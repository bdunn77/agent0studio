"""Return the real model catalogue for the Agent Zero image API."""

import time

from helpers.api import ApiHandler, Request, Response

from usr.plugins.agent0studio.helpers import fonts, studio




def _vision_models(client) -> list[dict]:
    """List chat models that accept image input, for the chat selector.

    Vision support is a capability flag on each text model, so it is read from
    the catalogue instead of being hardcoded: the gateway currently exposes ~103
    of 138 text models with `supportsVision`.
    """
    try:
        models = client.list_models("text", ttl=300)
    except Exception:
        return []

    out: list[dict] = []
    for entry in models:
        spec = entry.get("model_spec") or {}
        caps = spec.get("capabilities") or {}
        if not caps.get("supportsVision"):
            continue
        model_id = entry.get("id")
        if not model_id:
            continue
        name = spec.get("name") or model_id
        pricing = spec.get("pricing") or {}
        price_in = (pricing.get("input") or {}).get("usd")
        price_out = (pricing.get("output") or {}).get("usd")
        context = spec.get("maxContextLength") or spec.get("contextLength")
        out.append({
            "id": model_id,
            "name": name,
            "price_in": price_in,
            "price_out": price_out,
            "context": context,
            "audio": bool(caps.get("supportsAudioInput")),
            "reasoning": bool(caps.get("supportsReasoning")),
            "uncensored": bool(spec.get("uncensored")) or "uncensored" in str(name).lower(),
            "offline": bool(spec.get("offline")),
        })
    out.sort(key=lambda m: (m["price_in"] if isinstance(m["price_in"], (int, float)) else 9999, m["id"]))
    return out


class Models(ApiHandler):
    async def process(self, input: dict, request: Request) -> dict | Response:
        # refresh=true bypasses the in-memory catalogue cache so the UI's
        # auto-refresh sees models the key gained since the last fetch.
        force = bool(input.get("refresh"))
        try:
            catalog = studio.client().model_catalog(force=force)
        except Exception as exc:  # noqa: BLE001
            return studio.public_error(exc)
        cfg = studio.config()
        edits = [m for m in catalog.get("inpaint", []) if not m.get("offline")]
        edits.sort(key=lambda m: (m.get("pricing", {}).get("inpaint", {}).get("usd") or 999, m.get("id") or ""))
        # Models the gateway refused at runtime (e.g. "pricing unavailable"): the
        # Editing picker marks them "unavailable" so the user does not pick one
        # and wait for the same failure. The mark expires (studio.MODEL_UNAVAILABLE_TTL).
        try:
            unavail = studio.unavailable_models()
        except Exception:  # noqa: BLE001
            unavail = {}
        edits = [dict(m, unavailable=bool(unavail.get(m.get("id"))),
                      unavailable_reason=unavail.get(m.get("id")) or "") for m in edits]
        images = [dict(m, unavailable=bool(unavail.get(m.get("id")))) for m in catalog.get("image", [])]
        return {
            "ok": True,
            "image": images,
            "models": images,
            "edit": edits,
            "upscale": catalog.get("upscale", []),
            "fonts": fonts.catalog(),
            "chat_models": _vision_models(studio.client()),
            "fetched_at": time.time(),
            "defaults": {
                "model": cfg.get("default_model"),
                "chat_model": cfg.get("chat_model"),
                "max_style_references": cfg.get("max_style_references"),
                "catalog_refresh_seconds": cfg.get("catalog_refresh_seconds") or 600,
            },
        }
