"""Image editing operations for A0 Studio.

Two families live here:
  * local pixel tools (remove_bg, upscale, adjust, crop, rotate, flip, resize,
    text, flatten) running in-process with PIL + numpy;
  * AI edits (`action="ai_edit"`) sent to the gateway's `/v1/image/edit`
    endpoint with one of the catalogue's `type=inpaint` edit models. When a
    painted mask is supplied, only the masked crop is sent to the model and the
    answer is blended back through the mask (feathered, optionally colour
    matched), because the gateway's edit endpoint accepts no mask field.
"""

import asyncio
import base64

from helpers.api import ApiHandler, Request, Response

from usr.plugins.agent0studio.helpers import image_engine as ie, segmentation, studio




# The gateway rejects an edit input under 256 px on either side (and under
# 16384 pixels total). Mask crops are grown to this and tiny sources upscaled.
MIN_EDIT_SIDE = ie.MIN_EDIT_SIDE
MAX_EDIT_SEND = ie.MAX_EDIT_SEND_SIDE  # longest side of the picture we upload


def _edit_as_bytes(image, max_side: int = MAX_EDIT_SEND) -> tuple[bytes, str]:
    """Encode an edit source for the gateway (>= 256 px, <= max_side, JPEG/PNG).

    Shared with the main-selector edit path (api/generate.py) so both lanes
    apply the exact same size and format rules.
    """
    return ie.edit_source_bytes(image, max_side=max_side)


def _send_side_for(resolution) -> int:
    """A 1K edit model gains nothing from a 2048 px upload; cap it at 1280."""
    return 1280 if str(resolution or "").strip().upper() == "1K" else MAX_EDIT_SEND


def _grow_box(box, size, min_side=MIN_EDIT_SIDE):
    """Expand a crop box to at least min_side on both axes, staying in bounds."""
    w, h = size
    x0, y0, x1, y1 = box
    if x1 - x0 < min_side:
        need = min_side - (x1 - x0)
        x0 -= need // 2
        x1 += need - need // 2
    if y1 - y0 < min_side:
        need = min_side - (y1 - y0)
        y0 -= need // 2
        y1 += need - need // 2
    x0 = max(0, min(x0, max(0, w - min_side)))
    y0 = max(0, min(y0, max(0, h - min_side)))
    x1 = min(w, max(x1, min(w, x0 + min_side)))
    y1 = min(h, max(y1, min(h, y0 + min_side)))
    return (int(x0), int(y0), int(x1), int(y1))


def _ai_edit(base, input: dict, meta: dict):
    """Run one AI edit through /v1/image/edit (optionally masked)."""
    import base64 as _b64

    from usr.plugins.agent0studio.helpers.a0_client import ApiError

    prompt = str(input.get("prompt") or "").strip()
    if not prompt:
        raise ie.ImageError("Describe the edit you want (e.g. 'make it look like it is snowing').")
    model = str(input.get("model") or "").strip()
    if not model:
        raise ie.ImageError("Choose an AI editing model first.")

    client = studio.client()
    try:
        edit_ids = {m.get("id") for m in client.list_models("inpaint")}
    except Exception:  # noqa: BLE001
        edit_ids = set()
    if edit_ids and model not in edit_ids:
        raise ie.ImageError(f"{model} is not an image editing model - pick one from the AI edit list.")

    softness = float(input.get("softness") if input.get("softness") is not None else 8)
    blend = bool(input.get("blend_color", True))
    fmt = str(input.get("format") or "png").lower()
    if fmt in ("jpg", "jpe"):
        fmt = "jpeg"

    # --- paint layer (the gateway takes no mask/doodle field) --------------------
    # paint_mode = "mask"   -> only the painted region is edited (crop + composite)
    # paint_mode = "doodle" -> the coloured sketch is drawn over the picture and
    #                         sent as the source; the prompt names the colours.
    paint_mode = str(input.get("paint_mode") or "mask").strip().lower()
    box = None
    alpha = None
    doodle_img = None
    mask_value = input.get("mask")
    if mask_value and paint_mode == "doodle":
        try:
            strokes = ie.decode(studio.resolve_image(mask_value))
            a = ie.mask_alpha(strokes, base.size)
            if ie.mask_coverage(a) > 0.0002:
                doodle_img = strokes.convert("RGBA")
                meta["doodle"] = True
                meta["doodle_coverage"] = round(ie.mask_coverage(a), 4)
        except Exception as exc:  # noqa: BLE001
            meta["doodle_error"] = str(exc)[:160]
    elif mask_value:
        try:
            mask_img = ie.decode(studio.resolve_image(mask_value))
            alpha = ie.mask_alpha(mask_img, base.size)
            coverage = ie.mask_coverage(alpha)
            if coverage > 0.0002:
                box = ie.mask_bbox(alpha)
                meta["mask_coverage"] = round(coverage, 4)
        except Exception as exc:  # noqa: BLE001
            meta["mask_error"] = str(exc)[:160]
            alpha = None
            box = None

    payload = {
        "model": model,
        "prompt": prompt,
        "safe_mode": bool(input.get("safe_mode", False)),
        "enhance_prompt": bool(input.get("enhance_prompt", False)),
        "output_format": fmt if fmt in ("png", "jpeg", "webp") else "png",
    }
    if input.get("resolution"):
        payload["resolution"] = str(input["resolution"])

    max_side = _send_side_for(payload.get("resolution"))
    if doodle_img is not None:
        # Doodle: the sketch is composited over the whole picture and sent as
        # the source image; the edited answer replaces the picture.
        sketch = ie.overlay_doodle(base, doodle_img, opacity=0.85)
        blob, mime = _edit_as_bytes(sketch, max_side)
        payload["image"] = f"data:{mime};base64," + _b64.b64encode(blob).decode()
        meta["masked"] = False
        meta["doodle"] = True
    elif box and alpha is not None:
        box = _grow_box(box, base.size)
        crop = base.crop(box)
        blob, mime = _edit_as_bytes(crop, max_side)
        payload["image"] = f"data:{mime};base64," + _b64.b64encode(blob).decode()
        meta["masked"] = True
        meta["box"] = list(box)
        meta["softness"] = softness
        meta["blend_color"] = blend
    else:
        blob, mime = _edit_as_bytes(base, max_side)
        payload["image"] = f"data:{mime};base64," + _b64.b64encode(blob).decode()
        meta["masked"] = False

    if input.get("transparent_background"):
        payload["transparent_background"] = True

    try:
        generated = client.edit(payload)
    except ApiError as exc:
        if "pricing unavailable" in str(exc).lower():
            try:
                studio.mark_model_unavailable(model, str(exc)[:200])
            except Exception:  # noqa: BLE001
                pass
        raise ie.ImageError(str(exc)) from exc
    try:
        studio.clear_model_unavailable(model)
    except Exception:  # noqa: BLE001
        pass

    edited = ie.decode(generated.data)
    if meta.get("doodle"):
        out = edited.convert("RGBA") if edited.mode in ("RGBA", "LA", "PA") else edited.convert("RGB")
    elif meta.get("masked"):
        mask_crop = alpha.crop(box)
        out = ie.masked_composite(base, edited, mask_crop, box,
                                  softness=softness, match_color=blend)
    else:
        out = edited.convert("RGBA") if edited.mode in ("RGBA", "LA", "PA") else edited.convert("RGB")

    meta.update({
        "model": generated.meta.get("model") or model,
        "engine": "a0-image-edit",
        "format": fmt,
        "blurred": bool(generated.meta.get("blurred")),
        "violation": bool(generated.meta.get("violation")),
        "edited_size": list(edited.size),
    })
    return out


class Edit(ApiHandler):
    async def process(self, input: dict, request: Request) -> dict | Response:
        # The AI edit path makes a blocking HTTP call of 5-30 s; running it on
        # the event loop stalled every other request meanwhile (the same fix
        # already applied to generate.py and chat.py).
        return await asyncio.to_thread(self._process_blocking, input)

    def _process_blocking(self, input: dict) -> dict | Response:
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
                model_id = str(input.get("model") or "").strip()
                out = None
                engine_note = ""
                # The key's catalogue lists real upscale models (Venice
                # `upscaler`, priced per 2x/4x tier). Try the gateway first when
                # one is chosen; the Agent Zero gateway does not route
                # /v1/image/upscale yet, so the call 404s and we fall back to
                # the free local engine with a visible note instead of failing.
                if model_id:
                    try:
                        client = studio.client()
                        up_ids = {m.get("id") for m in client.list_models("upscale")}
                        if not up_ids or model_id in up_ids:
                            blob, mime = ie.edit_source_bytes(base, max_side=MAX_EDIT_SEND)
                            gen = client.upscale({
                                "model": model_id,
                                "image": f"data:{mime};base64," + base64.b64encode(blob).decode(),
                                "scale": "4x" if factor >= 4 else "2x",
                                "output_format": "png",
                            })
                            out = ie.decode(gen.data)
                            meta.update({"model": gen.meta.get("model") or model_id})
                            factor = 4.0 if factor >= 4 else 2.0
                    except Exception as exc:  # noqa: BLE001
                        engine_note = ("Upscale model '%s' could not run on the gateway (%s); "
                                       "used the local engine." % (model_id, str(exc)[:160]))
                if out is None:
                    out = ie.upscale(
                        base,
                        factor=factor,
                        sharpen=bool(input.get("sharpen", True)),
                        enhance=bool(input.get("enhance", False)),
                    )
                    meta.update({"factor": factor, "engine": "local-engine"})
                else:
                    meta.update({"factor": factor, "engine": "a0-upscale"})
                if engine_note:
                    meta["note"] = engine_note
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
                    valign=str(input.get("valign") or "top"),
                )
                meta.update({
                    "font": str(input.get("font_key") or "inter"),
                    "align": str(input.get("align") or "left"),
                    "valign": str(input.get("valign") or "top"),
                })
            elif action == "flatten":
                out = ie.flatten(base, tuple(input.get("background") or (255, 255, 255)))
            elif action == "ai_edit":
                out = _ai_edit(base, input, meta)
            else:
                return {"ok": False, "error": f"Unknown edit action: {action}"}

            # WebP keeps alpha, encodes ~6x faster than optimised PNG and is a
            # fraction of the size, so the canvas updates almost instantly.
            fmt = str(input.get("format") or "webp").lower()
            blob, mime = ie.encode_bytes(out, fmt)
            record = {}
            url = None
            if input.get("save", True):
                # Lineage of a tool edit: the canvas image it was applied to.
                # A data-URL canvas carries no asset id in the URL, so the UI
                # sends it explicitly - without it the edit had no parent and
                # the reference strip could never appear.
                src_id = str(input.get("source_asset_id") or "").strip()
                parent = src_id or studio.asset_id_from_url(str(input.get("image") or "")) or None
                batch_id = str(input.get("batch") or "").strip()[:64] or None
                record = studio.add_asset(
                    blob, mime,
                    {"kind": "edit", "op": action,
                     "parent": parent,
                     "batch": batch_id,
                     "prompt": (input.get("prompt") or "").strip() or None,
                     **(({"model": meta["model"]} if meta.get("model") else {})
                        if action == "ai_edit" else {}),
                     **(({"masked": True} if meta.get("masked") else {})
                        if action == "ai_edit" else {})},
                    image=out,
                )
                url = f"/api/plugins/agent0studio/media?id={record['id']}"
                record["url"] = url
                record["thumb_url"] = studio.thumb_url(record["id"])
            # When the asset is saved the browser loads the cached URL, so no
            # multi-megabyte base64 payload is sent back over JSON.
            encoded = None if url else base64.b64encode(blob).decode()
            return {"ok": True, "image": encoded, "url": url, "mime": mime,
                    "width": out.width, "height": out.height,
                    "asset": record or None, "meta": meta}
        except Exception as exc:  # noqa: BLE001
            return studio.public_error(exc)
