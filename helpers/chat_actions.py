"""Turn an assistant reply into a concrete, applicable studio action.

The chat was only answering questions; the point of a studio assistant is to
actually change the image. The model is asked to append one machine-readable
line describing the operation it recommends, which is parsed and validated here
before the UI offers it as a one-click Apply button.

Only whitelisted operations with numeric/string parameters survive, so a model
reply can never invoke arbitrary behaviour.
"""

from __future__ import annotations

import json
import re

ACTION_RE = re.compile(r"ACTION\s*:\s*", re.IGNORECASE)
FENCE_RE = re.compile(r"```(?:json)?\s*|```")
BOLD_RE = re.compile(r"\*\*|__")


def _extract_json(text: str) -> dict | None:
    """Find the first balanced {...} block that parses as a JSON object."""
    for match in ACTION_RE.finditer(text):
        start = text.find("{", match.end())
        if start == -1:
            continue
        depth = 0
        in_string = False
        escape = False
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escape:
                    escape = False
                elif char == "\\":
                    escape = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    candidate = text[start:index + 1]
                    try:
                        parsed = json.loads(candidate)
                    except Exception:
                        break
                    return parsed if isinstance(parsed, dict) else None
    return None

SLIDER_BOUNDS = {
    "brightness": (0.2, 2.0),
    "contrast": (0.2, 2.0),
    "saturation": (0.0, 2.0),
    "sharpness": (0.0, 3.0),
    "blur": (0.0, 12.0),
    "warmth": (-1.0, 1.0),
}


def _clamp(value, low, high):
    return max(low, min(high, value))


def _num(params: dict, key: str) -> float | None:
    try:
        return float(params.get(key))
    except (TypeError, ValueError):
        return None


def parse(reply: str) -> tuple[str, dict | None]:
    """Split a reply into (visible_text, action_or_None)."""
    if not reply:
        return "", None

    cleaned = FENCE_RE.sub("", reply)
    raw_action = _extract_json(cleaned)

    # Hide the machine line from the user, whatever formatting the model used.
    text = cleaned
    marker = ACTION_RE.search(text)
    if marker:
        brace = text.find("{", marker.end())
        text = text[: marker.start()] + (text[brace:] if brace == -1 else "")
    text = BOLD_RE.sub("", text).strip()

    if not raw_action:
        return text or reply.strip(), _fallback_adjust(cleaned)

    op = str(raw_action.get("op") or raw_action.get("action") or "").strip().lower()
    params = raw_action.get("params") if isinstance(raw_action.get("params"), dict) else raw_action

    if op == "adjust":
        clean: dict = {"op": "adjust"}
        changed = False
        for key, (low, high) in SLIDER_BOUNDS.items():
            value = _num(params, key)
            if value is not None:
                clean[key] = round(_clamp(value, low, high), 3)
                changed = True
        return text, (clean if changed else None)

    if op == "clarify":
        # The chat model is the reasoner: when a model reference is ambiguous it
        # asks instead of guessing. Options are plain model tokens; the handler
        # re-resolves each one against the live catalogue before showing it.
        question = str(params.get("question") or "").strip()
        raw_options = params.get("options")
        if isinstance(raw_options, str):
            raw_options = [part.strip() for part in raw_options.split(",")]
        options = []
        if isinstance(raw_options, list):
            for item in raw_options[:8]:
                if isinstance(item, dict):
                    value = str(item.get("value") or item.get("id") or item.get("model") or "")
                    label = str(item.get("label") or "")
                else:
                    value = str(item or "")
                    label = ""
                value = " ".join(value.strip().lower().split())
                if value and len(value) <= 64 and all(
                    ch.isalnum() or ch in "-._ " for ch in value
                ):
                    options.append({"label": label.strip()[:60], "value": value})
        if not question or not options:
            return text, None
        return text, {"op": "clarify", "question": question[:200], "options": options}

    if op in {"remove_bg", "upscale", "generate"}:
        clean = {"op": op}
        if op == "upscale":
            factor = _num(params, "factor") or 2
            clean["factor"] = 2 if factor < 3 else 4
        if op == "generate":
            prompt = str(params.get("prompt") or "").strip()
            if not prompt:
                return text, None
            clean["prompt"] = prompt[:1500]
            # A generation may be spread across several models. The ids are
            # validated against the real catalogue later; here we only keep a
            # bounded list of plausible id strings so a model reply can never
            # inject arbitrary behaviour.
            raw_models = params.get("models")
            if isinstance(raw_models, str):
                raw_models = [part.strip() for part in raw_models.split(",")]
            if isinstance(raw_models, list):
                models = []
                for item in raw_models[:12]:
                    mid = " ".join(str(item or "").strip().lower().split())
                    # Display labels are allowed here ("Seedream v5.5"): the
                    # chat model names models the way the UI shows them, and
                    # rejecting spaces silently dropped the whole model list,
                    # so a promised three-model batch rendered ONE picture with
                    # the default model. The planner resolves every token
                    # against the real catalogue, so nothing invented survives.
                    if mid and len(mid) <= 64 and all(
                        ch.isalnum() or ch in "-._ " for ch in mid
                    ):
                        if mid not in models:
                            models.append(mid)
                if models:
                    clean["models"] = models
            for key in ("aspect_ratio", "resolution", "quality"):
                value = str(params.get(key) or "").strip()
                if value and len(value) <= 16:
                    clean[key] = value
            count = _num(params, "count")
            if count and 1 <= count <= 16:
                clean["count"] = int(count)
            # Negative prompt: what the picture must NOT show ("no text, no people").
            negative = str(params.get("negative_prompt") or "").strip()
            if negative:
                clean["negative_prompt"] = negative[:300]
        return text, clean

    return text, None


FALLBACK_RE = re.compile(
    r"(brightness|contrast|saturation)\s*[:=]?\s*\**\s*([+-]?\d{1,3})\s*%?",
    re.IGNORECASE,
)


def _fallback_adjust(text: str) -> dict | None:
    """Recover a simple adjust proposal when the model skipped the ACTION line.

    A signed percentage ("brightness +50") becomes a multiplier (1.5); a bare
    number is treated as the multiplier itself when it looks like one.
    """
    found = {}
    for match in FALLBACK_RE.finditer(BOLD_RE.sub("", text)):
        key = match.group(1).lower()
        raw = match.group(2)
        try:
            value = float(raw)
        except ValueError:
            continue
        if raw.startswith(("+", "-")) or abs(value) > 3:
            value = 1.0 + value / 100.0
        low, high = SLIDER_BOUNDS[key]
        found[key] = round(_clamp(value, low, high), 3)
    return {"op": "adjust", **found} if found else None


def system_hint() -> str:
    """Instructions appended to the chat system prompt."""
    return (
        "\n\nRULES FOR EDITING:\n"
        "- If the user asks to CHANGE, FIX, IMPROVE or EDIT the picture, end the reply "
        "with exactly one machine line, and nothing after it:\n"
        'ACTION: {"op":"adjust","brightness":1.25}\n'
        "- Sliders are multipliers: 1.0 is neutral, above 1.0 increases, below 1.0 "
        "decreases. warmth is -1..1, blur 0..12, sharpness 0..3.\n"
        "- Operations: adjust | remove_bg | upscale (factor 2 or 4) | generate (prompt) "
        "- Keep prose to at most two short sentences, then the ACTION line.\n"
        "- If the user only asked a question, answer normally with NO ACTION line.\n"
        "\nRULES FOR MAKING PICTURES (you are the studio's art director):\n"
        "- When the user wants something MADE, they do not have to name a model. You "
        "choose, and the studio renders it. Name the models in your prose only briefly.\n"
        "- One picture, or \"use <model>\": pick the single best model for the subject.\n"
        "- 'N different models' / 'across N models': choose N DISTINCT models of "
        "different families that suit the subject, and set them in the ACTION line:\n"
        'ACTION: {"op":"generate","prompt":"...","models":["id1","id2"],"count":10}\n'
        "- Mixing a batch across models is often better than repeating one model; "
        "when the user asks for several pictures without saying why, spread them.\n"
        "- Read the request for hard requirements and set them: aspect ratio "
        "(b-roll/video -> 16:9; reels -> 9:16), resolution tier, transparent "
        "background, and the image count.\n"
        "- Only name ids from the catalogue below. Never invent a model.\n"
        "- 'count' is the total number of images, not per model.\n"
        "- If the user's wording names a model ambiguously and you cannot tell which "
        "they mean (e.g. 'sunburst' fits two models, 'krea' fits four), do NOT "
        "guess. Ask a short question and list the real candidates instead:\n"
        'ACTION: {"op":"clarify","question":"Which Sunburst model did you mean?",'
        '"options":["gpt-image-2-6-sunburst","gpt-image-2-5-sunburst"]}\n'
        "- Use clarify only when the choice is genuinely ambiguous; if one model is "
        "clearly meant, just render. Never emit clarify together with a generate action."
        "\nCOMPARING MODELS (very common request):\n"
        "- Phrases like 'use 5 different models', 'use the 5 cheapest models', "
        "'compare them', 'showcase how they perform', 'head to head' mean the user "
        "wants an apples-to-apples quality comparison.\n"
        "- In that case you MUST write ONE strong, detailed prompt (25-60 words: a "
        "clear subject, composition, lighting, fine detail, some legible text or a "
        "reflection, natural anatomy, style). Put it in ACTION.prompt. The SAME "
        "prompt is sent identically to every model, so the only variable is the model.\n"
        "- Never use the user's instruction sentence as the prompt, and never give "
        "different models different subjects - the pictures would not be comparable.\n"
        "- Pick the models the user asked for: 'N different models' -> N distinct "
        "families; 'cheapest models' -> the cheapest real text-to-image models "
        "(z-image-turbo, chroma, venice-sd35, flux-3-1-image-fast, mai-image-2-7-flash "
        "and similar $0.01-0.02 models), avoiding niche anime checkpoints unless asked.\n"
        "\nPROMPT CRAFT (apply to every generation request):\n"
        "- TERSENESS: if the user's prompt is a short subject (e.g. 'a red barn'), write a "
        "richer ACTION.prompt that KEEPS every subject word they used and adds setting, "
        "light, material detail and lens/style. Never swap the subject for a different one.\n"
        "- AVOIDANCE: if the user says no text / no people / no watermark, add "
        '"negative_prompt":"text, letters, people, watermark" (only the unwanted terms).\n'
        "- In your prose, state the shared prompt in one sentence so the user can see "
        "exactly what every model received."
    )


def model_hint(catalog: list | None) -> str:
    """Compact catalogue so the assistant can name models and sizes accurately.

    Without this the chat can only guess: it had no idea which image models
    exist, what they cost, or which sizing family each one uses.
    """
    rows = []
    for entry in (catalog or []):
        model_id = entry.get("id")
        if not model_id or entry.get("offline"):
            continue
        constraints = entry.get("constraints") or {}
        pricing = (entry.get("pricing") or {}).get("generation") or {}
        price = pricing.get("usd")
        price_txt = f"${price}" if price not in (None, "") else "price n/a"
        if constraints.get("resolutions"):
            family = "tiers " + "/".join(str(r) for r in constraints["resolutions"][:3])
        elif constraints.get("aspectRatios"):
            family = "aspect ratios"
        else:
            family = "width/height"
        rows.append(f"- {model_id} ({price_txt}, {family})")
    if not rows:
        return ""
    return (
        "\n\nIMAGE MODELS AVAILABLE (use the id exactly as written):\n"
        + "\n".join(rows)
        + "\n\nWhen the user asks for a specific model, size, resolution or number of images, "
          "confirm those details back to them in one short line. Default to at most 4 images "
          "unless they ask for more."
    )
