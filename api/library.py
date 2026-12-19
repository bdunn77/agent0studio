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
                    folder=input.get("folder"),
                    favorites=bool(input.get("favorites")),
                    sort=str(input.get("sort") or "newest"),
                    q=str(input.get("q") or ""),
                    project=input.get("project"),
                    prompt_exact=input.get("prompt_exact"),
                    batch=input.get("batch"),
                )}
            if action == "create_folder":
                return {"ok": True, "folder": studio.create_folder(str(input.get("name") or "")),
                        "folders": studio.folder_counts()}
            if action == "timeline":
                return {"ok": True, "items": studio.timeline(input.get("limit") or 80)}
            if action == "folders":
                return {"ok": True, "folders": studio.folder_counts()}
            if action == "set_folder":
                return {"ok": True, "asset": studio.update_asset(
                    str(input.get("id") or ""), folder=str(input.get("folder") or ""))}
            if action == "rename_folder":
                moved = studio.rename_folder(str(input.get("old") or ""),
                                             str(input.get("new") or ""))
                return {"ok": True, "moved": moved, "folders": studio.folder_counts()}
            if action == "delete_folder":
                moved = studio.delete_folder(str(input.get("name") or ""),
                                             str(input.get("move_to") or ""))
                return {"ok": True, "moved": moved, "folders": studio.folder_counts()}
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
                return {"ok": True, "trashed": moved, "trash_count": len(studio.list_trash(200))}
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
                return {"ok": True, "items": studio.list_trash(input.get("limit") or 60)}
            if action == "restore":
                return {"ok": True, "restored": studio.restore_asset(str(input.get("id") or ""))}
            if action == "purge":
                return {"ok": True, "purged": studio.purge_asset(str(input.get("id") or ""))}
            if action == "empty_trash":
                return {"ok": True, "purged": studio.empty_trash()}
            if action == "create_project":
                return {"ok": True, "project": studio.create_project(str(input.get("name") or ""))}
            if action == "rename_project":
                return {"ok": True, "project": studio.rename_project(
                    str(input.get("id") or ""), str(input.get("name") or ""))}
            if action == "delete_project":
                moved = studio.delete_project(str(input.get("id") or ""),
                                              str(input.get("move_to") or ""))
                return {"ok": True, "moved": moved}
            if action == "projects":
                return {"ok": True, "projects": [
                    {**rec, "count": studio.project_counts().get(pid, 0)}
                    for pid, rec in studio.load_projects().items()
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
                return {"ok": True, "trashed": moved, "trash_count": len(studio.list_trash(500))}
            if action == "batch":
                # Apply one action to many ids: trash / restore / favorite / folder.
                ids = [str(x) for x in (input.get("ids") or []) if str(x).strip()]
                requested_total = len(ids)
                verb = str(input.get("verb") or "").strip()
                folder = str(input.get("folder") or "")
                favorite = bool(input.get("value", True))
                done = 0
                blocked: list[str] = []
                remaining = list(ids)
                if verb == "trash":
                    # A reference image may only go once its children are gone,
                    # so keep retrying: a batch holding both child and parent
                    # still ends with the parent deleted, child first.
                    rest = list(ids)
                    for _pass in range(len(rest) + 1):
                        if not rest:
                            break
                        progressed = False
                        leftover: list[str] = []
                        for asset_id in rest:
                            if studio.delete_block_reason(asset_id):
                                leftover.append(asset_id)
                                continue
                            if studio.delete_asset(asset_id):
                                done += 1
                                progressed = True
                        rest = leftover
                        if not progressed:
                            break
                    blocked = rest
                    remaining = []
                for asset_id in remaining:
                    try:
                        if verb == "trash":
                            done += 1 if studio.delete_asset(asset_id) else 0
                        elif verb == "restore":
                            done += 1 if studio.restore_asset(asset_id) else 0
                        elif verb == "favorite":
                            studio.update_asset(asset_id, favorite=favorite)
                            done += 1
                        elif verb == "folder":
                            studio.update_asset(asset_id, folder=folder)
                            done += 1
                        elif verb == "project":
                            studio.update_asset(asset_id, project=str(input.get("project") or ""))
                            done += 1
                    except Exception:  # noqa: BLE001
                        continue
                return {"ok": True, "affected": done, "requested": requested_total,
                        "blocked": blocked, "verb": verb}
            return {"ok": False, "error": f"Unknown library action: {action}"}
        except Exception as exc:  # noqa: BLE001
            return studio.public_error(exc)
