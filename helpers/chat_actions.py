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
        "- If the user only asked a question, answer normally with NO ACTION line."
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
