"""Prompt enhancement, expansion and description.

The previous version asked for 700 tokens, which is below the length of a rich
expansion: the model returned `finish_reason=length` and the text stopped
mid-word ("...intricate micro-"). Enhance/Expand therefore cut off what it was
saying.

This version gives a realistic token budget, detects a truncated reply and
retries with a larger budget, then fits the result to the *selected image
model's* real `promptCharacterLimit` and reports exactly what happened.
"""

from helpers.api import ApiHandler, Request, Response

from usr.plugins.agent0studio.helpers import image_engine as ie, studio

ENHANCE_SYSTEM = (
    "You refine prompts for text-to-image models. Return only the improved prompt, "
    "one paragraph, no preamble, no quotes, no explanation. Keep every concrete detail "
    "the user already wrote, and add precise visual specifics: subject, composition, "
    "lighting, materials, colour palette, lens and style."
)
EXPAND_SYSTEM = (
    "You expand short text-to-image prompts into a rich descriptive prompt. Return only "
    "the expanded prompt, one paragraph, no preamble, no quotes. Preserve the user's "
    "subject and intent exactly."
)

# A rich expansion runs to ~700-900 tokens; give headroom, then retry bigger.
TOKEN_BUDGETS = (1600, 3000, 4500)
DEFAULT_TARGET_LIMIT = 1500


def _target_limit(model_catalog: list, model_id: str) -> int:
    for entry in model_catalog or []:
        if entry.get("id") == model_id:
            limit = (entry.get("constraints") or {}).get("promptCharacterLimit")
            if isinstance(limit, int) and limit > 0:
                return limit
    return DEFAULT_TARGET_LIMIT


def _fit(text: str, limit: int) -> tuple[str, bool]:
    """Trim to the model limit on a sentence boundary when possible."""
    if not limit or len(text) <= limit:
        return text, False
    window = text[:limit]
    for separator in (". ", "! ", "? ", "; ", ", "):
        cut = window.rfind(separator)
        if cut >= int(limit * 0.6):
            return window[: cut + 1].rstrip(), True
    return window[: limit - 1].rstrip() + "\u2026", True


class Prompt(ApiHandler):
    async def process(self, input: dict, request: Request) -> dict | Response:
        try:
            action = (input.get("action") or "enhance").strip()
            prompt = (input.get("prompt") or "").strip()

            # Surprise Me: instant procedural invention, or AI invention.
            if action == "surprise":
                from usr.plugins.agent0studio.helpers import surprise

                theme = str(input.get("theme") or "")
                mode = str(input.get("mode") or "local").strip().lower()
                if mode == "ai":
                    result = surprise.ai_prompt(
                        str(input.get("chat_model") or ""), theme,
                    )
                else:
                    result = surprise.compose(theme)
                result["ok"] = True
                result["themes"] = surprise.themes()
                result["space"] = surprise.space_size()
                return result

            if action == "remix":
                from usr.plugins.agent0studio.helpers import surprise

                result = surprise.remix(prompt, str(input.get("theme") or ""))
                result["ok"] = True
                return result

            if action == "surprise_themes":
                from usr.plugins.agent0studio.helpers import surprise

                return {"ok": True, "themes": surprise.themes(),
                        "space": surprise.space_size()}
            if action != "describe" and not prompt:
                raise ValueError("Write a prompt first.")

            cfg = studio.config()
            model = (input.get("chat_model") or cfg.get("chat_model") or "").strip()
            target_model = (input.get("target_model") or cfg.get("default_model") or "").strip()

            catalog = []
            try:
                catalog = studio.client().model_catalog().get("image", [])
            except Exception:
                catalog = []
            limit = _target_limit(catalog, target_model)

            messages: list[dict] = []
            if action == "describe":
                images = input.get("images") or []
                if not images:
                    raise ValueError("Load an image first.")
                decoded = ie.decode(studio.resolve_image(images[0]))
                b64, mime = ie.encode(decoded, "png")
                messages = [{"role": "user", "content": [
                    {"type": "text", "text": (
                        "Write a single text-to-image prompt that would recreate this "
                        "image. Return only the prompt."
                    )},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                ]}]
            else:
                system = ENHANCE_SYSTEM if action == "enhance" else EXPAND_SYSTEM
                # Tell the model the destination model's budget so it self-limits.
                system = f"{system} Keep the result under {limit} characters."
                messages = [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ]
                if input.get("images"):
                    try:
                        decoded = ie.decode(studio.resolve_image(input["images"][0]))
                        b64, mime = ie.encode(decoded, "png")
                        messages[1] = {"role": "user", "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                        ]}
                    except Exception:
                        pass

            client = studio.client()
            text = ""
            finish = ""
            used_budget = TOKEN_BUDGETS[0]
            attempts: list[dict] = []
            for budget in TOKEN_BUDGETS:
                used_budget = budget
                result = client.chat(model, messages, max_tokens=budget, temperature=0.6)
                candidate = (result.get("text") or "").strip().strip('"').strip()
                finish = result.get("finish_reason") or ""
                attempts.append({"budget": budget, "chars": len(candidate), "finish": finish})
                # Keep the longest complete answer.
                if len(candidate) > len(text):
                    text = candidate
                if finish != "length" and candidate:
                    break

            truncated_by_model = finish == "length"
            fitted, trimmed = _fit(text, limit)

            notes = []
            if trimmed:
                notes.append(
                    f"Shortened to {limit} characters for {target_model or 'the selected model'}."
                )
            if truncated_by_model:
                notes.append(
                    "The model hit its token limit; the text may end abruptly."
                )

            return {
                "ok": True,
                "prompt": fitted,
                "model": result.get("model") if 'result' in dir() else model,
                "limit": limit,
                "target_model": target_model,
                "characters": len(fitted),
                "truncated_by_model": truncated_by_model,
                "trimmed_to_limit": trimmed,
                "note": " ".join(notes),
                "attempts": attempts,
                "max_tokens_used": used_budget,
            }
        except Exception as exc:  # noqa: BLE001
            return studio.public_error(exc)
