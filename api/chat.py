"""Vision chat about the images in the studio.

Images are downscaled and WebP-compressed before upload (see helpers/chat_media),
because sending the canvas at full resolution produced multi-megabyte data URLs
that made requests stall long enough for the UI to look frozen.

When the assistant proposes an operation that needs no extra model choice
(adjust / remove_bg / upscale), it is executed immediately and the edited image is
returned with the reply. The chat therefore hands back a picture, not advice.
"""

import asyncio
import base64
import io
import re

from helpers.api import ApiHandler, Request, Response

from usr.plugins.agent0studio.helpers import (
    chat_actions,
    chat_exec,
    chat_media,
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
    # Visual verbs are unambiguous: "draw a lighthouse" needs no image noun.
    if re.search(r"\b(?:draw|paint|render|illustrate|sketch|visuali[sz]e)\b", raw, re.IGNORECASE):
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
            return False
    # A request that is mostly about a prompt/description is meta work.
    if META_RE.search(raw) and not re.search(
        r"\b(?:make|create|generate|draw|paint|render)\b\s+(?:me\s+)?"
        r"(?:an?|the|\d{1,2}|two|three|four|five)?\s*"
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


def _apply(client, cfg, model, icon, instruction, raw_images, allow_actions, catalog=None):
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

    # 1) A brand-new image: "create/generate/draw me ..."
    wants_image = _looks_like_generate(instruction)
    if (action is None and wants_image) or (action and action.get("op") == "generate"):
        # The user's own sentence wins. The model used to supply a prompt of
        # its own invention (asked for a bottle, it drew an isometric study
        # room), and preferring that over the literal request is what made the
        # picture unrelated to the ask. The model prompt is only a fallback
        # for when nothing usable survives the deterministic parse.
        prompt = _generation_prompt(instruction)
        if not prompt and action and action.get("prompt"):
            prompt = str(action["prompt"])

        # Deterministic parse first, then anything the model proposed.
        parsed = _parse_generation_params(instruction, catalog)
        image_model = (
            parsed.get("model")
            or (action or {}).get("model")
            or str(cfg.get("default_model") or "z-image-turbo")
        )
        aspect_ratio = parsed.get("aspect_ratio") or (action or {}).get("aspect_ratio")
        resolution = parsed.get("resolution") or (action or {}).get("resolution")
        count = parsed.get("count") or (action or {}).get("count") or 1

        requested = {
            "op": "generate", "prompt": prompt, "model": image_model,
            "aspect_ratio": aspect_ratio, "resolution": resolution,
            "count": int(count),
        }
        try:
            made = chat_exec.generate_images(
                client, prompt, image_model,
                aspect_ratio=aspect_ratio, resolution=resolution, count=int(count),
            )
            return requested, made, made[0][2] if made else {}
        except Exception as exc:  # noqa: BLE001
            return requested, None, {"error": str(exc)[:200]}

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
STRIP_COUNT_RE = re.compile(
    r"\b\d{1,2}\s*(?:images?|pictures?|photos?|variations?|versions?)\s*(?:of)?\s*",
    re.IGNORECASE,
)


def _generation_prompt(instruction: str) -> str:
    """Turn a chat request into a clean image prompt.

    Meta instructions ("2 images", "using venice-sd35", "at 4K in 1:1") are
    configuration, not content: leaving them in makes the model draw them into
    the picture and pollutes the stored prompt.
    """
    text = (instruction or "").strip()

    def _clean(value: str) -> str:
        out = STRIP_MODEL_RE.sub("", value)
        out = STRIP_CLAUSE_RE.sub("", out)
        out = STRIP_SIZE_RE.sub("", out)
        out = STRIP_COUNT_RE.sub("", out)
        out = re.sub(r"\s{2,}", " ", out).strip(" .,:-")
        return out or value.strip(" .,:-")

    # Step 1: drop only the request verb phrase.
    body = re.sub(
        r"^\s*(?:please\s+)?(?:can you\s+|could you\s+)?"
        r"(?:create|generate|make|draw|paint|render|show|give)\b"
        r"(?:\s+me)?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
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


COUNT_RE = re.compile(r"\b(\d{1,2})\s*(?:images?|pictures?|variations?|versions?)\b", re.IGNORECASE)
SIZE_RE = re.compile(r"\b(\d{3,4})\s*[x\u00d7]\s*(\d{3,4})\b", re.IGNORECASE)
RES_RE = re.compile(r"\b(1\.5K|1K|2K|4K)\b", re.IGNORECASE)
RATIO_RE = re.compile(r"\b(\d{1,2}:\d{1,2})\b")
MODEL_RE = re.compile(r"\b(?:use|with|using|model)\s+([a-z0-9][a-z0-9.\-]{2,40})", re.IGNORECASE)


def _catalog_lookup(catalog: list) -> dict:
    return {str(m.get("id")): m for m in (catalog or []) if m.get("id")}


def _match_model(text: str, catalog: list) -> str:
    """Find a model id the user explicitly named, tolerating spaces vs dashes."""
    low = (text or "").lower()
    ids = list(_catalog_lookup(catalog))
    # Longest ids first so 'flux-3-1-image-fast' wins over 'flux-3-1-image'.
    for model_id in sorted(ids, key=len, reverse=True):
        if model_id.lower() in low:
            return model_id
        spaced = model_id.lower().replace("-", " ")
        if len(spaced) > 4 and spaced in low:
            return model_id
    return ""


def _parse_generation_params(instruction: str, catalog: list) -> dict:
    """Read model, size, resolution and count straight from the sentence.

    The chat model is helpful but unreliable for exact numbers, so obvious
    requests ("4 images", "2048x2048", "at 4K", "use nano-banana-pro") are
    parsed deterministically here and take precedence.
    """
    text = instruction or ""
    params: dict = {}

    count = COUNT_RE.search(text)
    if count:
        try:
            params["count"] = max(1, min(chat_exec.MAX_IMAGES_PER_REQUEST, int(count.group(1))))
        except ValueError:
            pass

    model_id = _match_model(text, catalog)
    if model_id:
        params["model"] = model_id

    lookup = _catalog_lookup(catalog)
    entry = lookup.get(params.get("model") or "") or {}
    constraints = (entry.get("constraints") or {}) if entry else {}

    size = SIZE_RE.search(text)
    if size:
        params["width"] = int(size.group(1))
        params["height"] = int(size.group(2))

    resolution = RES_RE.search(text)
    if resolution:
        params["resolution"] = resolution.group(1).upper().replace("1.5K", "1.5K")

    ratio = RATIO_RE.search(text)
    if ratio:
        options = constraints.get("aspectRatios") or []
        if not options or ratio.group(1) in options:
            params["aspect_ratio"] = ratio.group(1)

    return params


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
                allow_actions, catalog=catalog)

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
                for item in executed:
                    # generate yields (bytes, mime, meta); edits yield (bytes, mime)
                    data, mime = item[0], item[1]
                    record = studio.add_asset(
                        data, mime,
                        {"kind": (action or {}).get("op") or "chat",
                         "op": (action or {}).get("op"),
                         "model": (action or {}).get("model"),
                         "prompt": ((action or {}).get("prompt") or visible or "")[:400] or None,
                         "source": "chat"},
                    )
                    url = f"/api/plugins/agent0studio/media?id={record['id']}"
                    record["url"] = url
                    produced.append({
                        "url": url,
                        "asset": record,
                        "image": f"data:{mime};base64,{base64.b64encode(data).decode()}",
                    })

                payload["images"] = produced
                payload["image"] = produced[0]["image"] if produced else None
                payload["url"] = produced[0]["url"] if produced else None
                payload["image_meta"] = meta or {}
                payload["asset"] = produced[0]["asset"] if produced else None
                payload["action"] = None  # already applied

                summary = _describe_result(action, meta, len(produced))
                # Lead with the factual line, then the model's prose with stray
                # markdown/thinking fragments removed.
                prose = _sanitize_text(visible)
                payload["text"] = f"{summary} {prose}".strip() if prose else summary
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
    r"operations:|hmm\b|actually\b)",
    re.IGNORECASE,
)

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


def _describe_result(action: dict | None, meta: dict | None, produced: int) -> str:
    """State exactly what was made, with model and size, so the chat is honest."""
    action = action or {}
    meta = meta or {}
    op = action.get("op") or "image"

    if op == "generate":
        model = action.get("model") or meta.get("model") or "the default model"
        # No markdown: this line is prepended to prose that has already had its
        # markers stripped, so bold here rendered as literal asterisks.
        bits = [f"Used {model}"]
        ratio = action.get("aspect_ratio")
        resolution = action.get("resolution")
        width, height = meta.get("width"), meta.get("height")
        if resolution:
            bits.append(f"at {resolution}")
        if ratio:
            bits.append(f"{ratio}")
        if width and height:
            bits.append(f"({width}x{height})")
        count = int(produced or 0)
        noun = "image" if count == 1 else "images"
        return ", ".join(bits) + f" - {count} {noun} generated."

    if op == "upscale":
        factor = action.get("factor") or 2
        return f"Upscaled {factor}x to {meta.get('width')}x{meta.get('height')}."
    if op == "remove_bg":
        return f"Background removed with {meta.get('engine') or 'local AI'}."
    return f"Applied {op} to your image."
