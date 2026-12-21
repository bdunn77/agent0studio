"""Vision chat about the images in the studio.

Images are downscaled and WebP-compressed before upload (see helpers/chat_media),
because sending the canvas at full resolution produced multi-megabyte data URLs
that made requests stall long enough for the UI to look frozen.

When the assistant proposes an operation that needs no extra model choice
(adjust / remove_bg / upscale), it is executed immediately and the edited image is
returned with the reply. The chat therefore hands back a picture, not advice.
"""

import asyncio
from difflib import SequenceMatcher
import io
import re
import uuid

from helpers.api import ApiHandler, Request, Response

from usr.plugins.agent0studio.helpers import (
    chat_actions,
    chat_exec,
    chat_media,
    chat_plan,
    image_engine as ie,
    studio,
)

MAX_IMAGES = chat_media.MAX_IMAGES
MAX_HISTORY = 12
MAX_TOKENS_LIMIT = 2000

EDIT_HINTS = (
    "bright", "dark", "contrast", "saturat", "sharpen", "blur", "warm", "cool",
    "remove the background", "remove background", "cut out", "upscale", "enlarge",
    "make it", "change", "edit", "fix the", "improve", "redraw", "replace",
)

# Requests that should produce a brand-new picture rather than tweak one.
GENERATE_HINTS = (
    "create an image", "create a image", "generate an image", "generate a image",
    "make an image", "make a image", "make me an image", "draw ", "paint ",
    "render an image", "render a", "show me an image", "show me a picture",
    "imagine ", "create a picture", "generate a picture", "new image of",
)


GENERATE_VERB_RE = re.compile(
    r"\b(?:create|generate|make|draw|paint|render|show|give)\b[^.?!]{0,40}?"
    r"\b(?:images?|pictures?|photos?|artwork|illustrations?|renders?|variations?)\b",
    re.IGNORECASE,
)


# Phrases that talk ABOUT images without asking for one. The verb-plus-noun
# pattern matched all of these, so "prompt to make similar image, do not make
# image" actually produced a picture, and the sentence became its prompt.
NEGATED_RE = re.compile(
    r"\b(?:do\s+not|don't|dont|no|never|without|stop)\s+(?:\w+\s+){0,2}?"
    r"(?:make|create|generate|draw|paint|render|show|give)\b",
    re.IGNORECASE,
)
META_RE = re.compile(
    r"\b(?:prompt|prompts|caption|description|text|words|lyrics|story|code|"
    r"instructions?)\b",
    re.IGNORECASE,
)
# "write/suggest/give me a prompt" and "what prompt" are meta, not renderable.
META_REQUEST_RE = re.compile(
    r"\b(?:write|suggest|invent|describe|give\s+me|what|which|recommend|improve|"
    r"refine|fix)\b[^.?!]{0,40}?\b(?:prompt|prompts|caption|description)\b",
    re.IGNORECASE,
)


def _looks_like_generate(text: str) -> bool:
    """True when the user is asking for a new picture to be made.

    The phrase list alone misses natural wordings such as "make 3 images" or
    "give me two pictures", so a verb-plus-noun pattern covers them. That
    pattern also matched sentences that merely MENTION images, which is why
    negation and prompt-writing requests are excluded explicitly.
    """
    raw = text or ""
    low = raw.lower()
    # "do not make an image" must never render.
    if NEGATED_RE.search(raw):
        return False
    # "write me a prompt to make a similar image" wants text, not pixels.
    if META_REQUEST_RE.search(raw):
        return False
    # "make a cool prompt about the swiss alps": the user asks us to COMPOSE a
    # prompt about a topic and render it. The meta check above and the meta
    # exclusion below both rejected this, so it never rendered at all.
    topic_req = _PROMPT_REQUEST_RE.search(raw)
    if topic_req and re.search(r"\b(?:make|create|generate|craft|compose|come\s+up\s+with)\b", raw, re.I):
        return True
    # Visual verbs are unambiguous: "draw a lighthouse" needs no image noun.
    if re.search(r"\b(?:draw|paint|render|illustrate|sketch|visuali[sz]e)\b", raw, re.IGNORECASE):
        return True
    # Model-comparison wording names MODELS, not an image noun: "use 5 different
    # models to compare them", "use the 5 cheapest models to showcase how they
    # perform with a cool prompt". Measured: the second sentence was not even
    # recognised as a render request. A trailing question mark with no make
    # verb ("which model should I use?") stays a question.
    comparison_ask = bool(re.search(r"\bmodels?\b", low)) and (
        bool(re.search(
            r"\b(?:compare|compares|comparing|comparison|showcase|benchmark|"
            r"perform|performance|head[- ]to[- ]head|treat|treats|"
            r"same\s+prompt|across\s+(?:different\s+)?models?)\b", low))
        or (bool(re.search(r"\b(?:use|using|run|try|test)\b[^.?!]{0,40}\bmodels?\b", low))
            and bool(re.search(r"\b(?:make|generate|create|render|draw|produce)\b", low)))
    )
    if comparison_ask and not (raw.strip().endswith("?") and not re.search(r"\b(?:make|generate|create|render|draw)\b", low)):
        return True
    matched_verb = any(hint in low for hint in GENERATE_HINTS) or bool(GENERATE_VERB_RE.search(raw))
    if not matched_verb:
        # "create a woman with red hair ..." names a subject but never says
        # "image", so the noun pattern misses it. Accept create/generate/make
        # when a substantive subject follows, or the render only happens if the
        # model happens to volunteer an action.
        subject = re.search(
            r"\b(?:create|generate|make)\b\s+(?:me\s+)?"
            r"(?:(?:a|an|the|some|\d{1,2})\s+)?"
            r"([a-z][a-z'\-]*(?:\s+[a-z][a-z'\-]*){1,})",
            raw,
            re.IGNORECASE,
        )
        if not subject:
            # A pasted prompt ending in an instruction ("... 3 images using
            # sunburst") has no leading request verb, so the anchored patterns
            # miss it and the chat only *talked* about rendering. A count plus
            # an image noun anywhere, or a long descriptive paste with no
            # question, is an ask for pictures.
            if re.search(
                r"\b\d{1,2}\s+(?:images?|pictures?|renders?|variations?|versions?|artworks?)\b",
                raw, re.IGNORECASE,
            ):
                return True
            if "?" not in raw and len(raw.split()) >= 35:
                return True
            return False
    # A request that is mostly about a prompt/description is meta work.
    if META_RE.search(raw) and not re.search(
        r"\b(?:make|create|generate|draw|paint|render)\b\s+(?:me\s+)?"
        # An adjective may sit between the count and the noun: "make 5 cool images".
        r"(?:a\s+|an\s+|the\s+|some\s+|\d{1,2}\s+|two\s+|three\s+|four\s+|five\s+)?"
        r"(?:[a-z][a-z-]*\s+){0,2}?"
        r"(?:images?|pictures?|photos?|artwork)\b",
        raw,
        re.IGNORECASE,
    ):
        return False
    return True


def _looks_like_edit(text: str) -> bool:
    low = (text or "").lower()
    return any(hint in low for hint in EDIT_HINTS)


def _prepare_images(raw_images: list) -> list[dict]:
    prepared: list[dict] = []
    for entry in raw_images[:MAX_IMAGES]:
        if not entry:
            continue
        try:
            image = ie.decode(studio.resolve_image(entry)).convert("RGB")
            buffer = io.BytesIO()
            image.save(buffer, "PNG")
            url, _mime = chat_media.data_url(buffer.getvalue())
        except Exception:
            continue
        prepared.append({"type": "image_url", "image_url": {"url": url}})
    return prepared


def _infer_action(client, model: str, instruction: str) -> dict | None:
    """Ask once for a strict JSON action when the reply carried none."""
    prompt = "\n".join([
        "Convert this image-editing request into one JSON object.",
        "Request: " + instruction,
        "",
        "Reply with ONLY JSON, no prose, no code fences. Schema:",
        '{"op":"adjust","brightness":1.0,"contrast":1.0,"saturation":1.0,'
        '"sharpness":1.0,"blur":0.0,"warmth":0.0}',
        "Use 1.0 for neutral, above 1.0 increases, below 1.0 decreases.",
        "warmth is -1..1, blur 0..12, sharpness 0..3.",
        'Or use {"op":"remove_bg"} / {"op":"upscale","factor":2} / '
        '{"op":"generate","prompt":"..."}.',
    ])
    try:
        result = client.chat(model, [{"role": "user", "content": prompt}],
                             max_tokens=160, temperature=0.0)
    except Exception:
        return None
    text = (result.get("text") or "").strip().strip("`")
    if text.lower().startswith("json"):
        text = text[4:].strip()
    _visible, action = chat_actions.parse("ACTION: " + text)
    if action is None:
        _visible, action = chat_actions.parse(text)
    return action


SUBJECT_SYSTEM = (
    "You are the art director of an image studio. The user asked for a picture "
    "but named no actual subject. Invent ONE concrete, visually striking "
    "subject that fits the brief: a specific scene, place, object or moment "
    "worth looking at. Reply with that subject only - no quotes, no preamble, "
    "no explanation, at most 25 words."
)


# Curated concrete subjects, used only if the chat model returns nothing
# usable. "something cool to look at" must still produce a real picture, and a
# one-letter answer (measured: the model replied "A") is not one.
_FALLBACK_SUBJECTS = (
    "a neon-lit Tokyo alley in the rain, reflections on wet asphalt, cinematic",
    "a lone lighthouse on a cliff at sunset, golden light breaking through clouds",
    "a snow-covered pine forest under the aurora borealis",
    "a vintage motorcycle parked in a sunlit desert canyon",
    "a hot air balloon drifting over misty mountains at sunrise",
    "an astronaut standing on a glowing alien shore, twin moons overhead",
)


# Words a truncated reply tends to end on. A subject ending in one of these
# was cut mid-phrase (measured: "An abandoned concrete brutal").
_DANGLING_WORDS = {
    "a", "an", "the", "of", "in", "on", "at", "to", "for", "with", "and",
    "or", "but", "that", "this", "its", "their", "his", "her", "very",
    "brutal", "solitary", "concrete",
}


def _usable_subject(text: str) -> bool:
    """Reject invented subjects that carry no picture.

    Measured failures: the chat model replied "A" (its reasoning leaked first)
    and the render dutifully drew the letter A; and a 40-token cap cut a reply
    to "An abandoned concrete brutal". A subject needs real words, no question
    mark, no payload brace, no dangling cut, and it must not itself be vague.
    """
    value = (text or "").strip()
    if len(value) < 12 or len(value.split()) < 3:
        return False
    if any(ch in value for ch in "{}?"):
        return False
    low = value.lower()
    if "action" in low or "json" in low or "prompt" in low or "constraint" in low:
        return False
    last = low.split()[-1].strip(".,;:!\"'")
    if last in _DANGLING_WORDS:
        return False
    return not chat_plan.is_vague(value)


def _invent_subject(client, model: str, instruction: str,
                    aspect_ratio: str | None = None) -> str:
    """Turn a subject-less brief into one concrete picture idea.

    "something cool to look at" drawn literally produced a grid of cameras and
    a poster of the phrase itself. The assistant is supposed to have taste:
    decide WHAT is cool, then render that. One short chat call, one retry when
    the answer is unusable, then a curated fallback - never the blank letter.
    """
    lines = ["Request: " + (instruction or "").strip()]
    if aspect_ratio:
        lines.append(f"Frame: {aspect_ratio} still")
    for attempt in range(2):
        try:
            result = client.chat(
                model,
                [
                    {"role": "system", "content": SUBJECT_SYSTEM},
                    {"role": "user", "content": "\n".join(lines)},
                ],
                # Measured: this chat model spends ~400 tokens of hidden
                # reasoning before answering. 80 cut the text to "Constraint";
                # 260 still truncated. 600 finished cleanly, so 700 leaves a
                # margin while staying one cheap call.
                max_tokens=700,
                temperature=0.9 if attempt == 0 else 1.0,
            )
        except Exception:
            break
        if result.get("truncated"):
            # A cut reply is not a subject, whatever it says.
            continue
        text = (result.get("text") or "").strip()
        text = re.sub(r"<think(?:ing)?>.*?<\/?(?:think|thinking)>", " ", text, flags=re.I | re.S)
        text = _strip_json_leaks(text)
        text = re.sub(r"^(?:subject|prompt|scene|idea)\s*:\s*", "", text.strip(), flags=re.I)
        for raw in text.splitlines():
            line = raw.strip().strip('"\u201c\u201d\'').replace("**", "").replace("`", "").strip()
            # Trim reasoning that leaked in front of the subject.
            line = re.split(r"\bACTION\b|\bSubject\s*:", line, maxsplit=1)[0].strip(" .,:-")
            if len(line) > 200:
                line = line[:200].rsplit(" ", 1)[0]
            if _usable_subject(line):
                return line
    # Deterministic fallback so the request still produces a real picture.
    seed = sum(ord(ch) for ch in (instruction or "")) % len(_FALLBACK_SUBJECTS)
    return _FALLBACK_SUBJECTS[seed]


COMPARE_SYSTEM = (
    "You are the art director of an image studio. The user wants to compare how "
    "different image models perform. Write ONE rich, concrete image prompt to be "
    "sent identically to every model, so the only variable is the model itself. "
    "Make it a genuine quality test: one clear subject, specific composition and "
    "lighting, fine material detail, some legible text or a reflection, natural "
    "anatomy (hands, faces, perspective), and a strong but achievable style. "
    "Reply with the prompt only - no quotes, no preamble, no explanation, "
    "between 25 and 60 words."
)

# Used when the chat model returns nothing usable. Each one is a fair quality
# test across models (detail, text, reflections, anatomy, lighting).
_FALLBACK_COMPARE_PROMPTS = (
    "A weathered brass espresso machine on a walnut counter in a sunlit "
    "cafe, steam curling up, polished chrome reflections, a chalkboard "
    "behind it reading \"FRESH ROAST\", coffee beans scattered, a "
    "barista's hand pulling the portafilter, warm window light, shallow "
    "depth of field, crisp product-photography detail",
    "A red-and-white fishing village on a steep cliff above a turquoise sea "
    "at golden hour, weathered wooden boats on the pebble beach, a painted "
    "sign reading \"HARBOUR CAFE\", gulls in flight, long shadows, "
    "wet rocks catching the low sun, fine salt spray, cinematic wide shot",
    "A vintage motorcycle parked on a wet cobblestone street in the rain at "
    "night, chrome and chrome spokes reflecting neon signs in Mandarin "
    "characters, steam rising from a street food stall, puddles mirroring "
    "the glow, a rider's gloved hand resting on the tank, 35mm film look",
)


def _craft_compare_prompt(client, model: str, instruction: str) -> str:
    """Write ONE good prompt to run identically across every model.

    A comparison ask ("use 5 models to compare them") names no subject: the
    assistant's job is to design a fair quality test. Without this, the models
    drew the instruction sentence (measured: five unrelated pictures - a portrait,
    a wooden frame, five people, a cottage, an infographic - so no comparison
    was possible)."""
    system = COMPARE_SYSTEM
    user = "Request: " + (instruction or "").strip()
    for attempt in range(2):
        try:
            result = client.chat(
                model,
                [{"role": "system", "content": system},
                 {"role": "user", "content": user}],
                max_tokens=700,
                temperature=0.9 if attempt == 0 else 1.0,
            )
        except Exception:
            break
        if result.get("truncated"):
            continue
        text = (result.get("text") or "").strip()
        text = re.sub(r"<think(?:ing)?>.*?</?(?:think|thinking)>", " ", text, flags=re.I | re.S)
        text = _strip_json_leaks(text)
        text = re.sub(r"^(?:prompt|subject|scene|idea)\s*:\s*", "", text.strip(), flags=re.I)
        for raw in text.splitlines():
            line = raw.strip().strip('"')
            line = line.replace("**", "").replace("`", "").strip()
            line = re.split(r"\bACTION\b", line, maxsplit=1)[0].strip(" .,:-")
            if len(line) > 600:
                line = line[:600].rsplit(" ", 1)[0]
            if _usable_subject(line):
                return line
    seed = sum(ord(ch) for ch in (instruction or "")) % len(_FALLBACK_COMPARE_PROMPTS)
    return _FALLBACK_COMPARE_PROMPTS[seed]


_PROMPT_REQUEST_RE = re.compile(
    r"\b(?:make|create|generate|craft|compose|write|come\s+up\s+with|give\s+me)\b"
    r"[^.?!]{0,24}?\bprompts?\b"
    r"[^.?!]{0,24}?\b(?:about|of|for|describing|depicting|showing)\b\s+(.+)$",
    re.IGNORECASE,
)

# Words that describe the KIND of prompt wanted, not the subject.
_PROMPT_ADJ = (
    "cool", "good", "great", "nice", "awesome", "amazing", "detailed", "rich",
    "better", "strong", "beautiful", "epic", "stunning", "creative", "fun",
    "simple", "short", "long", "really", "very", "a", "an", "the",
)


def _prompt_topic(instruction: str) -> str:
    """Return X for a "make a cool prompt about X" request, else "".

    Measured: "use the same model and make a cool prompt about the swiss alps"
    was stored as the literal prompt "and make a cool prompt about the swiss
    alps" and every model drew that sentence. The user asked for a composed
    prompt ABOUT the Alps, so the assistant must write one.
    """
    match = _PROMPT_REQUEST_RE.search(instruction or "")
    if not match:
        return ""
    topic = match.group(1).strip(" .,!?:;")
    topic = re.split(r"\b(?:and|then|but)\b", topic, maxsplit=1)[0].strip(" .,!?")
    words = topic.split()
    while words and words[0].lower() in _PROMPT_ADJ:
        words.pop(0)
    topic = " ".join(words).strip(" .,!?")
    if len(topic) < 2:
        return ""
    return topic


PROMPT_TOPIC_SYSTEM = (
    "You are the art director of an image studio. The user asked for a picture of "
    "a given topic. Write ONE rich, concrete image prompt about that topic: a "
    "specific scene, composition and lighting, fine material detail, and a clear "
    "style. IMPORTANT: the prompt must name the topic explicitly, using the "
    "topic's own key words (e.g. for 'christmas festival', say 'Christmas "
    "festival'), so anyone reading the prompt can tell what it shows. Reply with "
    "the prompt only - no quotes, no preamble, no explanation, between 25 and 60 "
    "words."
)


def _attach_subject(crafted: str, literal: str) -> str:
    """Make sure a crafted prompt still names the subject words it replaces.

    Measured: the crafted scene for "beatiful of christmas festival" was a
    beautiful snow village description that never said "Christmas festival",
    so the enrichment guard rejected it and the broken literal fragment was
    rendered instead. Missing subject words are prepended.
    """
    text = (crafted or "").strip()
    core = _core_words(literal)
    if not text or not core:
        return text
    pool = re.findall(r"[a-z]{3,}", text.lower())
    missing = [w for w in core if not _fuzzy_has(w, pool)]
    if not missing:
        return text
    prefix = " ".join(w.capitalize() for w in missing)
    return f"{prefix}: {text}"


def _craft_prompt_about(client, model: str, topic: str) -> str:
    """Write a good image prompt about one topic ("swiss alps")."""
    for attempt in range(2):
        try:
            result = client.chat(
                model,
                [{"role": "system", "content": PROMPT_TOPIC_SYSTEM},
                 {"role": "user", "content": "Topic: " + topic}],
                max_tokens=700,
                temperature=0.9 if attempt == 0 else 1.0,
            )
        except Exception:
            break
        if result.get("truncated"):
            continue
        text = (result.get("text") or "").strip()
        text = re.sub(r"<think(?:ing)?>.*?</?(?:think|thinking)>", " ", text, flags=re.I | re.S)
        text = _strip_json_leaks(text)
        text = re.sub(r"^(?:prompt|subject|scene|idea)\s*:\s*", "", text.strip(), flags=re.I)
        for raw in text.splitlines():
            line = raw.strip().strip('"').replace("**", "").replace("`", "").strip()
            line = re.split(r"\bACTION\b", line, maxsplit=1)[0].strip(" .,:-")
            if len(line) > 600:
                line = line[:600].rsplit(" ", 1)[0]
            if _usable_subject(line):
                return line
    return ""


def _build_clarify_from_action(action: dict, instruction: str, catalog: list) -> dict | None:
    """Turn a model-emitted clarify ACTION into clickable UI options.

    This is the reasoning path: the chat model decided on its own that a model
    reference was ambiguous ("with sunburst", "the krea one") and asked. The
    options are re-resolved against the live catalogue here, so an invented
    model can never be offered, and the original instruction travels with the
    block so a click can re-send it with the chosen id substituted.
    """
    entries = [e for e in (catalog or []) if e.get("id") and not e.get("offline")]
    by_id = {str(e.get("id")): e for e in entries}
    options: list[dict] = []
    seen: set[str] = set()
    for item in (action.get("options") or [])[:8]:
        if isinstance(item, dict):
            token = str(item.get("value") or item.get("id") or item.get("model") or "").strip()
        else:
            token = str(item or "").strip()
        if not token:
            continue
        model_id = token if token in by_id else chat_plan.resolve_model(token, entries)
        if not model_id or model_id in seen or model_id not in by_id:
            continue
        seen.add(model_id)
        entry = by_id[model_id]
        detail = chat_plan._price_label(entry)
        options.append({
            "label": str(entry.get("name") or model_id),
            "value": model_id,
            "detail": detail,
        })
    if len(options) < 2:
        return None  # not really ambiguous: let normal planning proceed
    return {
        "kind": "model",
        "token": str(action.get("token") or "").strip(),
        "question": str(action.get("question") or "").strip()[:200],
        "options": options,
        "instruction": instruction,
        "prompt": _generation_prompt(instruction),
    }


# "different models than those" asks for models NOT used in the last batch.
_EXCLUDE_MODEL_RE = re.compile(
    r"\b(?:different|other|distinct|new|fresh|unused)\s+models?\b[^.?!]{0,40}\b(?:than|from)\s+(?:those|these|the\s+(?:last|previous)\s+ones?|before)|\bmodels?\s+(?:other|different)\s+than\b",
    re.IGNORECASE,
)


def _exclude_models_requested(instruction: str) -> bool:
    """True when the user asks for models OTHER than the last batch."""
    return bool(_EXCLUDE_MODEL_RE.search(instruction or ""))


_SAME_MODEL_RE = re.compile(
    r"\b(?:same|previous|prior|last|those|these)\s+models?\b|"
    r"\bthe\s+models?\s+(?:from|as)\s+(?:before|last\s+time|the\s+last)\b",
    re.IGNORECASE,
)


def _same_model_requested(instruction: str) -> bool:
    """True when the user asks to keep using the models from the last batch.

    Measured: after a 5-model comparison the user said "use the same model and
    make a cool prompt about the swiss alps" and the assistant picked
    flux-3-1-image on its own instead of reusing the models it had just used.
    """
    return bool(_SAME_MODEL_RE.search(instruction or ""))


def _previous_models(messages: list, catalog: list) -> list[str]:
    """Model ids the most recent assistant generation message listed."""
    ids = [str(e.get("id") or "") for e in (catalog or []) if e.get("id")]
    if not ids:
        return []
    for item in reversed(messages or []):
        if item.get("role") != "assistant":
            continue
        text = str(item.get("content") or "")
        if "model" not in text.lower() and "used" not in text.lower():
            continue
        found: list[str] = []
        for model_id in sorted(ids, key=len, reverse=True):
            # Word boundaries: "gpt-image-2" is a substring of
            # "gpt-image-2-5-flare", so a plain `in` test reported 6 models
            # when 5 were used, and the extra one was a different model.
            if re.search(rf"(?<![a-z0-9-]){re.escape(model_id)}(?![a-z0-9-])", text) and model_id not in found:
                found.append(model_id)
        if found:
            return found
    return []


_STOP = {
    "a", "an", "the", "of", "to", "in", "on", "at", "for", "with", "and",
    "or", "is", "are", "be", "by", "from", "that", "this", "some", "it",
    "make", "create", "generate", "render", "draw", "show", "give", "me",
    "image", "images", "picture", "pictures", "please", "can", "you", "my",
}


# Quality/mood adjectives say HOW it should look, not WHAT to draw. They are
# dropped from the subject-word guard: a measured failure was
# "beatiful of christmas festival" (misspelled, and a quality word) - the chat
# model's rich scene prompt was REJECTED because "beatiful" did not reappear
# in it, so the broken fragment itself was rendered instead.
_QUALITY_WORDS = {
    "beautiful", "beatiful", "beutiful", "beautifull", "beautifu", "pretty",
    "lovely", "cool", "nice", "amazing", "awesome", "good", "great", "best",
    "better", "epic", "stunning", "gorgeous", "wonderful", "incredible",
    "charming", "cute", "perfect", "fantastic", "fabulous", "magnificent",
    "splendid", "attractive", "appealing", "impressive", "breathtaking",
    "aesthetic", "beauty", "very", "really", "super", "ultra", "high",
    "quality", "detailed", "realistic", "photorealistic", "cinematic",
    "pics", "pic", "vibes", "vibe", "style", "styled",
}


def _core_words(text: str) -> list[str]:
    return [
        w for w in re.findall(r"[a-z]{3,}", (text or "").lower())
        if w not in _STOP and w not in _QUALITY_WORDS
    ]


def _fuzzy_has(word: str, pool: list[str]) -> bool:
    """Exact hit, or a near miss (typos: 'beatiful' vs 'beautiful')."""
    if word in pool:
        return True
    if len(word) < 4:
        return False
    for other in pool:
        if abs(len(other) - len(word)) > 2:
            continue
        if SequenceMatcher(None, word, other).ratio() >= 0.82:
            return True
    return False


def _enrich_ok(literal: str, candidate: str) -> bool:
    """True when `candidate` is a richer prompt that still draws `literal`.

    The chat model is allowed to expand a terse subject ("a red barn" -> a
    full scene description) but it must not silently swap the subject - an
    earlier run asked for a bottle and got an isometric study room. Every
    SUBJECT word of the user's request must appear in the candidate (quality
    adjectives are ignored, typos are tolerated), and the candidate must be
    clearly longer.
    """
    cand = (candidate or "").strip()
    lit = (literal or "").strip()
    if len(cand) < max(60, len(lit) + 40):
        return False
    core = _core_words(lit)
    if not core:
        # Nothing but quality words left: any rich scene for this request wins.
        return True
    pool = re.findall(r"[a-z]{3,}", cand.lower())
    hits = sum(1 for w in core if _fuzzy_has(w, pool))
    return hits / len(core) >= 0.75


def _apply(client, cfg, model, icon, instruction, raw_images, allow_actions, catalog=None,
           history_messages=None):
    """Return (action, executed_images_or_None, meta_or_None).

    Generation needs no source image, so it is handled before the raw_images
    guard: asking the chat for a picture must produce one. The requested model,
    size, resolution and count are read from the sentence when present, so the
    assistant honours exactly what was asked.
    """
    if not allow_actions:
        return None, None, None

    action = icon
    catalog = catalog or []

    # 0) The chat model itself can ask a question instead of guessing. When it
    # is unsure which model the user meant (any wording: "with sunburst", "the
    # krea one", "in sunburst style"), it emits a clarify ACTION with real
    # options. Re-resolve them against the catalogue and hand them to the UI as
    # clickable buttons; nothing renders until the user picks.
    if action and action.get("op") == "clarify":
        # "use the same model" after a batch is NOT ambiguous: it means the set
        # just used. Measured: the chat model emitted a clarify ("which of the
        # five models?") instead of reusing them, so nothing rendered.
        if _same_model_requested(instruction) and _previous_models(history_messages or [], catalog):
            action = None
        else:
            clarify = _build_clarify_from_action(action, instruction, catalog)
            if clarify:
                return None, None, {"clarify": clarify}
            action = None  # unusable clarify: fall through to normal planning

    # 1) A brand-new image: "create/generate/draw me ..."
    wants_image = _looks_like_generate(instruction)
    if (action is None and wants_image) or (action and action.get("op") == "generate"):
        # The user's own sentence wins. The model used to supply a prompt of
        # its own invention (asked for a bottle, it drew an isometric study
        # room), and preferring that over the literal request is what made the
        # picture unrelated to the ask. The model prompt is only a fallback
        # for when nothing usable survives the deterministic parse.
        compare_mode = chat_plan.is_comparison(instruction)
        invented = ""
        prompt = _generation_prompt(instruction)
        action_prompt = str((action or {}).get("prompt") or "").strip()
        if not prompt and action_prompt:
            prompt = action_prompt
        elif prompt and action_prompt and not _same_model_requested(instruction) \
                and action_prompt != prompt and (
                    chat_plan.is_vague(prompt) or _enrich_ok(prompt, action_prompt)):
            # A vague/meta literal ("a different prompt 3 more than those") has
            # NO subject to preserve, so the subject-word guard must not reject
            # the assistant's rich scene prompt. Measured: the guard did reject
            # it and the meta fragment itself was rendered by the image model.
            # Agentic enrichment: the chat model wrote a richer prompt that
            # still contains every subject word the user asked for. Use it,
            # and record it as the chosen prompt so the reply states exactly
            # what was sent (the prose was written before this and can describe
            # slightly different wording; it is dropped when a subject is set).
            prompt = action_prompt
            invented = prompt

        # The planner chooses which of the catalogue's models fit the job, and
        # how to spread the batch when several pictures were asked for. The
        # chat model's own model picks (ACTION.models) take precedence when it
        # supplied valid ones, so the assistant can act as art director.
        exclude = _previous_models(history_messages or [], catalog) \
            if _exclude_models_requested(instruction) else None
        plan = chat_plan.build(
            instruction,
            catalog,
            action=action,
            prompt=prompt,
            default_model=str(cfg.get("default_model") or "z-image-turbo"),
            exclude=exclude,
        )

        # An ambiguous model reference ("using sunburst" fits both
        # gpt-image-2-5-sunburst and gpt-image-2-6-sunburst) must NOT be
        # guessed at. Hand the options back and let the user click one; the UI
        # re-sends the request with that model chosen. Nothing renders yet.
        clarify = plan.get("clarify")
        if clarify:
            return None, None, {"clarify": clarify}

        # A comparison ask ("use 5 different models to compare them") wants ONE
        # shared prompt sent identically to every model, so the only variable is
        # the model. The sentence names no subject, and measured runs drew the
        # instruction itself: five unrelated pictures (a portrait, a wooden
        # frame, five people, a cottage, an infographic) - nothing comparable.
        # So the assistant writes a real quality-test prompt and uses it
        # everywhere, then shows it back to the user.
        # Deterministic enrichment: a terse subject fragment must never reach
        # the image model raw. Measured live: "make beatiful image of christmas
        # festival using 3 different models" rendered the literal fragment
        # "beatiful of christmas festival" because the chat model's reply
        # carried prose but no usable ACTION.prompt. So when the literal is a
        # short subject and nothing richer was adopted above, the assistant
        # composes a proper prompt itself (subject words kept, guard-checked).
        if prompt and not compare_mode and not _same_model_requested(instruction) \
                and not _prompt_topic(instruction) and not chat_plan.is_vague(prompt):
            # A meta fragment ("a different prompt 3 more than those") is not a
            # subject: crafting a scene about it baked the instruction into the
            # picture. Leave it for the vague branch below, which prefers the
            # assistant's ACTION.prompt and otherwise invents a subject.
            # Is the current prompt still a terse subject fragment? Count only
            # subject words (quality adjectives and stop words excluded).
            words = [w for w in re.findall(r"[a-z']+", prompt.lower())
                     if w not in _STOP and w not in _QUALITY_WORDS]
            if len(words) <= 6 and len(prompt) <= 90:
                crafted = _attach_subject(_craft_prompt_about(client, model, prompt), prompt)
                if crafted and _enrich_ok(prompt, crafted):
                    prompt = crafted
                    invented = crafted
                    plan = chat_plan.build(
                        instruction,
                        catalog,
                        action=action,
                        prompt=prompt,
                        default_model=str(cfg.get("default_model") or "z-image-turbo"),
                    )

        # "use the same model(s)": reuse exactly what the last batch used, even
        # when the assistant picked something else (measured: it picked
        # flux-3-1-image after a five-model comparison).
        if _same_model_requested(instruction):
            prev = _previous_models(history_messages or [], catalog)
            if prev:
                # Build a clean action: the chat model's own single-model pick
                # and count=1 survived before and won in the planner, which is
                # why a five-model comparison followed by "use the same model"
                # rendered ONE image from gpt-image-2-5-flare.
                base = dict(action or {})
                base.pop("model", None)
                base["models"] = prev
                if len(prev) == 1:
                    base["model"] = prev[0]
                    base["count"] = 1
                else:
                    base["count"] = len(prev)
                # A count the USER wrote in the sentence still wins.
                if chat_plan._count(instruction):
                    base["count"] = chat_plan._count(instruction)
                action = base
                plan = chat_plan.build(
                    instruction,
                    catalog,
                    action=action,
                    prompt=prompt,
                    default_model=str(cfg.get("default_model") or "z-image-turbo"),
                    exclude=exclude,
                )

        # "make a cool prompt about the swiss alps": the user asks for a COMPOSED
        # prompt about a topic, then a render. The literal leftover ("and make
        # a cool prompt about the swiss alps") must never be the image prompt.
        topic = _prompt_topic(instruction)
        if topic and not compare_mode:
            action_prompt = str((action or {}).get("prompt") or "").strip()
            crafted = ""
            if action_prompt and not chat_plan.is_vague(action_prompt) and "prompt about" not in action_prompt.lower():
                crafted = action_prompt
            if not crafted:
                crafted = _attach_subject(_craft_prompt_about(client, model, topic), topic)
            if crafted:
                invented = crafted
                prompt = crafted
                plan = chat_plan.build(
                    instruction,
                    catalog,
                    action=action,
                    prompt=prompt,
                    default_model=str(cfg.get("default_model") or "z-image-turbo"),
                    exclude=exclude,
                )

        if compare_mode:
            # If the user named a subject ("compare 5 models on a cat"), that
            # subject IS the shared prompt. Only when no subject was given does
            # the assistant design a fair quality test itself.
            action_prompt = str((action or {}).get("prompt") or "").strip()
            if prompt and not chat_plan.is_vague(prompt):
                invented = prompt
            elif action_prompt and not chat_plan.is_vague(action_prompt):
                # The chat model already wrote a real prompt (measured: a
                # hummingbird concept it announced in prose). Use it rather
                # than crafting a second one the prose would not match.
                invented = action_prompt
                prompt = action_prompt
                plan = chat_plan.build(
                    instruction,
                    catalog,
                    action=action,
                    prompt=prompt,
                    default_model=str(cfg.get("default_model") or "z-image-turbo"),
                    exclude=exclude,
                )
            else:
                crafted = _craft_compare_prompt(client, model, instruction)
                if crafted:
                    invented = crafted
                    prompt = crafted
                    plan = chat_plan.build(
                        instruction,
                        catalog,
                        action=action,
                        prompt=prompt,
                        default_model=str(cfg.get("default_model") or "z-image-turbo"),
                    )

        # A request that names no subject at all ("something cool to look at")
        # is a brief, not a prompt. Left literal, the image model draws the
        # words: one run turned it into a grid of cameras, another printed the
        # sentence as a poster title. So the assistant picks a concrete subject
        # itself and renders that instead.
        if not compare_mode and not invented and chat_plan.is_vague(prompt):
            chosen = ""
            action_prompt = str((action or {}).get("prompt") or "").strip()
            if action_prompt and not chat_plan.is_vague(action_prompt):
                chosen = action_prompt
            else:
                chosen = _invent_subject(
                    client, model, instruction,
                    aspect_ratio=plan.get("aspect_ratio"),
                )
                if chosen:
                    invented = chosen
            if chosen:
                prompt = chosen
                plan = chat_plan.build(
                    instruction,
                    catalog,
                    action=action,
                    prompt=prompt,
                    default_model=str(cfg.get("default_model") or "z-image-turbo"),
                    exclude=exclude,
                )
        picks = plan.get("picks") or []
        requested = {
            "op": "generate",
            "prompt": prompt,
            "models": plan.get("models") or [],
            "model": (plan.get("models") or [None])[0],
            "picks": picks,
            "aspect_ratio": plan.get("aspect_ratio"),
            "resolution": plan.get("resolution"),
            "quality": plan.get("quality"),
            "count": plan.get("total") or 1,
            "subject": invented,
            "compare": compare_mode,
            "negative_prompt": plan.get("negative_prompt"),
            "requested_total": plan.get("total") or 1,
        }
        try:
            result = chat_exec.generate_plan(client, plan)
        except Exception as exc:  # noqa: BLE001
            return requested, None, {"error": str(exc)[:200]}

        made = result["made"]
        failures = result["failures"]
        used = result["used"]
        if not made:
            reason = failures[0]["error"] if failures else "no images were returned"
            meta = {"error": reason, "failures": failures, "models": plan.get("models") or []}
            return requested, None, meta
        meta = {
            "op": "generate",
            "models": [u["model"] for u in used],
            "used": used,
            "substitutions": result.get("substitutions") or [],
            "requested_total": plan.get("total") or 1,
            "failures": failures,
            "notes": plan.get("notes") or [],
            "subject": invented,
            "compare": compare_mode,
            "prompt": prompt,
            "aspect_ratio": plan.get("aspect_ratio"),
            "resolution": plan.get("resolution"),
            "quality": plan.get("quality"),
            "width": made[0][2].get("width"),
            "height": made[0][2].get("height"),
            "total": len(made),
            **{k: v for k, v in made[0][2].items() if k not in ("op", "engine", "index")},
        }
        return requested, made, meta

    if not raw_images:
        return (action if action else None), None, None

    if action is None and _looks_like_edit(instruction):
        action = _infer_action(client, model, instruction)
    if not action:
        return None, None, None
    if not chat_exec.runnable(action):
        return action, None, None
    try:
        source = ie.decode(studio.resolve_image(raw_images[0]))
        buffer = io.BytesIO()
        source.save(buffer, "PNG")
        data, mime, meta = chat_exec.execute(action, buffer.getvalue())
    except Exception as exc:  # noqa: BLE001
        return action, None, {"error": str(exc)[:200]}
    # Always hand back a list so callers treat every operation uniformly.
    return action, [(data, mime)], meta


# Only configuration clauses may be stripped. The old pattern ate any
# "with <word>" clause, so "a woman with red hair" became "woman hair" and
# "a study room with bookshelves" lost its bookshelves. A token now has to
# look like a model id (a digit, a dot, or an inner hyphen) to be treated as
# configuration; ordinary content words are left alone.
STRIP_CLAUSE_RE = re.compile(
    r"\s*\b(?:using|with)\s+"
    r"(?=[a-z0-9.\-]*\d|[a-z0-9]+[.\-][a-z0-9])"
    r"[a-z0-9][a-z0-9.\-]{2,40}"
    r"(?:\s+at\s+(?:\d+(?:\.\d+)?K|\d{3,4}\s*[x\u00d7]\s*\d{3,4}))?",
    re.IGNORECASE,
)
# "model <id>" and "with model <id>" are always configuration.
STRIP_MODEL_RE = re.compile(r"\s*\b(?:with\s+)?model\s+[a-z0-9][a-z0-9.\-]{2,40}", re.IGNORECASE)
STRIP_SIZE_RE = re.compile(
    r"\s*\b(?:at|in)\s+(?:\d+(?:\.\d+)?K|\d{3,4}\s*[x\u00d7]\s*\d{3,4}|\d{1,2}:\d{1,2})\b",
    re.IGNORECASE,
)
# The negative lookbehind protects an aspect ratio: in "2 9:16 images" the
# "16 images" part was being eaten as a count, which turned the prompt into
# "9:using the cheapest models" and made the model print the brief as a title.
STRIP_COUNT_RE = re.compile(
    r"(?<![:\d])\b\d{1,2}\s*(?:images?|pictures?|photos?|variations?|versions?)\s*(?:of)?\s*",
    re.IGNORECASE,
)
# "with / across / using N different models" is configuration, not content: it
# said how many models to spread the batch over, not what to draw.
STRIP_MODELS_RE = re.compile(
    r"\s*\b(?:with|across|using|use|using|from|over|via|by)\s+"
    r"(?:the\s+)?(?:\d{1,2}\s+)?"
    r"(?:[a-z][a-z-]*\s+){0,2}?"
    r"models?\b(?:\s+each)?",
    re.IGNORECASE,
)
# Comparison / showcase instructions ("... to compare them with", "to showcase
# how they perform", "head to head") are what the user wants DONE, not what to
# draw. Left in, the models drew the sentence itself. Only the fixed comparison
# phrases are removed: the earlier broad pattern ate the subject out of
# "compare 3 models on a neon race car at night" (prompt became empty).
STRIP_COMPARE_RE = re.compile(
    r"\s*\b(?:to\s+)?(?:"
    r"compare(?:\s+(?:them|these|those|it|each|the\s+models?|the\s+results?|the\s+outputs?|each\s+other))?(?:\s+with(?:\s+each\s+other)?)?"
    r"|showcase(?:\s+how\s+(?:they|each|the\s+models?)\s+perform[s]?)?"
    r"|see\s+how\s+(?:they|each|the\s+models?)\s+perform[s]?"
    r"|check\s+how\s+(?:they|each|the\s+models?)\s+perform[s]?"
    r"|how\s+(?:they|each|the\s+models?)\s+perform[s]?"
    r")\b",
    re.IGNORECASE,
)
# "compare 3 models on a neon race car" -> the verb and model count are the
# request, the rest is the subject.
STRIP_COMPARE_LEAD_RE = re.compile(
    r"^\s*(?:please\s+)?(?:compare|benchmark|test|showcase)\s+"
    r"(?:(?:\d{1,2}|some|a\s+few|the)\s+)?(?:[a-z][a-z-]*\s+){0,2}?models?\s*"
    r"(?:on|of|with|using|for|at)?\s*",
    re.IGNORECASE,
)
STRIP_COMPARE_TAIL_RE = re.compile(
    r"\s*\b(?:head[- ]to[- ]head|side[- ]by[- ]side|how\s+(?:they|each|the\s+models?)\s+perform[s]?|"
    r"(?:their|its)\s+(?:quality|performance|output|results?))\b[^.,;]*",
    re.IGNORECASE,
)
STRIP_EACH_RE = re.compile(r"\s*\b(?:1|one)?\s*images?\s+each\b|\s*\beach\b", re.IGNORECASE)
STRIP_BARE_MODELS_RE = re.compile(r"\s*\b\d{1,2}\s+models?\b", re.IGNORECASE)
# A leading count after the request verb ("make 5 house blueprints"): the
# number is the batch size, not part of the subject.
STRIP_LEADING_COUNT_RE = re.compile(
    r"^\s*(?:\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)\s+",
    re.IGNORECASE,
)
# Plural image nouns left in the middle of a subject ("house blueprint images")
# are still configuration; singular "photo"/"picture" stay because "a photo of
# a dog" needs the word.
STRIP_PLURAL_NOUN_RE = re.compile(
    r"\s*\b(?:images?|pictures?|variations?|versions?|renders?)\b",
    re.IGNORECASE,
)
# "for a b-roll" / "for a youtube thumbnail" names the USE of the picture, not
# its subject. The aspect ratio is already derived from that cue.
STRIP_USE_CLAUSE_RE = re.compile(
    r"\s*\bfor\s+(?:a\s+|an\s+|the\s+)?(?:b[- ]?roll|video|youtube|reels?|tiktok|"
    r"thumbnail|story|poster|banner|wallpaper|profile|avatar|storyboard)\b",
    re.IGNORECASE,
)
# A bare ratio ("9:16") is a size instruction, not part of the subject. The
# "at/in 16:9" form is handled above; this catches it standing on its own.
STRIP_BARE_RATIO_RE = re.compile(r"\s*\b\d{1,2}:\d{1,2}\b", re.IGNORECASE)
# A family short name ("using krea", "with ideogram") is configuration too. The
# id-clause pattern above needs a digit/dot/hyphen, so "krea" slipped through
# and the rendered prompt literally contained "using krea please".
_KNOWN_FAMILIES = (
    "nano-banana", "nano banana", "gpt-image", "gpt image", "flux", "seedream",
    "qwen-image", "qwen image", "krea", "ideogram", "recraft", "luma-uni",
    "luma uni", "grok-imagine", "grok imagine", "mai-image", "mai image",
    "wan-2-7", "lustify", "venice-sd35", "venice", "z-image", "z image",
    "chroma", "hunyuan", "muse-image", "muse image", "minimax", "kling", "wai",
)
STRIP_FAMILY_RE = re.compile(
    r"\s*\b(?:using|with|via|from|on)\s+(?:the\s+)?(?:"
    + "|".join(re.escape(name) for name in sorted(_KNOWN_FAMILIES, key=len, reverse=True))
    # Not followed by a hyphen, dot or word char: otherwise the family
    # "nano-banana" matched inside the full id "nano-banana-pro" and left
    # the prompt as "a lighthouse at sunset-pro".
    + r")(?![-.a-z0-9])(?:\s+(?:please|pls|thanks))?",
    re.IGNORECASE,
)
STRIP_PLEASE_RE = re.compile(r"\s*\b(?:please|pls)\b\s*", re.IGNORECASE)
# A tier alias after using/via ("... 3 images using sunburst") is configuration.
# Only using/via/from are accepted here, never "with": "a sunset with flare"
# is picture wording, not a model choice.
STRIP_TIER_RE = re.compile(
    r"\s*\b(?:using|via|from)\s+(?:the\s+)?"
    r"(?:sunburst|flare|turbo|lite|max|pro|fast|flash)\b(?![-.a-z0-9])"
    r"(?:\s+(?:please|pls|thanks))?",
    re.IGNORECASE,
)
# "using the cheapest models" is a budget instruction: left in, the image
# model draws the phrase itself. The trailing "model(s)/option(s)" is REQUIRED,
# because without it the pattern also ate "with the best" out of
# "a luxury car with the best lighting" and the wording was lost.
STRIP_BUDGET_RE = re.compile(
    r"\s*\b(?:using|with|from|via|over)\s+(?:the\s+)?"
    r"(?:cheapest|cheap|affordable|inexpensive|budget|best|top|most\s+expensive|"
    r"highest[- ]quality|premium|fastest)\b"
    r"(?:\s+(?:available|possible))?\s+(?:models?|options?)\b",
    re.IGNORECASE,
)


def _generation_prompt(instruction: str) -> str:
    """Turn a chat request into a clean image prompt.

    Meta instructions ("2 images", "using venice-sd35", "at 4K in 1:1") are
    configuration, not content: leaving them in makes the model draw them into
    the picture and pollutes the stored prompt.
    """
    text = (instruction or "").strip()
    # A prompt-writing request is a BRIEF, not a picture description: returning
    # it literally produced prompts like "and make a cool prompt about the swiss
    # alps" which the image model drew as text. Empty lets the caller craft one.
    if _prompt_topic(text):
        return ""

    def _clean(value: str) -> str:
        out = STRIP_MODEL_RE.sub("", value)
        out = STRIP_FAMILY_RE.sub("", out)
        out = STRIP_TIER_RE.sub("", out)
        out = STRIP_CLAUSE_RE.sub("", out)
        out = STRIP_BUDGET_RE.sub("", out)
        out = STRIP_PLEASE_RE.sub(" ", out)
        out = STRIP_MODELS_RE.sub("", out)
        out = STRIP_BARE_MODELS_RE.sub("", out)
        out = STRIP_COMPARE_TAIL_RE.sub("", out)
        out = STRIP_COMPARE_RE.sub("", out)
        out = STRIP_EACH_RE.sub(" ", out)
        out = STRIP_SIZE_RE.sub("", out)
        out = STRIP_BARE_RATIO_RE.sub("", out)
        out = STRIP_COUNT_RE.sub("", out)
        out = STRIP_USE_CLAUSE_RE.sub("", out)
        out = STRIP_LEADING_COUNT_RE.sub("", out)
        # Only drop the plural-noun *filler* when real subject words remain, so
        # "3 images" alone cannot strip its own meaning down to nothing.
        trimmed = STRIP_PLURAL_NOUN_RE.sub(" ", out)
        if re.search(r"[a-z]{3,}", trimmed, re.IGNORECASE):
            out = trimmed
        out = re.sub(r"\s{2,}", " ", out).strip(" .,:-")
        # Only function words left ("to make", "each") is not a subject.
        if out and all(w in ("to", "make", "each", "of", "per", "one", "image", "images", "with", "them", "the", "a", "an") for w in re.findall(r"[a-z]+", out.lower())):
            out = ""
        # If nothing but configuration was in the value, the result is empty on
        # purpose: "make 2 images using sunburst at 2K" has NO subject, and the
        # old fallback here put the config text right back as the prompt
        # (measured: prompt = "using sunburst at 2K"). An empty prompt lets the
        # planner recognise a subject-less brief and invent one.
        return out

    # Step 0: drop a conversational lead-in. A follow-up in chat reads
    # "nice, now make some cool fractal artwork" - the interjection and "now"
    # stopped the anchored verb strip, so the whole sentence ("nice, now make
    # ...") was stored and rendered as the prompt.
    lead_in = re.compile(
        r"^\s*(?:(?:nice|great|cool|ok|okay|good|lovely|perfect|awesome|wow|"
        r"thanks|thank\s+you|alright|sure|now)\b[\s,!.;:\-]*\s*)+",
        re.IGNORECASE,
    )
    text = lead_in.sub("", text).strip() or text
    # A conjunction left by a stripped clause: "use the same model and make ..."
    # used to leave "and make a cool prompt about the swiss alps".
    text = re.sub(r"^(?:and|then|so)\b[\s,]+\s*", "", text, flags=re.IGNORECASE).strip() or text

    # Step 1: drop only the request verb phrase (including "compare 3 models on").
    body = re.sub(
        r"^\s*(?:please\s+)?(?:can you\s+|could you\s+)?"
        r"(?:create|generate|make|draw|paint|render|show|give|use|using|run|try|test)\b"
        r"(?:\s+me)?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    body = STRIP_COMPARE_LEAD_RE.sub("", body or text)
    # "use 5 different models to make 1 image each" -> the "to make" is the
    # request, not the subject.
    body = re.sub(r"^\s*(?:the\s+)?(?:\d{1,2}\s+)?(?:[a-z][a-z-]*\s+){0,2}?models?\s*", "", body, flags=re.IGNORECASE)
    body = re.sub(r"^\s*(?:to\s+)?(?:make|create|generate|render|draw|produce)\b\s*", "", body, flags=re.IGNORECASE)
    body = STRIP_COMPARE_LEAD_RE.sub("", body)
    # "to make" left after the image noun was stripped is not content.
    body = re.sub(r"\s*\bto\s+(?:make|create|generate|render|draw|produce)\b\s*", " ", body, flags=re.IGNORECASE)
    # Step 2: drop a leading count or article plus an image noun, but only when
    # that noun is really there. Consuming the article unconditionally is what
    # turned "create a woman with red hair" into "woman hair".
    body = re.sub(
        r"^\s*(?:(?:an?|the)\s+|\d{1,2}\s+|two\s+|three\s+|four\s+|five\s+)?"
        r"(?:images?|pictures?|photos?|artwork|illustrations?|renders?|variations?)\b"
        r"(?:\s+of)?\s*",
        "",
        body or text,
        flags=re.IGNORECASE,
    )
    return _clean((body or text).strip())


# Model choice, count, size and ratio parsing all live in helpers/chat_plan.py now:
# the chat picks models from the catalogue instead of reading one id out of the
# sentence, and the old single-model parser here was dead code.


class Chat(ApiHandler):
    async def process(self, input: dict, request: Request) -> dict | Response:
        # Everything this handler does is blocking: urllib calls to the gateway,
        # plus a file write for every asset produced. Running that on the event
        # loop stalled every other request while a multi-image batch rendered,
        # which is exactly what made the Studio look frozen. Off-load it.
        return await asyncio.to_thread(self._process_blocking, input)

    def _process_blocking(self, input: dict) -> dict | Response:
        try:
            messages_in = input.get("messages") or []
            if not isinstance(messages_in, list) or not messages_in:
                raise ValueError("No messages supplied.")

            cfg = studio.config()
            model = (input.get("model") or cfg.get("chat_model") or "").strip()
            raw_images = [img for img in (input.get("images") or []) if img]
            images = _prepare_images(raw_images)
            allow_actions = str(input.get("allow_actions", True)).lower() not in ("false", "0")

            messages: list[dict] = []
            system = (input.get("system") or "").strip()
            if allow_actions:
                system = (system + chat_actions.system_hint()).strip()
                try:
                    catalog_for_hint = studio.client().model_catalog().get("image", [])
                except Exception:
                    catalog_for_hint = []
                system = (system + chat_actions.model_hint(catalog_for_hint)).strip()
            if system:
                messages.append({"role": "system", "content": system})

            history = messages_in[-MAX_HISTORY:]
            for index, item in enumerate(history):
                role = item.get("role") or "user"
                text = item.get("content") or ""
                if role == "assistant":
                    messages.append({"role": "assistant", "content": text})
                    continue
                content: list[dict] = [{"type": "text", "text": text}]
                if index == len(history) - 1:
                    for image in images:
                        content.append({"type": "image_url", "image_url": image["image_url"]})
                messages.append({"role": "user", "content": content})

            max_tokens = max(64, min(MAX_TOKENS_LIMIT, int(input.get("max_tokens") or 900)))
            result = studio.client().chat(
                model, messages,
                max_tokens=max_tokens,
                temperature=float(input.get("temperature") or 0.4),
            )

            visible, action = chat_actions.parse(result.get("text") or "")
            newest_user = next(
                (m.get("content") for m in reversed(messages_in)
                 if m.get("role") == "user" and isinstance(m.get("content"), str)),
                "",
            )
            catalog = []
            try:
                catalog = studio.client().model_catalog().get("image", [])
            except Exception:
                catalog = []

            action, executed, meta = _apply(
                studio.client(), cfg, model, action, newest_user, raw_images,
                allow_actions, catalog=catalog, history_messages=messages_in)

            payload = {
                "ok": True,
                **result,
                "text": _sanitize_text(visible),
                "action": action,
                "images_sent": len(images),
                "history_sent": len(history),
            }
            if executed:
                produced: list[dict] = []
                # One run id for every image this reply produced, so the chat
                # batch can be regrouped later like a manual run.
                chat_batch = "c" + uuid.uuid4().hex[:12]
                for item in executed:
                    # generate yields (bytes, mime, per-image meta); edits yield (bytes, mime)
                    data, mime = item[0], item[1]
                    item_meta = item[2] if len(item) > 2 and isinstance(item[2], dict) else {}
                    # A multi-model batch makes one picture per model, so the
                    # model on the record comes from THAT picture's meta, not a
                    # single request-level model.
                    item_model = (item_meta.get("model") or (action or {}).get("model"))
                    item_settings = {k: item_meta.get(k) for k in
                                     ("aspect_ratio", "resolution", "quality")
                                     if item_meta.get(k)}
                    record = studio.add_asset(
                        data, mime,
                        {"kind": (action or {}).get("op") or "chat",
                         "op": (action or {}).get("op"),
                         "model": item_model,
                         "prompt": ((action or {}).get("prompt") or visible or "")[:400] or None,
                         "settings": item_settings or None,
                         "batch": chat_batch,
                         "source": "chat"},
                    )
                    url = f"/api/plugins/agent0studio/media?id={record['id']}"
                    record["url"] = url
                    produced.append({
                        "url": url,
                        "asset": record,
                        # No inline base64: the UI loads images from the
                        # cacheable media URL. Measured: a 6-image chat reply
                        # carried ~3 MB of redundant base64 (~2.3 MB raw bytes
                        # encoded 4/3) that the browser decoded and discarded.
                    })

                payload["images"] = produced
                payload["image"] = produced[0]["url"] if produced else None
                payload["url"] = produced[0]["url"] if produced else None
                payload["image_meta"] = meta or {}
                payload["asset"] = produced[0]["asset"] if produced else None
                payload["action"] = None  # already applied

                summary = _describe_result(action, meta, len(produced))
                # Lead with the factual line, then the model's prose with stray
                # markdown/thinking fragments removed. When the subject had to be
                # invented AFTER the prose was written, that prose describes a
                # different picture (measured: prose said "cosmic nebula" while
                # the render was a brutalist tower), so the honest factual line
                # stands alone.
                prose = ""
                if not str(meta.get("subject") or "").strip():
                    candidate = _sanitize_text(visible)
                    # The prose is written BEFORE the render, and the model can
                    # promise more than it delivers (measured: the bubble said
                    # "three variations … Seedream v5.5, Krea 3, Ideogram v4.6"
                    # while one picture was made). When the prose contradicts
                    # what was actually produced, the factual line stands alone.
                    if not _prose_contradicts(candidate, meta, len(produced), catalog):
                        prose = candidate
                payload["text"] = f"{summary} {prose}".strip() if prose else summary
                payload["suggestions"] = _suggest_followups(action, meta, catalog)
            elif meta and meta.get("clarify"):
                # Ambiguous model reference: the reply is the question with
                # real options, and the UI shows them as clickable buttons.
                # Nothing was rendered, so no image fields are set.
                clarify = meta["clarify"]
                payload["clarify"] = clarify
                payload["text"] = str(clarify.get("question") or "Which model did you mean?")
                payload["action"] = None
            elif meta and meta.get("error"):
                # Generation failed: say so instead of leaving a reply that
                # claims images exist when none were produced.
                payload["text"] = (
                    f"I could not generate that image: {meta['error']}"
                )
                payload["error"] = meta["error"]
                payload["action"] = None
            return payload

        except Exception as exc:  # noqa: BLE001
            return studio.public_error(exc)


_THINK_RE = re.compile(r"<think(?:ing)?>.*?</think(?:ing)?>", re.IGNORECASE | re.DOTALL)
_THINK_TAG_RE = re.compile(r"</?(?:think|thinking)>", re.IGNORECASE)

# Echoed prompt rules and output templates are never an answer. The chat model
# sometimes parrots the system prompt back as prose ("Answer in at most two
# short sentences, concretely." / "2. Formulate the Response:").
_ECHO_RE = re.compile(
    r"(?:answer\s+in\s+at\s+most|at\s+most\s+two\s+short\s+sentences|"
    r"keep\s+prose\s+to|then\s+the\s+action\s+line|rules?\s+for\s+editing|"
    r"formulate\s+the\s+response|image\s+models\s+available|"
    r"use\s+the\s+id\s+exactly|sliders?\s+are\s+multipliers?|"
    r"operations?\s*:\s*adjust|confirm\s+those\s+details\s+back|"
    r"if\s+the\s+user\s+asks\s+to\s+change|if\s+the\s+user\s+only\s+asked|"
    r"default\s+to\s+at\s+most\s+\d+\s+images|"
    r"you\s+are\s+a\s+hands[- ]on\s+image\s+editing\s+assistant)",
    re.IGNORECASE,
)

# A numbered or bulleted plan step is reasoning, not an answer.
_PLAN_RE = re.compile(
    r"(?:^|\s)\d+[.)]\s*(?:formulate|compose|draft|write\s+the|plan|outline|"
    r"think|determine|analy[sz]e|consider|decide|respond|answer|finalize|review)\b",
    re.IGNORECASE,
)

# Self-talk means the model started reasoning instead of answering.
_SELF_TALK_RE = re.compile(
    r"\b(?:let me (?:check|think|see|look|try)|let\u2019s (?:check|see|think|try)|"
    r"let's (?:check|see|think|try)|i'll (?:check|try|generate|create|apply|use|call|run)|"
    r"i will (?:now\s+)?(?:check|generate|create|apply|use|call|run)|"
    r"checking (?:if|whether|the)|just generate|or whatever|is an op|an op\b|"
    r"operations:|hmm\b|actually\b|wait\s*,|"
    r"does the action line|the action line takes?|width/height or aspect_ratio|"
    r"i need to (?:check|confirm|decide|figure)|what (?:does|do) the (?:action|schema)|"
    r"action\s+(?:format|field|object|schema|payload)\b|"
    r"[a-z][^.!?]{0,60}\?\s*(?:yes|no|correct|done)\b)",
    re.IGNORECASE,
)


_ORPHAN_KEY_RE = re.compile(
    r'"\s*(?:op|action|prompt|prompts|models?|count|aspect_ratio|resolution|quality|subject|'
    r'clarify|question|options?|token|value|label)'
    r'\s*"\s*:'
)


def _strip_orphan_json(text: str) -> str:
    """Cut a payload tail that has no opening brace left on screen.

    Measured leak, after the JSON was partly consumed elsewhere:
      ...swirling stardust, vertical 9:16 format","models":["x","y"],"count":2}
    There is nothing to balance, so the key pattern is the signal: cut back to
    the start of that fragment and then back to the last complete sentence.
    """
    match = _ORPHAN_KEY_RE.search(text or "")
    if not match:
        return text
    # The fragment usually starts at the quote that closed the previous value.
    start = text.rfind('"', 0, match.start())
    if start < 0:
        start = match.start()
    head = text[:start].rstrip(" ,;:-\u2013\u2014")
    if head and head[-1] not in ".!?":
        boundary = max(head.rfind(". "), head.rfind("! "), head.rfind("? "))
        if boundary > 0:
            head = head[: boundary + 1]
        else:
            head = ""
    return head


def _strip_json_leaks(text: str) -> str:
    """Remove any JSON object that leaked into the prose.

    A model that emitted an operation payload without the ACTION: marker (or
    with a stray brace) left the raw JSON sitting in the chat bubble:
    ...{"op":"generate","models":[...],"count":2). Wait, does the action line…
    The handler parses one, so no blueprint-shaped text belongs in the reply.
    """
    out: list[str] = []
    i = 0
    n = len(text or "")
    while i < n:
        if text[i] == "{":
            depth = 0
            in_str = False
            esc = False
            j = i
            while j < n:
                ch = text[j]
                if in_str:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == '"':
                        in_str = False
                elif ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if depth == 0 and j < n:
                block = text[i:j + 1]
                # Only strip it when it looks like a payload, not prose braces.
                if re.search(r'"(?:op|action|prompt|models?|count|aspect_ratio)"\s*:', block):
                    i = j + 1
                    # Swallow the punctuation the JSON was wrapped in.
                    while i < n and text[i] in " )].\u201d\u2019,":
                        i += 1
                    continue
            else:
                # Unbalanced payload: the model emitted {"op":...,"count":2)
                # with no closing brace. Cut from the brace and drop the rest,
                # which is the trailing self-talk that leaked with it.
                tail = text[i:]
                if re.search(r'"(?:op|action|prompt|models?|count|aspect_ratio)"\s*:', tail[:400]):
                    break
        out.append(text[i])
        i += 1
    return _strip_orphan_json("".join(out))

_NOISE_RES = (_ECHO_RE, _PLAN_RE, _SELF_TALK_RE)

_LEADING_FILLER_RE = re.compile(
    r"^(?:okay|ok|sure|alright|certainly|absolutely|got it)\b[\s,.:;!\u2014\u2013\-]+",
    re.IGNORECASE,
)

_LEADING_SELF_TALK_RE = re.compile(
    r"^(?:let me (?:check|think|see)|let\u2019s (?:check|see|think)|let's (?:check|see|think)|"
    r"checking|i will now|i am going to|i've generated|i've created|sure thing)\b"
    r"[^.!?]*[.!?:]\s*",
    re.IGNORECASE,
)


def _sanitize_text(text: str) -> str:
    """Strip reasoning, echoed instructions and stray markup from a reply.

    The chat model sometimes leaks its own reasoning or parrots the system
    rules back into the prose ("Answer in at most two short sentences,
    concretely.", "2. Formulate the Response:"). The factual summary is added
    separately, so this only tidies the prose.
    """
    if not text:
        return ""
    cleaned = str(text)
    cleaned = _THINK_RE.sub(" ", cleaned)
    cleaned = _THINK_TAG_RE.sub(" ", cleaned)
    cleaned = _strip_json_leaks(cleaned)
    cleaned = cleaned.replace("**", "").replace("`", "")
    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    cleaned = " ".join(lines).strip()
    if not cleaned:
        return ""

    # "Sure - ..." is a normal opener, so only the interjection word is dropped.
    stripped = _LEADING_FILLER_RE.sub("", cleaned).strip()
    if stripped and stripped != cleaned:
        cleaned = stripped[0].upper() + stripped[1:]

    # A leading "Let me check ... ." sentence is reasoning if an answer follows.
    lead = _LEADING_SELF_TALK_RE.match(cleaned)
    if lead and cleaned[lead.end():].strip():
        cleaned = cleaned[lead.end():].strip()

    # Any reasoning marker mid-reply cuts everything from there on. The cut is
    # pulled back to the last complete sentence so no half clause survives.
    for _ in range(4):
        starts = [m.start() for m in (rx.search(cleaned) for rx in _NOISE_RES) if m]
        if not starts:
            break
        cut = min(starts)
        if cut > 0:
            head = cleaned[:cut]
            boundary = max(head.rfind(". "), head.rfind("! "), head.rfind("? "))
            if boundary > 0:
                cleaned = head[: boundary + 1].strip()
            else:
                cleaned = head.strip().rstrip(" -:;,") + "."
            break
        # Noise starts the reply: drop the first sentence and look again.
        m = re.search(r"[.!?]\s+", cleaned)
        if not m:
            cleaned = ""
            break
        cleaned = cleaned[m.end():].strip()

    # Remove a dangling catalogue fragment such as "($0.01, width/height)".
    cleaned = re.sub(r"\(\s*\$[0-9.]+\s*,[^)]*\)\s*", "", cleaned)
    cleaned = cleaned.replace("`", "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > 400:
        cleaned = cleaned[:400].rsplit(" ", 1)[0] + "..."
    return cleaned


_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
}

# "three variations", "2 images", "4 pieces" ... the promise the prose makes.
# "artworks"/"illustrations"/"paintings" were missing, so a reply that said
# "3 psychedelic fractal artworks" while ONE was made passed the guard.
_PROMISE_COUNT_RE = re.compile(
    r"\b(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b"
    r"(?=\s+(?:[a-z][a-z-]*\s+){0,2}?"
    r"(?:variations?|images?|pictures?|renders?|versions?|pieces?|shots?|takes?|options?|"
    r"artworks?|illustrations?|paintings?|designs?|concepts?|panels?|cards?)\b)",
    re.IGNORECASE,
)

# "across three distinct models", "using 2 models".
_PROMISE_MODELS_RE = re.compile(
    r"\b(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b"
    r"(?=\s+(?:(?:distinct|different|separate|unique|various|alternative)\s+)?models?\b)",
    re.IGNORECASE,
)


def _promised_numbers(text: str, pattern) -> set[int]:
    out: set[int] = set()
    for match in pattern.finditer(text or ""):
        raw = match.group(1).lower()
        value = int(raw) if raw.isdigit() else _NUMBER_WORDS.get(raw)
        if value:
            out.add(value)
    return out


def _mentioned_model_ids(text: str, catalog: list) -> set[str]:
    """Model ids the prose names, by id or by display label.

    Matched on word boundaries and never before a version character: the label
    "Ideogram V4" was matching inside "Ideogram v4.6", so a correct three-model
    batch looked like it had named a model it never used.
    """
    low = (text or "").lower()
    found: set[str] = set()
    for entry in (catalog or []):
        model_id = str(entry.get("id") or "")
        if not model_id:
            continue
        if re.search(rf"(?<![a-z0-9]){re.escape(model_id.lower())}(?![a-z0-9.])", low):
            found.add(model_id)
            continue
        name = " ".join(str(entry.get("name") or "").split()).lower()
        if not name or name == model_id.lower():
            continue
        # A bare everyday word as a label ("chroma") would match ordinary
        # prose, so a label only counts when it carries a digit or a space.
        if not (any(ch.isdigit() for ch in name) or " " in name):
            continue
        if re.search(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9.])", low):
            found.add(model_id)
    return found


def _prose_contradicts(prose: str, meta: dict | None, produced: int,
                       catalog: list | None) -> bool:
    """True when the reply text promises something the batch did not do.

    Measured failure: the bubble said "I'll render three variations ... using
    Seedream v5.5, Krea 3, and Ideogram v4.6" while exactly ONE picture from
    z-image-turbo was made. The factual line is added separately and is always
    right, so a prose that disagrees with it is dropped rather than shown.
    """
    text = (prose or "").strip()
    if not text:
        return False
    count = int(produced or 0)
    meta = meta or {}
    used = {str(u.get("model")) for u in (meta.get("used") or []) if u.get("model")}
    if not used:
        used = {str(m) for m in (meta.get("models") or []) if m}

    promised_images = _promised_numbers(text, _PROMISE_COUNT_RE)
    if count and promised_images and any(value != count for value in promised_images):
        return True
    if used:
        promised_models = _promised_numbers(text, _PROMISE_MODELS_RE)
        if promised_models and any(value != len(used) for value in promised_models):
            return True
        mentioned = _mentioned_model_ids(text, catalog or [])
        if mentioned and not mentioned <= used:
            return True
    return False


def _suggest_followups(action: dict | None, meta: dict | None, catalog: list | None) -> list[str]:
    """Offer concrete next steps based on what was actually produced.

    The chat is meant to be agentic: after rendering it should propose the
    moves a good art director would offer, relevant to THIS result (not a
    fixed menu): enlarge a favourite, make more of it, try another model,
    fix something. Suggestions are plain sentences the UI sends as the next
    user message.
    """
    meta = meta or {}
    used = [u for u in (meta.get("used") or []) if u.get("model") and u.get("count")]
    models = [u["model"] for u in used] or list(meta.get("models") or [])
    prompts: list[str] = []
    total = int(meta.get("total") or 0)
    subject = str(meta.get("subject") or "").strip()
    if meta.get("op") != "generate":
        return prompts
    if models:
        prompts.append(f"Make another one with {models[0]}, bigger and more detailed")
    if len(models) > 1:
        prompts.append(f"Use the best of the {len(models)} as a style reference and make 4 more")
    if subject:
        prompts.append("Remove all text from the image")
    if total <= 1:
        prompts.append("Generate 4 variations of this prompt")
    else:
        prompts.append("Upscale the sharpest one to 2x")
    prompts.append("Make a 16:9 wide version for a banner")
    return prompts[:4]


def _describe_result(action: dict | None, meta: dict | None, produced: int) -> str:
    """State exactly what was made, with model and size, so the chat is honest.

    A batch can span several models, so the summary names every model that
    actually returned something, and any model that failed is stated plainly
    instead of letting the count imply everything succeeded.
    """
    action = action or {}
    meta = meta or {}
    op = action.get("op") or "image"

    if op == "generate":
        used = [u for u in (meta.get("used") or []) if u.get("model") and u.get("count")]
        models = [u["model"] for u in used] or list(meta.get("models") or [])
        if not models:
            single = action.get("model") or meta.get("model")
            models = [single] if single else ["the default model"]
        # No markdown: this line is prepended to prose that has already had its
        # markers stripped, so bold here rendered as literal asterisks.
        if len(models) == 1:
            bits = [f"Used {models[0]}"]
        else:
            bits = [f"Used {len(models)} models ({', '.join(models)})"]
        ratio = action.get("aspect_ratio")
        resolution = action.get("resolution")
        width, height = meta.get("width"), meta.get("height")
        if resolution:
            bits.append(f"at {resolution}")
        if ratio:
            bits.append(f"{ratio}")
        if width and height and not ratio and not resolution:
            bits.append(f"({width}x{height})")
        count = int(produced or 0)
        noun = "image" if count == 1 else "images"
        line = ", ".join(bits) + f" - {count} {noun} generated."
        subject = str(meta.get("subject") or "").strip()
        if subject and meta.get("compare"):
            line += f" Shared prompt (same for every model): {subject}"
        elif subject:
            line += f" Prompt used: {subject}"
        subs = meta.get("substitutions") or []
        if subs:
            bits_sub = "; ".join(
                f"{x.get('failed')} -> {x.get('replaced_with')}" for x in subs[:4]
            )
            line += f" Auto-fallback used: {bits_sub}."
        failures = meta.get("failures") or []
        if failures:
            detail = "; ".join(
                f"{f.get('model')}: {f.get('error')}" for f in failures[:4]
            )
            line += f" {len(failures)} model(s) failed ({detail})."
        return line

    if op == "upscale":
        factor = action.get("factor") or 2
        return f"Upscaled {factor}x to {meta.get('width')}x{meta.get('height')}."
    if op == "remove_bg":
        return f"Background removed with {meta.get('engine') or 'local AI'}."
    return f"Applied {op} to your image."
