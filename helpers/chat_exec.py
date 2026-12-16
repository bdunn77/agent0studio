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

from PIL import Image

from usr.plugins.agent0studio.helpers import image_engine as ie, segmentation

AUTO_OPS = {"adjust", "remove_bg", "upscale"}


def generate_image(client, prompt: str, model: str, aspect_ratio: str | None = None,
                   resolution: str | None = None,
                   transparent: bool = False) -> tuple[bytes, str, dict]:
    """Create a brand-new image through the Agent Zero API.

    Chat is expected to hand back a picture when the user asks for one, so this
    path is executed immediately rather than offered as a button.
    """
    from usr.plugins.agent0studio.helpers import image_engine as ie

    clean = (prompt or "").strip()
    if not clean:
        raise ValueError("No prompt to generate from.")

    payload = {
        "model": model,
        "prompt": clean,
        "format": "webp",
        "hide_watermark": True,
        "transparent_background": bool(transparent),
    }
    if aspect_ratio:
        payload["aspect_ratio"] = aspect_ratio
    if resolution:
        payload["resolution"] = resolution

    images = client.generate(payload)
    if not images:
        raise ValueError("The image API returned nothing.")
    first = images[0]
    return first.data, first.mime, {
        "op": "generate", "model": model, "prompt": clean,
        "engine": "a0-api", "aspect_ratio": aspect_ratio, "resolution": resolution,
    }


MAX_IMAGES_PER_REQUEST = 8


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
