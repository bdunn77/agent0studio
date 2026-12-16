"""Report which editing lanes are usable right now."""

from helpers.api import ApiHandler, Request, Response

from usr.plugins.agent0studio.helpers import segmentation, studio


class Status(ApiHandler):
    async def process(self, input: dict, request: Request) -> dict | Response:
        cfg = studio.config()
        return {
            "ok": True,
            "local_engine": True,
            "segmentation": segmentation.status(),
            "api_base": cfg.get("api_base"),
            "default_model": cfg.get("default_model"),
            "chat_model": cfg.get("chat_model"),
        }
