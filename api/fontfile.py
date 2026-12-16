"""Serve a bundled font file to the browser.

Used so the on-canvas text preview uses the same TTF the renderer draws with.
The plugin static route is not reliably reachable for font files, so this handler
mirrors the media endpoint: a plain GET with a long-lived private cache.
"""

from pathlib import Path

from helpers.api import ApiHandler, Request, Response

from usr.plugins.agent0studio.helpers import fonts


class FontFile(ApiHandler):
    @classmethod
    def get_methods(cls) -> list[str]:
        return ["GET"]

    @classmethod
    def requires_csrf(cls) -> bool:
        # Loaded by @font-face, which cannot send a CSRF header.
        return False

    async def process(self, input: dict, request: Request) -> dict | Response:
        key = str(request.args.get("key") or "").strip().lower()
        option = fonts.BY_KEY.get(key)
        if option is None:
            return Response("Unknown font", status=404, mimetype="text/plain")

        path = Path(option.file)
        if not path.is_absolute():
            path = fonts.FONT_DIR / path
        if not path.is_file():
            return Response("Font missing", status=404, mimetype="text/plain")

        blob = path.read_bytes()
        response = Response(blob, mimetype="font/ttf")
        response.headers["Cache-Control"] = "private, max-age=31536000, immutable"
        response.headers["Content-Length"] = str(len(blob))
        return response
