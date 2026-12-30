"""Shared configuration, library storage and client factory."""

from __future__ import annotations

import io
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from usr.plugins.agent0studio.helpers import image_engine as ie
from usr.plugins.agent0studio.helpers.a0_client import A0Client

PLUGIN_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = PLUGIN_DIR / "data"
LIB_DIR = DATA_DIR / "library"
THUMB_DIR = DATA_DIR / "thumbs"
INDEX_PATH = LIB_DIR / "index.json"
PROJECTS_PATH = DATA_DIR / "projects.json"
MODEL_STATUS_PATH = DATA_DIR / "model_status.json"
# How long a "pricing unavailable" mark stays active before the model is
# offered again (Venice pricing availability comes and goes).
MODEL_UNAVAILABLE_TTL = 12 * 3600

DEFAULTS: dict[str, Any] = {
    "api_base": "https://llm.agent-zero.ai/v1",
    "default_model": "z-image-turbo",
    "chat_model": "gemini-3-5-flash-lite",
    "request_timeout": 300,
    "library_limit": 500,
    "max_style_references": 4,
    # How often the studio re-fetches the model catalogue so newly released
    # models show up without a restart (seconds).
    "catalog_refresh_seconds": 600,
}

EXT_BY_MIME = {"image/png": "png", "image/webp": "webp", "image/jpeg": "jpg", "image/gif": "gif"}

# One writer at a time: concurrent generations used to interleave index writes
# and leave a truncated file, which cost the library its index entirely.
#
# It is an RLock and it now guards the whole read-modify-write cycle, not just
# the write. Two generations finishing at the same instant both loaded the
# index, each saved its own copy last, and the loser's record vanished; the
# orphan file was then re-adopted by _reconcile as kind="recovered" with no
# prompt or model. That race cost 7 of 8 records in one concurrent batch.
_INDEX_LOCK = threading.RLock()
# Parsed-index cache. Rebuilding it costs ~360 ms because _reconcile stats every
# file in the library, and list_assets used to pay that twice per request.
_INDEX_CACHE: dict[str, Any] = {"key": None, "index": None}
# Thumbnails are tiny but were re-read from disk for every page render
# (~137 ms for 40). Cache by id with a bounded size.
_THUMB_CACHE: dict[str, str] = {}
_THUMB_CACHE_MAX = 512

# Small registry files re-read on every library list; cached against their
# (mtime, size) signature like the index and cleared on every save.
_REGISTRY_CACHE: dict[str, Any] = {}


_DIRS_READY = False


def ensure_dirs() -> None:
    """Create the data directories once per process.

    Called from nearly every helper, so it was re-running 4 mkdir syscalls per
    call (measured: 8 calls / 32 syscalls / 41 ms of a 53 ms library list).
    Nothing in the plugin removes these directories, so creating them once per
    process is safe; a restart re-checks.
    """
    global _DIRS_READY
    if _DIRS_READY:
        return
    for path in (DATA_DIR, LIB_DIR, THUMB_DIR, DATA_DIR / "exports"):
        path.mkdir(parents=True, exist_ok=True)
    _DIRS_READY = True


def config() -> dict[str, Any]:
    merged = dict(DEFAULTS)
    try:
        from helpers.plugins import get_plugin_config

        stored = get_plugin_config("agent0studio") or {}
        if isinstance(stored, dict):
            merged.update({k: v for k, v in stored.items() if v not in (None, "")})
    except Exception:
        pass
    return merged


def _resolve_api_key() -> str:
    """Find the Agent Zero API key the way the framework itself stores it.

    The key lives under the ``a0_venice`` provider, so the framework reads
    ``API_KEY_A0_VENICE`` from usr/.env (see helpers.dotenv / models.get_api_key).
    The environment is checked first, then the framework resolver, so the plugin
    keeps working when a key is rotated or only present in .env.
    """
    for name in ("API_KEY_A0_VENICE", "A0_VENICE_API_KEY", "A0_API_KEY"):
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    try:
        from helpers import dotenv

        value = (dotenv.get_dotenv_value("API_KEY_A0_VENICE") or "").strip()
        if value:
            return value
    except Exception:  # noqa: BLE001
        pass
    try:
        import models

        value = (models.get_api_key("a0_venice") or "").strip()
        if value and value != "None":
            return value
    except Exception:  # noqa: BLE001
        pass
    return ""


_CLIENT_CACHE: dict[tuple, A0Client] = {}


def client() -> A0Client:
    """Shared client, so the catalogue cache inside it survives between calls.

    Building a fresh A0Client per call meant every model_catalog() re-fetched
    the image and upscale catalogues from the gateway: two HTTP GETs per
    models, prompt and contact-sheet call, and the 600 s cache never hit.
    """
    cfg = config()
    api_base = str(cfg.get("api_base") or "").strip()
    api_key = _resolve_api_key()
    timeout = int(cfg.get("request_timeout") or 300)
    key = (api_base, api_key, timeout)
    cached = _CLIENT_CACHE.get(key)
    if cached is None:
        _CLIENT_CACHE.clear()
        cached = A0Client(api_base=api_base, api_key=api_key, timeout=timeout)
        _CLIENT_CACHE[key] = cached
    return cached


# ------------------------------------------------------------------- library IO
def _parse_index(raw: str) -> dict:
    """Parse the index, repairing truncation instead of losing every record.

    A truncated write left valid JSON followed by extra data. The old loader
    returned {} on any exception, so 71 images vanished from the UI and the next
    save would have overwritten the index and orphaned every file on disk.
    """
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        pass

    depth = 0
    in_string = False
    escaped = False
    last_good = None
    for position, char in enumerate(raw):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 1:
                last_good = position
    if last_good is None:
        return {}
    try:
        repaired = json.loads(raw[: last_good + 1] + "\n}")
        return repaired if isinstance(repaired, dict) else {}
    except Exception:
        return {}


def _exif_meta(source) -> dict:
    """Recover prompt/model/seed from an image's embedded EXIF, when present.

    `source` may be a Path or the raw image bytes. A record lost from the index
    can still be identified, and a fresh generation can recover the seed the
    gateway actually used even when the caller sent none: the gateway stamps a
    Venice.ai UserComment holding
    `{"generationParams":{modelName,prompt,seed,steps}}` into every image it
    returns. Reading it turns a useless "recovered" entry back into the real
    generation record.
    """
    try:
        # The Exif object is lazy: its IFD is read from the file on access, so
        # it must be resolved INSIDE the open() block. Reading it afterwards
        # raised and silently returned no metadata at all.
        comment = None
        if isinstance(source, (bytes, bytearray, memoryview)):
            opener = ie.Image.open(io.BytesIO(bytes(source)))
        else:
            opener = ie.Image.open(source)
        with opener as opened:
            exif = opened.getexif()
            if not exif:
                return {}
            try:
                comment = exif.get_ifd(0x8769).get(37510)
            except Exception:
                comment = None
            if not comment:
                comment = exif.get(37510)
            if not comment and opened.info.get("exif"):
                try:
                    comment = opened.info["exif"].get(37510)
                except Exception:
                    comment = None
        if not comment:
            return {}
        if isinstance(comment, bytes):
            text = comment.decode("utf-8", "ignore")
        else:
            text = str(comment)
        # EXIF UserComment carries an 8-byte charset header: "ASCII" or
        # "UNICODE"/"JIS", padded with NUL bytes. Stripping only the word
        # left the NUL padding in place and json.loads raised at character 0,
        # which is why EXIF recovery returned nothing at first.
        for marker in ("ASCII", "UNICODE", "JIS"):
            if text.startswith(marker):
                text = text[len(marker):]
                break
        text = text.replace(chr(0), "").strip()
        if not text.startswith("{"):
            start = text.find("{")
            if start == -1:
                return {}
            text = text[start:]
        data = json.loads(text)
        params = (data or {}).get("generationParams") or {}
        meta: dict[str, Any] = {}
        prompt = " ".join(str(params.get("prompt") or "").split())
        if prompt:
            meta["prompt"] = prompt
        name = str(params.get("modelName") or "").strip()
        if name:
            meta["model_name"] = name
            meta["model"] = _model_id_from_name(name)
        seed = params.get("seed")
        if seed not in (None, ""):
            try:
                meta["seed"] = int(seed)
            except (TypeError, ValueError):
                pass
        steps = params.get("steps")
        if steps not in (None, ""):
            try:
                meta["steps"] = int(steps)
            except (TypeError, ValueError):
                pass
        if meta.get("prompt"):
            meta["kind"] = "generation"
            meta["op"] = "generate"
            meta["recovered_from_exif"] = True
        return meta
    except Exception:
        return {}


_MODEL_NAME_CACHE: dict[str, str] = {}


def _model_id_from_name(name: str) -> str:
    """Map a display name ("Z-Image Turbo") back to its catalogue id."""
    label = str(name or "").strip()
    if not label:
        return ""
    if label in _MODEL_NAME_CACHE:
        return _MODEL_NAME_CACHE[label]
    resolved = ""
    try:
        catalog = client().model_catalog().get("image", [])
        lookup = {str(m.get("name") or "").lower(): str(m.get("id") or "") for m in catalog}
        lookup.update({str(m.get("id") or "").lower(): str(m.get("id") or "") for m in catalog})
        resolved = lookup.get(label.lower(), "")
    except Exception:
        resolved = ""
    if not resolved:
        guess = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
        resolved = guess
    _MODEL_NAME_CACHE[label] = resolved
    return resolved


def _scan_library_files() -> dict:
    """Rebuild records from the image files that still exist on disk."""
    rebuilt = {}
    try:
        with os.scandir(LIB_DIR) as it:
            entries = [Path(e.path) for e in it
                       if e.is_file() and e.name != INDEX_PATH.name]
    except Exception:
        return rebuilt
    mimes = {".png": "image/png", ".webp": "image/webp",
             ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
    for path in entries:
        mime = mimes.get(path.suffix.lower())
        if not mime:
            continue
        asset_id = path.stem
        if len(asset_id) < 8:
            continue
        record = {
            "id": asset_id,
            "file": path.name,
            "mime": mime,
            "bytes": path.stat().st_size,
            "created": path.stat().st_mtime,
            "kind": "recovered",
        }
        try:
            with ie.Image.open(path) as opened:
                record["width"], record["height"] = opened.size
        except Exception:
            pass
        # Recover prompt/model/seed from embedded EXIF so an orphaned file is
        # not reduced to an anonymous "recovered" tile.
        record.update(_exif_meta(path))
        rebuilt[asset_id] = record
    return rebuilt



_IMAGE_SUFFIXES = (".png", ".webp", ".jpg", ".jpeg", ".gif")


def _lib_files() -> tuple[dict[str, str], set[str]] | None:
    """One directory pass: {stem: filename} for images and every filename seen.

    os.scandir reads the directory entry type from d_type, so no per-file stat
    is needed to tell files from directories. The old code called Path.is_file()
    once per entry and then again per index record - 1200 stats on a 600-file
    library, measured at ~0.95 s on the container filesystem.

    Returns None when the directory cannot be listed, so callers can tell a
    real filesystem failure (keep the index intact) from an empty library.
    """
    by_stem: dict[str, str] = {}
    names: set[str] = set()
    try:
        with os.scandir(LIB_DIR) as it:
            for entry in it:
                if not entry.is_file() or entry.name == INDEX_PATH.name:
                    continue
                names.add(entry.name)
                if entry.name.lower().endswith(_IMAGE_SUFFIXES):
                    by_stem[entry.name.rsplit(".", 1)[0]] = entry.name
    except Exception:  # noqa: BLE001
        return None
    return by_stem, names


def _reconcile(index: dict) -> dict:
    """Match the index to the files that actually exist on disk.

    Records whose file is gone are dropped, and image files missing from the
    index are adopted. Without this a stale record makes get_asset fail and the
    canvas silently refuses to open an image.
    """
    scanned = _lib_files()
    if scanned is None:
        # The directory could not be listed; do not drop live records over it.
        return index
    by_stem, names = scanned

    changed = False

    for asset_id in list(index):
        record = index[asset_id]
        name = record.get("file") or ""
        if not name or name not in names:
            index.pop(asset_id, None)
            changed = True

    on_disk = {stem: LIB_DIR / fname for stem, fname in by_stem.items()}

    mimes = {".png": "image/png", ".webp": "image/webp",
             ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif"}
    for asset_id, path in on_disk.items():
        if asset_id in index:
            continue
        record = {
            "id": asset_id,
            "file": path.name,
            "mime": mimes.get(path.suffix.lower(), "image/png"),
            "bytes": path.stat().st_size,
            "created": path.stat().st_mtime,
            "kind": "recovered",
        }
        try:
            with ie.Image.open(path) as image:
                record["width"], record["height"] = image.size
        except Exception:
            pass
        record.update(_exif_meta(path))
        index[asset_id] = record
        changed = True

    if changed:
        try:
            save_index(index)
        except Exception:
            pass
    return index


def _index_key():
    """Signature that changes whenever the index file changes."""
    try:
        stat = INDEX_PATH.stat()
        return (stat.st_mtime_ns, stat.st_size)
    except Exception:  # noqa: BLE001
        return None


def load_index(repair: bool = True) -> dict[str, dict]:
    """Load the index, repairing it when possible instead of returning {}.

    Results are cached against the index file's mtime and size: the reconcile
    pass stats every library file, so re-parsing on each call made listing and
    editing several times slower than necessary.
    """
    ensure_dirs()
    with _INDEX_LOCK:
        key = _index_key()
        if key is not None and _INDEX_CACHE.get("key") == key and _INDEX_CACHE.get("index") is not None:
            return _INDEX_CACHE["index"]
        if not INDEX_PATH.exists():
            index = _scan_library_files()
            if index:
                save_index(index)
            else:
                _INDEX_CACHE["key"] = _index_key()
                _INDEX_CACHE["index"] = index
            return index

        raw = INDEX_PATH.read_text("utf-8", errors="ignore")
        index = _parse_index(raw)
        if index:
            index = _reconcile(index)
            _INDEX_CACHE["key"] = _index_key()
            _INDEX_CACHE["index"] = index
            return index

        recovered = _scan_library_files()
        if recovered and repair:
            save_index(recovered)
        _INDEX_CACHE["key"] = _index_key()
        _INDEX_CACHE["index"] = recovered
        return recovered


def save_index(index: dict[str, dict]) -> None:
    """Write the index atomically, one writer at a time.

    A plain write_text + replace is not enough: concurrent generations can
    interleave and leave a truncated file, which previously cost the whole
    library its index. The lock serialises writers, a per-process temp name
    avoids collisions, and fsync flushes before the rename.
    """
    ensure_dirs()
    payload = json.dumps(index, indent=1)
    with _INDEX_LOCK:
        tmp = INDEX_PATH.with_suffix(f".tmp{os.getpid()}")
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if INDEX_PATH.exists():
            try:
                backup = INDEX_PATH.with_suffix(".json.bak")
                tmp_bak = backup.with_suffix(f".bak.tmp{os.getpid()}")
                try:
                    # Hard link the current index as the backup: O(1) instead of
                    # copying the whole (often >500 KB) file on every save. The
                    # new index lands on a fresh inode via tmp.replace below, so
                    # the backup keeps the old contents. Falls back to a copy
                    # where links are unsupported.
                    tmp_bak.unlink(missing_ok=True)
                    os.link(INDEX_PATH, tmp_bak)
                except Exception:  # noqa: BLE001
                    tmp_bak.write_bytes(INDEX_PATH.read_bytes())
                tmp_bak.replace(backup)
            except Exception:  # noqa: BLE001
                pass  # a failed backup must never block the real save
        tmp.replace(INDEX_PATH)
        # Point the cache at what was just written. Clearing it made the next
        # reader re-parse the file from disk, which is where a concurrent
        # generation picked up the pre-write copy and clobbered this record.
        _INDEX_CACHE["key"] = _index_key()
        _INDEX_CACHE["index"] = index


def _write_thumb(asset_id: str, image: Any) -> None:
    try:
        thumb = ie.to_rgba(image)
        thumb.thumbnail((240, 240), ie.Image.LANCZOS)
        b64, _ = ie.encode(thumb, "jpeg", 80)
        target = THUMB_DIR / f"{asset_id}.b64"
        tmp = THUMB_DIR / f"{asset_id}.b64.tmp{os.getpid()}"
        tmp.write_text(b64, "utf-8")
        tmp.replace(target)
        _THUMB_CACHE.pop(asset_id, None)
    except Exception:
        pass


def add_asset(blob: bytes, mime: str = "image/png", meta: dict | None = None,
              image=None) -> dict:
    """Store an asset. Pass `image` (PIL) to avoid a second expensive decode."""
    ensure_dirs()
    asset_id = uuid.uuid4().hex[:16]
    ext = EXT_BY_MIME.get(mime, "png")
    path = LIB_DIR / f"{asset_id}.{ext}"
    path.write_bytes(blob)

    record: dict[str, Any] = {
        "id": asset_id,
        "file": path.name,
        "mime": mime,
        "bytes": len(blob),
        "created": time.time(),
    }
    record.update(meta or {})

    # The gateway stamps the seed it actually used into the image EXIF. When
    # the user left the seed field blank, the request carried None, so read it
    # back from the bytes - otherwise the image can never be reproduced.
    if record.get("seed") in (None, ""):
        try:
            exif_meta = _exif_meta(blob)
            if exif_meta.get("seed") is not None:
                record["seed"] = exif_meta["seed"]
            if not record.get("steps") and exif_meta.get("steps"):
                record["steps"] = exif_meta["steps"]
        except Exception:
            pass

    try:
        decoded = image if image is not None else ie.decode(blob)
        record["width"], record["height"] = decoded.size
        _write_thumb(asset_id, decoded)
    except Exception:
        pass

    # Hold the lock for the WHOLE read-modify-write. Without this two parallel
    # generations each saved a copy missing the other's record.
    with _INDEX_LOCK:
        # A private copy: readers holding the cached dict keep a consistent
        # snapshot, so adding a record can never raise "dictionary changed size
        # during iteration" inside a concurrent list_assets call. save_index
        # then publishes this copy as the new cache entry.
        index = dict(load_index())
        index[asset_id] = record
        limit = int(config().get("library_limit") or 500)
        live = [r for r in index.values() if not r.get("trashed")]
        if len(live) > limit:
            # Oldest live assets first, but a reference image with live children
            # is skipped: delete_asset would raise and the whole generation
            # would fail after the image was already paid for. Trashed records
            # no longer count against the cap, so restoring an image cannot
            # push the library over and evict a fresh one.
            oldest = sorted(live, key=lambda r: r.get("created", 0))
            counts = children_counts(index)
            for old in oldest:
                if len(live) <= limit:
                    break
                old_id = str(old["id"])
                if counts.get(old_id, 0) > 0:
                    continue
                delete_asset(old_id, index=index, persist=False)
                live.remove(old)
                for cid in _cited_ids(old):
                    if cid in counts:
                        counts[cid] -= 1
        save_index(index)
    return record


_IMPORT_FORMATS = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp", "GIF": "image/gif"}


def import_asset(value, label: str = "", source: str = "paste") -> dict:
    """Store a user-supplied image (clipboard paste) in the library.

    Accepts a data URL, raw base64 or a media URL (see resolve_image). The
    stored mime follows the real decoded bytes, not the data-URL prefix, and
    formats the library cannot file as-is are re-encoded to PNG.
    """
    blob = resolve_image(value)
    if not blob:
        raise ie.ImageError("No image supplied.")
    image = ie.decode(blob)
    fmt = str(getattr(image, "format", "") or "").upper()
    mime = _IMPORT_FORMATS.get(fmt)
    if not mime:
        blob, mime = ie.encode_bytes(image, "png")
    meta: dict[str, Any] = {"kind": "import", "op": "import", "source": source or "paste"}
    name = " ".join(str(label or "").split())
    if not name:
        name = ("pasted image " if source == "paste" else "imported image ") + time.strftime("%d %b %H:%M")
    meta["label"] = name[:120]
    record = add_asset(blob, mime, meta, image=image)
    record["url"] = f"/api/plugins/agent0studio/media?id={record['id']}"
    record["thumb_url"] = thumb_url(record["id"])
    return record


def thumb_url(asset_id: str) -> str:
    """Cacheable URL for an asset's thumbnail (served by the media endpoint)."""
    return f"/api/plugins/agent0studio/media?id={asset_id}&kind=thumb"


def thumb_b64(asset_id: str) -> str:
    """Base64 JPEG thumbnail for one asset, memoised."""
    cached = _THUMB_CACHE.get(asset_id)
    if cached is not None:
        return cached
    try:
        value = (THUMB_DIR / f"{asset_id}.b64").read_text("utf-8")
    except Exception:  # noqa: BLE001
        return ""
    if len(_THUMB_CACHE) >= _THUMB_CACHE_MAX and asset_id not in _THUMB_CACHE:
        # Drop the oldest entry only: clearing the whole cache made every
        # visible thumbnail re-read its sidecar after one new insert.
        _THUMB_CACHE.pop(next(iter(_THUMB_CACHE)), None)
    _THUMB_CACHE[asset_id] = value
    return value

def get_asset(asset_id: str) -> tuple[dict, bytes]:
    index = load_index()
    record = index.get(asset_id)
    if not record:
        raise ie.ImageError("Image not found in the library.")
    path = LIB_DIR / record["file"]
    if not path.exists():
        raise ie.ImageError("Image file is missing on disk.")
    return record, path.read_bytes()


def _is_live_parent(asset_id: str, idx: dict) -> bool:
    """True when a non-trashed asset still cites this one as parent or reference.

    A child cannot exist without its reference image: if the parent disappeared
    the child would lose the image it was generated from. So a parent with live
    children is protected - the children go first, then the parent.
    """
    for other_id, other in idx.items():
        if other_id == asset_id or other.get("trashed"):
            continue
        if str(other.get("parent") or "") == asset_id:
            return True
        for rid in (other.get("ref_parents") or []):
            if str(rid) == asset_id:
                return True
    return False


def trash_count(index: dict | None = None) -> int:
    """How many assets are in the trash, without building the trash entries."""
    idx = index if index is not None else load_index()
    return sum(1 for r in idx.values() if r.get("trashed"))


def _cited_ids(record: dict) -> set[str]:
    """Parents / references one record cites (its dependency edges)."""
    cited = set()
    pid = str(record.get("parent") or "")
    if pid:
        cited.add(pid)
    for rid in record.get("ref_parents") or []:
        if rid:
            cited.add(str(rid))
    return cited


def batch_assets(ids: list[str], verb: str, value: bool = True,
                 project: str = "") -> tuple[int, list[str]]:
    """Apply one verb to many assets with a SINGLE index write.

    The old handler called delete_asset / update_asset once per id, and each of
    those loaded the index and rewrote the whole (600+ KB) file - measured at
    ~40 ms per image, so trashing 50 selected images cost ~2 s of pure disk IO,
    plus an O(n) parent scan per id. Here the dependency counts are computed
    once and updated as images go, and the index is saved once at the end.

    Trash order: an asset is only trashed once nothing live cites it, retrying
    until no further progress is possible (children first, then parents).
    Returns (done, blocked).
    """
    ids = [str(x) for x in (ids or []) if str(x).strip()]
    with _INDEX_LOCK:
        index = load_index()
        done = 0
        blocked: list[str] = []
        if verb == "trash":
            counts = children_counts(index)
            rest = list(ids)
            for _pass in range(len(rest) + 1):
                if not rest:
                    break
                progressed = False
                leftover: list[str] = []
                for asset_id in rest:
                    record = index.get(asset_id)
                    if not record:
                        continue  # unknown id: dropped, as the old loop did
                    if record.get("trashed"):
                        done += 1
                        continue
                    if counts.get(asset_id, 0) > 0:
                        leftover.append(asset_id)
                        continue
                    record["trashed"] = True
                    record["trashed_at"] = time.time()
                    done += 1
                    progressed = True
                    for cid in _cited_ids(record):
                        if cid in counts:
                            counts[cid] -= 1
                rest = leftover
                if not progressed:
                    break
            blocked = rest
        elif verb == "restore":
            for asset_id in ids:
                record = index.get(asset_id)
                if not record:
                    continue
                record.pop("trashed", None)
                record.pop("trashed_at", None)
                done += 1
        elif verb == "purge":
            # Permanent delete of selected trash items. A record that a live
            # image still cites as parent/reference is blocked, never orphaned.
            counts = children_counts(index)
            for asset_id in ids:
                record = index.get(asset_id)
                if not record:
                    continue
                if counts.get(asset_id, 0) > 0:
                    blocked.append(asset_id)
                    continue
                _purge(asset_id, index, False)
                done += 1
        elif verb == "favorite":
            for asset_id in ids:
                record = index.get(asset_id)
                if not record:
                    continue
                record["favorite"] = bool(value)
                done += 1
        elif verb == "project":
            for asset_id in ids:
                record = index.get(asset_id)
                if not record:
                    continue
                record["project"] = str(project or "")
                done += 1
        if done:
            save_index(index)
        return done, blocked


def delete_block_reason(asset_id: str, index: dict | None = None) -> str:
    """Empty string when the asset may be deleted, else the reason it may not."""
    idx = index if index is not None else load_index()
    record = idx.get(str(asset_id))
    if not record or record.get("trashed"):
        return ""
    if _is_live_parent(str(asset_id), idx):
        return ("This image is the reference for other images. Delete its children "
                "first - a child cannot outlive its reference image.")
    return ""


def delete_asset(asset_id: str, index: dict | None = None, persist: bool = True) -> bool:
    """Move an asset to the trash (soft delete).

    Deleting used to unlink the file immediately, which is unforgiving in a
    library of 88 images. The file now stays until it is purged, so restore is
    instant and safe.

    A reference image that still has live children is refused: the children must
    be deleted first so every child keeps access to the image it came from.
    """
    with _INDEX_LOCK:
        idx = index if index is not None else load_index()
        record = idx.get(asset_id)
        if not record:
            return False
        if persist and _is_live_parent(str(asset_id), idx):
            raise ie.ImageError(
                "This image still has child generations. Delete those children first - "
                "a child cannot outlive its reference image."
            )
        record["trashed"] = True
        record["trashed_at"] = time.time()
        if persist:
            save_index(idx)
        return True


def restore_asset(asset_id: str) -> bool:
    with _INDEX_LOCK:
        index = load_index()
        record = index.get(str(asset_id))
        if not record:
            return False
        record.pop("trashed", None)
        record.pop("trashed_at", None)
        save_index(index)
        return True


def purge_asset(asset_id: str) -> bool:
    """Permanently remove one asset and its files."""
    with _INDEX_LOCK:
        index = dict(load_index())
        if _is_live_parent(str(asset_id), index):
            raise ie.ImageError(
                "This image still has child generations. Delete those children first - "
                "a child cannot outlive its reference image."
            )
        return _purge(asset_id, index, True)


def empty_trash() -> int:
    with _INDEX_LOCK:
        index = dict(load_index())
        ids = [a for a, r in index.items() if r.get("trashed")]
        # Trashing a parent is already refused while children live, but a purge
        # must not be able to orphan one either. One count pass instead of a
        # full index scan per trashed id (the trash can hold hundreds).
        counts = children_counts(index)
        ids = [a for a in ids if counts.get(str(a), 0) == 0]
        for asset_id in ids:
            _purge(asset_id, index, False)
        if ids:
            save_index(index)
        return len(ids)


def _purge(asset_id: str, idx: dict, persist: bool) -> bool:
    record = idx.pop(asset_id, None)
    if not record:
        return False
    try:
        (LIB_DIR / record["file"]).unlink(missing_ok=True)
    except Exception:
        pass
    try:
        (THUMB_DIR / f"{asset_id}.b64").unlink(missing_ok=True)
    except Exception:
        pass
    _THUMB_CACHE.pop(asset_id, None)
    if persist:
        save_index(idx)
    return True


def _model_catalog_map() -> dict[str, dict]:
    """Map catalogue model id -> its trimmed catalogue entry, best effort."""
    out: dict[str, dict] = {}
    try:
        for kind in ("image", "upscale"):
            for model in client().model_catalog().get(kind, []):
                mid = str(model.get("id") or "")
                if mid:
                    out[mid] = model
    except Exception:  # noqa: BLE001
        pass
    return out


def _model_cost_usd(record: dict, catalog: dict[str, dict]) -> float | None:
    """USD cost of one generation, resolved from the model's own pricing.

    Mirrors the store's assetCostUsd: the asset's saved settings pick the
    resolution/quality tier, falling back to the catalogue defaults, then the
    flat generation price. Returns None when the model or price is unknown.
    """
    model = catalog.get(str(record.get("model") or ""))
    if not model:
        return None
    pricing = model.get("pricing") or {}
    constraints = model.get("constraints") or {}
    settings = record.get("settings") or {}

    def _usd(value):
        if isinstance(value, dict) and isinstance(value.get("usd"), (int, float)):
            return float(value["usd"])
        return None

    tiers = constraints.get("resolutions") or []
    resolution = settings.get("resolution") if settings.get("resolution") in tiers else (
        constraints.get("defaultResolution") or (tiers[0] if tiers else None)
    )
    qualities = constraints.get("qualities") or []
    quality = settings.get("quality") if settings.get("quality") in qualities else (
        constraints.get("defaultQuality") or (qualities[0] if qualities else None)
    )

    by_quality = pricing.get("quality")
    if isinstance(by_quality, dict) and resolution in by_quality:
        levels = by_quality.get(resolution) or {}
        level = quality if quality in levels else (next(iter(levels), None))
        usd = _usd((levels.get(level) or {}) if level else None)
        if usd is not None:
            return usd

    by_res = pricing.get("resolutions")
    if isinstance(by_res, dict) and by_res:
        if resolution in by_res:
            usd = _usd(by_res.get(resolution))
            if usd is not None:
                return usd
        usd = _usd(next(iter(by_res.values())))
        if usd is not None:
            return usd

    return _usd(pricing.get("generation"))


def _model_display(model, names: dict[str, str]) -> str:
    """Readable model name for a sheet tile caption."""
    mid = str(model or "").strip()
    if not mid:
        return "model unknown"
    return names.get(mid) or mid


def _tile_model_line(record: dict, catalog: dict[str, dict]) -> str:
    """Model name plus the price paid for that image, e.g. 'Krea v2 Medium - $0.04'."""
    name = _model_display(record.get("model"), {k: (v.get("name") or k) for k, v in catalog.items()})
    usd = _model_cost_usd(record, catalog)
    if usd is None:
        return name
    return f"{name} - ${usd:.2f}"


def contact_sheet(asset_ids: list[str], columns: int = 3, cell: int = 420) -> dict:
    """Compose selected assets into one labelled PNG grid.

    Comparing a multi-model run by downloading six files is tedious; one sheet
    showing every result with its model name is what the comparison actually
    needs.
    """
    ids = [str(a) for a in (asset_ids or []) if str(a).strip()]
    if not ids:
        raise ie.ImageError("Select at least one image.")
    ids = ids[:24]
    columns = max(1, min(6, int(columns or 3)))

    catalog = _model_catalog_map()
    tiles = []
    for asset_id in ids:
        try:
            record, blob = get_asset(asset_id)
        except Exception:  # noqa: BLE001
            continue
        image = ie.decode(blob).convert("RGB")
        width, height = image.size
        scale = min(float(cell) / max(1, width), float(cell) / max(1, height))
        resized = image.resize(
            (max(1, int(width * scale)), max(1, int(height * scale))), ie.Image.LANCZOS
        )
        tiles.append((resized, asset_label(record), _tile_model_line(record, catalog),
                      _model_display(record.get("model"),
                                     {k: (v.get("name") or k) for k, v in catalog.items()})))

    if not tiles:
        raise ie.ImageError("None of the selected images could be read.")

    caption_h = 56
    pad = 14
    rows = (len(tiles) + columns - 1) // columns
    sheet_w = pad + columns * (cell + pad)
    sheet_h = pad + rows * (cell + caption_h + pad)

    # image_engine imports PIL lazily inside its functions, so the classes are
    # not reachable as attributes of the module.
    from PIL import Image as PILImage, ImageDraw as PILImageDraw, ImageFont as PILImageFont

    sheet = PILImage.new("RGB", (sheet_w, sheet_h), (18, 18, 22))
    draw = PILImageDraw.Draw(sheet)
    try:
        from usr.plugins.agent0studio.helpers import fonts as font_registry

        font = PILImageFont.truetype(font_registry.resolve("inter"), 15)
        mfont = PILImageFont.truetype(font_registry.resolve("inter"), 13)
    except Exception:  # noqa: BLE001
        font = PILImageFont.load_default()
        mfont = font

    for index, (tile, caption, model_name, _plain) in enumerate(tiles):
        column = index % columns
        row = index // columns
        x = pad + column * (cell + pad)
        y = pad + row * (cell + caption_h + pad)
        # Centre the tile inside its cell so mixed aspect ratios look tidy.
        ox = x + (cell - tile.width) // 2
        oy = y + (cell - tile.height) // 2
        sheet.paste(tile, (ox, oy))
        text = caption if len(caption) <= 46 else caption[:43].rstrip() + "..."
        draw.text((x + 2, y + cell + 6), text, font=font, fill=(215, 215, 225))
        # The model is what the sheet is for: name it on every tile so a
        # multi-model comparison is readable without opening the library.
        if model_name:
            mtext = model_name if len(model_name) <= 52 else model_name[:49].rstrip() + "..."
            try:
                mfont = PILImageFont.truetype(font_registry.resolve("inter"), 13)
            except Exception:  # noqa: BLE001
                mfont = font
            draw.text((x + 2, y + cell + 30), mtext, font=mfont, fill=(255, 214, 102))

    data, mime = ie.encode_bytes(sheet, "png")
    record = add_asset(
        data, mime,
        {"kind": "contact_sheet", "op": "contact_sheet",
         "prompt": f"contact sheet of {len(tiles)} image(s)",
         "count": len(tiles),
         "models": [plain for _, _, _, plain in tiles if plain]},
        image=sheet,
    )
    record["url"] = f"/api/plugins/agent0studio/media?id={record['id']}"
    return record


EXPORT_PRESETS = {
    "web": {"format": "jpeg", "quality": 82, "max_edge": 2048},
    "instagram": {"format": "jpeg", "quality": 92, "max_edge": 1080, "square": True},
    "print": {"format": "png", "quality": 100, "max_edge": 4096},
    "transparent": {"format": "png", "quality": 100, "max_edge": 4096, "alpha": True},
    "original": {"format": "png", "quality": 100, "max_edge": 0},
}


def export_asset(asset_id: str, preset: str = "web") -> tuple[bytes, str, str]:
    """Encode one asset for a named preset: (bytes, mime, filename)."""
    record, blob = get_asset(str(asset_id))
    spec = EXPORT_PRESETS.get(str(preset), EXPORT_PRESETS["web"])

    image = ie.decode(blob)
    fmt = spec["format"]
    max_edge = int(spec.get("max_edge") or 0)
    if max_edge:
        image = ie.fit_within(image, max_edge, max_edge)
    if spec.get("square"):
        image = ie.center_square(image)
    if fmt in ("jpeg", "jpg") and image.mode not in ("RGB", "L"):
        # JPEG cannot store alpha: flatten onto white rather than failing.
        background = ie.Image.new("RGB", image.size, (255, 255, 255))
        rgba = image.convert("RGBA")
        background.paste(rgba, mask=rgba.split()[-1])
        image = background

    # Provenance travels with the file: a downloaded image keeps the prompt,
    # model and settings that made it, so it can be reproduced later.
    metadata = {
        "prompt": (record.get("prompt") or "")[:900],
        "model": str(record.get("model") or ""),
        "seed": str(record.get("seed") if record.get("seed") is not None else ""),
        "op": str(record.get("op") or record.get("kind") or ""),
        "asset": str(record.get("id") or ""),
        "software": "A0 Studio",
    }
    try:
        from PIL import PngImagePlugin

        if fmt in ("png", "webp"):
            info = PngImagePlugin.PngInfo()
            for key, value in metadata.items():
                if value:
                    info.add_text(key, value)
            buffer = io.BytesIO()
            image.save(buffer, "PNG" if fmt == "png" else "WEBP", pnginfo=info)
            data = buffer.getvalue()
            mime = "image/png" if fmt == "png" else "image/webp"
        else:
            data, mime = ie.encode_bytes(image, fmt, int(spec.get("quality") or 92))
    except Exception:  # noqa: BLE001
        data, mime = ie.encode_bytes(image, fmt, int(spec.get("quality") or 92))

    ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}.get(mime, "png")
    stem = str(record.get("id") or "image")[:12]
    return data, mime, f"agent0studio-{preset}-{stem}.{ext}"


def load_projects() -> dict[str, dict]:
    """Project registry: id -> {name, created}.

    Projects carry a stable id so renaming never breaks the assets that point
    at them, unlike the older free-text folder field.
    """
    ensure_dirs()
    try:
        stat = PROJECTS_PATH.stat()
        key = ("projects", stat.st_mtime_ns, stat.st_size)
    except Exception:  # noqa: BLE001
        key = None
    if key is not None and _REGISTRY_CACHE.get("key") == key:
        return dict(_REGISTRY_CACHE.get("value") or {})
    try:
        raw = PROJECTS_PATH.read_text("utf-8", errors="ignore")
        data = json.loads(raw) if raw.strip() else {}
        if isinstance(data, dict):
            result = {str(k): v for k, v in data.items() if isinstance(v, dict)}
            if key is not None:
                _REGISTRY_CACHE["key"] = key
                _REGISTRY_CACHE["value"] = result
            return dict(result)
    except Exception:  # noqa: BLE001
        pass
    return {}


def save_projects(projects: dict[str, dict]) -> None:
    ensure_dirs()
    _REGISTRY_CACHE.pop("key", None)
    payload = json.dumps(projects, indent=1)
    with _INDEX_LOCK:
        tmp = PROJECTS_PATH.with_suffix(f".tmp{os.getpid()}")
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(PROJECTS_PATH)


def load_model_status() -> dict[str, dict]:
    """Per-model status flags recorded at runtime (e.g. pricing unavailable)."""
    ensure_dirs()
    try:
        raw = MODEL_STATUS_PATH.read_text("utf-8", errors="ignore")
        data = json.loads(raw) if raw.strip() else {}
        if isinstance(data, dict):
            return {str(k): v for k, v in data.items() if isinstance(v, dict)}
    except Exception:  # noqa: BLE001
        pass
    return {}


def save_model_status(status: dict[str, dict]) -> None:
    ensure_dirs()
    payload = json.dumps(status, indent=1)
    with _INDEX_LOCK:
        tmp = MODEL_STATUS_PATH.with_suffix(f".tmp{os.getpid()}")
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(MODEL_STATUS_PATH)


def mark_model_unavailable(model_id: str, reason: str = "") -> None:
    """Remember that the gateway refused this model (e.g. pricing unavailable).

    The Editing picker shows an "unavailable" flag so the user does not pick
    it and wait for the same failure. The mark expires after MODEL_UNAVAILABLE_TTL.
    """
    model_id = str(model_id or "").strip()
    if not model_id:
        return
    status = load_model_status()
    status[model_id] = {"unavailable": True, "reason": str(reason or "")[:200],
                        "at": time.time()}
    save_model_status(status)


def clear_model_unavailable(model_id: str) -> None:
    model_id = str(model_id or "").strip()
    if not model_id:
        return
    status = load_model_status()
    if model_id in status:
        status.pop(model_id, None)
        save_model_status(status)


def unavailable_models(now: float | None = None) -> dict[str, str]:
    """model id -> reason for models currently flagged unavailable (not expired)."""
    now = time.time() if now is None else now
    out: dict[str, str] = {}
    for model_id, rec in load_model_status().items():
        if not rec.get("unavailable"):
            continue
        try:
            at = float(rec.get("at") or 0)
        except (TypeError, ValueError):
            at = 0.0
        if now - at <= MODEL_UNAVAILABLE_TTL:
            out[model_id] = str(rec.get("reason") or "")
    return out


def _project_descendants(projects: dict[str, dict], root_id: str) -> set[str]:
    """The project and every project nested under it (any depth)."""
    out = {root_id}
    changed = True
    while changed:
        changed = False
        for pid, rec in projects.items():
            parent = str(rec.get("parent") or "")
            if parent and parent in out and pid not in out:
                out.add(pid)
                changed = True
    return out


def project_subtree(project_id: str) -> set[str]:
    """Public helper: ids of a project and all of its descendants."""
    if not project_id:
        return set()
    return _project_descendants(load_projects(), str(project_id))


def project_tree() -> list[dict]:
    """Projects in depth-first tree order, each with depth and path.

    The UI renders this list as an indented set of dropdown options, so the
    order and the depth labels are computed once here instead of in JS.
    """
    projects = load_projects()
    children: dict[str, list[str]] = {}
    for pid, rec in projects.items():
        parent = str(rec.get("parent") or "")
        if parent and parent not in projects:
            parent = ""
        children.setdefault(parent, []).append(pid)
    for ids in children.values():
        ids.sort(key=lambda pid: str(projects[pid].get("name", "")).lower())

    out: list[dict] = []
    seen: set[str] = set()

    def walk(pid: str, depth: int, path: list[str]) -> None:
        if pid in seen:
            return  # corrupted cycle guard
        seen.add(pid)
        rec = projects[pid]
        names = path + [str(rec.get("name") or pid)]
        out.append({**rec, "parent": str(rec.get("parent") or ""),
                    "depth": depth, "path": " / ".join(names)})
        for kid in children.get(pid, []):
            walk(kid, depth + 1, names)

    for root in children.get("", []):
        walk(root, 0, [])
    # Any project left unseen (a cycle) still appears so nothing is lost.
    for pid, rec in projects.items():
        if pid not in seen:
            out.append({**rec, "parent": "", "depth": 0,
                        "path": str(rec.get("name") or pid)})
    return out


def create_project(name: str, parent: str = "") -> dict:
    label = " ".join(str(name or "").split())
    if not label:
        raise ie.ImageError("Give the project a name.")
    projects = load_projects()
    parent_id = str(parent or "").strip()
    if parent_id and parent_id not in projects:
        raise ie.ImageError("Parent project not found.")
    for record in projects.values():
        same_parent = str(record.get("parent") or "") == parent_id
        if same_parent and str(record.get("name", "")).lower() == label.lower():
            raise ie.ImageError(f'A project called "{label}" already exists here.')
    project_id = uuid.uuid4().hex[:10]
    record = {"id": project_id, "name": label, "created": time.time(),
              "parent": parent_id}
    projects[project_id] = record
    save_projects(projects)
    return record


def rename_project(project_id: str, name: str) -> dict:
    label = " ".join(str(name or "").split())
    if not label:
        raise ie.ImageError("Give the project a name.")
    projects = load_projects()
    record = projects.get(str(project_id))
    if not record:
        raise ie.ImageError("Project not found.")
    record["name"] = label
    save_projects(projects)
    return record


def delete_project(project_id: str, move_to: str = "") -> int:
    """Remove a project; its assets fall back to `move_to` (default: none).

    Subprojects are not deleted: they are re-parented to the deleted
    project's own parent, so a nested tree is never silently wiped.
    """
    projects = load_projects()
    target = str(project_id)
    if target not in projects:
        raise ie.ImageError("Project not found.")
    parent_id = str(projects[target].get("parent") or "")
    projects.pop(target)
    for record in projects.values():
        if str(record.get("parent") or "") == target:
            record["parent"] = parent_id
    save_projects(projects)

    index = load_index()
    moved = 0
    for record in index.values():
        if str(record.get("project") or "") == target:
            record["project"] = str(move_to or "")
            moved += 1
    if moved:
        save_index(index)
    return moved


def project_counts(index: dict | None = None) -> dict[str, int]:
    """Project id -> number of live assets, with "" for unassigned."""
    idx = index if index is not None else load_index()
    counts: dict[str, int] = {"": 0}
    for project_id in load_projects():
        counts[project_id] = 0
    for record in idx.values():
        if record.get("trashed"):
            continue
        key = str(record.get("project") or "")
        counts[key] = counts.get(key, 0) + 1
    return counts


def asset_label(record: dict) -> str:
    """A readable label for one asset.

    Prompt text wins, because that is what the user recognises. Without a
    prompt, an operation + model + date description beats a raw hex id that
    means nothing in a long library.
    """
    label = " ".join(str(record.get("label") or "").split())
    if label:
        return label if len(label) <= 90 else label[:87].rstrip() + "..."

    prompt = " ".join(str(record.get("prompt") or "").split())
    if prompt:
        return prompt if len(prompt) <= 90 else prompt[:87].rstrip() + "..."

    op = str(record.get("op") or record.get("kind") or "image")
    model = str(record.get("model") or "")
    created = record.get("created")
    when = ""
    try:
        if created:
            import datetime as _dt

            when = _dt.datetime.fromtimestamp(float(created)).strftime("%d %b %H:%M")
    except Exception:  # noqa: BLE001
        when = ""

    parts = [op.replace("_", " ")]
    if model:
        parts.append(model)
    if when:
        parts.append(when)
    label = " \u00b7 ".join(parts)
    width = record.get("width") or 0
    height = record.get("height") or 0
    if width and height:
        label = f"{label} ({width}x{height})"
    return label


def list_assets(page: int = 1, per_page: int = 40,
                favorites: bool = False, sort: str = "newest",
                q: str = "", project=None, prompt_exact=None,
                batch=None) -> dict:
    """List library assets with optional project / favourite / text filters.

    `q` searches the whole library (not just the visible page) across prompt,
    model and operation, so a specific image stays findable at any size.
    """
    index = load_index()
    records = [r for r in index.values() if not r.get("trashed")]

    if project is not None:
        # Filtering by a parent project shows its subprojects' images too:
        # a project is a branch of the tree, not just its own bucket.
        wanted_projects = project_subtree(str(project))
        records = [r for r in records if str(r.get("project") or "") in wanted_projects]

    if prompt_exact is not None:
        wanted_prompt = str(prompt_exact)
        records = [r for r in records if str(r.get("prompt") or "") == wanted_prompt]

    # A run id stamped on every image one generation/edit run produced. It is
    # the only trustworthy batch key: matching on the prompt alone merged a
    # generation with an unrelated edit that happened to share the wording.
    if batch is not None:
        wanted_batch = str(batch)
        records = [r for r in records if str(r.get("batch") or "") == wanted_batch]

    needle = str(q or "").strip().lower()
    if needle:
        def _haystack(record: dict) -> str:
            parts = [
                record.get("prompt") or "", record.get("model") or "",
                record.get("op") or "", record.get("kind") or "",
                record.get("source") or "", record.get("label") or "",
            ]
            return " ".join(str(p) for p in parts if p).lower()

        records = [r for r in records if needle in _haystack(r)]

    if favorites:
        records = [r for r in records if r.get("favorite")]

    if sort == "oldest":
        records.sort(key=lambda r: r.get("created", 0))
    elif sort == "model":
        records.sort(key=lambda r: (str(r.get("model") or ""), -float(r.get("created", 0))))
    else:
        records.sort(key=lambda r: r.get("created", 0), reverse=True)

    per_page = max(1, min(120, int(per_page or 40)))
    page = max(1, int(page or 1))
    start = (page - 1) * per_page
    chunk = records[start:start + per_page]

    dupes = duplicate_map(index)
    kids = children_counts(index)
    counts_by_project = project_counts(index)
    items = []
    for record in chunk:
        entry = dict(record)
        entry["thumb_url"] = thumb_url(record["id"])
        entry["label"] = asset_label(record)
        entry["dupes"] = dupes.get(record["id"], 1)
        # How many images cite this one as a parent or style reference.
        entry["child_count"] = kids.get(record["id"], 0)
        items.append(entry)

    return {
        "items": items,
        "total": len(records),
        "page": page,
        "per_page": per_page,
        "pages": max(1, (len(records) + per_page - 1) // per_page),
        "projects": [
            {**rec, "count": counts_by_project.get(rec.get("id"), 0)}
            for rec in project_tree()
        ],
        "project_count": counts_by_project.get("", 0),
        "favorite_count": sum(
            1 for r in index.values() if r.get("favorite") and not r.get("trashed")
        ),
        "trash_count": sum(1 for r in index.values() if r.get("trashed")),
        "duplicate_count": _redundant(dupes),
    }


def _dupe_key(record: dict):
    """Identity of the *image*, ignoring when it happened.

    Two runs of the same prompt on the same model at the same size are
    duplicates for cleanup purposes even though they are separate assets.
    """
    prompt = " ".join(str(record.get("prompt") or "").split()).lower()
    if not prompt:
        return None
    # Parent, references and seed are part of the identity: an edit and a
    # generation that share a prompt are not copies of each other, and two
    # fresh seeds are two different renders.
    return (
        prompt,
        str(record.get("model") or ""),
        int(record.get("width") or 0),
        int(record.get("height") or 0),
        str(record.get("parent") or ""),
        tuple(str(r) for r in (record.get("ref_parents") or [])),
        record.get("seed"),
    )


def duplicate_map(index: dict | None = None) -> dict[str, int]:
    """asset id -> number of copies in its duplicate group (1 when unique)."""
    idx = index if index is not None else load_index()
    groups: dict[tuple, list[str]] = {}
    for asset_id, record in idx.items():
        if record.get("trashed"):
            continue
        key = _dupe_key(record)
        if key is None:
            continue
        groups.setdefault(key, []).append(asset_id)
    out: dict[str, int] = {}
    for ids in groups.values():
        if len(ids) > 1:
            for asset_id in ids:
                out[asset_id] = len(ids)
    return out


def _redundant(dupes: dict[str, int]) -> int:
    """Number of removable copies across all duplicate groups.

    ``dupes`` maps *every* asset of a group of size N to N, so a group of 3
    appears three times in the values. Divide by the group size to recover
    the number of groups; otherwise the copies are counted twice.
    """
    counts: dict[int, int] = {}
    for size in dupes.values():
        counts[size] = counts.get(size, 0) + 1
    redundant = 0
    for size, assets in counts.items():
        if size < 2:
            continue
        redundant += (size - 1) * (assets // size)
    return redundant


def trash_duplicates() -> int:
    """Keep the newest copy of each group and trash the rest."""
    index = load_index()
    groups: dict[tuple, list[str]] = {}
    for asset_id, record in index.items():
        if record.get("trashed"):
            continue
        key = _dupe_key(record)
        if key is None:
            continue
        groups.setdefault(key, []).append(asset_id)

    moved = 0
    counts = children_counts(index)
    for ids in groups.values():
        if len(ids) < 2:
            continue
        # Newest survives; the older copies go to the trash.
        keep = max(ids, key=lambda a: index[a].get("created", 0))
        for asset_id in ids:
            if asset_id == keep:
                continue
            record = index.get(asset_id)
            if not record or record.get("trashed"):
                continue
            # Duplicate cleanup used to trash a parent whose children still
            # live, and the children lost the reference image they came from.
            if counts.get(str(asset_id), 0) > 0:
                continue
            record["trashed"] = True
            record["trashed_at"] = time.time()
            moved += 1
            for cid in _cited_ids(record):
                if cid in counts:
                    counts[cid] -= 1
    if moved:
        save_index(index)
    return moved


def list_trash(limit: int = 60) -> list[dict]:
    """Recently trashed assets, newest first, for the restore UI."""
    index = load_index()
    records = [r for r in index.values() if r.get("trashed")]
    records.sort(key=lambda r: r.get("trashed_at") or 0, reverse=True)
    out = []
    for record in records[: max(1, min(200, int(limit or 60)))]:
        entry = dict(record)
        entry["label"] = asset_label(record)
        entry["thumb_url"] = thumb_url(record["id"])
        out.append(entry)
    return out


def update_asset(asset_id: str, favorite=None, parent=None,
                 project=None) -> dict:
    """Update editable metadata for one asset."""
    with _INDEX_LOCK:
        index = load_index()
        record = index.get(str(asset_id))
        if not record:
            raise ie.ImageError("Image not found in the library.")
        if favorite is not None:
            record["favorite"] = bool(favorite)
        if parent is not None:
            record["parent"] = str(parent)
        if project is not None:
            record["project"] = str(project)
        save_index(index)
        return record


def lineage_of(asset_id: str, limit: int = 24) -> dict:
    """Parent/child relations for one asset.

    Two link types exist: `parent` (an edit derived from one image) and
    `ref_parents` (the library images a generation used as style references).
    Children are DERIVED by scanning the index, so no bidirectional bookkeeping
    can drift: a child is any record whose parent or ref_parents names this id.
    """
    index = load_index()
    record = index.get(str(asset_id))
    if not record:
        raise ie.ImageError("Image not found in the library.")

    def _summary(rec: dict) -> dict:
        return {
            "id": rec.get("id"),
            "label": asset_label(rec),
            "created": rec.get("created"),
            "op": rec.get("op") or rec.get("kind") or "image",
            "model": rec.get("model"),
            "thumb_url": thumb_url(rec.get("id") or ""),
        }

    parent_id = str(record.get("parent") or "")
    parent = _summary(index[parent_id]) if parent_id and parent_id in index else None

    refs: list[dict] = []
    for rid in record.get("ref_parents") or []:
        if rid and rid in index and rid != asset_id:
            refs.append(_summary(index[rid]))

    children: list[dict] = []
    for other_id, other in index.items():
        if other_id == asset_id or other.get("trashed"):
            continue
        if str(other.get("parent") or "") == asset_id or asset_id in (other.get("ref_parents") or []):
            children.append(other)
    children.sort(key=lambda r: r.get("created", 0), reverse=True)

    return {
        "parent": parent,
        "ref_parents": refs,
        "children": [_summary(r) for r in children[:limit]],
        "child_count": len(children),
    }


def same_run_count(asset_id: str) -> int:
    """How many live images belong to the same run as this one (including itself).

    A run is the batch id stamped on every image one generation/edit run
    produced. Legacy images without a batch id fall back to the prompt + lineage
    rule mirrored from the studio store: same prompt, same edit/generation kind
    and same parent. Used to hide the "Compare same prompt" button when there
    is nothing to compare against.
    """
    index = load_index()
    record = index.get(str(asset_id))
    if not record:
        return 0
    live = [r for r in index.values() if not r.get("trashed")]
    batch_id = str(record.get("batch") or "").strip()
    if batch_id:
        return sum(1 for r in live if str(r.get("batch") or "").strip() == batch_id)
    prompt = str(record.get("prompt") or "").strip()
    if not prompt:
        return 0
    edit_ops = {"ai_edit"}
    edit_kinds = {"edit", "ai_edit", "chat_edit"}

    def _is_edit(r: dict) -> bool:
        return str(r.get("kind") or "") in edit_kinds or str(r.get("op") or "") in edit_ops

    own_edit = _is_edit(record)
    own_parent = str(record.get("parent") or "")
    count = 0
    for r in live:
        if str(r.get("prompt") or "").strip() != prompt:
            continue
        if _is_edit(r) != own_edit:
            continue
        if str(r.get("parent") or "") != own_parent:
            continue
        count += 1
    return count


def children_counts(index: dict | None = None) -> dict[str, int]:
    """How many images cite each asset as a parent or a reference."""
    idx = index if index is not None else load_index()
    counts: dict[str, int] = {}
    for asset_id, rec in idx.items():
        if rec.get("trashed"):
            continue
        cited = set()
        pid = str(rec.get("parent") or "")
        if pid:
            cited.add(pid)
        for rid in rec.get("ref_parents") or []:
            if rid:
                cited.add(str(rid))
        for cid in cited:
            counts[cid] = counts.get(cid, 0) + 1
    return counts


def timeline(limit: int = 80) -> list[dict]:
    """Recent activity, newest first, with parent links for lineage.

    Every generation and edit is stored as its own asset, so the record set is
    already a timeline; `parent` turns it into a branching history.
    """
    index = load_index()
    records = sorted(
        (r for r in index.values() if not r.get("trashed")),
        key=lambda r: r.get("created", 0),
        reverse=True,
    )
    out = []
    for record in records[: max(1, min(400, int(limit or 80)))]:
        out.append({
            "id": record.get("id"),
            "created": record.get("created"),
            "op": record.get("op") or record.get("kind") or "image",
            "kind": record.get("kind"),
            "model": record.get("model"),
            "prompt": (record.get("prompt") or "")[:160],
            "label": (record.get("label") or "")[:160],
            "favorite": bool(record.get("favorite")),
            "parent": record.get("parent") or "",
            "width": record.get("width"),
            "height": record.get("height"),
            "thumb_url": thumb_url(record["id"]),
        })
    return out


MEDIA_PREFIX = "/api/plugins/agent0studio/media"


def asset_id_from_url(value: str) -> str:
    """Extract the asset id from a media URL, or return ""."""
    text = str(value or "")
    if MEDIA_PREFIX not in text:
        return ""
    query = text.split("?", 1)[1] if "?" in text else ""
    for part in query.split("&"):
        if part.startswith("id="):
            return part[3:].split("#")[0]
    return ""


def resolve_image(value) -> bytes:
    """Turn any accepted image reference into raw bytes.

    Accepts a media URL (loaded straight from disk, no base64 round-trip), a
    data URL, or raw base64. This lets the UI pass a cheap cacheable URL for the
    current canvas instead of uploading megabytes of base64 for every edit.
    """
    import base64

    if isinstance(value, bytes):
        return value
    text = str(value or "").strip()
    if not text:
        raise ValueError("No image supplied.")

    asset_id = asset_id_from_url(text)
    if asset_id:
        _record, blob = get_asset(asset_id)
        return blob

    if text.startswith("data:") and "," in text:
        text = text.split(",", 1)[1]
    return base64.b64decode(text)

def health() -> dict:
    """Non-destructive health report: counts, orphans, missing files, backup.

    Read-only so the UI can show it without touching the library. Anything it
    flags is repaired by the next load_index() reconcile pass.
    """
    ensure_dirs()
    index = load_index(repair=False)
    live = [r for r in index.values() if not r.get("trashed")]
    trashed = [r for r in index.values() if r.get("trashed")]
    scanned = _lib_files()
    by_stem, names = scanned if scanned is not None else ({}, set())
    missing = [r["id"] for r in index.values()
               if not scanned or str(r.get("file") or "") not in names]
    on_disk = set(by_stem)
    orphans = sorted(on_disk - set(index))
    thumbs = {p.name[:-4] for p in THUMB_DIR.iterdir() if p.name.endswith(".b64")}
    backup = INDEX_PATH.with_suffix(".json.bak")
    return {
        "live": len(live), "trashed": len(trashed), "total": len(index),
        "missing_files": missing[:20],
        "orphan_files": orphans[:20],
        "orphan_count": len(orphans),
        "missing_thumbs": len([r for r in live if r["id"] not in thumbs]),
        "library_limit": int(config().get("library_limit") or 500),
        "index_bytes": INDEX_PATH.stat().st_size if INDEX_PATH.exists() else 0,
        "backup_bytes": backup.stat().st_size if backup.exists() else 0,
        "backup_age_s": (time.time() - backup.stat().st_mtime) if backup.exists() else None,
        "duplicates": _redundant(duplicate_map(index)),
    }


def public_error(exc: Exception) -> dict:
    return {"ok": False, "error": str(exc) or exc.__class__.__name__}
