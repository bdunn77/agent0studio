"""Agent0 Studio lifecycle hooks (framework runtime).

install() prepares directories and makes sure the image libraries the plugin
needs are present in the framework runtime, so a fresh Agent Zero install is
ready to use without any manual step. It is safe to rerun.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from helpers.print_style import PrintStyle

PLUGIN_DIR = Path(__file__).resolve().parent

# pip package name -> import name
REQUIRED = {"Pillow": "PIL", "numpy": "numpy"}
# Optional AI background removal: the plugin degrades to flood fill without it.
OPTIONAL = {"rembg": "rembg", "onnxruntime": "onnxruntime"}


def _module_present(name: str) -> bool:
    try:
        __import__(name)
        return True
    except Exception:
        return False


def _pip_install(packages: list[str]) -> str:
    """Install into the running framework runtime. Returns an error string or ''."""
    if not packages:
        return ""
    try:
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "--quiet", *packages],
            check=True,
            timeout=900,
        )
        return ""
    except Exception as exc:  # noqa: BLE001
        return str(exc)


def _ensure_dirs() -> None:
    for rel in ("data", "data/library", "data/thumbs", "data/exports"):
        (PLUGIN_DIR / rel).mkdir(parents=True, exist_ok=True)


def install() -> None:
    """Prepare directories and install dependencies. Safe to rerun."""
    _ensure_dirs()

    missing = [pkg for pkg, mod in REQUIRED.items() if not _module_present(mod)]
    if missing:
        error = _pip_install(missing)
        still = [pkg for pkg, mod in REQUIRED.items() if not _module_present(mod)]
        if still:
            raise RuntimeError(
                "Agent0 Studio could not install required packages ("
                + ", ".join(still) + ")" + (f": {error}" if error else "")
            )
        PrintStyle().print("Agent0 Studio: installed " + ", ".join(missing))

    optional_missing = [pkg for pkg, mod in OPTIONAL.items() if not _module_present(mod)]
    if optional_missing:
        _pip_install(optional_missing)
    absent = [pkg for pkg, mod in OPTIONAL.items() if not _module_present(mod)]
    if absent:
        PrintStyle().print(
            "Agent0 Studio: AI background removal unavailable (" + ", ".join(absent)
            + "); flood-fill fallback active"
        )
    else:
        PrintStyle().print("Agent0 Studio: AI background removal ready")
    PrintStyle().print("Agent0 Studio installed and ready")


def pre_update() -> None:
    """No owned processes to stop."""
    _ensure_dirs()


def uninstall() -> None:
    """Library data lives under the plugin directory and is removed with it."""
    PrintStyle().print("Agent0 Studio removed")
