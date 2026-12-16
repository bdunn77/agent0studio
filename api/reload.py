"""Reload this plugin's Python modules inside the running server process.

Backend edits normally need a server restart because imported modules stay in
sys.modules. This handler purges only this plugin's namespace and clears the
cached API handlers, so the next request re-imports fresh code.
"""

import sys

from helpers.api import ApiHandler, Request, Response
from helpers import cache

CACHE_AREA = "api_handlers(api)"
PREFIX = "usr.plugins.agent0studio"


class Reload(ApiHandler):
    @classmethod
    def requires_loopback(cls) -> bool:
        return True

    async def process(self, input: dict, request: Request) -> dict | Response:
        removed = [name for name in list(sys.modules) if name == PREFIX or name.startswith(PREFIX + ".")]
        for name in removed:
            sys.modules.pop(name, None)
        try:
            cache.clear(CACHE_AREA)
        except Exception:
            pass
        return {"ok": True, "removed": len(removed), "modules": sorted(removed)[:12]}
