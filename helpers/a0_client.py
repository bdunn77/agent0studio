"""Agent Zero API client for Agent0 Studio.

Verified surface (probed live against https://llm.agent-zero.ai):
  GET  /v1/models?type=image|upscale|text|all
  POST /v1/image/generate   -> {"images": ["<base64>"]}
  POST /v1/chat/completions -> OpenAI compatible, vision capable

Accepted generate fields (zod strict schema): model, prompt, negative_prompt,
seed, steps, cfg_scale, style_preset, hide_watermark, safe_mode,
transparent_background, aspect_ratio, resolution, quality, width, height,
style_references, lora_strength, embed_exif_metadata, format.
Image/mask inputs are NOT accepted by the gateway, so editing is performed by
the local image engine inside this plugin.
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
    def _request(self, method: str, path: str, body: dict | None = None,
                 timeout: int | None = None) -> dict:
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
                    raw = resp.read()
                return json.loads(raw) if raw else {}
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
                if exc.code == 429 and attempt < 2:
                    last = ApiError(message, exc.code, detail)
                    time.sleep(4 * (attempt + 1))
                    continue
                raise ApiError(message, exc.code, detail) from None
            except urllib.error.URLError as exc:
                last = ApiError(f"Could not reach the Agent Zero API: {exc.reason}")
                if attempt < 2:
                    time.sleep(2)
                    continue
                raise last from None
        raise last or ApiError("Request failed")

    # ------------------------------------------------------------------ models
    def list_models(self, kind: str = "image", ttl: int = 600) -> list[dict]:
        cached = self._models_cache.get(kind)
        if cached and (time.time() - cached[0]) < ttl:
            return cached[1]
        payload = self._request("GET", f"/models?type={kind}", timeout=60)
        models = payload.get("data") or []
        self._models_cache[kind] = (time.time(), models)
        return models

    def model_catalog(self) -> dict[str, list[dict]]:
        """Return trimmed catalogue entries grouped by kind."""
        out: dict[str, list[dict]] = {"image": [], "upscale": []}
        for kind in out:
            try:
                models = self.list_models(kind)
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
        try:
            for model in self.list_models("image"):
                if model.get("id") == model_id:
                    return (model.get("model_spec") or {}).get("constraints") or {}
        except ApiError:
            return {}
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

        if not constraints.get("supportsTransparentBackground"):
            body.pop("transparent_background", None)

        # A 4K PNG exceeds the gateway's response-body limit (502); WebP fits.
        if str(body.get("resolution", "")).upper() == "4K" and str(body.get("format", "")).lower() == "png":
            body["format"] = "webp"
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
