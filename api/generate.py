"""Text-to-image generation through the Agent Zero API.

Supports generating from **several models in one request** so the user can
compare them side by side: `models: ["venice-sd35", "z-image-turbo"]` produces
one batch per model, each conformed to that model's own sizing rules, and every
result records the model that made it.
"""

import time

from helpers.api import ApiHandler, Request, Response

from usr.plugins.agent0studio.helpers import studio

SEED_MAX = 999999999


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
        "variants": max(1, min(4, int(input.get("n") or 1))),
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
            low = str(exc).lower()
            if attempt + 1 >= attempts or not any(m in low for m in TRANSIENT_MARKERS):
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
        base = _base_payload(input)
        ref_parents = _ref_parent_ids(input)
        models = _requested_models(input)
        if not models:
            return {"ok": False, "error": "Choose at least one image model."}
        if not base["prompt"]:
            return {"ok": False, "error": "Enter a prompt."}

        client = studio.client()
        saved: list[dict] = []
        failures: list[dict] = []

        for model_id in models:
            payload = dict(base, model=model_id)
            try:
                images = _generate_with_retry(client, payload)
            except Exception as exc:  # noqa: BLE001
                # One failing model must not discard the others, and the reason
                # must be readable so the UI can name the model that failed.
                failures.append({"model": model_id, "error": _short_reason(exc)})
                continue

            if not images:
                # A 200 with an empty image list used to save nothing and record
                # no failure, so that model silently disappeared from the run.
                failures.append({"model": model_id,
                                 "error": "The model returned no image."})
                continue

            for generated in images:
                settings = generated.meta.get("settings") or {}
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
                        # Lineage: the library images this generation used as
                        # style references. `parent` alone is one-to-one (edits),
                        # while a generation can be shaped by several images.
                        "ref_parents": ref_parents,
                        "parent": ref_parents[0] if ref_parents else None,
                    },
                )
                record["url"] = f"/api/plugins/agent0studio/media?id={record['id']}"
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
