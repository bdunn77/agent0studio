"""Lightweight metadata for one library asset (no image bytes).

Replaces the old 'get' action that returned the whole image as base64 just to
read its dimensions and record.
"""

from helpers.api import ApiHandler, Request, Response

from usr.plugins.agent0studio.helpers import studio


class AssetInfo(ApiHandler):
    async def process(self, input: dict, request: Request) -> dict | Response:
        asset_id = str(input.get("id") or "").strip()
        try:
            record, _blob = studio.get_asset(asset_id)
        except Exception as exc:  # noqa: BLE001
            return studio.public_error(exc)
        try:
            lineage = studio.lineage_of(asset_id)
        except Exception:  # noqa: BLE001
            lineage = {"parent": None, "ref_parents": [], "children": [], "child_count": 0}
        try:
            run_count = studio.same_run_count(asset_id)
        except Exception:  # noqa: BLE001
            run_count = 0
        return {
            "ok": True,
            "asset": record,
            "lineage": lineage,
            "same_run_count": run_count,
            "url": f"/api/plugins/agent0studio/media?id={asset_id}",
            "thumb_url": f"/api/plugins/agent0studio/media?id={asset_id}&kind=thumb",
        }
