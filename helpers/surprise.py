"""Procedural prompt invention for the Surprise Me feature.

Two modes are offered to the UI:

* **local** - composed from independent word banks. The space is enormous
  (subjects x settings x mediums x lighting x palettes x composition x twists x
  moods), it costs nothing, and it works offline. A ring buffer plus a token
  overlap test rejects near-duplicates, so pressing Surprise repeatedly keeps
  producing genuinely different prompts.
* **ai** - asks the chat model for a single novel idea, used when the user
  wants invention rather than recombination.

Both return the same shape: {"prompt": str, "parts": {...}, "mode": str}.
"""

from __future__ import annotations

import random
import re
import time
from typing import Any

# ---------------------------------------------------------------- word banks

SUBJECTS = [
    "a clockwork whale", "a librarian made of stained glass",
    "a migrating city on stilts", "a botanist who cultivates lightning",
    "a cartographer of smells", "a retired captain who collects storms",
    "a monastery of hummingbird monks", "a tea house suspended in fog",
    "a biomechanical deer", "a cartographer of dreams",
    "a lighthouse keeper in a desert", "a flock of paper cranes carrying letters",
    "an archivist of lost sounds", "a skeleton orchestra",
    "a whale that swims through cloud", "a greenhouse on the moon",
    "a fox in a three-piece suit", "a lantern festival of jellyfish",
    "a cathedral grown from coral", "a snail carrying a cathedral shell",
    "a wandering glacier herder", "a bird assembled from clock hands",
    "a market where memories are traded", "an astronaut gardener",
    "a moth the size of a sail", "a tower of stacked libraries",
    "a snow leopard on a rooftop", "a ferryman of comets",
    "a pack of origami wolves", "a confectioner of clouds",
    "a seed vault guarded by stone lions", "an orchestra of glass instruments",
]

SETTINGS = [
    "an abandoned art-deco swimming pool", "a fog-filled pine forest at dawn",
    "a neon-drenched alley after rain", "a salt flat under two moons",
    "an overgrown observatory dome", "a sunken cathedral",
    "a rooftop garden above a megacity", "a glacier cave lit blue from within",
    "a library stairwell spiralling into darkness", "a desert of hourglasses",
    "floating islands chained together", "an abandoned amusement park",
    "tea terraces disappearing into mist", "a bioluminescent shoreline",
    "a brutalist parking garage at night", "a canal city at blue hour",
    "a Victorian greenhouse conservatory", "a field of volcanic ash",
    "rice terraces under monsoon rain", "a cavern of glowing mushrooms",
    "a frozen shipwreck on black sand", "a train station with no trains",
]

MEDIUMS = [
    "photorealistic editorial photograph", "hand-painted gouache illustration",
    "1980s airbrushed poster art", "ink wash painting", "isometric 3D render",
    "claymation still", "risograph print", "cinematic 35mm film still",
    "Art Nouveau poster", "charcoal sketch", "vaporwave digital collage",
    "stained glass window design", "double-exposure photograph",
    "tilt-shift miniature photograph", "low-poly game art", "cyanotype",
    "oil painting in the Dutch Golden Age style", "papercraft diorama",
    "flat vector illustration", "macro photograph", "pixel art scene",
    "grainy polaroid photograph",
]

LIGHTING = [
    "soft rim lighting", "hard noon sun with deep shadows", "candlelight glow",
    "neon spill from below", "volumetric god rays", "flat overcast light",
    "golden hour backlight", "bioluminescent glow", "a single bare bulb",
    "flickering firelight", "moonlight through fog", "studio softbox key light",
    "a lightning flash", "window light full of dust motes",
]

PALETTES = [
    "teal and amber", "muted pastels", "high-contrast monochrome",
    "candy-bright saturation", "desaturated sepia", "iridescent oil-slick colour",
    "warm terracotta and cream", "deep forest green and gold",
    "magenta and cyan neon", "dusty rose and sage", "burnt orange and slate",
]

COMPOSITIONS = [
    "extreme close-up at f/1.4", "wide 16mm environmental shot",
    "high aerial drone view", "low worm's-eye angle",
    "centred symmetrical composition", "off-centre rule-of-thirds framing",
    "shallow depth of field with creamy bokeh", "deep focus foreground to horizon",
    "overhead flat lay", "pure silhouette against the light",
]

TWISTS = [
    "rain falling upward", "shadows pointing the wrong way",
    "trees growing inside out", "a single door standing alone in the distance",
    "gravity reversed for one object", "reflections showing a different scene",
    "objects dissolving into birds", "long time-lapse trails of motion",
    "an enormous hand emerging from the fog", "everything doubled in still water",
    "one element in colour while the rest is monochrome",
    "fish swimming through the air", "a staircase that folds back on itself",
]

MOODS = [
    "serene", "melancholic", "ominous", "playful", "dreamlike",
    "awe-struck", "nostalgic", "eerie calm", "hopeful", "quietly absurd",
]

THEMES: dict[str, dict[str, Any]] = {
    "nature": {
        "extra_subjects": ["a fox with antlers of moss", "a whale made of leaves",
                           "a glacier that breathes", "a flock of origami locusts"],
        "prefer": ["a fog-filled pine forest at dawn", "a field of volcanic ash",
                   "rice terraces under monsoon rain", "a bioluminescent shoreline"],
    },
    "scifi": {
        "extra_subjects": ["a derelict generation ship", "a terraforming machine",
                           "a robot gardener", "an orbital monastery"],
        "prefer": ["a salt flat under two moons", "a brutalist parking garage at night",
                   "a rooftop garden above a megacity"],
    },
    "cozy": {
        "extra_subjects": ["a hedgehog in a knitted scarf", "a cat asleep on a bookshelf",
                           "a mouse running a tiny bakery"],
        "prefer": ["a Victorian greenhouse conservatory", "a canal city at blue hour",
                   "tea terraces disappearing into mist"],
    },
    "surreal": {
        "extra_subjects": ["a staircase with no destination", "a person made of weather",
                           "a room inside a dewdrop"],
        "prefer": ["a desert of hourglasses", "floating islands chained together",
                   "a train station with no trains"],
    },
}

# ------------------------------------------------------------------- history

_RECENT: list[str] = []
_RECENT_MAX = 40


def _tokens(text: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", text.lower()) if len(t) > 3}


def _too_similar(candidate: str) -> bool:
    """Reject a candidate that overlaps a recent prompt too heavily."""
    cand = _tokens(candidate)
    if not cand:
        return False
    for previous in _RECENT:
        other = _tokens(previous)
        if not other:
            continue
        overlap = len(cand & other) / max(1, len(cand | other))
        if overlap > 0.55:
            return True
    return False


def _remember(prompt: str) -> None:
    _RECENT.append(prompt)
    if len(_RECENT) > _RECENT_MAX:
        del _RECENT[0]


# ---------------------------------------------------------------- generation

def compose(theme: str = "", attempts: int = 12) -> dict[str, Any]:
    """Compose one prompt, retrying until it is not a near-duplicate."""
    pack = THEMES.get(str(theme or "").strip().lower(), {})
    subjects = SUBJECTS + list(pack.get("extra_subjects") or [])
    settings = SETTINGS + list(pack.get("prefer") or [])

    rng = random.Random(time.time_ns() ^ random.getrandbits(32))
    parts: dict[str, str] = {}
    prompt = ""
    for _ in range(max(1, attempts)):
        parts = {
            "subject": rng.choice(subjects),
            "setting": rng.choice(settings),
            "medium": rng.choice(MEDIUMS),
            "lighting": rng.choice(LIGHTING),
            "palette": rng.choice(PALETTES),
            "composition": rng.choice(COMPOSITIONS),
            "twist": rng.choice(TWISTS),
            "mood": rng.choice(MOODS),
        }
        prompt = (
            f"{parts['medium']} of {parts['subject']} in {parts['setting']}, "
            f"{parts['lighting']}, {parts['palette']} palette, "
            f"{parts['composition']}, {parts['twist']}, "
            f"{parts['mood']} mood, ultra detailed, 8k"
        )
        if not _too_similar(prompt):
            break

    _remember(prompt)
    return {"prompt": prompt, "parts": parts, "mode": "local", "theme": theme or ""}


def remix(prompt: str, theme: str = "") -> dict[str, Any]:
    """Keep the subject of an existing prompt but change its treatment.

    Surprise invents from nothing; remix is for when the user already has a
    direction and wants it pushed somewhere unexpected without losing what they
    wrote. Only the delivery changes: medium, light, palette, twist or mood.
    """
    base = " ".join(str(prompt or "").split())
    if not base:
        return compose(theme)

    pack = THEMES.get(str(theme or "").strip().lower(), {})
    rng = random.Random(time.time_ns() ^ random.getrandbits(32))

    axis = rng.choice(["medium", "lighting", "palette", "twist", "mood", "composition"])
    banks = {
        "medium": MEDIUMS,
        "lighting": LIGHTING,
        "palette": PALETTES,
        "twist": TWISTS,
        "mood": MOODS,
        "composition": COMPOSITIONS,
    }
    choice = rng.choice(banks[axis] + list(pack.get("prefer") or []))

    # Strip a leading old medium so remixed mediums do not stack up.
    trimmed = base
    for medium in sorted(MEDIUMS, key=len, reverse=True):
        if trimmed.lower().startswith(medium.lower()):
            trimmed = trimmed[len(medium):].lstrip(" ,")
            break

    if axis == "medium":
        result = f"{choice} of {trimmed}"
    elif axis == "palette":
        result = f"{trimmed}, {choice} palette"
    elif axis == "mood":
        result = f"{trimmed}, {choice} mood"
    else:
        result = f"{trimmed}, {choice}"

    result = " ".join(result.split())
    _remember(result)
    return {"prompt": result, "parts": {axis: choice}, "mode": "remix",
            "theme": theme or "", "axis": axis}


def themes() -> list[str]:
    return sorted(THEMES)


def space_size() -> int:
    """How many distinct prompts the local generator can produce."""
    return (len(SUBJECTS) * len(SETTINGS) * len(MEDIUMS) * len(LIGHTING)
            * len(PALETTES) * len(COMPOSITIONS) * len(TWISTS) * len(MOODS))


AI_SYSTEM = (
    "You invent prompts for a text-to-image model. Produce ONE surprising, \
"
    "specific, visually rich idea that a person would not have thought of alone. "
    "Make it concrete: a subject, a place, a medium or look, light and colour, and "
    "one odd detail that makes it memorable. Return only the prompt, one paragraph, "
    "no preamble, no quotes, under 90 words."
)


def ai_prompt(chat_model: str, theme: str = "") -> dict[str, Any]:
    """Ask the chat model for one invented prompt."""
    from usr.plugins.agent0studio.helpers import a0_client

    recent = "\n".join(f"- {p}" for p in _RECENT[-6:]) or "- (none yet)"
    ask = f"Theme: {theme or 'anything'}.\nAvoid repeating these recent ideas:\n{recent}\n"
    client = a0_client.A0Client()
    if not chat_model:
        chat_model = client.default_chat_model() if hasattr(client, "default_chat_model") else ""
    if not chat_model:
        raise RuntimeError("No chat model configured for AI surprises.")
    # A0Client.chat() takes the model first, then messages, so both are passed
    # by keyword to avoid the positional clash that broke this path.
    messages = [
        {"role": "system", "content": AI_SYSTEM},
        {"role": "user", "content": ask},
    ]

    # A small max_tokens makes the model hit `finish_reason=length` and return
    # *no text at all* (measured: 400 -> empty, 900 -> complete). Retry with a
    # growing budget and keep the longest completed reply.
    best = ""
    for budget in (600, 1000, 1500):
        result = client.chat(model=chat_model, messages=messages, max_tokens=budget)
        if isinstance(result, dict):
            text = result.get("text") or result.get("content") or ""
            truncated = bool(result.get("truncated"))
        else:
            text = str(result or "")
            truncated = False
        text = " ".join(str(text or "").split())
        if len(text) > len(best):
            best = text
        if best and not truncated:
            break

    prompt = best
    if not prompt:
        raise RuntimeError("The model returned an empty idea.")
    _remember(prompt)
    return {"prompt": prompt, "parts": {"subject": prompt}, "mode": "ai", "theme": theme or ""}
