"""Local pixel editing operations (no Venice edit endpoint required)."""

import base64

from helpers.api import ApiHandler, Request, Response

from usr.plugins.agent0studio.helpers import image_engine as ie, segmentation, studio



class Edit(ApiHandler):
    async def process(self, input: dict, request: Request) -> dict | Response:
        action = (input.get("action") or "").strip()
        try:
            source = input.get("image")
            if not source:
                raise ie.ImageError("No image supplied.")
            base = ie.decode(studio.resolve_image(source))
            meta: dict = {"op": action}

            if action == "remove_bg":
                out = None
                engine = ""
                coverage = {}
                model_name = str(input.get("model") or segmentation.DEFAULT_MODEL)
                refine = bool(input.get("refine_edges", True))
                # Engine choice: local AI segmentation, then flood fill.
                choice = str(input.get("engine") or "auto").lower()
                try_local = choice in ("auto", "local", "ai") and segmentation.rembg_available()

                # 1) Local AI segmentation (rembg / ONNX): free and always on-device.
                if out is None and try_local:
                    try:
                        cut = segmentation.remove(base, model=model_name, refine_edges=refine,
                                                  erode=int(input.get("erode") or 3))
                        out = cut.image
                        engine = cut.engine
                        coverage = cut.coverage
                        model_name = cut.model
                    except Exception as exc:  # noqa: BLE001
                        meta["segmentation_error"] = str(exc)[:200]

                # 2) Last resort: the old flood fill (flat backgrounds only).
                if out is None:
                    out = ie.remove_background(
                        base,
                        tolerance=int(input.get("tolerance") or 28),
                        feather_px=float(input.get("feather") or 2),
                        seed_border=bool(input.get("seed_border", True)),
                    )
                    engine = "flood-fill"

                meta.update({"engine": engine, "model": model_name, "coverage": coverage})
            elif action == "upscale":
                factor = float(input.get("factor") or 2)
                out = ie.upscale(
                    base,
                    factor=factor,
                    sharpen=bool(input.get("sharpen", True)),
                    enhance=bool(input.get("enhance", False)),
                )
                meta.update({"factor": factor, "engine": "local-engine"})
            elif action == "adjust":
                # Adjustments are absolute against a saved baseline, so returning a
                # slider to its default restores the original pixels instead of
                # stacking on top of the previous result.
                baseline = input.get("source")
                target = ie.decode(studio.resolve_image(baseline)) if baseline else base
                out = ie.adjust(
                    target,
                    brightness=float(input.get("brightness") or 1),
                    contrast=float(input.get("contrast") or 1),
                    saturation=float(input.get("saturation") or 1),
                    sharpness=float(input.get("sharpness") or 1),
                    blur=float(input.get("blur") or 0),
                    warmth=float(input.get("warmth") or 0),
                )
                meta.update({k: input.get(k) for k in
                             ("brightness", "contrast", "saturation", "sharpness", "blur", "warmth")})
            elif action == "crop":
                out = ie.crop(base, input.get("x") or 0, input.get("y") or 0,
                              input.get("width") or base.width, input.get("height") or base.height)
            elif action == "rotate":
                out = ie.rotate(base, float(input.get("degrees") or 90))
            elif action == "flip":
                out = ie.flip(base, str(input.get("axis") or "h"))
            elif action == "resize":
                out = ie.resize(base, input.get("width") or base.width,
                                input.get("height") or base.height)
            elif action == "text":
                out = ie.add_text(
                    base, str(input.get("text") or ""), input.get("x") or 24,
                    input.get("y") or 24, int(input.get("size") or 48),
                    str(input.get("color") or "#ffffff"),
                    int(input.get("stroke") or 0),
                    str(input.get("stroke_color") or "#000000"),
                    font_key=str(input.get("font_key") or "inter"),
                    align=str(input.get("align") or "left"),
                    line_spacing=float(input.get("line_spacing") or 1.2),
                )
                meta.update({
                    "font": str(input.get("font_key") or "inter"),
                    "align": str(input.get("align") or "left"),
                })
            elif action == "flatten":
                out = ie.flatten(base, tuple(input.get("background") or (255, 255, 255)))
            else:
                return {"ok": False, "error": f"Unknown edit action: {action}"}

            # WebP keeps alpha, encodes ~6x faster than optimised PNG and is a
            # fraction of the size, so the canvas updates almost instantly.
            fmt = str(input.get("format") or "webp").lower()
            blob, mime = ie.encode_bytes(out, fmt)
            record = {}
            url = None
            if input.get("save", True):
                parent = studio.asset_id_from_url(str(input.get("image") or "")) or None
                record = studio.add_asset(
                    blob, mime,
                    {"kind": "edit", "op": action,
                     "parent": parent,
                     "prompt": (input.get("prompt") or "").strip() or None},
                    image=out,
                )
                url = f"/api/plugins/agent0studio/media?id={record['id']}"
                record["url"] = url
            # When the asset is saved the browser loads the cached URL, so no
            # multi-megabyte base64 payload is sent back over JSON.
            encoded = None if url else base64.b64encode(blob).decode()
            return {"ok": True, "image": encoded, "url": url, "mime": mime,
                    "width": out.width, "height": out.height,
                    "asset": record or None, "meta": meta}
        except Exception as exc:  # noqa: BLE001
            return studio.public_error(exc)
