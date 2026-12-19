"""Execute a chat-proposed edit and return the resulting image.

The chat assistant used to only *suggest* an action, leaving the user with text
and a button. A photo studio assistant should hand back the edited picture, so
the cheap, deterministic operations are applied immediately here and the result
is returned to the UI for inline display.

Only operations that need no extra model choice are executed automatically:
adjust, remove_bg and upscale. generate still requires a model and is surfaced
as an action button instead.
"""

from __future__ import annotations

import io
import time

from PIL import Image

from usr.plugins.agent0studio.helpers import image_engine as ie, segmentation

AUTO_OPS = {"adjust", "remove_bg", "upscale"}


MAX_IMAGES_PER_REQUEST = 8
MAX_BATCH_IMAGES = 16

# Failures that are worth one more attempt: the gateway rate-limits errors per
# minute and upstream 502s happen, so a single dropped model in a ten-model run
# is usually recovered by retrying.
_TRANSIENT = (
    "429", "rate limit", "too many", "timeout", "timed out", "502", "503",
    "504", "bad gateway", "unavailable", "connection reset", "temporarily",
)


def _short_reason(exc: Exception) -> str:
    text = " ".join(str(exc).split()) or exc.__class__.__name__
    return text if len(text) <= 160 else text[:157].rstrip() + "..."


def _generate_with_retry(client, payload: dict, attempts: int = 2):
    last = None
    for attempt in range(attempts):
        try:
            return client.generate(payload)
        except Exception as exc:  # noqa: BLE001
            last = exc
            low = str(exc).lower()
            if attempt + 1 >= attempts or not any(marker in low for marker in _TRANSIENT):
                raise
            time.sleep(1.5 + attempt)
    if last:
        raise last


MAX_PARALLEL_MODELS = 8


def generate_plan(client, plan: dict) -> dict:
    """Run a multi-model plan and report what each model actually produced.

    One failing model must not discard the others, and the caller needs to know
    which models failed and why: a chat reply that says "10 images" when three
    models errored is dishonest. Returns made/failures/used instead of raising,
    so the endpoint can still return the partial batch with an honest summary.

    Models run IN PARALLEL (bounded by MAX_PARALLEL_MODELS): the gateway accepts
    overlapping renders (measured: 2 concurrent 1K renders ~4.8s wall vs ~6s for
    one sequential), so a five-model comparison takes one model's time, not
    five. Results are collected in the ORIGINAL pick order so the batch order is
    stable, and each model still fulfils its own count sequentially.
    """
    prompt = str(plan.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("No prompt to generate from.")

    aspect = plan.get("aspect_ratio") or None
    resolution = plan.get("resolution") or None
    quality = plan.get("quality") or None
    transparent = bool(plan.get("transparent"))
    negative = str(plan.get("negative_prompt") or "").strip() or None

    picked = plan.get("picks") or []
    # Agentic recovery: when the user did NOT name a model, a failed model is
    # replaced by the next best unused one from this pool instead of returning
    # fewer images than asked. A failure measured in production: flux-3-1-image
    # rejecting a prompt with a content-policy error dropped one of five.
    alts = [str(m) for m in (plan.get("alts") or []) if m] if not plan.get("named") else []
    substitutions: list[dict] = []
    budget = MAX_BATCH_IMAGES
    made: list[tuple[bytes, str, dict]] = []
    failures: list[dict] = []
    used: list[dict] = []

    def _run_model(model: str, count: int, reason: str):
        """Generate `count` images from one model; returns (produced, error).

        Runs without touching shared state, so it is safe in a worker thread.
        The final `index` is assigned later, in collection order.

        When the count exceeds one gateway call's variant cap (4 at 1K, 2 at 2K,
        1 at 4K), the batches for THIS model now run concurrently too - a
        10-image single-model ask is 3 parallel calls instead of 3 serial ones.
        Short deliveries are topped up in a follow-up round.
        """
        produced_local: list[tuple[bytes, str, dict]] = []
        error_local = ""
        tier = str(resolution or "").strip().upper()
        batch_cap = 1 if tier in ("4K", "1.5K") else (2 if tier == "2K" else 4)

        def _one_batch(batch: int):
            payload = {
                "model": model,
                "prompt": prompt,
                "format": "webp",
                "hide_watermark": True,
                "transparent_background": transparent,
                "variants": batch,
            }
            if aspect:
                payload["aspect_ratio"] = aspect
            if resolution:
                payload["resolution"] = resolution
            if quality:
                payload["quality"] = quality
            if negative:
                payload["negative_prompt"] = negative
            try:
                generated = _generate_with_retry(client, payload)
            except Exception as exc:  # noqa: BLE001
                return [], _short_reason(exc)
            if not generated:
                return [], "The model returned no image."
            out = []
            for entry in generated[:batch]:
                out.append((entry.data, entry.mime, {
                    "op": "generate",
                    "model": model,
                    "prompt": prompt,
                    "engine": "a0-api",
                    "aspect_ratio": aspect,
                    "resolution": resolution,
                    "quality": quality,
                    "count": count,
                    "reason": reason,
                }))
            return out, ""

        remaining_local = count
        rounds = 0
        while remaining_local > 0 and rounds < 3:
            rounds += 1
            sizes: list[int] = []
            left = remaining_local
            while left > 0:
                sizes.append(min(batch_cap, left))
                left -= batch_cap
            if len(sizes) == 1:
                got, err = _one_batch(sizes[0])
                batches = [(got, err)]
            else:
                from concurrent.futures import ThreadPoolExecutor
                with ThreadPoolExecutor(max_workers=min(len(sizes), 4),
                                        thread_name_prefix="a0studio-batch") as pool:
                    batches = list(pool.map(_one_batch, sizes))
            got_this_round = 0
            for got, err in batches:
                if got:
                    produced_local.extend(got)
                    got_this_round += len(got)
                elif err:
                    error_local = error_local or err
            if got_this_round == 0:
                break  # nothing came back: do not loop again
            remaining_local -= got_this_round
        return produced_local, error_local

    # --- build the job list -------------------------------------------------
    jobs: list[dict] = []
    for pick in picked:
        model = str(pick.get("model") or "").strip()
        try:
            count = int(pick.get("count") or 1)
        except (TypeError, ValueError):
            count = 1
        if not model or count <= 0:
            continue
        jobs.append({"model": model, "count": count,
                     "reason": str(pick.get("reason") or "")})

    # --- run them in parallel (bounded) -------------------------------------
    results: list[tuple[list, str] | None] = [None] * len(jobs)
    workers = max(1, min(MAX_PARALLEL_MODELS, len(jobs)))
    if workers <= 1:
        for i, job in enumerate(jobs):
            results[i] = _run_model(job["model"], job["count"], job["reason"])
    else:
        from concurrent.futures import ThreadPoolExecutor, as_completed
        with ThreadPoolExecutor(max_workers=workers,
                                thread_name_prefix="a0studio-gen") as pool:
            futures = {
                pool.submit(_run_model, job["model"], job["count"], job["reason"]): i
                for i, job in enumerate(jobs)
            }
            for fut in as_completed(futures):
                i = futures[fut]
                try:
                    results[i] = fut.result()
                except Exception as exc:  # noqa: BLE001
                    results[i] = ([], _short_reason(exc))

    # --- collect in original order, substituting for short/failed runs ------
    def _append(produced_list):
        for item in produced_list:
            meta = dict(item[2])
            meta["index"] = len(made) + 1
            made.append((item[0], item[1], meta))

    for job, res in zip(jobs, results):
        model, count = job["model"], job["count"]
        produced, error = res if res else ([], "no result")

        if len(produced) < count and alts:
            missing = count - len(produced)
            while missing > 0 and alts and budget - len(made) - len(produced) > 0:
                replacement = alts.pop(0)
                extra, extra_error = _run_model(replacement, missing, "auto-fallback")
                if extra:
                    produced = list(produced) + list(extra)
                    substitutions.append({
                        "failed": model,
                        "replaced_with": replacement,
                        "count": len(extra),
                        "reason": error or extra_error or "short batch",
                    })
                    failures.append({"model": model,
                                     "error": (error or "short batch") + f" (replaced by {replacement})"})
                    missing -= len(extra)
                else:
                    failures.append({"model": replacement, "error": extra_error or "no image"})
            if len(produced) >= count:
                error = ""

        if len(produced) < count:
            detail = error or f"returned {len(produced)} of {count} images"
            failures.append({"model": model, "error": detail})
        if produced:
            took = len(produced)
            if budget - len(made) < took:
                produced = produced[: max(0, budget - len(made))]
                took = len(produced)
            if took:
                _append(produced)
                # Attribute every image to the model that ACTUALLY produced it.
                # A fallback image was previously counted under the failed
                # model's name, so the reply named the wrong producer.
                by_model: dict[str, int] = {}
                for item in produced:
                    meta_m = str((item[2] or {}).get("model") or model)
                    by_model[meta_m] = by_model.get(meta_m, 0) + 1
                for meta_m, n_made in by_model.items():
                    reason = job["reason"] if meta_m == model else "auto-fallback"
                    used.append({"model": meta_m, "count": n_made, "reason": reason})
                budget -= took

    if not made and not failures:
        raise ValueError("The image API returned nothing.")
    return {"made": made, "failures": failures, "used": used,
            "substitutions": substitutions}


def generate_images(client, prompt: str, model: str,
                    aspect_ratio: str | None = None,
                    resolution: str | None = None,
                    count: int = 1,
                    transparent: bool = False) -> list[tuple[bytes, str, dict]]:
    """Create one or more images and report exactly what was used.

    The user can ask for several pictures and can name a model, size or
    resolution in the same sentence, so the count is honoured rather than
    silently reduced to one. The gateway accepts up to four variants per call,
    so larger requests are split across calls.
    """
    clean = (prompt or "").strip()
    if not clean:
        raise ValueError("No prompt to generate from.")

    try:
        wanted = int(count)
    except (TypeError, ValueError):
        wanted = 1
    wanted = max(1, min(MAX_IMAGES_PER_REQUEST, wanted))

    results: list[tuple[bytes, str, dict]] = []
    remaining = wanted

    # High resolution tiers multiply the response size, and the gateway aborts
    # with 502 "Upstream response body too large" when several large variants
    # arrive at once. Send fewer per call as the tier grows.
    tier = str(resolution or "").strip().upper()
    batch_cap = 1 if tier in ("4K", "1.5K") else (2 if tier == "2K" else 4)
    errors: list[str] = []
    while remaining > 0:
        batch = min(batch_cap, remaining)
        payload = {
            "model": model,
            "prompt": clean,
            "format": "webp",
            "hide_watermark": True,
            "transparent_background": bool(transparent),
            "variants": batch,
        }
        if aspect_ratio:
            payload["aspect_ratio"] = aspect_ratio
        if resolution:
            payload["resolution"] = resolution

        images = client.generate(payload)
        if not images:
            raise ValueError("The image API returned nothing.")
        for image in images[:batch]:
            results.append((image.data, image.mime, {
                "op": "generate",
                "model": model,
                "prompt": clean,
                "engine": "a0-api",
                "aspect_ratio": aspect_ratio,
                "resolution": resolution,
                "index": len(results) + 1,
                "count": wanted,
            }))
        remaining -= min(batch, len(images))
        if len(images) < batch:
            break
    return results


def generate_image(client, prompt: str, model: str, aspect_ratio: str | None = None,
                   resolution: str | None = None,
                   transparent: bool = False) -> tuple[bytes, str, dict]:
    """Single-image wrapper kept for existing callers."""
    made = generate_images(client, prompt, model, aspect_ratio, resolution, 1, transparent)
    if not made:
        raise ValueError("The image API returned nothing.")
    return made[0]


def runnable(action: dict | None) -> bool:
    return bool(action) and str(action.get("op")) in AUTO_OPS


def _num(params: dict, key: str, default: float) -> float:
    try:
        return float(params.get(key))
    except (TypeError, ValueError):
        return default


def execute(action: dict, blob: bytes) -> tuple[bytes, str, dict]:
    """Apply one action to an image and return (png_bytes, mime, meta)."""
    op = str(action.get("op"))
    image = Image.open(io.BytesIO(blob))
    image.load()
    meta: dict = {"op": op}

    if op == "adjust":
        result = ie.adjust(
            image,
            brightness=_num(action, "brightness", 1.0),
            contrast=_num(action, "contrast", 1.0),
            saturation=_num(action, "saturation", 1.0),
            sharpness=_num(action, "sharpness", 1.0),
            blur=_num(action, "blur", 0.0),
            warmth=_num(action, "warmth", 0.0),
        )
        meta.update({k: action[k] for k in
                     ("brightness", "contrast", "saturation", "sharpness", "blur", "warmth")
                     if k in action})
        meta["engine"] = "local-engine"

    elif op == "remove_bg":
        if segmentation.rembg_available():
            cut = segmentation.remove(image, model=str(action.get("model") or segmentation.DEFAULT_MODEL),
                                      refine_edges=bool(action.get("refine_edges", True)))
            result = cut.image
            meta.update({"engine": cut.engine, "model": cut.model, "coverage": cut.coverage})
        else:
            result = ie.remove_background(image)
            meta["engine"] = "flood-fill"

    elif op == "upscale":
        factor = 4.0 if _num(action, "factor", 2.0) >= 3 else 2.0
        result = ie.upscale(image, factor=factor,
                            enhance=bool(action.get("enhance", False)))
        meta.update({"engine": "local-engine", "factor": factor})

    else:
        raise ValueError(f"Operation cannot be auto-applied: {op}")

    buffer = io.BytesIO()
    result.convert("RGBA").save(buffer, "PNG")
    meta.update({"width": result.width, "height": result.height})
    return buffer.getvalue(), "image/png", meta
