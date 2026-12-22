"""Library listing, retrieval and deletion."""

from helpers.api import ApiHandler, Request, Response

from usr.plugins.agent0studio.helpers import image_engine as ie, studio


class Library(ApiHandler):
    async def process(self, input: dict, request: Request) -> dict | Response:
        action = (input.get("action") or "list").strip()
        try:
            if action == "list":
                return {"ok": True, **studio.list_assets(
                    page=input.get("page") or 1,
                    per_page=input.get("per_page") or 40,
                    favorites=bool(input.get("favorites")),
                    sort=str(input.get("sort") or "newest"),
                    q=str(input.get("q") or ""),
                    project=input.get("project"),
                    prompt_exact=input.get("prompt_exact"),
                    batch=input.get("batch"),
                )}
            if action == "timeline":
                return {"ok": True, "items": studio.timeline(input.get("limit") or 80)}
            if action == "favorite":
                return {"ok": True, "asset": studio.update_asset(
                    str(input.get("id") or ""), favorite=bool(input.get("value", True)))}
            if action == "set_parent":
                return {"ok": True, "asset": studio.update_asset(
                    str(input.get("id") or ""), parent=str(input.get("parent") or ""))}
            if action == "get":
                record, blob = studio.get_asset(str(input.get("id") or ""))
                encoded, _ = ie.encode(ie.decode(blob), "png")
                return {"ok": True, "asset": {**record, "data": encoded}}
            if action == "delete":
                # Soft delete: the file stays until it is purged.
                asset_id = str(input.get("id") or "")
                reason = studio.delete_block_reason(asset_id)
                if reason:
                    return {"ok": False, "error": reason, "blocked": True}
                moved = studio.delete_asset(asset_id)
                return {"ok": True, "trashed": moved, "trash_count": studio.trash_count()}
            if action == "import":
                # Clipboard paste / dropped file: store the user's own image in
                # the library so it can be used as a reference or edited later.
                record = studio.import_asset(
                    input.get("data") or input.get("image") or "",
                    str(input.get("label") or ""),
                    str(input.get("source") or "paste"),
                )
                return {"ok": True, "asset": record, "url": record.get("url")}
            if action == "health":
                return {"ok": True, **studio.health()}
            if action == "repair":
                # Force a reconcile pass and report what it found.
                studio._INDEX_CACHE["key"] = None
                before = studio.health()
                studio.load_index(repair=True)
                after = studio.health()
                return {"ok": True, "before": before, "after": after}
            if action == "trash":
                return {"ok": True, "items": studio.list_trash(input.get("limit") or 60),
                        "trash_count": studio.trash_count()}
            if action == "restore":
                return {"ok": True, "restored": studio.restore_asset(str(input.get("id") or ""))}
            if action == "purge":
                return {"ok": True, "purged": studio.purge_asset(str(input.get("id") or ""))}
            if action == "empty_trash":
                return {"ok": True, "purged": studio.empty_trash()}
            if action == "create_project":
                return {"ok": True, "project": studio.create_project(
                    str(input.get("name") or ""), str(input.get("parent") or ""))}
            if action == "rename_project":
                return {"ok": True, "project": studio.rename_project(
                    str(input.get("id") or ""), str(input.get("name") or ""))}
            if action == "delete_project":
                moved = studio.delete_project(str(input.get("id") or ""),
                                              str(input.get("move_to") or ""))
                return {"ok": True, "moved": moved}
            if action == "projects":
                counts = studio.project_counts()
                return {"ok": True, "projects": [
                    {**rec, "count": counts.get(rec.get("id"), 0)}
                    for rec in studio.project_tree()
                ]}
            if action == "set_project":
                return {"ok": True, "asset": studio.update_asset(
                    str(input.get("id") or ""), project=str(input.get("project") or ""))}
            if action == "contact_sheet":
                record = studio.contact_sheet(
                    [str(x) for x in (input.get("ids") or [])],
                    columns=input.get("columns") or 3,
                )
                return {"ok": True, "asset": record, "url": record.get("url")}
            if action == "trash_duplicates":
                moved = studio.trash_duplicates()
                return {"ok": True, "trashed": moved, "trash_count": studio.trash_count()}
            if action == "batch":
                # Apply one action (trash / restore / favorite / project) to many
                # ids in ONE index write. The per-id loop this replaced saved the
                # whole index once per image (~40 ms each) and scanned the index
                # once per image for live children.
                ids = [str(x) for x in (input.get("ids") or []) if str(x).strip()]
                requested_total = len(ids)
                verb = str(input.get("verb") or "").strip()
                favorite = bool(input.get("value", True))
                if verb not in ("trash", "restore", "purge", "favorite", "project"):
                    return {"ok": False, "error": f"Unknown batch verb: {verb}"}
                done, blocked = studio.batch_assets(
                    ids, verb, value=favorite,
                    project=str(input.get("project") or ""),
                )
                return {"ok": True, "affected": done, "requested": requested_total,
                        "blocked": blocked, "verb": verb}
            return {"ok": False, "error": f"Unknown library action: {action}"}
        except Exception as exc:  # noqa: BLE001
            return studio.public_error(exc)
