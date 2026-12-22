"""Local image editing helpers for A0 Studio.

Everything here runs in-process with PIL + numpy so that background removal,
upscaling, adjustments, cropping and text work without any Venice edit endpoint
(the Agent Zero gateway exposes text-to-image, image edit and chat-completions only).
"""

from __future__ import annotations

import base64
import io

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

MAX_EDGE = 8192
DEFAULT_FONT_KEY = "inter"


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





# ------------------------------------------------------------ background remover
def remove_background(image: Image.Image, tolerance: int = 28, feather_px: float = 2.0,
                      seed_border: bool = True) -> Image.Image:
    """Flood-fill the background from border seeds and return a transparent PNG.

    Uses PIL only (no OpenCV): the border pixels are flood-filled to a sentinel
    colour, and every pixel that became the sentinel is background.
    """
    rgba = to_rgba(image)
    rgb = rgba.convert("RGB")
    w, h = rgb.size
    if w == 0 or h == 0:
        raise ImageError("Empty image")

    if not seed_border:
        alpha = Image.new("L", (w, h), 0)
    else:
        sentinel = (255, 0, 255)
        filled = rgb.copy()
        tol = max(0, int(tolerance))
        step = max(1, min(w, h) // 48)
        seeds = []
        for x in range(0, w, step):
            seeds.append((x, 0)); seeds.append((x, h - 1))
        for y in range(0, h, step):
            seeds.append((0, y)); seeds.append((w - 1, y))
        seen = set()
        for sx, sy in seeds:
            if (sx, sy) in seen:
                continue
            seen.add((sx, sy))
            if filled.getpixel((sx, sy)) == sentinel:
                continue
            ImageDraw.floodfill(filled, (sx, sy), sentinel, thresh=tol)
        # Build the alpha mask from the sentinel pixels.
        arr = np.asarray(filled)
        bg = np.all(arr == np.array(sentinel, dtype=np.uint8), axis=-1)
        alpha_arr = np.where(bg, 0, 255).astype(np.uint8)
        alpha = Image.fromarray(alpha_arr, "L")

    if feather_px and feather_px > 0:
        alpha = alpha.filter(ImageFilter.GaussianBlur(float(feather_px)))

    out = rgb.convert("RGBA")
    out.putalpha(alpha)
    return out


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
             align: str = "left", line_spacing: float = 1.2,
             valign: str = "top") -> Image.Image:
    """Draw (optionally multi-line) text on the image.

    The dragged point on the canvas is the *anchor*, so alignment is relative
    to it: left keeps the block starting at x, centre centres the block on x,
    right ends the block at x. Multiple lines align against each other exactly
    like a text editor. ``valign`` (top/middle/bottom) does the same on the
    vertical axis so the block can be centred on the image.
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
        # fonts.resolve already searches the bundled files first and OS sans-serif
        # fonts (Linux/macOS/Windows) after; load_default is the final safeguard.
        try:
            font = ImageFont.truetype(font_registry.resolve(DEFAULT_FONT_KEY), int(size))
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
    vmode = (valign or "top").strip().lower()
    draw_y = int(y)
    if vmode == "middle":
        draw_y = int(y) - block_h // 2
    elif vmode == "bottom":
        draw_y = int(y) - block_h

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







# The gateway's /v1/image/edit rejects any input whose short side is below
# 256 px ("Input image must be at least 256 pixels on each side", measured:
# 256x256 ok, 300x100 and 200x200 refused) and any image under 16384 pixels.
MIN_EDIT_SIDE = 256


def ensure_min_side(image: Image.Image, min_side: int = MIN_EDIT_SIDE) -> Image.Image:
    """Upscale a too-small image so its short side reaches `min_side`."""
    w, h = image.size
    short = min(w, h)
    if short >= min_side or short <= 0:
        return image
    scale = min_side / float(short)
    size = (max(min_side, int(round(w * scale))), max(min_side, int(round(h * scale))))
    return image.resize(size, Image.LANCZOS)


MAX_EDIT_SEND_SIDE = 2048


def edit_source_bytes(image: Image.Image, max_side: int = MAX_EDIT_SEND_SIDE) -> tuple[bytes, str]:
    """Encode ONE AI-edit source inside the gateway's rules in a single pass.

    >= 256 px on the short side (the gateway refuses anything smaller),
    <= `max_side` on the long side (the edit model re-renders at its own
    resolution tier anyway, and a 4K upload only makes the request slower),
    PNG only when the picture has alpha, JPEG q92 otherwise.
    """
    img = ensure_min_side(image)
    longest = max(img.size)
    if longest > max_side:
        ratio = max_side / float(longest)
        img = img.resize((max(1, int(img.width * ratio)),
                          max(1, int(img.height * ratio))), Image.LANCZOS)
    buffer = io.BytesIO()
    if img.mode in ("RGBA", "LA", "PA"):
        img.convert("RGBA").save(buffer, "PNG")
        return buffer.getvalue(), "image/png"
    img.convert("RGB").save(buffer, "JPEG", quality=92)
    return buffer.getvalue(), "image/jpeg"


# -------------------------------------------------- AI edit / inpaint helpers
def mask_alpha(mask: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Turn a painted mask (RGBA data URL, RGBA or L) into an L mask at `size`.

    The browser canvas paints with an opaque colour, so the alpha channel is
    what defines the selected area. A plain L mask (white = edit) is accepted
    too, which is the shape the old inpaint endpoint used to take.
    """
    w, h = size
    if mask.mode in ("RGBA", "LA", "PA"):
        alpha = mask.convert("RGBA").split()[3]
    else:
        alpha = mask.convert("L")
    if alpha.size != (w, h):
        alpha = alpha.resize((w, h), Image.LANCZOS)
    return alpha


def _small_mask(alpha: Image.Image, max_side: int = 512) -> tuple[Image.Image, float]:
    """Return a downscaled copy for fast geometry and the scale factor back."""
    longest = max(alpha.size)
    if longest <= max_side:
        return alpha, 1.0
    ratio = max_side / float(longest)
    small = alpha.resize((max(1, int(alpha.width * ratio)),
                          max(1, int(alpha.height * ratio))), Image.BILINEAR)
    return small, 1.0 / ratio


def mask_bbox(alpha: Image.Image, threshold: int = 8,
              pad_frac: float = 0.04) -> tuple[int, int, int, int] | None:
    """Bounding box of the painted area (padded), or None when nothing is painted."""
    small, scale = _small_mask(alpha)
    box = small.point(lambda v: 255 if v > threshold else 0).getbbox()
    if not box:
        return None
    x0, y0, x1, y1 = (int(round(v * scale)) for v in box)
    pad_x = int(round((x1 - x0) * pad_frac)) + 8
    pad_y = int(round((y1 - y0) * pad_frac)) + 8
    return (max(0, x0 - pad_x), max(0, y0 - pad_y),
            min(alpha.width, x1 + pad_x), min(alpha.height, y1 + pad_y))


def mask_coverage(alpha: Image.Image, threshold: int = 8) -> float:
    """Fraction (0..1) of the image the mask covers."""
    hist = alpha.convert("L").histogram()
    painted = sum(hist[threshold + 1:])
    return painted / float(max(1, alpha.width * alpha.height))


def overlay_doodle(base: Image.Image, strokes: Image.Image, opacity: float = 0.85) -> Image.Image:
    """Composite COLOURED doodle strokes over the base image for the edit model.

    Venice's public edit endpoints take no mask/region channel, so a doodle is
    sent as part of the picture: the user's coloured sketch is drawn over the
    photo (alpha = painted strokes) and the prompt names the colours, e.g.
    "a dog in the blue doodle and a bird in the green doodle". Returns RGB.
    """
    layer = strokes.convert("RGBA")
    if layer.size != base.size:
        layer = layer.resize(base.size, Image.LANCZOS)
    r, g, b, a = layer.split()
    if opacity < 0.999:
        a = a.point(lambda v: int(v * opacity))
    layer = Image.merge("RGBA", (r, g, b, a))
    return Image.alpha_composite(base.convert("RGBA"), layer).convert("RGB")


def masked_composite(base: Image.Image, edited_crop: Image.Image,
                     mask_crop: Image.Image, box: tuple[int, int, int, int],
                     softness: float = 8.0, match_color: bool = False) -> Image.Image:
    """Blend an AI-edited crop back into the full image through the painted mask.

    `mask_crop` is the alpha mask cropped to `box`. `softness` is the feather
    radius in pixels (0 = hard edge). `match_color` nudges the patch so its
    average colour inside the mask equals the original pixels there, removing
    most of the seam a brighter or cooler edit leaves along the mask edge.
    Returns an RGB image the same size as `base`.
    """
    x0, y0, x1, y1 = box
    w, h = max(1, x1 - x0), max(1, y1 - y0)
    crop = edited_crop.convert("RGB").resize((w, h), Image.LANCZOS)
    mask = mask_crop.convert("L").resize((w, h), Image.BILINEAR)
    if softness and softness > 0.05:
        mask = mask.filter(ImageFilter.GaussianBlur(radius=float(softness)))

    base_rgb = base.convert("RGB")
    before_crop = base_rgb.crop((x0, y0, x1, y1))
    if match_color:
        arr = np.asarray(crop, dtype=np.float32)
        ref = np.asarray(before_crop, dtype=np.float32)
        weights = np.asarray(mask, dtype=np.float32) > 64
        if int(weights.sum()) >= 16:
            delta = ref[weights].mean(axis=0) - arr[weights].mean(axis=0)
            delta = np.clip(delta, -60.0, 60.0)
            if float(np.abs(delta).max()) > 0.5:
                arr = np.clip(arr + delta, 0, 255)
                crop = Image.fromarray(arr.astype(np.uint8), "RGB")

    full_mask = Image.new("L", base_rgb.size, 0)
    full_mask.paste(mask, (x0, y0))
    full_patch = base_rgb.copy()
    full_patch.paste(crop, (x0, y0))
    return Image.composite(full_patch, base_rgb, full_mask)
