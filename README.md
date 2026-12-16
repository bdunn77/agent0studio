# Agent0 Studio — Agent Zero plugin

![Agent0 Studio in action](webui/header.gif)

A Venice-Studio-style image workspace that runs entirely on your **Agent Zero API key**
(`llm.agent-zero.ai`). Generate images with the full Agent Zero image catalogue, edit them
with built-in local image tools (no extra service or API key), and talk to a vision AI that
can see the image you are working on.

Open it from **Quick Actions → palette icon** in the sidebar.

## Install

1. Install the plugin into Agent Zero (Plugins → Install, from this repository or a ZIP).
2. `hooks.install()` prepares the `data/` directories and installs the image libraries into
the framework runtime (`Pillow`, `numpy`). It also tries to install the optional AI
background-removal stack (`rembg`, `onnxruntime`); if that fails, background removal falls
back to a local flood fill and everything else keeps working.
3. Make sure your Agent Zero API key is available. It is the same key the framework uses for
the `a0_venice` provider: `API_KEY_A0_VENICE` in `usr/.env` (Agent Zero → Settings → API
keys → Agent Zero API). The plugin also reads the environment directly, so an exported
`API_KEY_A0_VENICE` works too.

No manual setup step or Execute button is needed. Generated images are stored under the
plugin's own `data/` directory and are removed with the plugin.

## What it does

| Area | Features |
|---|---|
| Create | Prompt, negative prompt, image model picker (54 models as of the last check) with per-model aspect ratios / resolutions / qualities / steps, style presets, image count 1-4, seed, CFG, transparent background, watermark and safe-mode toggles, output format (WEBP / PNG / JPEG) |
| Multi-model | Pick any number of models for one run; each result is tagged with the model that made it, and failures are named per model with a Retry button |
| Prompt tools | Enhance prompt, Expand prompt, From image (writes a prompt by looking at your picture), Surprise (instant, offline), AI invents, Remix, 10 detailed starter templates, saved prompts |
| Adjust | Brightness, contrast, saturation, sharpness, blur, warmth — non-destructive, always applied against the original |
| Remove background | Local AI segmentation (rembg / ONNX ISNet or U²-Net), with alpha-matting edge refinement; falls back to border flood fill when the AI stack is unavailable |
| Resize and crop | Upscale 1.5x–4x, resize in pixels, interactive crop with 8 handles and ratio locks (free / 1:1 / 4:3 / 3:4 / 16:9 / 9:16) |
| Other edits | Rotate, flip horizontal/vertical, flatten transparency |
| Text on image | 28 bundled fonts (plus a system fallback), size, colour, outline, left/centre/right alignment, multi-line, dragged into place on the canvas |
| Chat | Vision chat about the current image; simple edits (adjust / remove background / upscale) are executed and returned as a picture, and "create an image of …" generates one inline |
| Library | Persistent on-disk library with thumbnails, search, sort, favourites, folders, projects, trash with restore, duplicate cleanup, contact sheet, image details with provenance |
| Viewing | Zoom 25–400%, 1:1, full-size fit-to-screen viewer, before/after (A/B) comparison picked by thumbnail, arrow-key navigation, timeline |
| Export | Presets for web / Instagram / print / transparent / original, with prompt, model and seed embedded in PNG/WEBP exports |

Keyboard shortcuts: Ctrl/Cmd+Enter generate, Ctrl/Cmd+Z undo (Shift+Z redo), Ctrl/Cmd+F focus
search, Ctrl/Cmd+S export original, Esc closes the topmost overlay, Left/Right step through images.

## How images are made and edited

The Agent Zero gateway exposes two things this plugin uses:

- `POST /v1/image/generate` — text-to-image generation.
- `POST /v1/chat/completions` — chat and vision chat.

Everything else — removing a background, upscaling, adjusting, cropping, rotating, adding
text — runs **locally in Python** inside the plugin (`helpers/image_engine.py` with PIL and
numpy, plus `helpers/segmentation.py` for AI background removal). Those tools work offline
and cost nothing beyond the plugin install.

The gateway does not route an image-edit or inpainting endpoint (the model catalogue lists
`*-edit` models but `/v1/image/generate` rejects them), so this plugin does not offer
inpainting, mask painting, or AI image-to-image editing. It also cannot make video or audio:
the A0 key does not expose those models, and the Video/Audio tabs are disabled for that reason.

### Per-model request rules

The catalogue has three sizing families, and the client conforms each request to the model
it is sent to:

| Family | Example models | What is sent |
|---|---|---|
| Pixel `width`/`height` | `venice-sd35`, `z-image-turbo`, `chroma` | ratio converted to real dimensions, rounded to the model divisor |
| Aspect ratio only | `flux-2-pro`, `flux-2-max`, all `qwen-image*` | `aspect_ratio` only (the Qwen family rejects width/height) |
| Resolution tiers | `seedream-v5-5`, `gpt-image-2`, `mai-image-*` | `resolution` + `aspect_ratio` |

Other rules enforced per model: `quality` only where the model lists tiers, `steps` clamped
to the model maximum, prompts truncated to the model's `promptCharacterLimit`, `transparent_background`
only where supported, seeds clamped to 999,999,999 (larger values are rejected by the gateway),
multiple images sent as `variants` (the gateway rejects `n`), and 4K requests switched to WebP
because a 4K PNG response exceeds the gateway body limit.

### Style references

Only models that declare `supportsStyleReferences` accept reference images (four models at
the last check, e.g. `krea-v2-large`, `luma-uni-1`). Attaching a reference narrows the run to
those models automatically.

## Configuration

`default_config.yaml` holds sensible defaults; edit them through the plugin settings:

| Key | Meaning |
|---|---|
| `api_base` | Agent Zero API base (default `https://llm.agent-zero.ai/v1`) |
| `default_model` | Image model used when none is chosen |
| `chat_model` | Vision chat default (any vision-capable text model can be picked in the UI) |
| `request_timeout` | Seconds per API request |
| `library_limit` | Maximum assets kept in the library index |
| `max_style_references` | Maximum attached style references |

The API key is **not** stored in this plugin: it is read from `API_KEY_A0_VENICE`
(Agent Zero's `a0_venice` provider key).

## Data and privacy

- Generated, edited and uploaded images live in `data/` inside the plugin directory, which
  is excluded from git and deleted when the plugin is removed.
- The plugin talks only to your Agent Zero API base (`llm.agent-zero.ai` by default).
- Removing a background with the AI stack downloads model weights once (cached by rembg in
  the user's home directory).

## Architecture

| Path | Role |
|---|---|
| `hooks.py` | install / update / uninstall lifecycle: directories and dependency install |
| `api/` | thin handlers: `models`, `generate`, `edit`, `prompt`, `chat`, `library`, `media`, `asset_info`, `fontfile`, `status`, `reload` |
| `helpers/a0_client.py` | the only network surface: models catalogue, image generation, chat |
| `helpers/image_engine.py` | local image operations with PIL + numpy |
| `helpers/segmentation.py` | AI background removal via rembg / ONNX (optional) |
| `helpers/studio.py` | config, API key resolution, library index and storage |
| `helpers/fonts.py` | bundled font registry |
| `helpers/surprise.py` | offline procedural prompt generator |
| `webui/studio-v99.html`, `webui/studio-store-v85.js`, `webui/studio.css` | the Alpine.js UI |
| `extensions/webui/sidebar-quick-actions-main-start/studio-entry.html` | sidebar Quick Actions button |
| `fonts/` | 28 bundled typefaces (OFL / Apache — see `fonts/NOTICE.md`) |

## Limitations

- Text-to-image and chat only from the gateway; all editing is local (no inpainting, no
  AI upscaler model, no video or audio).
- Vision chat reads a downscaled copy of the canvas (768 px WebP), so very fine detail may
  not be noticed by the chat model.
- AI background removal needs `rembg` + `onnxruntime` in the framework runtime; without them
  background removal uses flood fill, which only works well on plain backgrounds.
- Seeds are sent and stored, but the gateway does not guarantee identical output for the
  same seed.

## Changelog

### 1.18.2 — no model cap per run

- Removed the 6-model limit on multi-model runs. `MAX_MODELS` in `api/generate.py` and the
  `slice(0, 6)` / `list.length >= 6` guards in the store are gone, so a run can use any
  number of distinct models from the catalogue (one gateway call per model, sequentially).

### 1.18.1 — release audit

- README rewritten for release: removed stale claims (including the old "real pixel engine"
  wording and features that no longer exist) and documented install, features, configuration
  and honest limitations.
- Removed 56 leftover backup and superseded UI files from the repository.
- Removed the OpenCV dependency: background flood fill now uses PIL only.
- `hooks.install()` now installs the required image libraries itself instead of failing a
  fresh install when they are absent.
- The API key is resolved from `API_KEY_A0_VENICE`, the environment, or the framework's
  `a0_venice` provider key, so it works on installs where the key is only in `usr/.env`.
- Removed hardcoded Linux font paths; the fallback font resolves on Linux, macOS and Windows.
- Removed unused code: a shadowed duplicate function, 17 store methods, 3 store properties,
  2 unused helper functions and an unused bundled font.

### 1.18.0 — reference lineage

Every image remembers what shaped it: style references are stored as parent links, the
details panel shows source / reference / derived images as clickable thumbnails, and grid
thumbnails show a derived-image count.

### Earlier versions

See the commit history — 1.0.0 through 1.17.0 built generation, local editing, library,
projects, folders, comparison, export and the model selector.
