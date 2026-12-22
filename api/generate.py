"""Text-to-image generation through the Agent Zero API.

Supports generating from **several models in one request** so the user can
compare them side by side: `models: ["venice-sd35", "z-image-turbo"]` produces
one batch per model, each conformed to that model's own sizing rules, and every
result records the model that made it.
"""

import asyncio
import time

from helpers.api import ApiHandler, Request, Response

from usr.plugins.agent0studio.helpers import studio

SEED_MAX = 999999999

# How many models may render at once. The gateway accepts overlapping renders
# (measured: 2 concurrent 1K renders ~4.8s wall vs ~6s serial), so a multi-model
# run on the Image tab is one model's time instead of N. Kept conservative so a
# 4-or-5 model batch does not trip the per-minute error limiter.
MAX_PARALLEL_MODELS = 8

# The gateway accepts at most 4 `variants` in ONE call, which used to cap the
# whole run at 4 images per model. Bigger counts are now split into several
# small calls (run in parallel), so the cap here is a budget guard, not the
# gateway limit.
MAX_PER_MODEL = 12
MAX_TOTAL_IMAGES = 32


def _clamp_seed(value):
    """Fit a seed into the range the gateway accepts.

    Measured: 999999999 succeeds, 1000000000 fails with "Invalid request
    parameters". Clamping here keeps the stored seed honest, since the record is
    written from this payload.
    """
    if value in (None, ""):
        return None
    try:
        return max(0, min(SEED_MAX, int(value)))
    except (TypeError, ValueError):
        return None


def _base_payload(input: dict) -> dict:
    """Shared request fields, without the model."""
    payload = {
        "prompt": (input.get("prompt") or "").strip(),
        "negative_prompt": (input.get("negative_prompt") or "").strip() or None,
        "aspect_ratio": input.get("aspect_ratio") or None,
        "resolution": input.get("resolution") or None,
        "quality": input.get("quality") or None,
        "width": input.get("width") or None,
        "height": input.get("height") or None,
        "steps": input.get("steps") or None,
        "cfg_scale": input.get("cfg_scale") or None,
        # Clamp here, not only in the client: the asset record stores this value,
        # so it must be the seed the gateway actually used (ceiling 999999999).
        "seed": _clamp_seed(input.get("seed")),
        "style_preset": (input.get("style_preset") or "").strip() or None,
        "lora_strength": input.get("lora_strength") or None,
        "format": input.get("format") or "png",
        "hide_watermark": bool(input.get("hide_watermark", True)),
        "safe_mode": bool(input.get("safe_mode", False)),
        "transparent_background": bool(input.get("transparent_background", False)),
        "embed_exif_metadata": bool(input.get("embed_exif_metadata", True)),
    }
    refs = input.get("style_references") or []
    if isinstance(refs, list) and refs:
        payload["style_references"] = refs
    return payload


def _requested_models(input: dict) -> list[str]:
    """Read the requested models, keeping order and dropping duplicates."""
    raw = input.get("models")
    candidates: list[str] = []
    if isinstance(raw, list):
        candidates = [str(m or "").strip() for m in raw]
    elif isinstance(raw, str) and raw.strip():
        candidates = [raw.strip()]
    single = str(input.get("model") or "").strip()
    if single:
        candidates.append(single)

    seen: set[str] = set()
    ordered: list[str] = []
    for model_id in candidates:
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        ordered.append(model_id)
    # No cap: a run may use as many distinct models as the caller sends.
    return ordered


TRANSIENT_MARKERS = (
    "429", "rate limit", "too many", "timeout", "timed out", "502", "503",
    "504", "bad gateway", "unavailable", "connection reset", "temporarily",
)


def _short_reason(exc: Exception) -> str:
    """A short, readable failure reason for one model."""
    text = " ".join(str(exc).split()) or exc.__class__.__name__
    low = text.lower()
    if "image model pricing unavailable" in low:
        return ("This model is not usable right now - the gateway reports its "
                "pricing unavailable (upstream 503). Pick another model.")
    return text if len(text) <= 160 else text[:157].rstrip() + "..."


def _generate_with_retry(client, payload, attempts: int = 2):
    """Generate, retrying once when the failure looks transient.

    With several models in one run, the gateway's per-minute error limiter and
    occasional upstream 502s can drop a model. One retry recovers most of them
    instead of silently returning fewer images than the user asked for.
    """
    last = None
    for attempt in range(attempts):
        try:
            return client.generate(payload)
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt + 1 >= attempts or not _transient(exc):
                raise
            time.sleep(1.5 + attempt)
    if last:
        raise last


def _edit_model_ids(client) -> set[str]:
    """Model ids the gateway's /v1/image/edit endpoint accepts (type=inpaint)."""
    try:
        return {str(m.get("id")) for m in client.list_models("inpaint") if m.get("id")}
    except Exception:  # noqa: BLE001
        return set()


def _transient(exc: Exception) -> bool:
    low = str(exc).lower()
    if "pricing unavailable" in low:
        return False   # Venice has no price for this model: retrying cannot help
    return any(m in low for m in TRANSIENT_MARKERS)


def _edit_with_retry(client, payload: dict, attempts: int = 2, multi: bool = False):
    """One edit call; `multi` routes to /image/multi-edit (several images)."""
    last = None
    for attempt in range(attempts):
        try:
            return client.multi_edit(payload) if multi else client.edit(payload)
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt + 1 >= attempts or not _transient(exc):
                raise
            time.sleep(1.5 + attempt)
    if last:
        raise last


def _ref_parent_ids(input: dict) -> list[str]:
    """Library asset ids used as style references, in order.

    The client sends the image bytes the gateway needs; `asset_id` rides along
    so the saved child record can point back at the exact library images that
    shaped it.
    """
    out: list[str] = []
    raw = input.get("style_references") or []
    if not isinstance(raw, list):
        return out
    for ref in raw:
        if not isinstance(ref, dict):
            continue
        aid = str(ref.get("asset_id") or ref.get("assetId") or "").strip()
        if aid and aid not in out:
            out.append(aid)
    return out


class Generate(ApiHandler):
    async def process(self, input: dict, request: Request) -> dict | Response:
        # Every step here blocks (gateway HTTP calls, file writes). Running it
        # on the event loop serialised the pool's workers behind one another
        # and stalled every other request while a run was in flight - the same
        # bug that was fixed in the vision chat handler that has since been removed.
        return await asyncio.to_thread(self._process_blocking, input)

    def _process_blocking(self, input: dict) -> dict | Response:
        base = _base_payload(input)
        ref_parents = _ref_parent_ids(input)
        # One id for the whole run, stamped on every image it produces, so the
        # UI can regroup the exact batch later instead of guessing by prompt.
        batch_id = str(input.get("batch") or "").strip()[:64] or None
        models = _requested_models(input)
        if not models:
            return {"ok": False, "error": "Choose at least one image model."}
        if not base["prompt"]:
            return {"ok": False, "error": "Enter a prompt."}

        try:
            wanted = int(input.get("n") or 1)
        except (TypeError, ValueError):
            wanted = 1
        wanted = max(1, min(MAX_PER_MODEL, wanted))
        if wanted * len(models) > MAX_TOTAL_IMAGES:
            return {"ok": False,
                    "error": f"That is {wanted * len(models)} images; the cap is "
                             f"{MAX_TOTAL_IMAGES} per run. Lower the count or use fewer models."}

        client = studio.client()
        edit_ids = _edit_model_ids(client)
        # References are attached: every model in the run must be able to use
        # them (an editing model or a reference-capable model). A plain image
        # model would silently ignore the reference, and recording it as a
        # reference parent would make the UI claim a link that does not exist.
        if ref_parents:
            for model_id in models:
                if model_id in edit_ids:
                    continue
                cons = client._constraints_for(model_id) or {}
                max_refs = int(cons.get("maxStyleReferences") or 0)
                if max_refs <= 0:
                    return {"ok": False, "error": (
                        f"{model_id} cannot use references - choose a reference or "
                        "editing model, remove it, or clear the references.")}
                if len(ref_parents) > max_refs:
                    return {"ok": False, "error": (
                        f"{model_id} takes at most {max_refs} reference(s) - remove "
                        f"{len(ref_parents) - max_refs} or deselect that model.")}
        source_image = input.get("source_image") or None
        raw_sources = input.get("source_images")
        if not isinstance(raw_sources, list) or not raw_sources:
            raw_sources = [source_image] if source_image else []
        raw_ids = input.get("source_asset_ids")
        if not isinstance(raw_ids, list):
            raw_ids = [input.get("source_asset_id")] if input.get("source_asset_id") else []
        source_parent = str(next((i for i in raw_ids if i), "") or "").strip() or None
        saved: list[dict] = []
        failures: list[dict] = []

        # ---- prepare the edit sources ONCE for the whole run -----------------
        # Decoding and re-encoding a multi-megabyte upload per model/per image
        # was wasted work: every edit call carries the same prepared data URLs.
        # Edit models accept several input images (maxInputImages in their
        # constraints: base image + reference images); ALL attached images go.
        edit_source_urls: list[str] = []
        edit_source_error = ""
        if any(mid in edit_ids for mid in models):
            if not raw_sources:
                edit_source_error = "Attach or load the image to edit first."
            else:
                import base64 as _b64
                from usr.plugins.agent0studio.helpers import image_engine as _ie
                tier = str(base.get("resolution") or "").strip().upper()
                max_side = 1280 if tier == "1K" else _ie.MAX_EDIT_SEND_SIDE
                for raw_source in raw_sources:
                    if not raw_source:
                        continue
                    try:
                        blob = studio.resolve_image(raw_source)
                        src_img = _ie.decode(blob)
                        out_b, mime = _ie.edit_source_bytes(src_img, max_side=max_side)
                        edit_source_urls.append(f"data:{mime};base64," + _b64.b64encode(out_b).decode())
                    except Exception as exc:  # noqa: BLE001
                        edit_source_error = str(exc)[:200]
                if not edit_source_urls and not edit_source_error:
                    edit_source_error = "Attach or load the image to edit first."

        def _run_edit(model_id: str, payload: dict):
            """One AI edit model: the attached reference (explicit source) is the
            picture to change and the prompt is the instruction. /v1/image/edit
            takes one image and returns bytes, so N images here are N calls.
            """
            if not edit_source_urls:
                return model_id, payload, None, edit_source_error or "Attach or load the image to edit first."
            # Per-model input cap (maxInputImages; docs: 3 without it, 1 without
            # combineImages). Extra references beyond the cap are dropped.
            cons = client._constraints_for(model_id) or {}
            cap = int(cons.get("maxInputImages") or 0) or (3 if cons.get("combineImages") is not False else 1)
            imgs = edit_source_urls[:max(1, cap)]
            multi = len(imgs) > 1
            if multi:
                call = {
                    "modelId": model_id,
                    "prompt": payload["prompt"],
                    "images": imgs,
                    "output_format": payload.get("format") or "png",
                    "safe_mode": payload.get("safe_mode", False),
                    "transparent_background": payload.get("transparent_background", False),
                }
            else:
                call = {
                    "model": model_id,
                    "prompt": payload["prompt"],
                    "image": imgs[0],
                    "output_format": payload.get("format") or "png",
                    "safe_mode": payload.get("safe_mode", False),
                    "transparent_background": payload.get("transparent_background", False),
                }
            if payload.get("resolution"):
                call["resolution"] = payload["resolution"]
            if payload.get("aspect_ratio"):
                call["aspect_ratio"] = payload["aspect_ratio"]

            fallback_note = ""

            def _one(_i):
                nonlocal fallback_note
                try:
                    got = _edit_with_retry(client, call, multi=multi)
                    # It worked: if it was flagged unavailable before, clear it.
                    try:
                        studio.clear_model_unavailable(model_id)
                    except Exception:  # noqa: BLE001
                        pass
                    return got, ""
                except Exception as exc:  # noqa: BLE001
                    low = str(exc).lower()
                    # Remember a model the gateway says it cannot price so the
                    # picker flags it "unavailable" instead of letting the user
                    # pick it and wait for the same failure again.
                    if "pricing unavailable" in low:
                        try:
                            studio.mark_model_unavailable(model_id, str(exc)[:200])
                        except Exception:  # noqa: BLE001
                            pass
                    # The Agent Zero gateway sometimes refuses the multi-edit
                    # route with its pricing validator ("Invalid or unsupported
                    # image pricing parameters"). Rather than fail the run and
                    # lose a paid edit, fall back to the single-image edit with
                    # the base picture and say so.
                    if multi and ("pricing" in low or "not supported" in low):
                        try:
                            single = {"model": model_id, "prompt": call["prompt"],
                                      "image": imgs[0]}
                            for k in ("resolution", "aspect_ratio", "safe_mode",
                                      "output_format", "transparent_background"):
                                if k in call:
                                    single[k] = call[k]
                            got = _edit_with_retry(client, single, multi=False)
                            fallback_note = ("The gateway refused the multi-image edit for "
                                             f"{model_id} ({_short_reason(exc)}); "
                                             "used the first image only.")
                            return got, fallback_note
                        except Exception as exc2:  # noqa: BLE001
                            return None, _short_reason(exc2)
                    return None, _short_reason(exc)

            if wanted == 1:
                pairs = [_one(0)]
            else:
                # The edit endpoint has no batch parameter: N images = N calls.
                from concurrent.futures import ThreadPoolExecutor
                with ThreadPoolExecutor(max_workers=min(wanted, 4),
                                        thread_name_prefix="a0studio-edit") as pool:
                    pairs = list(pool.map(_one, range(wanted)))
            images = [g for g, _e in pairs if g]
            error = next((e for _g, e in pairs if e), "")
            if not images:
                return model_id, payload, None, error or "The edit model returned no image."
            # A fallback note (multi-image refused -> first image only) must
            # reach the user even when all images came back.
            note = error if fallback_note and error == fallback_note else ""
            if len(images) < wanted:
                note = note or f"returned {len(images)} of {wanted}"
            return model_id, payload, images, note

        def _run_one(model_id: str):
            """Render `wanted` images from one model; returns (model, payload,
            images, error). Safe in a worker thread: it only reads the shared
            payload and calls the HTTP client; nothing is saved here.

            The gateway takes at most 4 variants per call, so a count above 4
            is split into several small calls fired IN PARALLEL, with a
            follow-up round if a call returns fewer than asked.
            """
            payload = dict(base, model=model_id)
            if model_id in edit_ids:
                return _run_edit(model_id, payload)
            tier = str(base.get("resolution") or "").strip().upper()
            batch_cap = 1 if tier in ("4K", "1.5K") else (2 if tier == "2K" else 4)

            def _batch(size: int):
                call = dict(payload, variants=size)
                try:
                    got = _generate_with_retry(client, call)
                except Exception as exc:  # noqa: BLE001
                    return None, _short_reason(exc)
                if not got:
                    return None, "The model returned no image."
                return got[:size], ""

            images = []
            error = ""
            remaining = wanted
            rounds = 0
            while remaining > 0 and rounds < 3:
                rounds += 1
                sizes = []
                left = remaining
                while left > 0:
                    sizes.append(min(batch_cap, left))
                    left -= batch_cap
                if len(sizes) == 1:
                    batches = [_batch(sizes[0])]
                else:
                    from concurrent.futures import ThreadPoolExecutor
                    with ThreadPoolExecutor(max_workers=min(len(sizes), 4),
                                            thread_name_prefix="a0studio-batch") as pool:
                        batches = list(pool.map(_batch, sizes))
                got_round = 0
                for got, err in batches:
                    if got:
                        images.extend(got)
                        got_round += len(got)
                    elif err:
                        error = error or err
                if got_round == 0:
                    break
                remaining -= got_round
            if not images:
                return model_id, payload, None, error or "The model returned no image."
            return model_id, payload, images, ("" if len(images) >= wanted else f"returned {len(images)} of {wanted}")

        # Render models in parallel (bounded), then save in the ORIGINAL model
        # order so the library order and the response order stay stable.
        results: list = [None] * len(models)
        workers = max(1, min(MAX_PARALLEL_MODELS, len(models)))
        if workers <= 1:
            for i, model_id in enumerate(models):
                results[i] = _run_one(model_id)
        else:
            from concurrent.futures import ThreadPoolExecutor, as_completed
            with ThreadPoolExecutor(max_workers=workers,
                                    thread_name_prefix="a0studio-img") as pool:
                futures = {pool.submit(_run_one, mid): i
                           for i, mid in enumerate(models)}
                for fut in as_completed(futures):
                    i = futures[fut]
                    try:
                        results[i] = fut.result()
                    except Exception as exc:  # noqa: BLE001
                        results[i] = (models[i], None, None, _short_reason(exc))

        # Defensive: an unset slot must not crash the whole run.
        results = [r if r else (models[i], None, None, "no result")
                   for i, r in enumerate(results)]

        for model_id, payload, images, err in results:
            if not images:
                failures.append({"model": model_id,
                                 "error": err or "The model returned no image."})
                continue
            if err:
                # Partial run: keep the images that were paid for and still
                # report the shortfall against the model. Discarding them here
                # threw away real output (e.g. 2 of 4 returned).
                failures.append({"model": model_id, "error": err})
            for generated in images:
                settings = generated.meta.get("settings") or {}
                if model_id in edit_ids:
                    record = studio.add_asset(
                        generated.data,
                        generated.mime,
                        {
                            "kind": "edit",
                            "op": "ai_edit",
                            "prompt": payload["prompt"],
                            "model": generated.meta.get("model") or model_id,
                            "settings": settings,
                            "parent": source_parent,
                            "batch": batch_id,
                        },
                    )
                else:
                    record = studio.add_asset(
                        generated.data,
                        generated.mime,
                        {
                            "kind": "generation",
                            "op": "generate",
                            "prompt": payload["prompt"],
                            "model": model_id,
                            "seed": payload.get("seed"),
                            "format": payload.get("format"),
                            "settings": settings,
                            "ref_parents": ref_parents,
                            "parent": ref_parents[0] if ref_parents else None,
                            "batch": batch_id,
                        },
                    )
                record["url"] = f"/api/plugins/agent0studio/media?id={record['id']}"
                record["thumb_url"] = studio.thumb_url(record["id"])
                saved.append(record)

        if not saved:
            detail = failures[0]["error"] if failures else "No images were returned."
            return {"ok": False, "error": detail, "failures": failures}

        return {
            "ok": True,
            "images": saved,
            "models": models,
            "failures": failures,
            "count": len(saved),
        }
