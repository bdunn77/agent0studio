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
    # --- system fallback (rendered with the bundled default when no OS font is found) ---
    FontOption("dejavu", "DejaVu Sans", "", "System"),
)

BY_KEY = {option.key: option for option in CATALOG}
DEFAULT_KEY = "inter"


def _system_candidates() -> list[Path]:
    """Common OS sans-serif locations, for the System fallback entry only."""
    return [
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
        Path("/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"),
        Path("/Library/Fonts/Arial Bold.ttf"),
        Path("C:/Windows/Fonts/arialbd.ttf"),
        Path("C:/Windows/Fonts/segoeuib.ttf"),
    ]


def resolve(key: str | None) -> str:
    """Return an absolute font file path for a key, falling back safely."""
    option = BY_KEY.get((key or "").strip().lower()) or BY_KEY[DEFAULT_KEY]
    if option.file:
        candidate = Path(option.file)
        path = candidate if candidate.is_absolute() else FONT_DIR / candidate
        if path.is_file():
            return str(path)
    if option.key == "dejavu":
        for candidate in _system_candidates():
            if candidate.is_file():
                return str(candidate)
    # last resort: the bundled default font (always shipped with the plugin)
    fallback = FONT_DIR / BY_KEY[DEFAULT_KEY].file
    if fallback.is_file():
        return str(fallback)
    for candidate in _system_candidates():
        if candidate.is_file():
            return str(candidate)
    raise FileNotFoundError("No usable font file found")


def catalog() -> list[dict]:
    """Describe available fonts for the UI."""
    items = []
    for option in CATALOG:
        path = Path(option.file) if option.file else Path()
        full = path if (option.file and path.is_absolute()) else (FONT_DIR / path if option.file else Path())
        bundled = bool(option.file) and not path.is_absolute()
        try:
            available = Path(resolve(option.key)).is_file()
        except Exception:  # noqa: BLE001
            available = full.is_file()
        items.append({
            "key": option.key,
            "label": option.label,
            "category": option.category,
            "available": available,
            "url": f"/api/plugins/agent0studio/fontfile?key={option.key}" if bundled else None,
        })
    return items
