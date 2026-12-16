"""Agent0 Studio lifecycle hooks (framework runtime)."""

from __future__ import annotations

from pathlib import Path

from helpers.print_style import PrintStyle

PLUGIN_DIR = Path(__file__).resolve().parent
REQUIRED = ["PIL", "numpy", "cv2"]


OPTIONAL = ["rembg", "onnxruntime"]


def _check_dependencies() -> list[str]:
    missing: list[str] = []
    for name in REQUIRED:
        try:
            __import__(name)
        except Exception:
            missing.append(name)
    return missing


def _ensure_optional() -> list[str]:
    """Install the AI segmentation stack when it is missing.

    rembg + onnxruntime power real background removal. They are optional: the
    plugin degrades to the local flood fill when they cannot be installed, so a
    failure here must never block install.
    """
    missing = [name for name in OPTIONAL if not _module_present(name)]
    if not missing:
        return []
    try:
        import subprocess
        import sys

        subprocess.run(
            [sys.executable, "-m", "pip", "install", "--quiet", *missing],
            check=True,
            timeout=900,
        )
    except Exception as exc:  # noqa: BLE001
        PrintStyle().print(f"Agent0 Studio: optional segmentation install failed ({exc})")
        return missing
    return [name for name in missing if not _module_present(name)]


def _module_present(name: str) -> bool:
    try:
        __import__(name)
        return True
    except Exception:
        return False


def _ensure_dirs() -> None:
    for rel in ("data", "data/library", "data/exports", "data/uploads"):
        (PLUGIN_DIR / rel).mkdir(parents=True, exist_ok=True)


def install() -> None:
    """Prepare directories and verify image dependencies. Safe to rerun."""
    _ensure_dirs()
    missing = _check_dependencies()
    if missing:
        raise RuntimeError(
            "Agent0 Studio requires image libraries in the framework runtime: "
            + ", ".join(missing)
        )
    absent = _ensure_optional()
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
