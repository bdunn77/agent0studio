"""Choose the right image models for a chat request and plan the run.

The chat used to be a vision Q&A widget: it could describe the picture on the
canvas, and a request for new art was parsed for one model id and a count. A
studio assistant should instead decide WHICH of the fifty-odd models fits the
job at hand, spread a batch across them when that is more useful than five
identical pictures from one model, and then actually produce the images.

Everything here is deterministic: the catalogue metadata (description, traits,
pricing, per-model constraints) is enough to rank models for a request, and a
deterministic choice is reproducible and free. The chat model can still
override the picks through its ACTION line when it has a good reason.
"""

from __future__ import annotations

import re

MAX_MODELS = 12
MAX_IMAGES = 16

_WORD_NUM = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}

_IMG_NOUNS = (
    r"(?:images?|pictures?|photos?|shots?|renders?|variations?|versions?|"
    r"artworks?|illustrations?|blueprints?|plans?|concepts?)"
)

# A count anywhere shortly before an image noun: "5 house blueprint images".
# The lookbehind stops an aspect ratio being read as a count: in "9:16 images"
# the "16" is the ratio's height, not sixteen images.
_COUNT_NEAR_RE = re.compile(
    r"(?<![:\d])\b(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)\b"
    r"(?=[^.?!]{0,40}\b" + _IMG_NOUNS + r"\b)",
    re.IGNORECASE,
)

# A count straight after a make-verb, where no image noun appears at all:
# "generate 4 anime girls at the beach" / "make 3 transparent stickers".
_COUNT_AFTER_VERB_RE = re.compile(
    r"\b(?:generate|create|make|draw|paint|render|give\s+me)\b"
    r"[^.?!]{0,24}?(?<![:\d])\b(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)\b",
    re.IGNORECASE,
)

_MODELS_WANT_RES = (
    re.compile(r"\b(\d{1,2})\s+(?:different|distinct|separate|unique|various|alternative|other)\s+models?\b", re.I),
    re.compile(r"\b(?:using|with|across|from|via|over|by)\s+(\d{1,2})\s+(?:different\s+)?models?\b", re.I),
    # "the 5 cheapest models" / "5 best models": an adjective can sit between
    # the number and the noun. Without this, cheapest-model comparison runs
    # never saw the model count at all.
    re.compile(r"\b(\d{1,2})\s+(?:[a-z][a-z-]*\s+){0,2}models?\b", re.I),
    re.compile(r"\b(\d{1,2})\s+models?\b", re.I),
)

# "compare them", "showcase how they perform", "head to head": the user wants
# the models judged against each other, which means ONE shared, good prompt.
_COMPARE_RE = re.compile(
    r"\b(?:compare|compares|comparing|comparison|comparisons|"
    r"treat|treats|treating|"
    r"see\s+how\s+(?:the\s+)?(?:different\s+)?models?\s+(?:treat|handle|deal|perform)|"
    r"how\s+(?:the\s+)?(?:different\s+)?models?\s+(?:treat|handle|deal|perform)|"
    r"same\s+prompt(?:\s+across|\s+with|\s+for)?|"
    r"across\s+(?:different\s+)?models?|"
    r"head[- ]to[- ]head|side[- ]by[- ]side|benchmark|benchmarking|"
    r"showcase|show\s+how\s+(?:they|each|the\s+models?)\s+perform|"
    r"how\s+(?:they|each|different\s+models?|the\s+models?)\s+perform|"
    r"which\s+(?:model|one)\s+is\s+(?:better|best)|test\s+(?:out\s+)?(?:the\s+)?\d*\s*models?)\b",
    re.IGNORECASE,
)
_COMPARE_VERB_RE = re.compile(
    r"\b(?:use|using|run|try|render|generate|create|make|show|showcase|test|compare|put)\b",
    re.IGNORECASE,
)


def is_comparison(text: str) -> bool:
    """True when the user wants the models compared against each other.

    A plain question ("compare the prices of models?") stays a question; a
    comparison request names models or a prompt AND carries an action verb.
    """
    raw = text or ""
    if not _COMPARE_RE.search(raw):
        return False
    low = raw.lower()
    if "model" not in low and "prompt" not in low:
        return False
    if "?" in raw and not re.search(r"\b(?:make|generate|create|render|draw)\b", low):
        return False
    return bool(_COMPARE_VERB_RE.search(raw))

_DIFFERENT_MODELS_RE = re.compile(r"\b(?:a\s+)?(?:different|distinct|separate|unique|various)\s+models?\b", re.I)
_RATIO_RE = re.compile(r"\b(\d{1,2}):(\d{1,2})\b")
_RESOLUTION_RE = re.compile(r"\b(1\.5K|1K|2K|4K)\b", re.I)

_WIDE_CUES = ("b-roll", "b roll", "broll", "video", "landscape", "widescreen", "youtube", "thumbnail", "16:9", "cinematic wide", "banner")
_TALL_CUES = ("vertical", "reel", "tiktok", "story", "portrait orientation", "9:16", "phone wallpaper")
_SQUARE_CUES = ("square", "icon", "avatar", "profile pic", "sticker", "1:1")

_NEEDS = (
    (
        ("blueprint", "floor plan", "floorplan", "architectural", "architecture",
         "schematic", "diagram", "technical drawing", "cad drawing", "cross-section",
         "elevation drawing", "patent drawing", "wireframe"),
        {"adherence": 3, "typography": 2, "design": 1},
    ),
    (
        ("poster", "logo", "typography", "banner", "book cover", "cover art", "title card",
         "headline", "signage", "infographic", "chart", "menu", "packaging", "flyer"),
        {"typography": 4, "design": 2},
    ),
    (
        ("photo", "photograph", "photorealistic", "realistic", "portrait", "headshot",
         "product shot", "food shot", "lookbook", "editorial"),
        {"photo": 4},
    ),
    (
        ("anime", "manga", "waifu", "chibi"),
        {"anime": 5},
    ),
    (
        ("nsfw", "nude", "erotic", "uncensored", "explicit"),
        {"adult": 5},
    ),
    (
        ("quick", "fast", "cheap", "draft", "sketch", "concept", "idea", "ideas",
         "storyboard", "mockup", "placeholder"),
        {"fast": 2},
    ),
    (
        ("hero", "wallpaper", "for print", "print ready", "print-ready", "4k", "high detail",
         "billboard", "magazine", "cinematic still"),
        {"quality": 3},
    ),
    (
        ("artistic", "painterly", "abstract", "dreamy", "surreal", "painting"),
        {"aesthetic": 2},
    ),
)

NEED_PHRASES = {
    "adherence": "precise prompt adherence",
    "typography": "strong text rendering",
    "design": "design/poster work",
    "photo": "photorealistic",
    "anime": "anime",
    "adult": "uncensored",
    "fast": "fast and cheap",
    "quality": "top-tier detail",
    "aesthetic": "painterly aesthetic",
}

_TAGS = {
    "typography": ("text rendering", "typography", "legible, accurate text", "accurate text",
                   "typographic", "text inside images", "precise color and font"),
    "photo": ("photorealistic", "realism", "lifelike", "realistic", "photograph"),
    "design": ("design, branding", "posters, logos", "marketing graphics", "campaign",
               "product imagery", "product work", "branding", "posters"),
    "anime": ("anime",),
    "adult": ("adult-oriented",),
    "fast": ("fast", "quick", "turbo", "lite", "flash", "flare", "low latency",
             "cost-effective", "cost-efficient", "efficiency", "rapid", "in seconds"),
    "quality": ("flagship", "premium tier", "high-fidelity", "highest-fidelity",
                "hero-quality", "maximum fidelity", "top tier", "high-quality"),
    "adherence": ("prompt adherence", "prompt-faithful", "instruction", "precise composition",
                  "precise layout control", "close prompt adherence", "faithful"),
    "aesthetic": ("aesthetic", "refined", "artistic", "painterly"),
}

_FAMILY_PREFIXES = (
    "nano-banana", "gpt-image", "flux", "seedream", "qwen-image", "krea", "ideogram",
    "recraft", "luma-uni", "grok-imagine", "mai-image", "wan-2-7", "lustify",
    "venice-sd35", "z-image-turbo", "chroma", "hunyuan", "muse-image", "minimax",
    "kling", "wai-",
)


def _number(raw: str) -> int | None:
    token = str(raw or "").strip().lower()
    if token.isdigit():
        value = int(token)
        return value if value > 0 else None
    return _WORD_NUM.get(token)


def _price(entry: dict) -> float | None:
    pricing = entry.get("pricing") or {}
    generation = pricing.get("generation") or {}
    if isinstance(generation.get("usd"), (int, float)):
        return float(generation["usd"])
    resolutions = pricing.get("resolutions") or {}
    values = [
        float(tier.get("usd")) for tier in resolutions.values()
        if isinstance(tier, dict) and isinstance(tier.get("usd"), (int, float))
    ]
    return min(values) if values else None


def _family(model_id: str) -> str:
    low = (model_id or "").lower()
    for prefix in _FAMILY_PREFIXES:
        if low.startswith(prefix):
            return prefix
    return low


def _info(entry: dict) -> dict:
    model_id = str(entry.get("id") or "")
    text = ((entry.get("description") or "") + " " + model_id).lower()
    tags = {tag for tag, words in _TAGS.items() if any(word in text for word in words)}
    if model_id.lower().startswith("lustify"):
        # Lustify checkpoints are adult-only, so they are never picked for an
        # ordinary request. WAI-Illustrious is an anime model that merely
        # *permits* adult content, so it stays eligible for anime work.
        tags.add("adult")
        tags.add("anime")
    constraints = entry.get("constraints") or {}
    return {
        "id": model_id,
        "tags": tags,
        "traits": set(entry.get("traits") or []),
        "sets": set(entry.get("model_sets") or []),
        "adult": "adult" in tags,
        "ratios": list(constraints.get("aspectRatios") or []),
        "resolutions": list(constraints.get("resolutions") or []),
        "transparent": bool(constraints.get("supportsTransparentBackground")),
        "price": _price(entry),
    }


def _fits(entry: dict, info: dict, hard: dict) -> bool:
    ratio = hard.get("aspect_ratio")
    if ratio and info["ratios"] and ratio not in info["ratios"]:
        return False
    resolution = hard.get("resolution")
    if resolution and info["resolutions"] and resolution.upper() not in [r.upper() for r in info["resolutions"]]:
        return False
    if hard.get("transparent") and not info["transparent"]:
        return False
    return True


def _score(info: dict, needs: dict) -> float:
    score = 0.0
    for need, weight in needs.items():
        if need in info["tags"]:
            score += weight
    traits, sets = info["traits"], info["sets"]
    if "highest_quality" in traits:
        score += 1.5
    if "default" in traits:
        score += 1.0
    if "fastest" in traits:
        score += 0.5
    if "featured" in sets:
        score += 0.8
    if "venice_recommendations" in sets:
        score += 0.3
    if info["price"] is not None:
        # Everything else equal, the cheaper model wins. Capped so a $0.27
        # model can still be chosen when it is genuinely the only fit.
        score -= min(1.0, info["price"] * 5)
    if not needs:
        # No signal from the request: prefer general-purpose breadth over a
        # niche checkpoint (anime, adult).
        if "anime" in info["tags"] or info["adult"]:
            score -= 2.0
        if info["sets"] or "quality" in info["tags"]:
            score += 0.5
    return score


def _reason(info: dict, needs: dict) -> str:
    hits = [NEED_PHRASES[n] for n in needs if n in info["tags"] and n in NEED_PHRASES]
    if "highest_quality" in info["traits"]:
        hits.append("highest quality")
    if "default" in info["traits"] or "fastest" in info["traits"]:
        hits.append("fast default")
    if "featured" in info["sets"]:
        hits.append("featured")
    return ", ".join(dict.fromkeys(hits))[:80]


# Words that carry no subject at all. If a request contains ONLY these, the
# user said what KIND of picture they want (cool, pretty, interesting) without
# saying what to draw - and the assistant has to decide for them rather than
# passing the phrase to the image model, which then draws the phrase.
_VAGUE_WORDS = {
    "a", "an", "the", "of", "to", "at", "for", "with", "in", "on", "and",
    "some", "any", "something", "anything", "stuff", "whatever", "thing",
    "things", "one", "ones", "image", "images", "picture", "pictures",
    "photo", "photos", "render", "renders", "art", "artwork", "cool",
    "nice", "pretty", "interesting", "beautiful", "awesome", "fun", "neat",
    "random", "looking", "look", "view", "visual", "nice-looking", "amazing",
    "stunning", "good", "great", "best", "epic", "wild", "crazy",
    # Instruction/meta words carry no subject. Without them "use 5 different
    # models to make each to compare them with" was treated as a concrete
    # prompt and every model dutifully drew that sentence.
    "use", "using", "used", "compare", "compares", "comparing", "comparison",
    "comparisons", "them", "they", "their", "each", "per", "every", "models",
    "model", "different", "distinct", "separate", "various", "cheap",
    "cheapest", "cheaper", "showcase", "perform", "performance", "how",
    "results", "result", "output", "outputs", "quality", "same", "prompt",
    "prompts", "test", "show", "see", "let", "want", "wanna", "need",
    "would", "like", "can", "could", "you", "me", "my", "i", "we", "us",
    "our", "it", "its", "this", "that", "those", "these", "try", "out",
    "give", "do", "does", "make", "making", "create", "creating",
    "generate", "generating", "render", "rendering", "keep", "keeps",
    "head", "side", "benchmark", "which", "better", "usage",
    "treat", "treats", "treating", "handle", "handles", "deal", "deals",
    "same", "see", "check", "watch", "looks", "looked", "image", "cool",
    "similar", "alike", "compare", "contrast", "across", "result", "results",
    # Quantity/follow-up words: "a different prompt to make 3 more using
    # different models than those" left 'more' and 'than' as the only
    # “concrete” words, so the brief was mistaken for a real prompt and the
    # image model drew the meta sentence itself.
    "more", "less", "than", "another", "other", "others", "else", "again",
    "next", "new", "fresh", "batch", "couple", "few", "remaining", "rest",
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "extra", "additional", "further", "instead", "rather",
}


def is_vague(prompt: str) -> bool:
    """True when the request names no actual subject ("something cool")."""
    words = re.findall(r"[a-z][a-z'\-]*", (prompt or "").lower())
    if not words:
        return True
    concrete = [w for w in words if w not in _VAGUE_WORDS]
    return not concrete


def _request_needs(text: str) -> dict:
    low = (text or "").lower()
    needs: dict = {}
    for words, weights in _NEEDS:
        if any(word in low for word in words):
            for need, weight in weights.items():
                needs[need] = max(needs.get(need, 0), weight)
    return needs


def _request_hard(text: str) -> dict:
    raw = text or ""
    low = raw.lower()
    hard: dict = {}
    ratio = _RATIO_RE.search(raw)
    if ratio:
        hard["aspect_ratio"] = ratio.group(0)
    elif any(cue in low for cue in _WIDE_CUES):
        hard["aspect_ratio"] = "16:9"
    elif any(cue in low for cue in _TALL_CUES):
        hard["aspect_ratio"] = "9:16"
    elif any(cue in low for cue in _SQUARE_CUES):
        hard["aspect_ratio"] = "1:1"
    resolution = _RESOLUTION_RE.search(raw)
    if resolution:
        hard["resolution"] = resolution.group(1).upper()
    if any(word in low for word in ("transparent", "no background", "cut-out", "sticker")):
        hard["transparent"] = True
    if any(word in low for word in ("high quality", "highest quality", "best quality", "hd")):
        hard["quality"] = "high"
    # "using the cheapest models" is a hard budget constraint, not a vibe. It
    # has to outrank the featured/fast bonuses, otherwise a $0.07 model gets
    # picked and then described as "cheap" - which is how the chat lied to a
    # user who explicitly asked for the cheapest.
    if any(word in low for word in (
        "cheapest", "cheap", "budget", "low cost", "low-cost", "lowcost",
        "affordable", "inexpensive", "least expensive", "cheap models", "cheapest models",
    )):
        hard["cheapest"] = True
    return hard


def _inside_identifier(raw: str, start: int, end: int) -> bool:
    """True when this number is part of a token like flux-2-pro or venice-sd35."""
    before = raw[start - 1] if start > 0 else ""
    after = raw[end] if end < len(raw) else ""
    return before in "-._" or after in "-._"


def _count(text: str) -> int | None:
    raw = text or ""
    for pattern in (_COUNT_NEAR_RE, _COUNT_AFTER_VERB_RE):
        for match in pattern.finditer(raw):
            # "using flux-2-pro" is a model id, not a request for 2 images.
            # Reading the digit inside the id planned 2 pictures, and a model
            # like venice-sd35 would have asked for 16.
            if _inside_identifier(raw, match.start(1), match.end(1)):
                continue
            value = _number(match.group(1))
            if value:
                return max(1, min(MAX_IMAGES, value))
    return None


def _models_wanted(text: str) -> int | None:
    for pattern in _MODELS_WANT_RES:
        match = pattern.search(text or "")
        if not match:
            continue
        raw = match.group(1)
        if any(ch.isdigit() for ch in raw):
            value = int(raw)
        else:
            value = _number(raw) or 0
        if value > 0:
            return max(1, min(MAX_MODELS, value))
    return None


def match_named_model(text: str, catalog: list) -> str:
    low = (text or "").lower()
    ids = [str(e.get("id")) for e in (catalog or []) if e.get("id")]
    for model_id in sorted(ids, key=len, reverse=True):
        if model_id.lower() in low:
            return model_id
        spaced = model_id.lower().replace("-", " ")
        if len(spaced) > 5 and spaced in low:
            return model_id
    return ""


def family_matches(text: str, entries: list[dict]) -> str:
    """Return the single family prefix named in the text, or ''."""
    low = (text or "").lower()
    families = {_family(str(e.get("id"))) for e in entries}
    hits = [
        prefix for prefix in _FAMILY_PREFIXES
        if prefix in families
        and re.search(rf"(?<![a-z0-9]){re.escape(prefix)}(?![a-z0-9])", low)
    ]
    return hits[0] if len(hits) == 1 else ""


def family_candidates(text: str, entries: list[dict], needs: dict, hard: dict) -> list[str]:
    """Every fitting model of the family the user named, best first.

    More than one result means the request was ambiguous ("using krea" could
    be krea-3, krea-2-turbo, krea-v2-large or krea-v2-medium), which is what
    the chat should ASK about instead of quietly guessing.
    """
    family = family_matches(text, entries)
    if not family:
        return []
    cheapest = bool(hard.get("cheapest"))
    ranked: list[tuple] = []
    for entry in entries:
        model_id = str(entry.get("id") or "")
        if _family(model_id) != family:
            continue
        info = _info(entry)
        if info["adult"] and "adult" not in needs:
            continue
        if not _fits(entry, info, hard):
            continue
        score = _score(info, needs)
        price = info["price"] if info["price"] is not None else 9.9
        key = (round(price, 4), -score, model_id) if cheapest else (-score, price, model_id)
        ranked.append((key, model_id))
    ranked.sort(key=lambda item: item[0])
    return [model_id for _key, model_id in ranked]


def match_family(text: str, entries: list[dict], needs: dict, hard: dict) -> str:
    """Best single model of the named family (empty when the family is unknown)."""
    ranked = family_candidates(text, entries, needs, hard)
    return ranked[0] if ranked else ""


# Words that follow using/with but are not model aliases.
_ALIAS_SKIP = {
    "the", "a", "an", "my", "some", "this", "that", "these", "those", "please",
    "model", "models", "different", "distinct", "cheapest", "cheap", "best", "fastest",
    "quality", "high", "low", "medium", "transparent", "background", "square",
}


def alias_candidates(text: str, entries: list[dict]) -> tuple[str, list[str]]:
    """Return (token, candidate ids newest-first) for a tier alias.

    "using sunburst" matches BOTH gpt-image-2-5-sunburst and
    gpt-image-2-6-sunburst. Returning the whole list lets the chat ASK the
    user instead of quietly picking the newest.

    "with sunburst" (how people actually write it - measured: the user typed
    "make 2 images with sunburst" and the match silently missed) is accepted
    too, but only when the message names pictures: otherwise "a sunset with
    flare over the sea" would be read as a model choice.
    """
    low = (text or "").lower()
    names_pictures = bool(re.search(r"\b" + _IMG_NOUNS + r"\b", low)) or bool(
        re.search(r"\b\d{1,2}\s+(?:images?|pictures?|renders?|variations?|versions?)\b", low)
    )
    for match in re.finditer(r"\b(using|use|via|from|with)\s+([a-z][a-z0-9]{2,20})\b", low):
        connector, tok = match.group(1), match.group(2)
        if tok in _ALIAS_SKIP:
            continue
        if connector == "with" and not names_pictures:
            continue
        cands = [
            e for e in (entries or [])
            if str(e.get("id") or "").lower().endswith("-" + tok)
        ]
        if not cands:
            continue
        cands.sort(key=lambda e: (-(e.get("created") or 0), str(e.get("id"))))
        return tok, [str(e["id"]) for e in cands]
    return "", []


def match_alias(text: str, entries: list[dict]) -> str:
    """Resolve a tier alias ("using sunburst") to its newest real model id."""
    tok, cands = alias_candidates(text, entries)
    return cands[0] if cands else ""


def _price_label(entry: dict) -> str:
    price = _price(entry)
    if price is None:
        return ""
    return f"${price:.3f}" if price < 0.1 else f"${price:.2f}"


def _clarify_block(token: str, model_ids: list[str], entries: list[dict],
                   prompt: str, count: int | None, hard: dict,
                   action: dict | None, instruction: str = "") -> dict:
    """Build an ask-the-user block for an ambiguous model reference.

    "using sunburst" fits both gpt-image-2-5-sunburst and
    gpt-image-2-6-sunburst, and "using krea" fits four Krea models. Rather
    than silently picking one, the chat asks and offers the real models as
    clickable choices. Nothing is rendered until the user picks.
    """
    by_id = {str(e.get("id")): e for e in (entries or []) if e.get("id")}
    options: list[dict] = []
    for model_id in model_ids[:6]:
        entry = by_id.get(model_id, {})
        detail = _price_label(entry)
        options.append({
            "label": str(entry.get("name") or model_id),
            "value": model_id,
            "detail": detail,
        })
    if len(options) == 1:
        question = f"Did you mean {options[0]['label']}?"
    else:
        question = f"\u201c{token}\u201d matches {len(options)} models. Which one should I use?"
    return {
        "kind": "model",
        "token": token,
        "question": question,
        "options": options,
        "prompt": prompt,
        "count": count,
        # Kept so a click can re-send the SAME request with the user's chosen
        # model substituted for the ambiguous token.
        "instruction": instruction,
    }


def _compact(value: str) -> str:
    return "".join(ch for ch in str(value or "").lower() if ch.isalnum())


def resolve_model(token: str, catalog: list) -> str:
    """Map a model token to a real catalogue id.

    The chat model names models the way the UI shows them ("Seedream v5.5",
    "Krea 3"), not as ids, and the previous code only accepted an exact id:
    the whole list was dropped and a promised three-model batch rendered ONE
    picture with the default model. Resolution is exact-id first, then the
    display name, then a separator-insensitive match, then a unique compact
    prefix - and anything invented still resolves to "".
    """
    raw = " ".join(str(token or "").strip().lower().split())
    if not raw:
        return ""
    entries = [e for e in (catalog or []) if e.get("id")]
    ids = {str(e.get("id")): e for e in entries}
    if raw in ids:
        return raw
    squeezed = raw.replace(" ", "-")
    if squeezed in ids:
        return squeezed
    # Display name, exactly ("seedream v5.5").
    for model_id, entry in ids.items():
        name = " ".join(str(entry.get("name") or "").strip().lower().split())
        if name and name == raw:
            return model_id
    # Compact match folds spaces, dashes and dots: "gpt image 2.5 flare"
    # and "gpt-image-2-5-flare" and "GPT Image 2.5 Flare" all agree.
    want = _compact(raw)
    if len(want) < 4:
        return ""
    exact: list[str] = []
    for model_id, entry in ids.items():
        if want in (_compact(model_id), _compact(entry.get("name") or "")):
            exact.append(model_id)
    if len(exact) == 1:
        return exact[0]
    # Unique prefix, longest wins (".5" vs "v5.5" stay distinct via length).
    prefixed = [
        model_id for model_id, entry in ids.items()
        if _compact(model_id).startswith(want) or _compact(entry.get("name") or "").startswith(want)
    ]
    if len(prefixed) == 1:
        return prefixed[0]
    return ""


def _distribute(total: int, models: list[str]) -> list[dict]:
    count = len(models)
    base, extra = divmod(total, count)
    return [
        {"model": model, "count": base + (1 if i < extra else 0)}
        for i, model in enumerate(models)
    ]


def _pick(entries: list[dict], needs: dict, hard: dict, wanted: int):
    """Rank, then prefer one model per family so a '10 models' ask is varied."""
    ranked: list[tuple[float, dict, dict]] = []
    relaxed: list[tuple[float, dict, dict]] = []
    for entry in entries:
        info = _info(entry)
        if info["adult"] and "adult" not in needs:
            continue
        # An anime checkpoint is the wrong pick for a general quality test:
        # measured, "use the 5 cheapest models" pulled in wai-Illustrious. Only
        # use it when the request actually wants anime.
        if "anime" in info["tags"] and "anime" not in needs and str(info["id"]).startswith("wai-"):
            continue
        score = _score(info, needs)
        if _fits(entry, info, hard):
            ranked.append((score, entry, info))
        else:
            relaxed.append((score, entry, info))

    # A cheapest-model request ranks by price FIRST. The generic score still
    # breaks ties between models of the same price, but a $0.07 'featured'
    # model can no longer outrank a $0.01 one when the user asked for cheap.
    cheapest = bool(hard.get("cheapest"))

    def _rank_key(item):
        score, _entry, info = item
        price = info["price"] if info["price"] is not None else 9.9
        if cheapest:
            return (round(price, 4), -score, info["id"])
        return (-score, price, info["id"])

    ranked.sort(key=_rank_key)
    relaxed.sort(key=_rank_key)

    chosen: list[tuple[float, dict, dict]] = []
    seen_families: set[str] = set()
    for item in ranked:
        if len(chosen) >= wanted:
            break
        family = _family(item[2]["id"])
        if family in seen_families:
            continue
        seen_families.add(family)
        chosen.append(item)
    if len(chosen) < wanted:
        taken = {c[2]["id"] for c in chosen}
        for item in ranked:
            if len(chosen) >= wanted:
                break
            if item[2]["id"] in taken:
                continue
            chosen.append(item)
            taken.add(item[2]["id"])
    if len(chosen) < wanted:
        # Hard constraints (aspect ratio / resolution / transparency) excluded
        # everything that fits the brief. Say so and fall back to the best
        # models at large instead of returning nothing.
        taken = {c[2]["id"] for c in chosen}
        note = None
        for item in relaxed:
            if len(chosen) >= wanted:
                break
            if item[2]["id"] in taken:
                continue
            chosen.append(item)
            taken.add(item[2]["id"])
            note = note or item
        return chosen, bool(note)
    return chosen, False


def build(instruction: str, catalog: list, action: dict | None = None,
          prompt: str = "", default_model: str = "",
          exclude: list | set | tuple | None = None) -> dict:
    """Turn a chat request into a concrete multi-model run plan.

    `exclude` lists model ids already used in the previous batch, so a
    “different models than those” follow-up cannot silently pick the same
    models again.
    """
    text = instruction or ""
    skip = {str(m) for m in (exclude or []) if m}
    entries = [
        e for e in (catalog or [])
        if e.get("id") and not e.get("offline") and str(e.get("id")) not in skip
    ]
    needs = _request_needs(text)
    hard = _request_hard(text)
    count = _count(text)
    wanted = _models_wanted(text)
    spread = bool(_DIFFERENT_MODELS_RE.search(text))

    action = action or {}
    if count is None and action.get("count"):
        try:
            value = int(action["count"])
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            count = min(MAX_IMAGES, value)

    # The user naming a FAMILY ("using krea") or a TIER ALIAS ("using
    # sunburst") that matches several models is ambiguous. Instead of quietly
    # guessing (which is how "sunburst" became whichever was newest), the plan
    # returns a clarify block and the chat asks with clickable options.
    clarify = None
    named = match_named_model(text, entries)
    if not named:
        family = family_matches(text, entries)
        if family:
            fam = family_candidates(text, entries, needs, hard)
            if len(fam) > 1:
                clarify = _clarify_block(family, fam, entries, prompt, count, hard, action, instruction=text)
            elif fam:
                named = fam[0]
    if not named and clarify is None:
        alias_token, alias_cands = alias_candidates(text, entries)
        if len(alias_cands) > 1:
            clarify = _clarify_block(alias_token, alias_cands, entries, prompt, count, hard, action, instruction=text)
        elif alias_cands:
            named = alias_cands[0]
    if not named and clarify is None and action.get("model"):
        named = resolve_model(str(action.get("model")), entries)

    action_models = action.get("models")
    if isinstance(action_models, str):
        action_models = [action_models]
    # Resolve each token against the catalogue: ids pass straight through,
    # display labels ("Seedream v5.5") map to their real id, and anything
    # invented is dropped rather than silently emptying the whole list.
    resolved: list[str] = []
    for token in (action_models or []):
        model_id = resolve_model(str(token), entries)
        if model_id and model_id not in resolved:
            resolved.append(model_id)
    action_models = resolved

    if clarify:
        return {
            "prompt": prompt or text,
            "picks": [],
            "total": 0,
            "models": [],
            "aspect_ratio": hard.get("aspect_ratio") or action.get("aspect_ratio") or None,
            "resolution": hard.get("resolution") or action.get("resolution") or None,
            "quality": hard.get("quality") or action.get("quality") or None,
            "transparent": bool(hard.get("transparent")),
            "notes": [],
            "spread": spread or wanted is not None or (count or 0) > 1,
            "alts": [],
            "named": bool(named),
            "negative_prompt": str(action.get("negative_prompt") or "").strip() or None,
            "clarify": clarify,
        }

    notes: list[str] = []
    picks: list[dict] = []
    total = count or 1

    if named:
        picks = [{"model": named, "count": count or 1, "reason": "you named this model"}]
    elif action_models:
        # The assistant is the art director here: its chosen models win over
        # the deterministic guess, as long as they exist in the catalogue.
        models = action_models[:MAX_MODELS]
        total = count or max(len(models), wanted or 0) or len(models)
        total = min(MAX_IMAGES, total)
        models = models[:total]
        picks = _distribute(total, models)
        for pick in picks:
            pick["reason"] = "assistant pick"
    elif wanted or spread:
        want = wanted or min(count or 4, MAX_MODELS)
        chosen, relaxed = _pick(entries, needs, hard, want)
        models = [c[2]["id"] for c in chosen] or [default_model or "z-image-turbo"]
        total = count or len(models)
        total = min(MAX_IMAGES, max(total, len(models) if wanted else total))
        if len(models) > total:
            models = models[:max(1, total)]
            chosen = chosen[:len(models)]
        picks = _distribute(total, models)
        by_id = {c[2]["id"]: c[2] for c in chosen}
        for pick in picks:
            pick["reason"] = _reason(by_id.get(pick["model"], _info({"id": pick["model"]})), needs)
        if relaxed:
            notes.append("some models could not match every size/format constraint")
    elif count and count > 1:
        # A batch of pictures: spread it across the best few models so the
        # user gets variety to choose from instead of near-identical output.
        chosen, relaxed = _pick(entries, needs, hard, min(count, MAX_MODELS))
        models = [c[2]["id"] for c in chosen] or [default_model or "z-image-turbo"]
        total = count
        if len(models) > total:
            models = models[:total]
            chosen = chosen[:len(models)]
        picks = _distribute(total, models)
        by_id = {c[2]["id"]: c[2] for c in chosen}
        for pick in picks:
            pick["reason"] = _reason(by_id.get(pick["model"], _info({"id": pick["model"]})), needs)
        if relaxed:
            notes.append("some models could not match every size/format constraint")
    else:
        chosen, relaxed = _pick(entries, needs, hard, 1)
        model = chosen[0][2]["id"] if chosen else (default_model or "z-image-turbo")
        picks = [{"model": model, "count": 1,
                  "reason": _reason(chosen[0][2], needs) if chosen else ""}]
        total = 1
        if relaxed:
            notes.append("no model matched every size/format constraint")

    aspect = hard.get("aspect_ratio") or action.get("aspect_ratio") or None
    resolution = hard.get("resolution") or action.get("resolution") or None
    quality = hard.get("quality") or action.get("quality") or None
    transparent = bool(hard.get("transparent"))

    picks = [p for p in picks if p.get("count", 0) > 0]
    chosen_ids = {p["model"] for p in picks if p.get("model")}
    # Alternates for agentic recovery: if one of these models fails at render
    # time (content policy, upstream 502, empty response) and the user did NOT
    # name a model, the runner substitutes the next best unused model instead
    # of silently returning fewer images than asked.
    alts: list[str] = []
    if not named:
        ranked_alts, _relaxed = _pick(entries, needs, hard, min(MAX_MODELS, len(entries)))
        for _score, _entry, info in ranked_alts:
            mid = info["id"]
            if mid not in chosen_ids and mid not in alts:
                alts.append(mid)
            if len(alts) >= 4:
                break
    negative = str(action.get("negative_prompt") or "").strip() or None
    return {
        "prompt": prompt or text,
        "picks": picks,
        "total": sum(p.get("count", 0) for p in picks),
        "models": [p["model"] for p in picks if p.get("count", 0) > 0],
        "alts": alts,
        "named": bool(named),
        "negative_prompt": negative,
        "aspect_ratio": aspect,
        "resolution": resolution,
        "quality": quality,
        "transparent": transparent,
        "notes": notes,
        "spread": spread or wanted is not None or (count or 0) > 1,
    }
