"""Curated fonts for on-canvas text.

Bundled into the plugin's own fonts/ directory so text rendering does not depend
on what the base image happens to ship. Files come from Google Fonts (OFL/Apache
licensed) and are removed with the plugin on uninstall.

Keys are stable identifiers used by the UI; any unknown key falls back to the
default font so a stale UI cannot break text placement.
"""

from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path

FONT_DIR = Path(__file__).resolve().parent.parent / "fonts"


@dataclass(frozen=True)
class FontOption:
    key: str
    label: str
    file: str
    category: str


CATALOG: tuple[FontOption, ...] = (
    # --- clean sans (body / UI style) ---
    FontOption("inter", "Inter", "Inter.ttf", "Sans"),
    FontOption("montserrat", "Montserrat", "Montserrat.ttf", "Sans"),
    FontOption("roboto", "Roboto", "Roboto.ttf", "Sans"),
    FontOption("opensans", "Open Sans", "OpenSans.ttf", "Sans"),
    FontOption("lato", "Lato", "Lato.ttf", "Sans"),
    FontOption("raleway", "Raleway", "Raleway.ttf", "Sans"),
    FontOption("nunito", "Nunito", "Nunito.ttf", "Sans"),
    FontOption("worksans", "Work Sans", "WorkSans.ttf", "Sans"),
    FontOption("dmsans", "DM Sans", "DMSans.ttf", "Sans"),
    # --- display / poster ---
    FontOption("archivoblack", "Archivo Black", "ArchivoBlack.ttf", "Display"),
    FontOption("anton", "Anton", "Anton.ttf", "Display"),
    FontOption("bebasneue", "Bebas Neue", "Bebas_Neue.ttf", "Display"),
    FontOption("oswald", "Oswald", "Oswald.ttf", "Display"),
    FontOption("bungee", "Bungee", "Bungee.ttf", "Display"),
    FontOption("righteous", "Righteous", "Righteous.ttf", "Display"),
    FontOption("alfaslab", "Alfa Slab One", "AlfaSlabOne.ttf", "Display"),
    # --- serif / editorial ---
    FontOption("playfair", "Playfair Display", "PlayfairDisplay.ttf", "Serif"),
    FontOption("merriweather", "Merriweather", "Merriweather.ttf", "Serif"),
    FontOption("lora", "Lora", "Lora.ttf", "Serif"),
    FontOption("ebgaramond", "EB Garamond", "EBGaramond.ttf", "Serif"),
    FontOption("librebaskerville", "Libre Baskerville", "LibreBaskerville.ttf", "Serif"),
    # --- script / handwritten ---
    FontOption("pacifico", "Pacifico", "Pacifico.ttf", "Script"),
    FontOption("dancingscript", "Dancing Script", "DancingScript.ttf", "Script"),
    FontOption("caveat", "Caveat", "Caveat.ttf", "Script"),
    FontOption("greatvibes", "Great Vibes", "GreatVibes.ttf", "Script"),
    FontOption("satisfy", "Satisfy", "Satisfy.ttf", "Script"),
    # --- mono / technical ---
    FontOption("jetbrainsmono", "JetBrains Mono", "JetBrainsMono.ttf", "Mono"),
    FontOption("spacemono", "Space Mono", "SpaceMono.ttf", "Mono"),
    # --- system fallback ---
    FontOption("dejavu", "DejaVu Sans", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "System"),
)

BY_KEY = {option.key: option for option in CATALOG}
DEFAULT_KEY = "inter"


def resolve(key: str | None) -> str:
    """Return an absolute font file path for a key, falling back safely."""
    option = BY_KEY.get((key or "").strip().lower())
    if option is None:
        option = BY_KEY[DEFAULT_KEY]
    candidate = Path(option.file)
    path = candidate if candidate.is_absolute() else FONT_DIR / candidate
    if path.is_file():
        return str(path)
    # last resort: bundled default, then a system font
    fallback = FONT_DIR / BY_KEY[DEFAULT_KEY].file
    if fallback.is_file():
        return str(fallback)
    return "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def catalog() -> list[dict]:
    """Describe available fonts for the UI."""
    items = []
    for option in CATALOG:
        path = Path(option.file)
        full = path if path.is_absolute() else FONT_DIR / path
        bundled = not path.is_absolute()
        items.append({
            "key": option.key,
            "label": option.label,
            "category": option.category,
            "available": full.is_file(),
            "url": f"/api/plugins/agent0studio/fontfile?key={option.key}" if bundled else None,
        })
    return items


def available_count() -> int:
    return sum(1 for item in catalog() if item["available"])
