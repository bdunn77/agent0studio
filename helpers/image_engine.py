"""Local pixel engine for Agent0 Studio.

Everything here runs in-process with PIL/numpy/OpenCV so that background
removal, upscaling, adjustments, cropping and text work without any Venice edit
endpoint (the Agent Zero gateway exposes text-to-image + chat only).
"""

from __future__ import annotations

import base64
import io
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

MAX_EDGE = 8192


class ImageError(RuntimeError):
    pass


# --------------------------------------------------------------------- codecs
def decode(data: str | bytes) -> Image.Image:
    if isinstance(data, str):
        if data.startswith("data:") and "," in data:
            data = data.split(",", 1)[1]
        try:
            raw = base64.b64decode(data)
        except Exception as exc:  # noqa: BLE001
            raise ImageError(f"Invalid base64 image payload: {exc}") from exc
    else:
        raw = data
    try:
        image = Image.open(io.BytesIO(raw))
        image.load()
        return image
    except Exception as exc:  # noqa: BLE001
        raise ImageError(f"Unsupported or corrupt image data: {exc}") from exc


def encode(image: Image.Image, fmt: str = "png", quality: int = 92) -> tuple[str, str]:
    fmt = (fmt or "png").lower()
    buffer = io.BytesIO()
    if fmt in ("jpg", "jpeg"):
        image.convert("RGB").save(buffer, "JPEG", quality=quality, optimize=True)
        return base64.b64encode(buffer.getvalue()).decode(), "image/jpeg"
    if fmt == "webp":
        # method 2 is ~10x faster than 4 with almost no size penalty
        image.save(buffer, "WEBP", quality=quality, method=2)
        return base64.b64encode(buffer.getvalue()).decode(), "image/webp"
    # optimize=True costs seconds on large canvases (measured 6.1s vs 0.9s on a
    # 2048x2048 image) for a marginal size win, so it is left off deliberately.
    image.save(buffer, "PNG")
    return base64.b64encode(buffer.getvalue()).decode(), "image/png"


def encode_bytes(image: Image.Image, fmt: str = "webp", quality: int = 90) -> tuple[bytes, str]:
    """Encode straight to bytes, skipping the base64 round-trip."""
    fmt = (fmt or "webp").lower()
    buffer = io.BytesIO()
    if fmt in ("jpg", "jpeg"):
        image.convert("RGB").save(buffer, "JPEG", quality=quality, optimize=False)
        return buffer.getvalue(), "image/jpeg"
    if fmt == "png":
        image.save(buffer, "PNG")
        return buffer.getvalue(), "image/png"
    image.save(buffer, "WEBP", quality=quality, method=2)
    return buffer.getvalue(), "image/webp"


def to_rgba(image: Image.Image) -> Image.Image:
    return image.convert("RGBA") if image.mode != "RGBA" else image.copy()


def flatten(image: Image.Image, background: tuple[int, int, int] = (255, 255, 255)) -> Image.Image:
    if image.mode != "RGBA":
        return image.convert("RGB")
    canvas = Image.new("RGB", image.size, background)
    canvas.paste(image, mask=image.split()[3])
    return canvas


def clamp_edge(image: Image.Image, limit: int = MAX_EDGE) -> Image.Image:
    w, h = image.size
    if max(w, h) <= limit:
        return image
    scale = limit / max(w, h)
    return image.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)


# ------------------------------------------------------------ background remover
def remove_background(image: Image.Image, tolerance: int = 28, feather_px: float = 2.0,
                      seed_border: bool = True) -> Image.Image:
    """Flood-fill the background from border seeds and return a transparent PNG."""
    rgba = to_rgba(image)
    arr = np.asarray(rgba.convert("RGB"))
    h, w = arr.shape[:2]
    if h == 0 or w == 0:
        raise ImageError("Empty image")

    mask = np.zeros((h + 2, w + 2), np.uint8)
    filled = arr.copy()
    base_mask = np.zeros((h, w), np.uint8)

    if seed_border:
        seeds = []
        step = max(1, min(w, h) // 48)
        for x in range(0, w, step):
            seeds.append((x, 0))
            seeds.append((x, h - 1))
        for y in range(0, h, step):
            seeds.append((0, y))
            seeds.append((w - 1, y))
        seen = set()
        for sx, sy in seeds:
            key = (sx, sy)
            if key in seen:
                continue
            seen.add(key)
            if int(base_mask[sy, sx]) == 255:
                continue
            m = mask.copy()
            cv2.floodFill(filled, m, (sx, sy), (0, 0, 0),
                          loDiff=(tolerance,) * 3, upDiff=(tolerance,) * 3,
                          flags=8 | cv2.FLOODFILL_MASK_ONLY | (255 << 8))
            filled_mask = m[1:-1, 1:-1]
            base_mask = np.maximum(base_mask, filled_mask)
    else:
        base_mask[:] = 255

    alpha = 255 - base_mask
    if feather_px and feather_px > 0:
        alpha = cv2.GaussianBlur(alpha, (0, 0), feather_px)

    out = np.dstack([arr, alpha])
    return Image.fromarray(out, "RGBA")


# --------------------------------------------------------------------- upscale
def upscale(image: Image.Image, factor: float = 2.0, sharpen: bool = True,
            enhance: bool = False) -> Image.Image:
    factor = float(factor)
    if factor not in (2.0, 4.0) and not (1.0 < factor <= 4.0):
        factor = 2.0
    src = to_rgba(image)
    target = (max(1, int(src.width * factor)), max(1, int(src.height * factor)))
    if max(target) > MAX_EDGE:
        raise ImageError(f"Result would exceed {MAX_EDGE}px on the long edge.")

    big = src.resize(target, Image.LANCZOS)
    if enhance:
        big = big.filter(ImageFilter.UnsharpMask(radius=2.4, percent=135, threshold=3))
        big = ImageEnhance.Contrast(big).enhance(1.04)
    if sharpen:
        big = big.filter(ImageFilter.UnsharpMask(radius=1.2, percent=70, threshold=2))
    return big


# ----------------------------------------------------------------- adjustments
def adjust(image: Image.Image, brightness: float = 1.0, contrast: float = 1.0,
           saturation: float = 1.0, sharpness: float = 1.0, blur: float = 0.0,
           warmth: float = 0.0) -> Image.Image:
    out = to_rgba(image)
    alpha = out.split()[3] if out.mode == "RGBA" else None
    rgb = out.convert("RGB")
    if blur and blur > 0:
        rgb = rgb.filter(ImageFilter.GaussianBlur(float(blur)))
    if brightness != 1.0:
        rgb = ImageEnhance.Brightness(rgb).enhance(max(0.05, float(brightness)))
    if contrast != 1.0:
        rgb = ImageEnhance.Contrast(rgb).enhance(max(0.05, float(contrast)))
    if saturation != 1.0:
        rgb = ImageEnhance.Color(rgb).enhance(max(0.0, float(saturation)))
    if sharpness != 1.0:
        rgb = ImageEnhance.Sharpness(rgb).enhance(max(0.0, float(sharpness)))
    if warmth:
        arr = np.asarray(rgb).astype(np.int16)
        shift = int(float(warmth) * 30)
        arr[..., 0] = np.clip(arr[..., 0] + shift, 0, 255)
        arr[..., 2] = np.clip(arr[..., 2] - shift, 0, 255)
        rgb = Image.fromarray(arr.astype(np.uint8), "RGB")
    if alpha is not None:
        result = rgb.convert("RGBA")
        result.putalpha(alpha)
        return result
    return rgb


# ----------------------------------------------------- geometry and text tools
def crop(image: Image.Image, x: int, y: int, width: int, height: int) -> Image.Image:
    src = to_rgba(image)
    x = max(0, int(x)); y = max(0, int(y))
    width = max(1, int(width)); height = max(1, int(height))
    box = (x, y, min(src.width, x + width), min(src.height, y + height))
    if box[2] - box[0] < 1 or box[3] - box[1] < 1:
        raise ImageError("Invalid crop rectangle.")
    return src.crop(box)


def rotate(image: Image.Image, degrees: float = 90, expand: bool = True) -> Image.Image:
    return to_rgba(image).rotate(float(degrees), expand=expand, resample=Image.BICUBIC)


def flip(image: Image.Image, axis: str = "h") -> Image.Image:
    src = to_rgba(image)
    return src.transpose(Image.FLIP_LEFT_RIGHT if axis == "h" else Image.FLIP_TOP_BOTTOM)


def resize(image: Image.Image, width: int, height: int) -> Image.Image:
    width = max(1, min(MAX_EDGE, int(width)))
    height = max(1, min(MAX_EDGE, int(height)))
    return to_rgba(image).resize((width, height), Image.LANCZOS)


def fit_within(image: Image.Image, max_w: int, max_h: int) -> Image.Image:
    """Scale down to fit inside max_w x max_h. Never upscales."""
    try:
        width, height = image.size
        if not max_w or not max_h or not width or not height:
            return image
        scale = min(float(max_w) / width, float(max_h) / height, 1.0)
        if scale >= 0.999:
            return image
        return image.resize(
            (max(1, int(round(width * scale))), max(1, int(round(height * scale)))),
            Image.LANCZOS,
        )
    except Exception:  # noqa: BLE001
        return image


def center_square(image: Image.Image) -> Image.Image:
    """Crop the largest centred square."""
    try:
        width, height = image.size
        side = min(width, height)
        if side <= 0:
            return image
        left = (width - side) // 2
        top = (height - side) // 2
        return image.crop((left, top, left + side, top + side))
    except Exception:  # noqa: BLE001
        return image


ALIGNMENTS = {"left", "center", "right", "justify"}


def add_text(image: Image.Image, text: str, x: int, y: int, size: int = 48,
             color: str = "#ffffff", stroke: int = 0,
             stroke_color: str = "#000000", font_key: str = "inter",
             align: str = "left", line_spacing: float = 1.2) -> Image.Image:
    """Draw (optionally multi-line) text on the image.

    The dragged point on the canvas is the *anchor*, so alignment is relative
    to it: left keeps the block starting at x, centre centres the block on x,
    right ends the block at x. Multiple lines align against each other exactly
    like a text editor.
    """
    if not text.strip():
        raise ImageError("Enter text to add.")

    mode = (align or "left").strip().lower()
    if mode not in ALIGNMENTS:
        mode = "left"
    # PIL understands left/center/right for per-line alignment.
    line_align = {"left": "left", "center": "center", "right": "right",
                  "justify": "justify"}[mode]

    out = to_rgba(image)
    draw = ImageDraw.Draw(out)

    from PIL import ImageFont

    from usr.plugins.agent0studio.helpers import fonts as font_registry

    font = None
    try:
        font = ImageFont.truetype(font_registry.resolve(font_key), int(size))
    except Exception:  # noqa: BLE001
        font = None
    if font is None:
        try:
            font = ImageFont.truetype(
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", int(size))
        except Exception:  # noqa: BLE001
            font = ImageFont.load_default()

    body = text.replace("\r\n", "\n")
    spacing = max(0, int(round(int(size) * (float(line_spacing) - 1.0))))
    stroke_width = int(stroke)

    # Measure the block so the anchor can be honoured.
    try:
        box = draw.multiline_textbbox(
            (0, 0), body, font=font, spacing=spacing,
            align=line_align, stroke_width=stroke_width,
        )
        block_w = box[2] - box[0]
        block_h = box[3] - box[1]
        offset_x, offset_y = box[0], box[1]
    except Exception:  # noqa: BLE001
        block_w = block_h = 0
        offset_x = offset_y = 0

    draw_x = int(x)
    if mode == "center":
        draw_x = int(x) - block_w // 2
    elif mode == "right":
        draw_x = int(x) - block_w
    draw_y = int(y)

    # Compensate the bbox origin (negative for stroke/shadow) so the visible
    # block starts exactly at the requested point.
    draw.text(
        (draw_x - offset_x, draw_y - offset_y),
        body,
        font=font,
        fill=color,
        stroke_width=stroke_width,
        stroke_fill=stroke_color,
        align=line_align,
        spacing=spacing,
    )
    return out


def info(image: Image.Image) -> dict[str, Any]:
    return {
        "width": image.width,
        "height": image.height,
        "mode": image.mode,
        "has_alpha": image.mode == "RGBA",
    }


def thumbnail(image: Image.Image, edge: int = 320) -> str:
    copy = to_rgba(image)
    copy.thumbnail((edge, edge), Image.LANCZOS)
    b64, _ = encode(copy, "png")
    return b64
