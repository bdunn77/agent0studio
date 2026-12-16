"""Prepare images for vision chat.

The chat endpoint used to send the canvas at full resolution as PNG. A 1024²
canvas becomes a ~1.9 MB data URL and a 4K canvas 20 MB+, which made requests
slow enough that the UI appeared frozen. Vision models do not need that detail:
both providers resize internally anyway.

Images are therefore downscaled to a bounded long edge and encoded as WebP,
which keeps payloads around 30-120 KB with no visible loss for analysis.
"""

from __future__ import annotations

import base64
import io

from PIL import Image

MAX_EDGE = 768
QUALITY = 82
MAX_IMAGES = 4


def data_url(blob: bytes) -> tuple[str, str]:
    """Return a small (data-url, mime) pair for one image."""
    with Image.open(io.BytesIO(blob)) as opened:
        image = opened.convert("RGB")
    if max(image.size) > MAX_EDGE:
        image.thumbnail((MAX_EDGE, MAX_EDGE), Image.LANCZOS)

    buffer = io.BytesIO()
    image.save(buffer, "WEBP", quality=QUALITY, method=4)
    encoded = base64.b64encode(buffer.getvalue()).decode()
    return f"data:image/webp;base64,{encoded}", "image/webp"


def describe_payload(blob: bytes) -> dict:
    return {"bytes": len(blob)}
