"""Agent Zero API client for A0 Studio.

Verified surface (probed live against https://llm.agent-zero.ai):
  GET  /v1/models?type=image|inpaint|upscale|text|all
  POST /v1/image/generate   -> {"images": ["<base64>"]}
  POST /v1/image/edit       -> the edited image itself (raw bytes + Content-Type)
  POST /v1/chat/completions -> OpenAI compatible, vision capable

Accepted generate fields (zod strict schema): model, prompt, negative_prompt,
seed, steps, cfg_scale, style_preset, hide_watermark, safe_mode,
transparent_background, aspect_ratio, resolution, quality, width, height,
style_references, lora_strength, embed_exif_metadata, format.

The editing models are listed under `type=inpaint` (40 of them). `/image/edit`
takes a strict body (model, prompt, image, output_format, resolution,
aspect_ratio, safe_mode, enhance_prompt, transparent_background) and returns
image bytes, NOT JSON. It rejects `quality`, `format`, `seed` and any mask or
multi-image fields (verified 400), so a masked patch is blended locally by
`image_engine.masked_composite` (doodles are composited over the picture with
`overlay_doodle`). `/image/multi-edit` exists on the gateway but its pricing
validator currently refuses it (400), so multi-image edits fall back to the
single-image edit with the first picture.
"""

from __future__ import annotations

import base64
import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

DEFAULT_BASE = "https://llm.agent-zero.ai/v1"
ALLOWED_GENERATE_KEYS = {
    "model", "prompt", "negative_prompt", "seed", "steps", "cfg_scale",
    "style_preset", "hide_watermark", "safe_mode", "transparent_background",
    "aspect_ratio", "resolution", "quality", "width", "height", "variants",
    "style_references", "lora_strength", "embed_exif_metadata", "format",
}
# /image/edit accepts only this strict subset (verified live: quality, format,
# seed, mask and extra image fields all return 400).
ALLOWED_EDIT_KEYS = {
    "model", "prompt", "image", "output_format", "resolution", "aspect_ratio",
    "safe_mode", "enhance_prompt", "transparent_background",
    "disable_prompt_optimization_thinking",
}
# /image/multi-edit (the gateway route for edit models that take several input
# images, maxInputImages in their constraints): modelId + images[], no `model`.
ALLOWED_MULTI_EDIT_KEYS = {
    "modelId", "prompt", "images", "output_format", "resolution", "aspect_ratio",
    "quality", "safe_mode", "transparent_background",
}
MULTI_EDIT_DEFAULT_CAP = 3  # Venice docs: cap is 3 unless maxInputImages says otherwise
FORMATS = {"jpeg", "png", "webp"}


class ApiError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, detail: Any = None):
        super().__init__(message)
        self.status = status
        self.detail = detail


@dataclass
class GeneratedImage:
    data: bytes
    mime: str
    meta: dict = field(default_factory=dict)


def _detect_mime(blob: bytes) -> str:
    if blob[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        return "image/webp"
    if blob[:2] == b"\xff\xd8":
        return "image/jpeg"
    if blob[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return "application/octet-stream"


def decode_image_payload(value: str) -> tuple[bytes, str]:
    """Accept raw base64 or a data URL and return (bytes, mime)."""
    data_url_mime = None
    b64 = value
    if value.startswith("data:") and "," in value:
        head, b64 = value.split(",", 1)
        data_url_mime = head[5:].split(";")[0] or None
    blob = base64.b64decode(b64)
    return blob, data_url_mime or _detect_mime(blob)



def _retry_clamped(client: "A0Client", body: dict, exc: "ApiError") -> None:
    """Clamp per-side limits reported by the gateway, else re-raise."""
    match = re.search(r"at most (\d+)", str(exc))
    if not match or "width" not in str(exc).lower():
        raise exc
    cap = int(match.group(1))
    changed = False
    for key in ("width", "height"):
        value = body.get(key)
        if isinstance(value, int) and value > cap:
            body[key] = max(64, cap - (cap % 8))
            changed = True
    if not changed:
        raise exc


class A0Client:
    def __init__(self, api_base: str | None = None, api_key: str | None = None,
                 timeout: int = 300):
        self.api_base = (api_base or DEFAULT_BASE).rstrip("/")
        self.api_key = api_key or os.environ.get("API_KEY_A0_VENICE", "").strip()
        self.timeout = timeout
        self._models_cache: dict[str, tuple[float, list[dict]]] = {}

    # ---------------------------------------------------------------- plumbing
    def _request_raw(self, method: str, path: str, body: dict | None = None,
                     timeout: int | None = None) -> tuple[bytes, dict]:
        """Send a request and return (body bytes, headers).

        /v1/image/edit answers with the image itself rather than JSON, so the
        text lanes keep `_request` (json) while edits read the bytes here.
        """
        if not self.api_key:
            raise ApiError("Agent Zero API key is not configured "
                           "(set API_KEY_A0_VENICE).")
        url = f"{self.api_base}{path}"
        data = json.dumps(body).encode() if body is not None else None
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept-Encoding": "identity",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"

        last: Exception | None = None
        for attempt in range(3):
            req = urllib.request.Request(url, data=data, method=method,
                                         headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                    return resp.read(), dict(resp.headers.items())
            except urllib.error.HTTPError as exc:
                raw = exc.read()
                text = raw.decode("utf-8", "replace")
                detail: Any
                try:
                    detail = json.loads(text)
                except Exception:
                    detail = text[:800]
                message = text
                if isinstance(detail, dict):
                    message = (
                        detail.get("detail")
                        or (detail.get("error") or {}).get("message")
                        if isinstance(detail.get("error"), dict)
                        else detail.get("error")
                    ) or text
                message = str(message)[:500]
                # Gateway rate-limits *errors* per minute; back off and retry.
                # 502/503/504 and upstream "pricing unavailable" are left to the
                # caller's own retry (generate._edit_with_retry / _generate_with_retry)
                # so a failing model is not retried 3x inside 2x outside = 6 times.
                if exc.code == 429 and attempt < 2:
                    last = ApiError(message, exc.code, detail)
                    time.sleep(2 * (attempt + 1))
                    continue
                raise ApiError(message, exc.code, detail) from None
            except urllib.error.URLError as exc:
                last = ApiError(f"Could not reach the Agent Zero API: {exc.reason}")
                if attempt < 2:
                    time.sleep(2)
                    continue
                raise last from None
        raise last or ApiError("Request failed")

    def _request(self, method: str, path: str, body: dict | None = None,
                 timeout: int | None = None) -> dict:
        raw, _headers = self._request_raw(method, path, body, timeout)
        return json.loads(raw) if raw else {}

    # ------------------------------------------------------------------ models
    def list_models(self, kind: str = "image", ttl: int = 600,
                    force: bool = False) -> list[dict]:
        """Fetch the model catalogue for one kind.

        `force=True` skips the in-memory cache so a newly released model shows
        up immediately (the catalogue auto-refresh uses it).
        """
        cached = self._models_cache.get(kind)
        if not force and cached and (time.time() - cached[0]) < ttl:
            return cached[1]
        payload = self._request("GET", f"/models?type={kind}", timeout=60)
        models = payload.get("data") or []
        self._models_cache[kind] = (time.time(), models)
        return models

    def model_catalog(self, force: bool = False) -> dict[str, list[dict]]:
        """Return trimmed catalogue entries grouped by kind."""
        out: dict[str, list[dict]] = {"image": [], "inpaint": [], "upscale": []}
        for kind in out:
            try:
                models = self.list_models(kind, force=force)
            except ApiError:
                models = []
            for model in models:
                spec = model.get("model_spec") or {}
                constraints = spec.get("constraints") or {}
                out[kind].append({
                    "id": model.get("id"),
                    "name": spec.get("name") or model.get("id"),
                    "description": spec.get("description") or "",
                    "created": model.get("created"),
                    "uncensored": bool(spec.get("uncensored")),
                    "offline": bool(spec.get("offline")),
                    "privacy": spec.get("privacy") or "",
                    "traits": spec.get("traits") or [],
                    "model_sets": spec.get("model_sets") or [],
                    "pricing": spec.get("pricing") or {},
                    "supports_web_search": bool(spec.get("supportsWebSearch")),
                    "supports_style_references": bool(spec.get("supportsStyleReferences")),
                    "owns_prompt_thinking": bool(spec.get("supportsOptimizePromptThinking")),
                    "constraints": constraints,
                })
        return out

    def _constraints_for(self, model_id: str) -> dict:
        """Return the real constraint block for a model (empty when unknown)."""
        for kind in ("image", "inpaint"):
            try:
                for model in self.list_models(kind):
                    if model.get("id") == model_id:
                        return (model.get("model_spec") or {}).get("constraints") or {}
            except ApiError:
                continue
        return {}

    def conform_payload(self, body: dict) -> dict:
        """Normalize a payload to the chosen model's real sizing rules.

        Venice documents three sizing families and they are not interchangeable:
          * pixel models (e.g. venice-sd35, z-image-turbo) -> width/height
          * aspect models (e.g. flux-2-pro, all qwen-image*) -> aspect_ratio only;
            the Qwen family rejects width/height outright
          * tier models (e.g. seedream-v5-5, gpt-image-2) -> resolution + aspect_ratio
        Sending the wrong family (or an unlisted tier) fails pricing validation.
        """
        model_id = body.get("model")
        constraints = self._constraints_for(model_id) if model_id else {}
        if not constraints:
            return body

        resolutions = constraints.get("resolutions") or []
        ratios = constraints.get("aspectRatios") or []
        qualities = constraints.get("qualities") or []
        divisor = max(1, int(constraints.get("widthHeightDivisor") or 1))

        # Quality is per model, not per run. In a multi-model batch the value is
        # taken from the primary model, so a tiered model inherits nothing and
        # fails with "requires an explicit quality tier". Choose one here.
        if qualities:
            if body.get("quality") not in qualities:
                body["quality"] = constraints.get("defaultQuality") or qualities[0]
        else:
            body.pop("quality", None)

        if resolutions:
            if body.get("resolution") not in resolutions:
                body["resolution"] = constraints.get("defaultResolution") or resolutions[0]
            body.pop("width", None)
            body.pop("height", None)
            if ratios and body.get("aspect_ratio") not in ratios:
                body["aspect_ratio"] = constraints.get("defaultAspectRatio") or ratios[0]
        elif ratios:
            body.pop("width", None)
            body.pop("height", None)
            body.pop("resolution", None)
            if body.get("aspect_ratio") not in ratios:
                body["aspect_ratio"] = constraints.get("defaultAspectRatio") or ratios[0]
        else:
            body.pop("resolution", None)
            ratio = body.pop("aspect_ratio", None)
            if not (body.get("width") and body.get("height")) and ratio and ":" in str(ratio):
                # Pixel models take no aspect_ratio, so derive real dimensions.
                try:
                    rw, rh = (float(part) for part in str(ratio).split(":", 1))
                except (TypeError, ValueError):
                    rw = rh = 1.0
                if rw > 0 and rh > 0:
                    base = 1024
                    if rw >= rh:
                        body["width"] = base
                        body["height"] = max(64, int(round(base * rh / rw)))
                    else:
                        body["width"] = max(64, int(round(base * rw / rh)))
                        body["height"] = base
            for key in ("width", "height"):
                value = body.get(key)
                if isinstance(value, int) and value > 0 and divisor > 1:
                    body[key] = max(divisor, int(round(value / divisor)) * divisor)

        qualities = constraints.get("qualities") or []
        if "quality" in body and body["quality"] not in qualities:
            body.pop("quality", None)

        steps = constraints.get("steps") or {}
        if "steps" in body:
            max_steps = steps.get("max") or 0
            if max_steps <= 0:
                body.pop("steps", None)
            else:
                try:
                    body["steps"] = max(1, min(int(max_steps), int(body["steps"])))
                except (TypeError, ValueError):
                    body.pop("steps", None)

        limit = constraints.get("promptCharacterLimit") or 0
        prompt = str(body.get("prompt") or "")
        if limit and len(prompt) > limit:
            body["prompt"] = prompt[:limit]
        if limit and isinstance(body.get("negative_prompt"), str) and len(body["negative_prompt"]) > limit:
            body["negative_prompt"] = body["negative_prompt"][:limit]

        # Documented ranges (Venice API schema): cfg_scale 0 < x <= 20,
        # lora_strength 0..100. Clamp instead of letting the gateway 400.
        if "cfg_scale" in body:
            try:
                body["cfg_scale"] = max(0.1, min(20.0, float(body["cfg_scale"])))
            except (TypeError, ValueError):
                body.pop("cfg_scale", None)
        if "lora_strength" in body:
            try:
                body["lora_strength"] = max(0, min(100, int(body["lora_strength"])))
            except (TypeError, ValueError):
                body.pop("lora_strength", None)

        if not constraints.get("supportsTransparentBackground"):
            body.pop("transparent_background", None)
        elif body.get("transparent_background") and str(body.get("format", "")).lower() in ("jpeg", "jpg"):
            # Transparent background requires png or webp (Venice schema).
            body["format"] = "png"

        # A 4K PNG exceeds the gateway's response-body limit (502); WebP fits.
        if str(body.get("resolution", "")).upper() == "4K" and str(body.get("format", "")).lower() == "png":
            body["format"] = "webp"

        # Style references are per model: a model that does not accept them has
        # them dropped, and a model that caps them takes only the first N. The
        # UI keeps references attached across model changes, so a run may carry
        # references into models that cannot use them.
        if "style_references" in body:
            refs = body.get("style_references")
            max_refs = int(constraints.get("maxStyleReferences") or 0)
            if not max_refs:
                body.pop("style_references", None)
            elif isinstance(refs, list) and len(refs) > max_refs:
                body["style_references"] = refs[:max_refs]
        return body

    # ---------------------------------------------------------------- generate
    def generate(self, payload: dict) -> list[GeneratedImage]:
        body = {k: v for k, v in payload.items()
                if k in ALLOWED_GENERATE_KEYS and v not in (None, "")}
        if not body.get("model"):
            raise ApiError("Choose an image model first.")
        if not str(body.get("prompt", "")).strip():
            raise ApiError("Enter a prompt.")
        if "format" in body:
            # "jpg" is a natural thing to ask for and must mean jpeg, not fall
            # back to png: a jpg request silently stored a PNG before this.
            chosen = str(body["format"]).strip().lower()
            if chosen in ("jpg", "jpe"):
                chosen = "jpeg"
            body["format"] = chosen if chosen in FORMATS else "png"
        # The gateway rejects seeds above 999999999 with "Invalid request
        # parameters" (measured: 999999999 ok, 1000000000 fails), so clamp
        # rather than fail a whole generation on a random seed.
        if body.get("seed") not in (None, ""):
            try:
                body["seed"] = max(0, min(999999999, int(body["seed"])))
            except (TypeError, ValueError):
                body.pop("seed", None)

        if "style_references" in body:
            refs = body.get("style_references")
            if not isinstance(refs, list):
                body.pop("style_references", None)
            else:
                # The documented field is `image`; accept older `url`/`dataUrl` shapes
                # so a cached frontend build cannot break generation.
                cleaned = []
                for ref in refs:
                    if not isinstance(ref, dict):
                        continue
                    image = ref.get("image") or ref.get("url") or ref.get("dataUrl")
                    if not isinstance(image, str) or not image:
                        continue
                    try:
                        strength = float(ref.get("strength", 0.5))
                    except (TypeError, ValueError):
                        strength = 0.5
                    cleaned.append({"image": image, "strength": min(1.0, max(0.1, strength))})
                if cleaned:
                    body["style_references"] = cleaned
                else:
                    body.pop("style_references", None)

        body = self.conform_payload(dict(body))

        try:
            result = self._request("POST", "/image/generate", body)
        except ApiError as exc:
            if "too large" in str(exc).lower() and str(body.get("format", "")).lower() != "webp":
                body["format"] = "webp"
                result = self._request("POST", "/image/generate", body)
            else:
                _retry_clamped(self, body, exc)
                result = self._request("POST", "/image/generate", body)
        images = result.get("images") or []
        if not images:
            raise ApiError("The API returned no image data.", detail=result)
        out: list[GeneratedImage] = []
        for entry in images:
            blob, mime = decode_image_payload(entry)
            out.append(GeneratedImage(data=blob, mime=mime, meta={
                "request": result.get("request"),
                "timing": result.get("timing"),
                "id": result.get("id"),
                "model": body.get("model"),
                "prompt": body.get("prompt"),
                "settings": {k: v for k, v in body.items()
                             if k not in ("model", "prompt", "style_references")},
            }))
        return out

    def conform_edit_payload(self, body: dict) -> dict:
        """Normalize a /image/edit body to the edit model's real rules.

        Edit models have the same sizing families as image models (resolution
        tiers, aspect ratios or auto) but the endpoint takes a strict schema:
        no quality, steps, seed or negative_prompt, and `auto` as the aspect
        ratio infers the size from the source image.
        """
        model_id = body.get("model")
        constraints = self._constraints_for(model_id) if model_id else {}
        if not constraints:
            return body
        resolutions = constraints.get("resolutions") or []
        ratios = constraints.get("aspectRatios") or []
        if resolutions:
            if body.get("resolution") not in resolutions:
                body["resolution"] = constraints.get("defaultResolution") or resolutions[0]
        else:
            body.pop("resolution", None)
        if ratios:
            if body.get("aspect_ratio") not in ratios:
                body["aspect_ratio"] = "auto" if "auto" in ratios else ratios[0]
        else:
            body.pop("aspect_ratio", None)
        limit = int(constraints.get("promptCharacterLimit") or 0)
        if limit:
            prompt = str(body.get("prompt") or "")
            if len(prompt) > limit:
                body["prompt"] = prompt[:limit]
        if not constraints.get("supportsTransparentBackground"):
            body.pop("transparent_background", None)
        elif body.get("transparent_background") and str(body.get("output_format") or "").lower() in ("jpeg", "jpg"):
            body["output_format"] = "png"
        for key in ("quality", "steps", "seed", "format", "negative_prompt"):
            body.pop(key, None)
        return body

    # ------------------------------------------------------------------ edit
    def edit(self, payload: dict) -> GeneratedImage:
        """Run one AI image edit (POST /image/edit).

        The gateway answers with the edited image bytes (Content-Type header),
        not JSON, and the source may be a data URL, raw base64 or an HTTP URL.
        """
        body = {k: v for k, v in payload.items()
                if k in ALLOWED_EDIT_KEYS and v not in (None, "")}
        model_id = str(body.get("model") or "").strip()
        if not model_id:
            raise ApiError("Choose an image editing model first.")
        if not str(body.get("prompt") or "").strip():
            raise ApiError("Describe the edit you want.")
        image = body.get("image")
        if not image:
            raise ApiError("No source image supplied.")
        if isinstance(image, (bytes, bytearray)):
            body["image"] = ("data:image/png;base64,"
                             + base64.b64encode(bytes(image)).decode())
        elif isinstance(image, str) and not image.startswith(("data:", "http://", "https://")):
            body["image"] = "data:image/png;base64," + image.replace("\n", "")
        fmt = str(body.get("output_format") or payload.get("format") or "").strip().lower()
        if fmt in ("jpg", "jpe"):
            fmt = "jpeg"
        if fmt in FORMATS:
            body["output_format"] = fmt
        else:
            body.pop("output_format", None)
        body = self.conform_edit_payload(dict(body))

        try:
            raw, headers = self._request_raw("POST", "/image/edit", body)
        except ApiError as exc:
            if ("transparent background is not supported" in str(exc).lower()
                    and "transparent_background" in body):
                body.pop("transparent_background", None)
                raw, headers = self._request_raw("POST", "/image/edit", body)
            else:
                raise
        lower = {k.lower(): v for k, v in headers.items()}
        mime = str(lower.get("content-type") or "").split(";")[0].strip()
        if not mime.startswith("image/"):
            mime = _detect_mime(raw)
        if not raw or mime == "application/octet-stream":
            raise ApiError("The API returned no image data.")
        return GeneratedImage(data=raw, mime=mime, meta={
            "model": lower.get("x-venice-model-id") or body.get("model"),
            "prompt": body.get("prompt"),
            "blurred": str(lower.get("x-venice-is-blurred") or "").lower() == "true",
            "violation": str(lower.get("x-venice-is-content-violation") or "").lower() == "true",
            "settings": {k: v for k, v in body.items()
                         if k not in ("model", "prompt", "image")},
        })

    # ----------------------------------------------------------------- upscale
    def upscale(self, payload: dict) -> GeneratedImage:
        """Run one AI upscale (POST /image/upscale).

        The catalogue lists `type=upscale` models (Venice `upscaler`, priced per
        2x/4x tier), but the Agent Zero gateway does not route the upscale
        endpoint: the path answers 404 and the edit route rejects the model's
        pricing parameters. The request is sent anyway so the plugin uses the
        gateway the day it starts routing; today it raises ApiError(status=404)
        and the caller falls back to the local engine with a visible note.
        """
        body = {k: v for k, v in payload.items() if v not in (None, "", [], {})}
        model_id = str(body.get("model") or "").strip()
        if not model_id:
            raise ApiError("Choose an upscaling model first.")
        image = body.get("image")
        if not image:
            raise ApiError("No source image supplied.")
        if isinstance(image, (bytes, bytearray)):
            body["image"] = ("data:image/png;base64,"
                             + base64.b64encode(bytes(image)).decode())
        elif isinstance(image, str) and not image.startswith(("data:", "http://", "https://")):
            body["image"] = "data:image/png;base64," + image.replace("\n", "")
        try:
            raw, headers = self._request_raw("POST", "/image/upscale", body)
        except ApiError as exc:
            if getattr(exc, "status", None) == 404:
                raise ApiError("The Agent Zero gateway does not route /v1/image/upscale yet.",
                               404, None) from exc
            raise
        lower = {k.lower(): v for k, v in headers.items()}
        mime = str(lower.get("content-type") or "").split(";")[0].strip()
        if not mime.startswith("image/"):
            mime = _detect_mime(raw)
        if not raw or mime == "application/octet-stream":
            raise ApiError("The API returned no image data.")
        return GeneratedImage(data=raw, mime=mime, meta={
            "model": lower.get("x-venice-model-id") or model_id,
            "settings": {k: v for k, v in body.items() if k not in ("model", "image")},
        })

    def conform_multi_edit_payload(self, body: dict) -> dict:
        """Normalize a /image/multi-edit body (modelId + images list)."""
        model_id = body.get("modelId")
        constraints = self._constraints_for(model_id) if model_id else {}
        if not constraints:
            return body
        resolutions = constraints.get("resolutions") or []
        ratios = constraints.get("aspectRatios") or []
        if resolutions:
            if body.get("resolution") not in resolutions:
                body["resolution"] = constraints.get("defaultResolution") or resolutions[0]
        else:
            body.pop("resolution", None)
        if ratios and body.get("aspect_ratio") not in ratios:
            body["aspect_ratio"] = "auto" if "auto" in ratios else ratios[0]
        qualities = constraints.get("qualities") or []
        if qualities:
            if body.get("quality") not in qualities:
                body["quality"] = constraints.get("defaultQuality") or qualities[0]
        else:
            body.pop("quality", None)
        limit = int(constraints.get("promptCharacterLimit") or 0)
        if limit and len(str(body.get("prompt") or "")) > limit:
            body["prompt"] = str(body["prompt"])[:limit]
        if not constraints.get("supportsTransparentBackground"):
            body.pop("transparent_background", None)
        elif body.get("transparent_background") and str(body.get("output_format") or "").lower() in ("jpeg", "jpg"):
            body["output_format"] = "png"
        max_inputs = int(constraints.get("maxInputImages") or 0)
        if not max_inputs:
            max_inputs = MULTI_EDIT_DEFAULT_CAP if constraints.get("combineImages") else 1
        images = body.get("images")
        if isinstance(images, list) and len(images) > max_inputs:
            body["images"] = images[:max_inputs]
        return body

    def multi_edit(self, payload: dict) -> GeneratedImage:
        """Edit with SEVERAL input images (POST /image/multi-edit).

        `payload` = {modelId, prompt, images:[data urls], resolution?,
        quality?, output_format?, aspect_ratio?, safe_mode?, transparent_background?}.
        The gateway answers with image bytes like /image/edit.
        """
        body = {k: v for k, v in payload.items()
                if k in ALLOWED_MULTI_EDIT_KEYS and v not in (None, "", [])}
        model_id = str(body.get("modelId") or "").strip()
        if not model_id:
            raise ApiError("Choose an image editing model first.")
        if not str(body.get("prompt") or "").strip():
            raise ApiError("Describe the edit you want.")
        images = body.get("images") or []
        if not isinstance(images, list) or not images:
            raise ApiError("No source image supplied.")
        cleaned = []
        for entry in images:
            if isinstance(entry, (bytes, bytearray)):
                cleaned.append("data:image/png;base64," + base64.b64encode(bytes(entry)).decode())
            elif isinstance(entry, str) and entry.strip():
                if not entry.startswith(("data:", "http://", "https://")):
                    entry = "data:image/png;base64," + entry.replace("\n", "")
                cleaned.append(entry)
        if not cleaned:
            raise ApiError("No source image supplied.")
        body["images"] = cleaned
        fmt = str(body.get("output_format") or payload.get("format") or "").strip().lower()
        if fmt in ("jpg", "jpe"):
            fmt = "jpeg"
        if fmt in FORMATS:
            body["output_format"] = fmt
        else:
            body.pop("output_format", None)
        body = self.conform_multi_edit_payload(dict(body))

        try:
            raw, headers = self._request_raw("POST", "/image/multi-edit", body)
        except ApiError as exc:
            if ("transparent background is not supported" in str(exc).lower()
                    and "transparent_background" in body):
                body.pop("transparent_background", None)
                raw, headers = self._request_raw("POST", "/image/multi-edit", body)
            else:
                raise
        lower = {k.lower(): v for k, v in headers.items()}
        mime = str(lower.get("content-type") or "").split(";")[0].strip()
        if not mime.startswith("image/"):
            mime = _detect_mime(raw)
        if not raw or mime == "application/octet-stream":
            raise ApiError("The API returned no image data.")
        return GeneratedImage(data=raw, mime=mime, meta={
            "model": lower.get("x-venice-model-id") or body.get("modelId"),
            "prompt": body.get("prompt"),
            "blurred": str(lower.get("x-venice-is-blurred") or "").lower() == "true",
            "violation": str(lower.get("x-venice-is-content-violation") or "").lower() == "true",
            "inputs": len(cleaned),
            "settings": {k: v for k, v in body.items()
                         if k not in ("modelId", "prompt", "images")},
        })

    # ------------------------------------------------------------- vision chat
    def chat(self, model: str, messages: list[dict], max_tokens: int = 900,
             temperature: float = 0.4) -> dict:
        body = {
            "model": model,
            "messages": messages,
            "max_tokens": int(max_tokens),
            "temperature": float(temperature),
        }
        result = self._request("POST", "/chat/completions", body)
        choices = result.get("choices") or []
        choice = choices[0] if choices else {}
        message = choice.get("message") or {}
        return {
            "text": message.get("content") or "",
            "model": result.get("model") or model,
            "usage": result.get("usage") or {},
            "finish_reason": choice.get("finish_reason") or "",
            "truncated": (choice.get("finish_reason") or "") == "length",
        }


def image_data_url(blob: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(blob).decode()}"
