"""Background removal via real segmentation models (rembg / ONNX).

The original border flood fill only worked on flat, uniform backgrounds. Real
photographs need a saliency model, so this module runs U²-Net / ISNet locally
through onnxruntime. Sessions are cached per model because the first build can
take ~30s (weights are downloaded once, then reused from ~/.rembg).

Every entry point degrades gracefully: if rembg or its weights are unavailable
the caller falls back to the local flood-fill engine.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from PIL import Image

DEFAULT_MODEL = "isnet-general-use"
KNOWN_MODELS = [
    "isnet-general-use",
    "u2net",
    "u2netp",
    "u2net_human_seg",
    "silueta",
]

_LOCK = threading.Lock()
_SESSIONS: dict[str, object] = {}
_IMPORT_ERROR: str | None = None


@dataclass
class Cutout:
    image: Image.Image
    engine: str
    model: str = ""
    coverage: dict = field(default_factory=dict)


def rembg_available() -> bool:
    global _IMPORT_ERROR
    try:
        import rembg  # noqa: F401
        return True
    except Exception as exc:  # noqa: BLE001
        _IMPORT_ERROR = str(exc)
        return False


def import_error() -> str:
    return _IMPORT_ERROR or ""


def _session(model: str):
    """Build (and memoise) a rembg session for one model."""
    model = model if model in KNOWN_MODELS else DEFAULT_MODEL
    with _LOCK:
        if model in _SESSIONS:
            return _SESSIONS[model]
        from rembg import new_session

        session = new_session(model)
        _SESSIONS[model] = session
        return session


def _coverage(alpha: Image.Image) -> dict:
    import numpy as np

    arr = np.asarray(alpha)
    total = arr.size or 1
    return {
        "transparent_pct": round(100.0 * float((arr < 40).sum()) / total, 1),
        "opaque_pct": round(100.0 * float((arr > 215).sum()) / total, 1),
        "soft_pct": round(100.0 * float(((arr >= 40) & (arr <= 215)).sum()) / total, 1),
    }


def remove(image: Image.Image, model: str = DEFAULT_MODEL,
           refine_edges: bool = True, erode: int = 3) -> Cutout:
    """Run a real segmentation model and return an RGBA cutout.

    refine_edges uses rembg's alpha matting, which produces softer, more
    natural edges on hair and fur. It is slower, so it is optional.
    """
    from rembg import remove as rembg_remove

    session = _session(model)
    source = image.convert("RGB") if image.mode not in ("RGB", "RGBA") else image

    kwargs: dict = {"session": session}
    if refine_edges:
        kwargs.update({
            "alpha_matting": True,
            "alpha_matting_foreground_threshold": 240,
            "alpha_matting_background_threshold": 10,
            "alpha_matting_erode_size": max(1, int(erode)),
        })

    result = rembg_remove(source, **kwargs)
    if not isinstance(result, Image.Image):
        result = Image.open(result)
    result = result.convert("RGBA")

    return Cutout(
        image=result,
        engine="rembg" + ("+matting" if refine_edges else ""),
        model=model if model in KNOWN_MODELS else DEFAULT_MODEL,
        coverage=_coverage(result.split()[3]),
    )


def status() -> dict:
    return {
        "available": rembg_available(),
        "error": import_error(),
        "models": KNOWN_MODELS,
        "default": DEFAULT_MODEL,
        "loaded": sorted(_SESSIONS),
    }
