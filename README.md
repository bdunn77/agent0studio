# A0 Studio — Agent Zero plugin

![A0 Studio in action](webui/header.gif)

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
| Create | Prompt, negative prompt, model picker over the live catalogue (auto-refreshed; 55 image + 40 edit models at the last check) showing each model's real aspect ratios / resolutions / qualities / steps, style presets, image count 1-12 (total cap 32/run), seed, CFG, transparent background, watermark and safe-mode toggles, output format (WEBP / PNG / JPEG) |
| Multi-model | Pick any number of models for one run; each result is tagged with the model that made it, and failures are named per model with a Retry button |
| Prompt tools | Enhance prompt, Expand prompt, From image (writes a prompt by looking at your picture), Surprise (instant, offline), AI invents, Remix, 10 detailed starter templates, saved prompts |
| Adjust | Brightness, contrast, saturation, sharpness, blur, warmth — non-destructive, always applied against the original |
| Remove background | Local AI segmentation (rembg / ONNX ISNet or U²-Net), with alpha-matting edge refinement; falls back to border flood fill when the AI stack is unavailable |
| Resize and crop | Upscale 1.5x–4x, resize in pixels, interactive crop with 8 handles and ratio locks (free / 1:1 / 4:3 / 3:4 / 16:9 / 9:16) |
| AI edit | Image editing models (`type=inpaint`, 40 models) via `/v1/image/edit`, whole-image, **mask** (only the painted area is reworked) or **doodle** (a coloured sketch drawn over the picture — say what each colour becomes), up to each model's `maxInputImages` references, stroke undo, softness and colour-match blending; models the gateway refuses are flagged unavailable |
| Other edits | Rotate, flip horizontal/vertical, flatten transparency |
| Text on image | 28 bundled fonts (plus a system fallback), size, colour, outline, left/centre/right alignment, multi-line, dragged into place on the canvas |
| Library | Persistent on-disk library with thumbnails, search, sort, favourites, projects (collections with subprojects), trash with restore, duplicate cleanup, contact sheet, image details with provenance, paste an image from the clipboard (Ctrl+V), upload images from disk with the Upload button beside Paste image. **Expand library** fills the studio window with the Media grid or Timeline, larger thumbnails and a floating tools strip (select, favourite, compare, sheet, download, file into project, trash) that stays pinned while browsing; click an image to view it full size, Esc to shrink back |
| Canvas | Two-press trash button for the image on the canvas (moves it to the trash and clears every view in one step), favourite toggle, upload, info, copy |
| Viewing | Zoom 25%–1600%, 1:1, full-size viewer with ←/→ sequence navigation, zoom, trash, Tools, undo/redo, A/B, favourite, Info, Copy, Download and the prompt + metadata rows, before/after (A/B) comparison picked by thumbnail, arrow-key navigation, timeline |
| Export | Presets for web / Instagram / print / transparent / original; the PNG presets embed the prompt, model and seed as PNG text metadata |

Keyboard shortcuts: Ctrl/Cmd+Enter generate, Ctrl/Cmd+Z undo (Shift+Z redo), Ctrl/Cmd+F focus
search, Ctrl/Cmd+S export original, Esc closes the topmost overlay, Left/Right step through images.

## How images are made and edited

The Agent Zero gateway exposes two image endpoints plus the chat-completions endpoint this plugin uses for prompt tools:

- `POST /v1/image/generate` — text-to-image generation.
- `POST /v1/image/edit` — AI image editing with the `type=inpaint` edit models (40 of them,
e.g. `flux-3-1-image-fast-edit` from $0.02, `nano-banana-2-edit`, `gpt-image-2-6-*`, `qwen-image-3-*`).
  The answer is the edited image bytes, not JSON.
- `POST /v1/chat/completions` — a vision-capable text model powers Enhance prompt, Expand prompt, From image and AI invents.

Everything else — removing a background, upscaling, adjusting, cropping, rotating, adding
text — runs **locally in Python** inside the plugin (`helpers/image_engine.py` with PIL and
numpy, plus `helpers/segmentation.py` for AI background removal). Those tools work offline
and cost nothing beyond the plugin install.

### AI edit: whole picture, mask, doodle, references

The 40 editing models (`type=inpaint`) can be picked two ways: in the main model selector
(an **Editing** filter lists them) or in **Tools → AI edit**. Either way the prompt is the
edit instruction, and the picture being edited is the attached reference (or, when nothing
is attached, whatever is on the canvas).

Three ways to steer an edit, all local (Venice's edit endpoints have **no mask channel**):

- **Whole picture** — write the instruction and press **AI edit image**; the picture goes to
  `/v1/image/edit` as-is.
- **Mask** — paint over an area, then edit. The plugin crops the canvas to the painted area's
  bounding box (grown to >= 256 px), sends only that crop, and blends the answer back through
  the feathered alpha mask (`masked_composite`, optional **Match colour**, softness slider).
- **Doodle** — sketch in colours over the picture and describe what each colour becomes
  ("a dog in the blue doodle and a bird in the green doodle"). 16 swatches + a colour picker,
  brush/eraser, stroke undo. The sketch is composited over the image (85% opacity) and that
  composite is sent as the source; the model sees the coloured strokes in the prompt's context.

**References / multi-image.** Each edit model takes up to its `maxInputImages` input images
(up to 16: Flux 3.1 = 10, GPT Image 2.x = 16, Nano Banana = 14; 3 when the catalogue omits the field). The References picker accepts
that many. The plugin tries `POST /v1/image/multi-edit` with all of them; if the Agent Zero
gateway refuses that route (it currently answers `400 Invalid or unsupported image pricing
parameters`), the run falls back to the single-image edit with the first picture and says so.

**Unavailable models.** A model the gateway refuses with *pricing unavailable* is recorded in
`data/model_status.json` and marked **unavailable** in the pickers (disabled) for 12 hours, so
you don't pick it and wait for the same failure.

**Model catalogue.** The catalogue (image, edit, upscale) is loaded live from
`GET /v1/models` with every model's real constraints, and re-fetched every 10 minutes (and on
tab focus, or with the **↻** button) so newly released models show up without a reload. When
a new model appears a notice names it.

**Per-model capabilities are enforced**: resolutions, aspect ratios, qualities, steps, prompt
character limits, transparent background, reference caps and input-image caps all come from
the live catalogue; the UI hides what a model cannot accept and the backend strips anything
extra before sending.

The key's upscale models (`GET /v1/models?type=upscale`, e.g. Venice `upscaler` at 2x/4x) are listed in the Upscale picker and sent to the gateway first; the gateway does not route `/v1/image/upscale` yet (404), so the plugin falls back to the free local engine and says so in a notice. The plugin cannot make
video or audio: the A0 key does not expose those models, and the studio is image-only (the old
disabled Video/Audio tabs were removed in 1.44.0).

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
| `chat_model` | Vision-capable text model used by the prompt tools (Enhance, Expand, From image, AI invents) |
| `request_timeout` | Seconds per API request |
| `library_limit` | Maximum live images kept; the oldest (never a reference with live children) are moved to the trash when exceeded |
| `max_style_references` | Maximum attached style references |
| `catalog_refresh_seconds` | How often the model catalogue is re-fetched (default 600) |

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
| `api/` | thin handlers: `models`, `generate`, `edit`, `prompt`, `library`, `media`, `asset_info`, `fontfile` |
| `default_config.yaml` | plugin defaults merged under the user settings saved by `webui/config.html` |
| `helpers/a0_client.py` | the only network surface: models catalogue (image + inpaint/edit), image generation, image edit, chat-completions |
| `helpers/image_engine.py` | local image operations with PIL + numpy |
| `helpers/segmentation.py` | AI background removal via rembg / ONNX (optional) |
| `helpers/studio.py` | config, API key resolution, library index and storage |
| `helpers/fonts.py` | bundled font registry |
| `helpers/surprise.py` | offline procedural prompt generator |
| `webui/studio-v99.html`, `webui/studio-store-v85.js`, `webui/studio.css`, `webui/config.html`, `webui/adjust-pipeline.js` | the Alpine.js UI, the live adjust preview mirror (`adjust-pipeline.js`, same math as `helpers/image_engine.adjust()`) and the plugin settings screen |
| `extensions/webui/sidebar-quick-actions-main-start/studio-entry.html` | sidebar Quick Actions button |
| `fonts/` | 28 bundled typefaces (OFL / Apache — see `fonts/NOTICE.md`) |

## Limitations

- The gateway routes text-to-image, single-image edit (`/v1/image/edit`) and chat-completions. It does
  not price `/image/multi-edit` (multi-image edits fall back to the first image with a note)
  and does not proxy `/image/upscale` (the key's upscale models are offered in the picker,
  but the call 404s and upscale falls back to the local engine with a notice). No video or audio.
- Venice's edit endpoints accept no mask channel, so mask and doodle are applied locally
  (crop + composite, or coloured sketch over the picture).
- Some editing models intermittently answer `pricing unavailable` upstream; they are flagged
  unavailable for 12 hours after a refusal.
- AI background removal needs `rembg` + `onnxruntime` in the framework runtime; without them
  background removal uses flood fill, which only works well on plain backgrounds.
- Seeds are sent and stored, but the gateway does not guarantee identical output for the
  same seed.

## Credits

- **A0 Studio** is a third-party community plugin for Agent Zero, not an official Agent Zero product.
- The plugin icon (`webui/thumbnail.jpg`) uses the Agent Zero symbol from the Agent Zero framework
  (`docs/res/a0-vector-graphics/lightSymbol.svg`), MIT licensed, copyright (c) 2025 Agent Zero, s.r.o.
- The icon wordmark is set in **Rubik** (SIL Open Font License 1.1).
- The 28 fonts bundled under `fonts/` are Google Fonts under their original licences (see `fonts/NOTICE.md`).

## Changelog

### 1.47.4 - project move is serialized and the info panel follows it

- Fixed: changing an image's project twice quickly could send the two writes out of order and leave the saved project disagreeing with the dropdown. Writes are now chained so the last choice the user made is the one that sticks.
- The open image-details panel (and every in-memory copy of the image) is updated immediately after a move, so the Project select can no longer snap back to the old value.

### 1.47.3 - image details actions always visible

- The image-details action buttons were only rendered when the image carried a prompt, so upscales and edits had no action strip. They are now always shown.

### 1.47.2 - delete forever actually deletes

- Fixed: after confirming **Delete forever** the toast said "0 image(s) deleted forever" and the image stayed in the trash. Cause: the running server still had the previous `helpers/studio.py` loaded (plugin toggles do not purge the `usr.plugins` module namespace), so the library `batch` handler never saw the new `purge` verb and silently reported `affected: 0`. The module namespace was purged in the running server and verified live: a trashed test image is now purged (`affected: 1`, trash count 483 -> 482, gone from the trash list).
- The batch toasts no longer claim success for zero work: deleting forever with nothing removed says so, blocked-by-live-child items are reported as an error/info naming the count, and restoring with nothing restored is reported as info. Same for the single-item Restore/Delete paths.

### 1.47.1 - trash: expandable, full-grid and fully selectable

- The **Trash** now fills the expanded library like the Media grid (it used to stay a 34vh horizontal strip). It also gets a taller grid in the normal view.
- Trash items are selectable exactly like library thumbnails: **click** picks one, **Ctrl/Cmd+click** toggles, **Shift+click** selects a range from the last anchor, **drag** draws a marquee (Shift+drag adds), **Ctrl+A** selects all. Each tile shows a checkbox, and a blue outline marks what is selected.
- New batch buttons in the trash header: **Select all / Clear selection**, **Restore selected** (back into the library) and **Delete forever** (permanent purge of the selected items, confirmed first). Each tile's own Restore and Delete still work on one item.
- Added the `purge` verb to the library batch endpoint so deleting many trashed images is one index write; an item still cited as a parent/reference by a live image is blocked, never orphaned.
- **Close trash** button returns to the library grid while staying in the expanded view.

### 1.47.0 - full size viewer: arrow navigation and the image action strip

- The full-size viewer opened from the expanded library now has **← / →** buttons with a **n / total** counter, so you step through every image of the sequence without leaving the enlarged view (Arrow keys still work too; the sequence follows the library grid while it is expanded).
- The viewer bar carries the canvas action strip: zoom **− / % / +** and **1:1 / Fit**, the two-press red **trash** (deletes the image and moves on to the next one), **Tools**, **undo / redo**, **A/B** (closes the viewer and opens compare), **★ favourite**, **Info** (the details panel now sits above the viewer), **Copy image**, **Download ▾** and **Close**.
- Under the toolbar the same **PROMPT row with Copy** and the metadata chips (model, size, cost, format, file size, operation, date) are shown, so the prompt and details are readable without opening Info. **Upload** and **Full size** are deliberately left out: you are already viewing full size and the library has its own Upload.
- Zooming in fit mode drags to pan; zoom resets to 100% on open and on every image change.

### 1.46.4 - faster library loading

- Library and From-library picker now request the server maximum of 120 images per page instead of 40 (3x fewer round trips for the same pictures).
- Remaining pages are fetched in parallel (bounded batches) rather than one at a time, so a 184-image library finishes in 2 requests instead of a serial chain. Both fill loops stay cancellable by a new filter/sort and de-duplicate by id.

### 1.46.3 - regression sweep after the full-window change

- The floating mobile **Exit** pill (shown at <=1024px) sat on top of the Generate button in the full-window studio. The header with its x close button is now always on screen in the default view, so the pill is no longer shown.
- Verified the full-window studio end to end at 1536px and 900px: open, canvas image load, adjust preview canvas, Tools panel, Media/Timeline (80 events), Trash, image details, expand library (uniform rows, no stacking), shrink, close (modal classes cleaned up), 0 console errors.

### 1.46.2 - From library picker reaches the whole library

- The **From library** reference picker no longer stops at the first page of 40 images: after page 1 the remaining pages are fetched and appended automatically (cancelled only by a new filter text), the same way the main library grid works.
- The picker is no longer a capped 260px scroll box: it grows with the studio and lays out in a denser grid, so every library image is reachable by normal page scrolling. The filter searches the whole library.

### 1.46.1 - library shows every image

- The library now loads **all** images on open instead of only the first page of 40: after page 1 the remaining pages are fetched and appended automatically (cancelled only by a new filter/sort, so a concurrent append cannot cut it short).
- In the full-window studio the library grid is no longer a nested 44vh scroll box: it grows to its full height and the studio itself scrolls, so every thumbnail is reachable with normal page scrolling. The expanded library still scrolls inside its own full-height grid.

### 1.46.0 - studio fills the window by default; expanded grid no longer stacks

- The studio modal now opens at the full Agent Zero window size (the same size the expanded library used to jump to). The **Expand library** button still switches to the library-only view (header hidden, prompt/model column hidden) inside that window, and does not change the window size any more.
- Fixed the expanded-library thumbnail stacking: the grid now sets `grid-auto-rows:max-content`, so each row is sized by the square tile (aspect-ratio) instead of Chromium sizing the implicit tracks from the image min-content (~119px for a 178px tile), which made rows overlap and thumbnails pile on top of each other once many images were loaded.

### 1.45.1 - dead-code sweep after the tab removal and library expansion

- Removed unused store members left behind by earlier UI rewrites: `aspectRatios`, `doodleOpacity`, `displayH`, `promptLimitInfo`, `newModels`, `previousImage` and the unused getters `compareBatchCards`, `canvasTrashLabel`, `editModelLabel`, `editSourceRef`, `negativePromptLimit`, `editExtrasInfo`, `styleRefModels`.
- Removed the unused library-bar measuring machinery (`libBarHeight`, `_measureLibBar`, `_watchLibBar`, the `--vs-libbar-h` CSS variable) from the expanded-library feature: the layout is pure CSS, so the observer and measurement were dead work.
- Removed the unused `image_data_url` helper from `helpers/a0_client.py` and two unused CSS rules (`.vs-btn-danger`, `.vs-compare-pair`). Deleted stale local `.bak` copies of the HTML and CSS.

### 1.45.0 - expand library (full-screen media / timeline view)

- Added an **Expand library** button beside Media / Timeline. It fills the studio window with the active view (Media grid or Timeline) at larger thumbnail sizes so far more images fit on screen, with the library tools strip (view switch, selection count, favourite, compare, sheet, download, file into project, trash, clear) floating pinned at the top.
- Selecting works as before inside the expanded view: Ctrl/Cmd+click, Shift+click, drag marquee and Ctrl+A. Deleting, filing into a project, favouriting and the trash drawer all work without leaving the expanded view; the trash panel is enlarged as well.
- A plain click on an image in the expanded view opens the full-size viewer on top of the library (Esc/Close returns to the library, Esc again shrinks it). The studio modal grows to the full viewport while expanded and restores on shrink or close.

### 1.44.0 — image-first release (tabs removed)

- Removed the **Chat** tab and the disabled **Video** and **Audio** tab buttons. The studio is now a single image-first view with no tab strip; the top bar keeps the busy indicator, running jobs and canvas size badge.
- Removed the chat backend and its helpers (`api/chat.py`, `helpers/chat_actions.py`, `chat_exec.py`, `chat_media.py`, `chat_plan.py`) together with the chat state, chat selector and chat CSS in the UI, and the vision-chat model list from `api/models.py`.
- The vision-capable text model setting (`chat_model`) is kept: it still powers Enhance prompt, Expand prompt, From image and AI invents.

### 1.43.5 — uploads filed in the library and timeline

- Every user-supplied image now goes through one import path: canvas Upload, drag-and-drop onto the canvas, reference Upload and clipboard paste all store the image in the library first (via `library action=import`) and then refresh the Library grid and the Timeline, so an uploaded image is no longer canvas-only.
- Added an **Upload** button (multi-file) to the right of **Paste image** in the Library panel; it adds the picked images to the library only, exactly like Paste image.
- Timeline rows and library search now read the import label (e.g. the uploaded file name), so imported images are findable and not shown as "(no prompt)".

### 1.43.4 — A0 Studio name, logo and attribution

- Display title is now **A0 Studio** across the manifest, window title, settings screen, sidebar button, toasts, hooks and README (plugin id stays `agent0studio`).
- Added `webui/thumbnail.jpg`: the official Agent Zero symbol framed by crop marks with an "A0 Studio" Rubik wordmark (256×256, 6.2 KB, under the Index 20 KB cap).
- README gained a Credits section (third-party plugin disclaimer, Agent Zero mark MIT, Rubik OFL).

### 1.43.3 — publish audit

- README: documentation drift fixed (chat helpers and `config.html` listed in the architecture table, `library_limit` described as the live-image cap that trashes the oldest images).
- Sidebar quick-action extension wrapped in its own `x-data` scope per the plugin UI contract.

### 1.43.2 — drop unused handlers

- Removed `api/status.py` and `api/reload.py` (no UI or framework callers; `reload` was a loopback-only dev helper). Removed the now-orphaned `segmentation.status()`, `import_error()` and `_IMPORT_ERROR` that only `api/status.py` used.

### 1.43.1 — fix batch trash

- Fixed the library batch handler calling `batch_assets(..., favorite=...)` when the function takes `value=` — every trash / restore / favourite / project batch (including the canvas and library trash buttons) failed with `batch_assets() got an unexpected keyword argument 'favorite'`.

### 1.43.0 — settings screen

- Added `webui/config.html`, so Agent Zero now shows a settings panel for A0 Studio under Settings → Agent: API base, default image model, default chat model, request timeout, library limit, max style references and catalogue refresh interval. Empty fields fall back to the plugin defaults in `default_config.yaml`.

### 1.42.0 — performance pass

- **Index loads ~50x faster on a cold process**: `_reconcile` and the library scan now use one `os.scandir` pass instead of a `Path.is_file()` stat per entry plus another per index record (965 ms → ~20 ms on a 600-file library). `health()` shares the same single pass. A failed directory listing keeps the index intact instead of dropping records.
- **Batch actions write the index once**: trash / restore / favourite / file-into-project on many images used to load and rewrite the whole index per image (~40 ms each). They now share one lock, one children-count pass and one save (`studio.batch_assets`), so trashing 50 selected images is one write instead of 50.
- **Trash count without building entries**: delete and duplicate-cleanup responses use `studio.trash_count()` (a count) instead of serialising the recent-trash list.
- **Quieter saves**: the index backup is hard-linked (O(1)) rather than copied on every save, with a copy fallback where links are unsupported.
- **Parent scans**: duplicate cleanup, empty-trash, the library cap eviction and asset deletion use one children-count pass instead of an O(n) scan per candidate; `_is_live_parent` no longer builds a list per record.
- **Thumbnail cache**: a full cache evicts one entry instead of clearing everything, and purging an asset drops its cached thumbnail.
- **UI refreshes**: `reloadLibrary` fetches the remaining pages in parallel after page 1, and the trash-sync after a delete runs the library, timeline and trash reloads together instead of in sequence.
- Removed the two remaining lint findings (`api/chat.py` unused import, `helpers/chat_exec.py` unused variable) — `ruff --select F,E9` is clean.

### 1.41.0 — paste an image from the clipboard

- **Ctrl+V anywhere inside the studio** now imports an image from the clipboard: the picture is
  stored in the library (labelled `pasted image ...`, searchable, reusable from **From library**)
  and attached as a reference in the same step — the model switch rules are the same as Upload.
- New **Paste image** buttons: under References (adds to library + attaches as reference) and in
  the Library toolbar (adds to the library only). Uses `navigator.clipboard.read()`; if the
  browser blocks it, the toast points at Ctrl+V.
- Text pasting is untouched: a text field with text on the clipboard keeps its normal paste.
- Backend: new `import` action on the `library` API (`studio.import_asset`) — validates the bytes
  with Pillow, stores the real detected format (PNG/JPEG/WEBP/GIF; others re-encoded to PNG),
  and `asset_label` now honours an explicit `label` (the pasted file name when there is one).

### 1.40.0 — projects, canvas trash and trash sync

- **Projects** are now a real tree: collections with **+ Sub** subprojects, rename and delete from the
  library toolbar; deleting a project keeps its images unassigned; filtering by a parent project
  shows its subprojects' images too. The old free-text folder field is gone.
- **Canvas trash button** (two-press confirm) moves the image on the canvas to the trash and clears
  every view in one step; rebuilding-proof against reference images (children first).
- **Trash sync**: deleting, restoring, purging or emptying now refreshes the library grid, the
  timeline, the trash count and the strip / compare strip under the canvas together, so no view
  keeps showing an image that is already in the trash.
- **Timeline** tab is selection-aware (Ctrl/Cmd+click toggle, Shift range, Ctrl+A select all) and
  re-renders after batch actions.
- **Image details** panel (Info) gained favourite, download and in-panel move-to-trash.
- **Library API**: `import` action (validated Pillow import for pasted images) and `same_run_count`
  on `asset_info`.
- **Publish readiness**: removed the leftover `.bak-*` files and `__pycache__`, fixed two unused
  imports/variables, and validated asset ids in the media handler.

### 1.39.0 — publish-readiness pass

- Removed 52 leftover backup files (all ignored by `.gitignore` now), cleaned the manifest
  description and refreshed the README to match the current feature set.

### 1.38.0 — doodle mode

- **Doodle** alongside **Mask** in Tools → AI edit: sketch in colours (16 swatches + colour
  picker, brush/eraser, stroke undo), the sketch is composited over the picture and sent with
  the prompt ("a dog in the blue doodle and a bird in the green doodle").

### 1.37.0 — catalogue auto-update

- The model catalogue is re-fetched every 10 minutes, on tab focus and via a **↻** button;
  newly released models appear with their real constraints and raise a notice.

### 1.36.0 — per-model capability enforcement

- The UI hides every control a model cannot accept (quality on edit models, style preset /
  negative prompt / seed / CFG / steps / watermark / auto-enhance on edit models, the
  reference-strength slider where it is ignored) and bounds cfg_scale, lora_strength, seed,
  negative-prompt length and transparent + JPEG combinations; the backend clamps the same.

### 1.35.0 — multi-reference edits

- Edit models accept up to their `maxInputImages` references; the backend calls
  `/v1/image/multi-edit` for 2+ images and falls back to the first image with a note when the
  gateway refuses that route.

### 1.34.0 — AI editing lane (edit models) + efficiency pass

- Editing models (40, `type=inpaint`) are first-class in the main model selector and
  the filter dropdown (**Editing**); attach the picture to edit (or use the canvas)
  and the prompt becomes the edit instruction. Mask brush: only the masked crop is
  edited, blended back through the feathered alpha mask (optional colour match).
- Efficiency, mirroring the generation lane: the source image is decoded and
  re-encoded once per run (shared by every model and every image); a 1K edit
  uploads at most 1280 px, other tiers 2048 px, JPEG q92 unless the picture has
  alpha; N images = N `/v1/image/edit` calls run in parallel (up to 4) with
  models also parallelised (up to 8); the `/edit` handler runs off the event loop
  (`asyncio.to_thread`); transient retries are owned by one layer (no 3x2 stack),
  `pricing unavailable` is never retried; auto-enhance never rewrites an edit
  instruction; the cost line says "per edit".
- Gateway rules enforced: edit input >= 256 px per side (tiny sources upscaled),
  edit models listed by `type=inpaint`, strict edit body (`quality`/`format`/
  `seed`/mask rejected -> dropped client-side).

### 1.20.0 — copy image to the clipboard

- New **Copy image** button everywhere you look at a picture: next to Download above the
  canvas, in the full-size viewer bar, in the library thumbnail hover strip and in the image
  details panel. One click puts the pixels on the clipboard so Ctrl+V drops it straight into
  an X/Twitter post, Discord, Slack, a document or any image editor.
- Images are normalised to PNG on the way (browsers only accept PNG on the image clipboard),
  so WEBP and JPEG outputs copy the same way as PNG.
- New store helpers `copyImageToClipboard(src, message)`, `copyCanvasImage()`,
  `copyInfoImage()`, `copyLibraryImage(item)`; honest error toast when the browser has no
  async clipboard image support, pointing at Download instead.

### 1.18.3 — cost beside the model name in Compare

- Each card in the Compare view now shows the price of that image next to its model name
  (`muse-image $0.02`, `luma-uni-1 $0.05`, `luma-uni-1-max $0.12`), resolved from the model
  catalogue and the settings the image was actually generated with. Reference card included.
- Compare items now carry their saved `settings` through every path (library pick, same-prompt
  reload, batch/generate/variation/chat results) so the price reflects the real resolution /
  quality tier instead of the catalogue default.
- New store helper `assetCostLabel(rec)`; hidden when a model has no catalogue price.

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
projects (collections), comparison, export and the model selector.
