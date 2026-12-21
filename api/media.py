"""Serve library images as raw bytes over a cacheable GET.

Opening an image used to POST a base64 JSON body: the server decoded the PNG,
re-encoded it to base64 and the browser decoded it again. Measured on a 3.6 MB
asset that cost **8.3 s** for a **4.8 MB** payload.

A plain GET takes the same file down as native bytes, lets the browser decode it
once, and becomes instant on repeat views through a long-lived private cache
because asset ids are unique per stored image.
"""

import re

from helpers.api import ApiHandler, Request, Response

from usr.plugins.agent0studio.helpers import studio


class Media(ApiHandler):
    @classmethod
    def get_methods(cls) -> list[str]:
        return ["GET"]

    @classmethod
    def requires_csrf(cls) -> bool:
        # Loaded from <img src>, which cannot send a CSRF header.
        return False

    async def process(self, input: dict, request: Request) -> dict | Response:
        # Multi-download: ?ids=id1,id2,...&preset=web returns ONE zip. Browsers
        # show a separate save prompt for every link click, so a selection of
        # several images used to fire a burst of them; a single zip is one save.
        preset = str(request.args.get("preset") or "").strip().lower()
        ids_param = str(request.args.get("ids") or "").strip()
        if ids_param:
            ids = [x.strip() for x in ids_param.split(",") if x.strip()]
            if not ids:
                return Response("Missing ids", status=400, mimetype="text/plain")
            if len(ids) > 200:
                return Response("Too many ids", status=400, mimetype="text/plain")
            import io as _io
            import zipfile as _zipfile
            chosen = preset if preset in studio.EXPORT_PRESETS else "web"
            buffer = _io.BytesIO()
            used: dict[str, int] = {}
            added = 0
            with _zipfile.ZipFile(buffer, "w", _zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                for asset_id in ids:
                    try:
                        data, _mime, filename = studio.export_asset(asset_id, chosen)
                    except Exception:  # noqa: BLE001
                        continue  # a missing/deleted id drops out, the rest ship
                    # Names repeat when a preset yields the same stem twice.
                    if filename in used:
                        used[filename] += 1
                        stem, dot, ext = filename.partition(".")
                        filename = f"{stem}-{used[filename]}" + (("." + ext) if dot else "")
                    else:
                        used[filename] = 0
                    zf.writestr(filename, data)
                    added += 1
            if not added:
                return Response("Nothing to export", status=404, mimetype="text/plain")
            blob = buffer.getvalue()
            zipname = f"agent0studio-{chosen}-{added}-images.zip"
            response = Response(blob, mimetype="application/zip")
            response.headers["Content-Disposition"] = f'attachment; filename="{zipname}"'
            response.headers["Content-Length"] = str(len(blob))
            response.headers["Cache-Control"] = "private, no-store"
            return response

        asset_id = str(request.args.get("id") or "").strip()
        kind = str(request.args.get("kind") or "full").strip().lower()

        if not asset_id:
            return Response("Missing id", status=400, mimetype="text/plain")
        # Asset ids are server-generated hex tokens; reject anything that could
        # escape the data directory through the thumbnail path join.
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", asset_id):
            return Response("Bad id", status=400, mimetype="text/plain")

        # Thumbnails come from the small cached base64 sidecar.
        if kind == "thumb":
            thumb = studio.thumb_b64(asset_id)
            if not thumb:
                return Response("Thumbnail not found", status=404, mimetype="text/plain")
            import base64
            try:
                blob = base64.b64decode(thumb)
            except Exception:
                return Response("Bad thumbnail", status=500, mimetype="text/plain")
            response = Response(blob, mimetype="image/jpeg")
            response.headers["Cache-Control"] = "private, max-age=86400"
            return response

        # Named export presets (web / instagram / print / transparent / original)
        # re-encode on the fly and download as an attachment.
        preset = str(request.args.get("preset") or "").strip().lower()

        if preset and preset in studio.EXPORT_PRESETS:
            try:
                data, mime, filename = studio.export_asset(asset_id, preset)
            except Exception as exc:  # noqa: BLE001
                return Response(str(exc), status=400, mimetype="text/plain")
            exported = Response(data, mimetype=mime)
            exported.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
            exported.headers["Content-Length"] = str(len(data))
            exported.headers["Cache-Control"] = "private, max-age=600"
            return exported

        try:
            record, blob = studio.get_asset(asset_id)
        except Exception as exc:  # noqa: BLE001
            return Response(str(exc), status=404, mimetype="text/plain")

        mime = record.get("mime") or "image/png"
        response = Response(blob, mimetype=mime)
        # Asset ids never change contents, so the browser may keep it.
        response.headers["Cache-Control"] = "private, max-age=31536000, immutable"
        response.headers["ETag"] = f'"{asset_id}-{len(blob)}"'
        response.headers["Content-Length"] = str(len(blob))
        return response
