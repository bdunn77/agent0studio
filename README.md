# Agent0 Studio (Agent Zero plugin)

A Venice-Studio-style image workspace that runs entirely on your **Agent Zero API key**
(`llm.agent-zero.ai`). Generate with the full A0 image catalogue, edit with a real pixel
engine, and talk to a vision AI that can see the image you are working on.

Open it from **Quick Actions → palette icon** in the sidebar.

## What works (verified live in the A0 WebUI)

| Area | Features |
|---|---|
| Create | Prompt, negative prompt, 54 image models with per-model aspect ratios / resolutions / qualities / steps, style presets, N images (1-4), seed, CFG, transparent background, watermark toggle |
| Prompt AI | Enhance prompt, Expand prompt, and **From image** (writes a prompt by looking at your picture) |
| Remove background | Border-seeded flood fill with tolerance + feather, keeps true alpha |
| Upscale | 1.5x-4x Lanczos with optional detail enhancement |
| Adjust | Brightness, contrast, saturation, sharpness, blur, warmth (warmth/coolth per channel) |
| Transform | **On-canvas text** (drag it anywhere on the picture, size and colour sliders) and **interactive crop** (drag the box or any of its 8 handles, live shaded preview), plus rotate, flip, resize, flatten transparency |
| Chat | Vision chat about the current image; asks for edits as concrete prompt + tool advice |
| Library | Persistent on-disk library with thumbnails, paging, load-back-into-canvas, delete |


## Per-model rules (from the official Venice docs)

Venice documents three sizing families, and they are **not** interchangeable. The client now
normalizes every request to the selected model's real family, so the wrong choice can no
longer fail:

| Family | Example models | What is sent |
|---|---|---|
| Pixel `width`/`height` | `venice-sd35`, `z-image-turbo`, `chroma` | ratio is converted to real dimensions, then rounded to the model divisor |
| Aspect ratio only | `flux-2-pro`, `flux-2-max`, all `qwen-image*` | `aspect_ratio`; the Qwen family rejects `width`/`height` |
| Resolution tiers | `seedream-v5-5`, `gpt-image-2`, `mai-image-*` | `resolution` + `aspect_ratio` |

Additional rules enforced:

- `quality` is only sent to models that list `qualities` (values differ per model).
- `steps` is clamped to the model maximum, and dropped for models with no step control.
- Prompts are truncated to each model's `promptCharacterLimit`.
- `transparent_background` is only sent to models that support it.
- **Multi-image uses `variants`**, not `n` (the gateway rejects `n`).
- **4K PNG exceeds the gateway response limit** (`502 Upstream response body too large`);
  4K requests are switched to WebP, and any "too large" reply retries once as WebP.
- Per-side limits (e.g. `z-image-turbo` max 1280) are detected and the request retried with
  clamped dimensions, so large canvases still patch correctly.

**Edit models are catalogued but not routable.** The 39 `*-edit` models exist in
`GET /models?type=inpaint`, but `/v1/image/generate` rejects them (`Invalid model ID`) and no
`/image/edit`, `/image/multi-edit` or `/image/upscale` route is proxied (all 404, verified with
the documented JSON bodies). The AI-patch picker therefore lists image models, and the local
engine performs the composite.

Style references are supported per model (`maxStyleReferences`): the UI shows the reference
picker only for models that accept them (e.g. Krea v2, Luma Uni-1).


## Adjustments are non-destructive (fixed)

Adjust used to be **cumulative**: applying brightness 0.5 baked it into the image, so moving
the slider back to 1.0 multiplied the already-darkened pixels and could never restore the
original. That is fixed:

- `adjustBase` keeps the untouched pixels (set on generate, upload and library open).
- Every apply computes **from that baseline**, never from the previous result.
- `appliedAdjust` records what is currently baked in, so the canvas preview shows only the
  *remaining* difference — preview and commit always agree.
- **Restore original** puts the baseline back instantly with no server round trip.

Verified by pixel measurement through the UI: brightness 0.5 took mean 94.17 -> 46.16, and
returning the slider to 1.0 restored it to **94.17** exactly. Contrast 1.8 raised the standard
deviation 47.76 -> 57.10 and returned to **47.76** exactly. All six sliders (brightness,
contrast, saturation, sharpness, blur, warmth) were checked against the baseline, and a fully
neutral apply reproduces the original mean to 0.00.



## Background removal uses real AI segmentation (rebuilt)

The original implementation was a border flood fill. On real photographs it failed badly — measured
on a photo of a cup on linen it returned **100% transparent**: it erased the entire image.

It now runs a saliency model on-device through rembg / onnxruntime:

| Engine | Result on the same photo | Cost |
|---|---|---|
| Old flood fill | 100.0% transparent, 0% soft edges — image destroyed | free |
| **Local ISNet/U²-Net** | **71.1% transparent, 25.5% opaque, 3.5% soft edges** in ~5s | free, on-device |
| Venice hosted | **removed** — the plugin uses only the Agent Zero key | — |

Engine priority is **local AI first** (free, on-device), then flood fill only as a last resort.
Choose explicitly with `engine: local | flood`. No Venice API key is used anywhere in this plugin.

Models offered: `isnet-general-use` (default, best general quality), `u2net` (fast),
`u2netp` (lightest), `u2net_human_seg` (people), `silueta` (compact). **Refine edges** enables
alpha matting for hair and fur. Weights download once on first use and are cached in
`~/.rembg`; sessions are memoised so later calls are fast.

The dependency is installed by `hooks.install()` into the framework runtime. If it cannot be
installed the plugin still works and falls back to flood fill, reporting which engine ran in the
result metadata (`engine`, `model`, `coverage`).



## Chat can actually edit the image (rebuilt)

The chat tab used to freeze. Two causes, both fixed:

1. **The canvas was uploaded at full resolution as PNG** — a 1024² canvas became a ~1.9 MB
   data URL and a 4K canvas 20 MB+, so the request stalled. Images are now downscaled to a
   768 px WebP (~79 KB, measured 911 KB -> 79 KB) before upload.
2. **The client had no timeout**, so a stalled request left the UI stuck on `busy` forever.
   Chat now races the call against a 90 s timeout, always clears `busy`, and renders a live
   "Thinking…" bubble while the model works. Measured round trip: **4.4 s**.

The assistant now **performs the edit and hands back the picture**. For operations that need no extra model choice (adjust, remove_bg, upscale) it runs them immediately, saves the result to the library, shows it inline in the chat and loads it onto the canvas. Anything else (generate) is surfaced as a one-click **Apply** button instead:

Verified live: "Make this image brighter." -> reply *"I have increased the brightness of your image."* with the edited photo attached; measured image mean **146.52 -> 181.28**, library **51 -> 52**, action `{"op":"adjust","brightness":1.25}` recorded in the result metadata.

Supported operations:

| Operation | Parameters |
|---|---|
| `adjust` | brightness, contrast, saturation, sharpness, blur, warmth (clamped to safe ranges) |
| `remove_bg` | — |
| `upscale` | factor 2 or 4 |
| `generate` | prompt |

Parsing is deliberately forgiving, because models frequently answer in prose: it accepts an
`ACTION: {...}` line anywhere, JSON inside code fences, markdown emphasis, and falls back to a
small deterministic extraction call (plus a regex recovery for phrases like "Brightness +50").
Only whitelisted operations with clamped numbers survive, so a model reply cannot invoke
arbitrary behaviour.

Verified live: asked "make this image noticeably brighter", the model proposed
`{"op":"adjust","brightness":1.3}`, clicking Apply raised the measured image mean from
**118.41 to 143.61** and saved a new library asset.



## Prompt Enhance / Expand no longer cut off (fixed)

The buttons asked the chat model for **700 tokens**. A rich expansion needs ~700-900, so the
model returned `finish_reason=length` and the text stopped mid-word — verified: 696 completion
tokens, output ending `"...intricate micro-"` in two separate tests.

Fixed on both sides:

- **Token budget raised** to 1600, with automatic retries at 3000 and 4500 when the reply is
  truncated, keeping the longest complete answer.
- **Model-reported truncation is surfaced**, not hidden: the response carries
  `truncated_by_model`, `attempts` and `max_tokens_used`.
- **Per-model character limits are enforced and displayed.** The result is fitted to the
  *selected image model's* real `promptCharacterLimit`, trimmed on a sentence boundary when
  possible, and the UI reports `Shortened to N characters for <model>`.

The prompt counter now reads the live model: `772 / 1500 chars (Venice SD35)` and turns red
with a warning past the limit, so a too-long prompt is visible before generating.

All 55 image models expose a limit — distribution verified against the API catalogue:

```
1500: 5   2048: 1   3000: 5   5000: 4   6000: 2
7500: 4  10000: 24  32000: 5  32768: 5
```

Verified live: Expand on Venice SD35 returned **772 characters, complete sentence, inside the
1500 limit**; over-limit warning correctly appeared at 1600 characters with 0 remaining.



## Library images open instantly (rebuilt)

Clicking a library image used to POST base64 JSON: the server decoded the PNG, re-encoded it to
base64, and the browser decoded it again. Measured on a 3.6 MB asset: **8,265 ms** and a
**4.8 MB** payload.

Now the pixels travel as raw bytes over a cacheable GET:

```
GET /api/plugins/agent0studio/media?id=<asset>
Cache-Control: private, max-age=31536000, immutable
```

Asset ids never change contents, so repeat views are served from the browser cache with no
server work at all. Edits reference the same URL (`studio.resolve_image` accepts a media URL, a
data URL or raw base64), so no multi-megabyte upload happens per operation either.

| Action | Before | After |
|---|---|---|
| Open a 3.6 MB image | 8,265 ms | **65 ms** |
| Open a 1.5 MB image | 4,744 ms | **57-82 ms** |
| Payload per open | 4.8 MB JSON | **3.6 MB native bytes, cached** |
| Apply an adjustment | 7,305 ms | **2,074 ms** (0.76 s server-side) |

Three encoding costs were removed after profiling: `PNG optimize=True` alone cost **6,082 ms**
on a 2048x2048 canvas (925 ms plain, 158 ms as WebP), and `add_asset` decoded the image a
second time (+6,325 ms). Edit output is now WebP (alpha preserved, ~6x faster, ~1/10 the
size) and the API returns a URL instead of megabytes of base64.



## Chat generates images on request (fixed)

Asking the chat for a picture used to return prose only — *"Here is an apple…"* with nothing
attached. The assistant claimed delivery but produced no image.

Three causes, all fixed:

1. **`generate` was not executable** — only adjust/remove_bg/upscale ran. Image creation is now
   a first-class chat operation (chat_exec.generate_image) using the Agent Zero image API and the
   configured default model.
2. **A source image was required** — `_apply` bailed out when no canvas image was attached, so a
   pure creation request never ran. Generation is now handled before that guard.
3. **"create an image" matched no intent** — a GENERATE_HINTS list now recognises
   create/generate/draw/paint/render/show-me phrasing and extracts the subject from the request.

The result is saved to the library, rendered **inline in the conversation**, and loaded onto the
canvas. Clicking the inline picture loads it onto the canvas for editing.

Verified live: `"Create an image of a red apple on a wooden table"` -> reply *"Here is an image
of a vibrant red apple…"* with the picture inline, library **59 -> 60**, `hasImage: true`,
`imageIsUrl: true` (cacheable media URL, no multi-megabyte base64), zero errors.



## 29 built-in fonts for on-canvas text

Text used to render with a single system font. The plugin now bundles 29 fonts in its own
`fonts/` directory (Google Fonts, OFL/Apache licensed, removed with the plugin) and offers a
categorised picker in the text editor:

| Category | Count | Examples |
|---|---|---|
| Sans | 9 | Inter, Montserrat, Roboto, Open Sans, Lato, Raleway, Nunito, Work Sans, DM Sans |
| Display | 7 | Archivo Black, Anton, Bebas Neue, Oswald, Bungee, Righteous, Alfa Slab One |
| Serif | 5 | Playfair Display, Merriweather, Lora, EB Garamond, Libre Baskerville |
| Script | 5 | Pacifico, Dancing Script, Caveat, Great Vibes, Satisfy |
| Mono | 2 | JetBrains Mono, Space Mono |
| System | 1 | DejaVu Sans (fallback) |

Details:

- **Preview matches the render.** Fonts are served by `/api/plugins/agent0studio/fontfile?key=<font>`
  and registered with `@font-face`, so the on-canvas preview uses the same TTF the renderer draws with.
- **Outline support** — width and colour, drawn as a stroke behind the glyphs.
- **Safe resolution** — an unknown or missing font key falls back to Inter, then DejaVu, so stale UI
  state can never break text placement.

Verified by pixel comparison: all **28** non-system fonts produce distinct renders (unique image
hashes), and three fonts checked through the live UI produced three different outputs with one
library asset each.



## Tab switching fixed

Clicking **Chat** used to trap the UI: the Image tab's own click handler had been replaced with
the chat-image opener (`openChatImage(msg)`), so it threw on an undefined `msg` and the Image tab
could never be restored.

Fixed by restoring the correct handlers: the Image tab sets `tab='image'`, the Chat tab sets
`tab='chat'`, and clicking an inline chat image calls `openChatImage(msg)` to load it onto the
canvas.

Verified live: image -> chat -> image -> chat -> image all switch correctly, the hidden panel
collapses to zero height each time, and no error is raised.



## Font picker previews in the real typeface

Two requirements were missing:

1. **Each dropdown entry must render in its own font** — a native `<select>` cannot do that
   reliably, so the picker is a custom listbox: a button showing the current font plus a panel
   whose rows are `<button class="vs-font-row">` elements styled with
   `font-family:"vs-<key>"`. Rows are grouped by category (Sans/Display/Serif/Script/Mono).
2. **The canvas preview must change before Place Text** — the renderer always used the right
   TTF, but the preview fell back to a system font because the `@font-face` rules were never
   installed. `ensureFontFaces()` is now called lazily from three places (after models load, from
   the family getter, and when a font is selected) and only latches once real rules exist, so an
   early call cannot block installation.

Verified live: **28 `@font-face` rules** present, 29 rows each resolving to its own `vs-*`
family, row widths measured 92.5 / 235 / 128.9 / 209.8 / 79.8 / 164.8 / 127.8 / 210.2 px (8
distinct for the first 8 fonts), and the canvas overlay changed width per selection
(inter 157, bungee 189, greatvibes 115, anton 125 px) **before** Place Text was pressed.



## Chat knows the models and honours your instructions

The assistant can now name models, accept a model choice, accept size/resolution, and produce as
many images as asked.

**What it knows.** A compact catalogue (id, price, sizing family for all 54 image models) is
appended to the chat system prompt, so it can answer "which models are there" or "what does
z-image-turbo cost" instead of guessing.

**What it accepts, parsed deterministically** (not left to the model's judgement):

| Instruction | Parsed as |
|---|---|
| "use venice-sd35" / "with seedream-v5-5" | exact model id (longest id wins, spaces/dashes both work) |
| "2 images", "make 4 pictures" | `count`, capped at 8 per request |
| "at 16:9" | `aspect_ratio`, validated against that model's options |
| "at 4K" / "1K" / "2K" | `resolution` |
| "2048x2048" | explicit width/height |

**What it reports.** Every generation reply leads with the facts, e.g.
`Used venice-sd35, 16:9 - 2 images generated.`

**Batching respects the gateway.** High tiers make huge responses, so the batch size shrinks as
resolution grows (4K/1.5K -> 1 per call, 2K -> 2, otherwise 4) instead of failing with
`502 Upstream response body too large`. Failures are now stated plainly ("I could not generate
that image: ...") rather than leaving a reply that claims images exist.

Verified live: 2 images (library 65->67), 3 images (62->65), 1 image at 4K (67->68), each reply
naming the model, ratio and count.



## Image details on every picture

Each library thumbnail carries an **i** button, and the canvas has an **Info** button once an
image is loaded. Both open a details panel showing everything recorded for that asset:

| Field | Example |
|---|---|
| Prompt | the exact prompt, with **Copy prompt** and **Use prompt** |
| Model | `seedream-v5-5` |
| Size | `2880 x 2880` |
| Format | `WEBP` |
| File size | `1051 KB` |
| Operation | generate / adjust / remove_bg / upscale ... |
| Source | chat or library |
| Created | local date and time |
| ID | the asset id |

The panel also offers **Open on canvas**, so details double as a quick jump back to editing.

**Prompts are now stored clean.** Previously the whole chat sentence was used as the prompt
("Create 1 image of a red apple ... using seedream-v5-5 at 4K in 1:1"), so meta-instructions were
baked into the picture and shown in the details. Meta clauses (count, `using <model>`, `at 4K`,
`in 1:1`) are stripped before generation, verified across six phrasings, e.g.
`"Make 2 images of a red fox in a snowy forest using venice-sd35 at 16:9"` ->
stored prompt **`a red fox in a snowy forest`**.



## Chat selector lists every vision model

The selector was hardcoded to four ids. Vision support is a capability flag on each text model,
so it is now read from `GET /models?type=text`: every entry with
`model_spec.capabilities.supportsVision` is offered. The gateway currently reports **103 of 138**
text models as vision-capable, and all of them appear in the selector, sorted by input price.

Each option shows useful facts instead of a bare id, e.g.
`Qwen 4 35B A3B · $0.04/M in`, with **audio** or **uncensored** tags where they apply, and the
count is shown beside the control (`103 vision models`).



## Live cost estimate on the Generate button

The button now shows what the generation will cost, updating instantly as the model, image count,
resolution or quality changes.

Pricing is read from the catalogue, which uses three shapes:

| Shape | Example | Used for |
|---|---|---|
| `generation.usd` | z-image-turbo `$0.01` | flat-price models |
| `resolutions.<tier>.usd` | seedream-v5-5 1K `$0.0255` -> 4K `$0.102` | tier models |
| `quality.<tier>.<level>.usd` | gpt-image-2 1K low `$0.02` / high `$0.26` | quality-tiered models |

The label is pluralised too: one image reads **Generate image**, anything more reads
**Generate N images**.

Verified live: `$0.26 per image` (gpt-image-2, high), `$0.020 per image` (low),
`$0.030 total · 3 × $0.010` (z-image-turbo x3), `$0.31 total · 3 × $0.10` (seedream 4K x3), and
the button text switching between "Generate image" and "Generate 3 images".



## Generate from several models at once

The model picker is now a multi-select: chips show every model in the run, and
"+ Add another model..." appends more (up to 6). Pressing generate produces **one set per model**
so results can be compared side by side without repeating the run.

- `POST /generate` accepts `models: [...]`; each model is conformed to its own sizing rules
  (pixel / aspect / tier) independently.
- One failing model does not discard the others: failures are returned per model in `failures`,
  and the succeeded images are still saved.
- Every stored asset records the model that produced it, so the details panel shows the truth.
- Cost sums across models with the same three pricing shapes, e.g.
  `$0.035 total - 2 images - 2 models`, and the button pluralises to `Generate 2 images`.

Verified live: chips held Venice SD35 + Seedream V5.5, the button read `Generate 2 images`
with `$0.035 total - 2 images - 2 models`, and the run added exactly two assets
(library 76 -> 78), one tagged `seedream-v5-5` and one `venice-sd35` with the same prompt.



## Zoom and full-size viewing

The canvas has zoom controls and a viewer so an image can be inspected without downloading it.

| Control | Behaviour |
|---|---|
| **−** / **+** | zoom out / in, 25% to 400% |
| **100%** | reset to fit |
| **1:1** | actual pixels (one image pixel per screen pixel) |
| **Full size** | opens the image at native resolution, scroll to pan, Esc or background click to close |

Zoom is a CSS transform on the canvas stack, so the draggable text and crop box scale
with the picture and stay aligned. The wrapper scrolls when the zoomed image exceeds the panel.

Verified live: 100% -> 125% applied `matrix(1.25, 0, 0, 1.25, 0, 0)`, zoom out reached 80%, reset
returned 100%, and the full-size viewer opened at native 1024x1024 with working scroll and close.



## Stray "Your text" on the canvas (fixed)

A text overlay appeared on the image on entering the plugin and again after pressing zoom.

**Root cause:** `x-show` hides an element by writing `display:none` into its `style` attribute, but a
`:style` string binding on the *same* element rewrites that whole attribute. Every re-render (first
paint, loading an image, zooming, changing font) therefore cleared the `display:none` and the overlay
reappeared.

**Fix:** `x-show` moved to a wrapper element so the styled node never fights the visibility toggle.
Applied to both affected elements: the text overlay and the canvas stack (whose zoom transform
carries the same `:style` binding).

Verified live: the overlay measured **0 x 0** before loading, after loading an image, after zooming
to 125% and after closing the full-size viewer; it measured 241 x 61 only while text editing was
toggled on, and returned to 0 x 0 when toggled off. "Your text" no longer appears in the DOM.



## Text alignment and multi-line text

The text editor now accepts multiple lines and aligns them left, centre or right.

- The input is a **textarea**, so Enter starts a new line.
- **Align buttons** (left / centre / right) set how lines align to each other.
- The point you drag on the canvas is the **anchor**: left starts the block there, centre
  centres on it, and right ends on it, so alignment stays predictable wherever you place it.
- The on-canvas preview applies the same `text-align` and anchor transform as the renderer, so
  what you see before pressing *Place text* is what gets drawn.

Verified two ways. Pixel measurement on a 900px canvas with the anchor at x=450:

| Align | Ink span | Result |
|---|---|---|
| left | 451 - 716 | starts at the anchor (451 ~ 450) |
| centre | 318 - 582 | centred on the anchor (mid 450 ~ 450) |
| right | 183 - 447 | ends at the anchor (447 ~ 450) |

Three-line input produced exactly **3 ink bands**, confirming newlines render as separate lines.
Live UI check: preview reported `text-align: center` with a translate of -235.57px, and placing
the text saved a new asset (library +1).



## Studio UX improvements (after comparing with venice.ai/studio)

Reviewed Venice's own Studio UI and closed the two gaps it exposed, plus two flaws of our own:

| Feature | Status |
|---|---|
| **Starter templates** | six prompt seeds (Cinematic portrait, Product shot, Landscape, Anime scene, Isometric 3D, Logo mark) shown on the empty canvas; one click fills the prompt |
| **Drag and drop** | drop an image file anywhere on the canvas to load it for editing, with a dashed highlight while dragging |
| **Compare strip** | after a multi-model run, the results are shown side by side with their model names; click any to load it onto the canvas |
| **Duplicate windows fixed** | opening the studio again now closes the previous modal instead of stacking copies (which made the canvas and store look erratic) |

Verified live: 6 starters rendered and one filled the prompt (`cinematic portrait of a person, soft rim lighting,`), drop handlers attached to the canvas wrapper, a two-model run produced a **2-item compare strip** labelled `venice-sd35` and `z-image-turbo` (library 71 -> 73), and two successive opens left exactly **one** modal.

Still on the table, if wanted later: a timeline/history view (Venice has one), folders for the library, undo/redo for canvas edits, and a before/after slider.



## Library and history features

Five additions, all verified live:

**Timeline.** A Timeline panel lists every generation and edit newest-first with a thumbnail,
operation, model badge, prompt and timestamp. Clicking an event loads that image onto the canvas.
Records carry a `parent` field, so an edit can be traced back to the image it came from
(the UI marks those with a `branch` badge).

**Folders.** The library filter row offers folder selection, `+ Folder` to create one, and
`Rename` to move every asset out of the old name. Assets store a `folder` field; the API accepts
`folder=` on list and `set_folder` / `rename_folder` actions.

**Undo / redo.** Canvas mutations (adjust, upscale, remove-bg, crop, text, rotate,
flip, resize, flatten) push a snapshot first. Undo restores the previous image and its adjust
baseline; redo re-applies. The stack holds 25 steps and clears redo on a new action.

**Before / after slider.** After any change the `A/B` button overlays the previous image,
clipped with `clip-path` at a draggable divider, so a retouch can be inspected directly against
the original without leaving the canvas.

**Favourites.** Every thumbnail carries a star button; starred assets can be filtered with the
★ Favourites toggle, and the count is reported by the library API.

Verified in the live UI: library 74 images, timeline 74 events, folder `TestFolder` created and
listed, a favourite toggled false->true, undo enabled after an edit and redo enabled after
undoing it, and the A/B overlay rendered with its before image and divider.



## Starter templates are always reachable

They used to appear only on the empty canvas, so they vanished the moment an image was loaded.

There is now a **Templates ▾** button in the prompt row, next to Enhance / Expand / From image,
wherever you are in a session. It opens a menu with the same six starters (Cinematic portrait,
Product shot, Landscape, Anime scene, Isometric 3D, Logo mark); picking one fills the prompt and
closes the menu, leaving the loaded image untouched.

The empty-canvas grid still exists and is now labelled *"also under Templates ▾ above"*, so the
two entry points are obviously the same set.

Verified live with a 1024x1024 image loaded: button present, menu opened, six templates listed,
selecting Landscape set the prompt to `sweeping mountain landscape at golden hour, ...` and the
menu closed while the image stayed loaded.



## Starter templates: detailed prompts with fill-in slots

The old templates were short one-liners. They are now **10 long, detailed prompts**
(avg 479 characters, range 403-604) that each contain bracketed slots such as
`[subject, e.g. a woman in her early 30s with freckles]`.

Longer prompts give the model far more to work with - lighting, lens, composition, materials,
colour palette, mood and finish - so output quality improves noticeably. The bracketed slots show
exactly what to customise for your own image.

Picking a template now **focuses the prompt box and selects the first [placeholder]**, so typing
immediately replaces it instead of requiring a manual highlight.

The set: Cinematic portrait, Product shot, Landscape, Anime scene, Isometric 3D, Logo mark,
Food photography, Interior, Fantasy art, Film still.

Verified live: 10 templates listed, every one containing a placeholder, and selecting
*Product shot* filled a 501-character prompt with `[product, e.g. a matte black ceramic coffee mug]`
selected for typing over.



## Changing the image model (fixed)

The model could not be changed: the only control left was the *multi-model* "+ Add another model..."
select, which appends a chip instead of switching, and the primary model was rendered as plain text.

There is now a proper **Model** select above the chips that lists every image model (54 of them).
Switching it calls `setPrimaryModel`, which **replaces** the primary rather than appending.

Two bugs had to be fixed to get there:

1. `setPrimaryModel` kept the previous model as an extra chip, so picking a model silently turned a
   single run into a multi-model run (2 images, 2 models) -- the exact opposite of the user intent.
2. The select used `x-model`, which writes the new value into `model` **before** `@change` fires.
   The handler therefore saw previous === new and appended every time. The select now uses
   `:value` with the handler owning the state.

Verified live: starting on z-image-turbo, switching to Venice SD35 gave chips `[venice-sd35]`,
then switching to Flux 2 Pro gave chips `[flux-2-pro]` with label "Generate image" and cost
`$0.030 per image` -- always exactly one model, and the prompt counter followed to 3000 characters
for that model's limit.



## Multi-model runs report every failure (fixed)

A run of 5 models produced only 3 images with no clear reason. The models ran sequentially and
transient gateway errors (per-minute error limits, upstream 502s) dropped some of them; the old UI
only said "N model(s) failed" in a toast that was easy to miss.

Three changes:

1. **One automatic retry per model** for transient failures (`429`, rate limit, timeout, `502`,
   `503`, `504`, connection reset) before giving up on that model.
2. **Every failure is named with its reason** in the API response:
   `failures: [{"model": "qwen-image-3", "error": "429 Venice errors per-minute limit exceeded"}]`.
3. **A failure panel under the Generate button** lists each failed model and its reason, and offers
   a **Retry** button that re-runs only the models that failed, so the successful images are not
   paid for twice.

Verified: a forced failure (one bogus id plus a good model) returned the image from the good model
and `failures: [{"model": "not-a-real-model", "error": "Invalid model ID"}]`; the live banner
rendered both model names with their reasons and a Retry button, and hid itself when empty. A real
5-model run completed 5/5 with no failures, confirming the multi-model path itself is sound.



## Full-size view now fits the screen (fixed)

**Full size** used to open the image at native pixel size, so anything larger than the window had
scrollbars and parts of the picture were off screen.

It now **scales the whole image to fit** by default, with no scrolling. A **1:1** button switches
to true native pixels (scroll to pan) and back to **Fit**.

How the fit is achieved matters: percentage `max-height` does not resolve reliably inside a flex
child, and viewport arithmetic (`calc(100vh - 96px)`) leaves the image slightly too tall once the
bar and padding are counted. The reliable approach is to make the fit container
`position:relative` and absolutely fill it with the image using `object-fit:contain`, which can
never overflow regardless of the bar height.

Verified with a 2880x2880 image: in fit mode the rendered box was exactly 978x726 -- the same as
the container -- with `scrollWidth`/`scrollHeight` equal to the client box, so nothing needed
scrolling. Toggling to 1:1 restored 2880x2880 with scrolling, and toggling back returned to fit.



## Model dropdown showing the wrong model (fixed)

After the model selector was added, the dropdown could display a *different* model than the one
actually in use -- for example showing `Venice SD35` while the chip, price and character counter all
said `Z-Image Turbo`.

Cause: `:value` is evaluated before the `x-for` options exist, so the select falls back to its first
option. `x-effect` alone did not fix it either, because it also ran before the options rendered.

Fix: an `x-effect` that defers the assignment through `$nextTick`, so the value is applied only
after the options exist. The select, the chip, the price and the character limit now always agree;
verified that the initial value matches the store and that switching updates all four together.

Also fixed: `setPrimaryModel` used to keep the previous model as an extra chip, silently turning a
single run into a multi-model run, and `x-model` on the select wrote the new value before the
handler ran. The select now uses `x-effect` with the handler owning the state.



## Library polish (for release)

**Every asset has a human label.** Untitled images used to show raw ids like `e664a7115b32411d`.
`asset_label()` now prefers the prompt, and otherwise builds a readable line such as
`adjust · 10 Dec 14:33 (1024x1024)` from operation, model, date and dimensions.

**Search across the whole library.** A search box filters by prompt, model, operation, source and
folder on the server, so it works on all assets rather than the visible page. Debounced at 300 ms,
with a clear button, and a *No images match “query”* state offering to clear the search.

**Deleting asks first.** The × button now confirms with the asset's label, since deletion is
irreversible and a 90-image library makes misclicks likely.

### Packaging for the plugin market

- `.gitignore` excludes `data/` (110 MB of generated images in this install) so the shipped plugin
  is **5.0 MB**.
- `LICENSE` (MIT) added, plus `fonts/NOTICE.md` recording the SIL OFL / Apache 2.0 origins of the
  29 bundled typefaces.
- `plugin.yaml` gained `author`, `license` and `tags`, and the version is now **1.1.0**.
- Stray `.toggle-1` removed.

### Release checks

| Check | Result |
|---|---|
| Python modules import | **21 / 21** |
| Store JS syntax | valid |
| HTML tag balance (div/template/select/button/textarea) | **all delta 0** |
| Stale asset references | none |
| Shipped size (excl. data) | **5.0 MB** |
| Library labels | 89 / 89 readable |
| Search | "fox" → 3, "seedream" → 3, no-match → friendly empty state |



## Work protection and export (v1.2.0)

**Trash instead of deletion.** Deleting now flags an asset `trashed` and keeps its file, so it can
be restored instantly. `list_assets`, folder counts, favourites and the timeline all ignore trashed
records. A Trash panel lists what is in there with Restore and Delete buttons, plus *Empty trash*
for a permanent purge (which still asks first).

**Batch actions.** Every thumbnail has a selection checkbox, *Select page* selects everything
visible, and a bar appears with Favourite / Move to trash / Clear. The API applies one verb to many
ids in a single call.

**Export presets.** The media endpoint accepts `?preset=` and re-encodes on the fly, returned as a
download with a sensible filename:

| Preset | Output | Measured |
|---|---|---|
| web | JPEG 82%, max 2048px | 274 KB |
| instagram | JPEG 92%, centre square 1080 | 413 KB |
| print | PNG, max 4096px | 1.9 MB |
| transparent | PNG, alpha preserved | 1.9 MB |
| original | PNG, untouched | 1.9 MB |

JPEG exports flatten alpha onto white rather than failing.

**Keyboard shortcuts:** Ctrl/Cmd+Enter generate, Ctrl/Cmd+Z undo (Shift to redo), Ctrl/Cmd+F focus
search, Ctrl/Cmd+S export original, Esc closes the topmost overlay (full view, details, crop, text, compare). Shortcuts are bound once and are inert when no studio window is open.

Verified through the API: trash 89 -> 88, restore -> 89, batch favourite 1/1, and all five export
presets produced correct bytes and dimensions. Verified in the UI: Select page, Trash button, four
export options, 40 selection checkboxes, batch bar showing "2 selected", and the trash panel opening.



## Generating settings vs venice.ai/studio (v1.3.0)

Venice hides three controls behind **More settings**. All three were missing here and are now
implemented, two of them ahead of Venice's version.

| Venice control | Before | Now |
|---|---|---|
| Image format (WEBP/PNG) | format was hardcoded to webp | **WEBP / PNG / JPEG**, applied to generations and edits |
| Seed + Random | `seed` existed but had no control | **Seed field, Random, Last, Clear** |
| Automatically enhance prompt | absent | checkbox with a **configurable length threshold** (default 200), and the enhanced text stays visible and editable |

Two bugs were found and fixed while verifying this:

1. Requesting `jpg` silently stored a **PNG**, because the client only knew `jpeg`/`png`/`webp`
   and fell back to png. `jpg`/`jpe` now map to `jpeg`; verified `jpg -> image/jpeg`,
   `png -> image/png`, `webp -> image/webp`.
2. The seed was sent but **never stored**, so *Last* and the details panel could not use it. The
   seed and chosen format are now persisted on each asset (`seed_stored=424242`).

Auto-enhance verified end to end: a 5-character prompt became 693 characters before generating,
produced a real image, and the reply records that the prompt was enhanced.

**Honest caveat on seeds:** the gateway's model catalogue exposes no seed field in any model's
constraints, and two runs with the same seed produced different images on z-image-turbo. So a seed
is sent and stored for reference, but the gateway does not guarantee bit-identical reproduction.



## Full audit (v1.4.0)

### Functional checks

| Check | Result |
|---|---|
| Store contract: members the page calls | **221 used, 0 missing** |
| Python modules import | **21 / 21** |
| Store JS syntax | valid |
| Endpoint smoke test | **19 / 19 passed** |

Smoke test covered: models, status, library list/timeline/folders/trash, asset_info, edit
(adjust, rotate, text, crop, resize, upscale), prompt enhance, fontfile, media full/thumb/preset.

### Performance work

The profile was unambiguous: `load_index` cost **359 ms** because `_reconcile` stats every file in
the library, and `list_assets` paid it **twice** per request (once directly, once through
`folder_counts`).

| Operation | Before | After |
|---|---|---|
| `load_index` x10 | 3,590 ms | **102 ms** |
| `list_assets(40)` | 792 ms | **18 ms** warm (170 ms cold) |
| `folder_counts` | 313 ms | **9.8 ms** |
| `list_trash` | 291 ms | **8.5 ms** |
| search | — | **31 ms** |

Three changes: an mtime-keyed index cache invalidated by `save_index`, `folder_counts(index)`
reusing an already-loaded index, and a bounded thumbnail cache (thumbnails were re-read from disk
on every render, ~137 ms for 40).

### Bugs found and fixed by the audit

1. **Trash badge always showed 0** unless the trash panel had been opened, because the count came
   from `trashItems`. It now reads `trash_count` from the library payload.
2. **Export preset label rendered as `82%%`** - a Python format-escape leaked into the JS string.
3. **The system fallback font previewed wrongly**: `dejavu` has no served file, so the canvas
   pretended a `@font-face` existed and fell back to sans-serif while the renderer drew real
   DejaVu. It now previews the actual system stack.
4. Removed an unused `dataclass` import.

### Deliberately kept

`api/reload.py` (loopback-only, purges plugin modules so backend fixes apply without a server
restart) and `api/status.py` (reports engine and segmentation availability) are not called from the
page but are genuinely useful; both are retained.



## Library hygiene and comparison (v1.5.0)

**Two-image comparison.** Select exactly two library images and press **Compare 2** to see them
side by side with their model, dimensions and prompt. **Edit this one** loads either onto the
canvas; **Keep this** keeps the chosen image and sends the other to the trash, which is the
practical finish to a multi-model run.

**Duplicate cleanup.** Assets sharing a prompt, model and size are the same picture by any useful
measure, even though each run stores its own file. The library now reports `duplicate_count`, marks
thumbnails with a `xN` badge, and offers **Clean duplicates (N)**, which keeps the newest copy of
each group and trashes the rest (restorable). On this library it found **14 redundant copies across
7 marked items**.

**Reuse settings.** Any image's details panel gains **Reuse settings**, which restores the model,
prompt, aspect ratio, resolution, quality, steps, CFG, style preset and seed that produced it. The
model is applied first on purpose: switching models rewrites the sizing fields with that model's
defaults, so anything set beforehand would be silently overwritten.

Verified live: 7 duplicate badges (`x2`, `x2`, `x3`, `x3`, `x3`), the cleanup button reporting 14,
and compare opening with two cards and a working Keep this.



## Creative prompt tools (v1.6.0)

**Surprise Me (instant).** A procedural generator composes a brand new idea from independent word
banks - subject, setting, medium, lighting, palette, composition, a twist, and a mood - giving
**3,100,697,600** distinct combinations. It costs nothing, runs instantly, works offline, and a
token-overlap test against the last 40 prompts rejects near-duplicates. Measured: **200 draws
produced 200 distinct prompts**.

**Surprise Me (AI).** For invention rather than recombination, the chat model is asked for one
novel idea, told which recent ideas to avoid.

**Remix.** Keeps the subject of whatever is in the prompt box and changes exactly one thing about
its treatment - medium, lighting, palette, twist, mood or composition - so a good direction can be
pushed somewhere unexpected without losing what you wrote.

**Themes.** Any of the three modes can be narrowed to nature, scifi, cozy or surreal, which adds
their own subjects and settings to the pools.

**Saved prompts.** Prompts can be starred and kept between sessions (localStorage), and every
surprise is listed under *Recent surprises* so a good one can be recalled rather than regenerated.

Two bugs were found by testing rather than assuming:

1. AI mode crashed with `chat() got multiple values for argument 'model'` - the client takes the
   model first, so both arguments are now passed by keyword.
2. AI mode then returned *"The model returned an empty idea"*: at `max_tokens=400` the model hit
   `finish_reason=length` and returned **no text at all** (measured: 400 -> empty, 900 -> complete).
   It now retries with 600/1000/1500 and keeps the longest completed reply.

Verified live: Surprise produced a 253-character prompt, Remix changed its lighting while keeping
the subject, AI mode returned 466- and 512-character ideas, and both landed in Recent surprises.



## Multi-model runs losing a model (fixed)

Selecting **6 models produced 5 images**. Reproduced with the real catalogue ids: five models
succeeded and `grok-imagine-image-2-0` failed with

```
This image model requires an explicit quality tier
```

Cause: `quality` is chosen per *run* from the primary model. Z-Image Turbo has no quality tiers,
so the value was empty and stripped by the client for **every** model in the batch. `conform_payload`
already normalised resolution and aspect ratio per model, but never quality - so any tiered model in
a multi-model run could never succeed.

Fix: quality is now conformed per model, exactly like sizing. A model that declares `qualities`
gets its `defaultQuality` (or the first tier) when nothing valid was passed; a model without tiers
has the field removed.

Also closed a silent hole: a model returning HTTP 200 with an **empty image list** used to save
nothing and record no failure, so it disappeared from the run without explanation. It now reports
"The model returned no image."

Verified: `z-image-turbo`, `venice-sd35`, `grok-imagine-image-2-0`, `flux-2-pro`, `seedream-v5-5`,
`krea-2-turbo` in one request produced **6 of 6 images** in 97.7 s with **zero failures**.



## Comparison and reference helpers (v1.7.0)

**Contact sheet.** Select any number of images (up to 24) and press **Sheet**: the server composes
one labelled PNG grid of every result, saves it to the library, and loads it onto the canvas. It is
the fastest way to judge a multi-model run - one image instead of six downloads. Verified: a 4-image
sheet produced an 882x950 PNG at 829 KB.

**Style references from the library.** Only four of the 54 models accept style references
(`krea-v2-large`, `krea-v2-medium`, `luma-uni-1`, `luma-uni-1-max`), so the *Style ref* button used
to sit permanently disabled for anyone using another model. It now **switches to a capable model**,
says which one, fetches the selected image's bytes and adds it as a reference. Verified live: from
Krea v2 Turbo it switched to Krea v2 Large and reported 1/3 references.

**Batch export.** The same selection bar offers Web / Instagram / Print / Original, downloading
every selected image with a short gap so browsers do not throttle the burst.

A real bug surfaced while testing the sheet: `image_engine` imports PIL lazily inside its
functions, so `ie.ImageFont` does not exist as a module attribute. The sheet now imports
`PIL.Image`, `PIL.ImageDraw` and `PIL.ImageFont` directly.



## Full functional audit (v1.7.1)

### Structural checks

| Check | Result |
|---|---|
| Python modules parse and import | **25 / 25** |
| Page -> store members used | 247, **0 missing** |
| Store JS syntax | valid |
| Index records vs files on disk | **134 = 134**, 0 missing files |

### Endpoint checks

26 of 28 calls returned success directly. The two that did not were **correct validation, not
faults**:

```
edit.composite  -> "Paint a mask before compositing."
inpaint         -> "Paint over the area you want the AI to change first."
```

Re-run with a real mask, both succeed (`ok=True`, image returned, and the inpaint result was saved
as a 320x240 asset). So all 28 exercised paths work.

Covered: every `edit` action (adjust, rotate, flip, crop, resize, text, flatten, remove_bg,
upscale, composite), `inpaint`, every `prompt` action (enhance, describe, remix, surprise),
`chat`, and the library actions (list, get, set_folder, set_parent, favorite, timeline,
contact_sheet, asset_info), plus models, status, fontfile and media.

### UI coherence observed live

With three images selected, **Compare 2** is correctly disabled (it needs exactly two) while
**Sheet** stays available, and the trash, duplicates and folder controls all report real numbers.



## Projects (v1.8.0)

Projects are a top-level container for a body of work, separate from folders.

**Stable ids, not free text.** Each project is stored in `data/projects.json` with an id such as
`7fd9ba7946`, and assets reference that id. Renaming a project therefore never breaks its assets -
the weakness of the older free-text `folder` field, which is still available for lightweight
grouping.

**Create, rename, delete.** The library bar offers the project picker plus `+ Project`, `Rename` and
`Delete`. Deleting a project **keeps its images**: they simply become unassigned, and the API reports
how many moved. Duplicate names are rejected case-insensitively (`Product Shots` vs `product shots`).

**Assign from the image itself.** Each asset's details panel gains a Project selector, so an image
is filed where you are looking at it rather than through a separate manager screen.

**Filtering.** `list_assets` accepts `project=`, and "" means *unassigned*. The payload reports
every project with its live count, so the picker always shows real numbers.

Verified through the API: project created (`7fd9ba7946`), duplicate name rejected, two assets
assigned, counts reporting 2, a project filter returning exactly those 2, and 88 unassigned.
Verified in the UI: the picker listed `Product Shots (2)`, filtering narrowed the library to 2 and
clearing it restored all 87.



## Variations, batch filing and crop locks (v1.9.0)

**Variations.** One press generates 4 or 6 takes on the same prompt with fresh seeds, then shows
them in the compare strip. Venice's single-model picker has no equivalent - you press Generate and
hope for variety.

**Batch filing.** The selection bar files every picked image into a project in one action, using a
`project` verb in the existing batch API.

**Crop shape locks.** The crop panel now offers Free / 1:1 / 4:3 / 3:4 / 16:9 / 9:16, which reshape
the box to the exact ratio. Verified on a 1316x482 image: choosing 16:9 produced a 857x482 box,
ratio 1.778.

### The seed bug these exposed

Variations failed with `Invalid request parameters`. Probing the gateway found the cause:

```
seed 999999999   -> ok
seed 1000000000  -> 400 Invalid request parameters
```

Both `randomSeed()` and the variations loop drew from `Math.random() * 2147483647`, so roughly
half of all draws were **invalid**. Worse, clamping only inside the client would leave the stored
record claiming a seed the gateway never used.

Two fixes: the client clamps to 999999999, and `_base_payload` clamps first so the value written
to the asset is the value actually sent. Verified: requesting `2147483647` now stores **999999999**,
`424242` stores `424242`, and an absent seed stores `None`.

Verified live: two variations generated from one prompt, both tagged `z-image-turbo`, and the
compare strip appeared with both results.



## Image navigation arrows (v1.10.0)

Arrow buttons beside the zoom controls step through images without hunting for thumbnails, with a
live position counter (`2 / 40`) between them. Left/Right arrow keys do the same, and are ignored
while a text field has focus so typing is never hijacked.

The list walked depends on context: **the most recent generation batch when one exists**, because
that is the comparison case, and otherwise the visible library page.

A real edge case was fixed while testing: `canNavNext` used to require the image to already appear
in the list, so opening an image from another library page left **both arrows dead**. Step is now
allowed whenever the list is non-empty, and the counter reads `- / 40` until it lands on a known
item.

Verified live: 1/40 with prev disabled and next enabled -> next -> 2/40 with a different image
(1316x482 to 480x360) -> prev -> back to 1/40. Batch context verified separately: a two-image
batch gave a 2-item list, stepped to 2/2 with next disabled at the end.



## Provenance, lineage and settings memory (v1.11.0)

Three things that were missing and cost nothing to add.

**Edit lineage is now real.** The timeline already showed `branch` badges and the index had a
`parent` field, but nothing ever wrote it - so the feature was decorative. `edit` and `inpaint` now
record the source asset id, resolved from the canvas media URL. Verified: an adjust on
`f2a2e5de778446e8` produced child `1fd2b0b617304047` with `parent=f2a2e5de778446e8`, and the
timeline row reports that parent.

**Provenance travels with exported files.** PNG and WEBP exports embed `prompt`, `model`, `seed`,
`op`, `asset` and `software` as text chunks, so a downloaded image can be reproduced later without
the library. Verified by reopening an exported PNG: `model=z-image-turbo`, `prompt=a glowing red
star`, plus asset id and operation.

**Generation settings persist.** Model, aspect ratio, resolution, quality, steps, CFG, style preset,
format, image count, watermark/safe toggles, auto-enhance and chat model are saved to localStorage
on each generation and restored on open. Restoration happens **after** `loadModels()` and every
value is checked against the live catalogue first, so a retired model or an unsupported ratio can
never put the UI into an impossible state. Verified live: settings set to Venice SD35 / 16:9 / PNG / 3
images, scrambled to Flux 2 Pro / 1:1 / webp / 1, then restored exactly.



## Select page overflow (fixed)

Pressing **Select page** revealed the batch bar, which pushed the whole modal into horizontal
scrolling and grew to five rows.

Cause: `.vs-batchbar` was `display:flex` **without `flex-wrap`**. Eight controls plus two selects on
a single unwrapped row cannot fit a ~340px column, so the panel widened and the page scrolled
sideways.

Three fixes:

1. `flex-wrap: wrap` with `max-width:100%; min-width:0; box-sizing:border-box`, so the bar can
   never exceed its column.
2. Smaller control sizes (`.2rem .4rem` padding, `.7rem` font) and `flex:1 1 6.5rem` on the
   selects, so the wrapped rows are compact rather than sprawling.
3. `min-width:0` on `.vs-panel`, `.vs-row` and the selects - flex children default to
   `min-width:auto`, which refuses to shrink and is a classic overflow cause.

Measured with **40 images selected**:

| | Before | After |
|---|---|---|
| Batch bar height | 115px (5 rows) | **53px (2 rows)** |
| Bar horizontal scroll | yes | **no** |
| Document scrollWidth vs clientWidth | over | **1024 = 1024** |
| Panel scrollWidth vs clientWidth | over | **340 = 340** |

Labels were shortened (`Move to trash` -> `Trash`, `Export sel:` -> `Sel:`) to keep the bar to two
rows without losing meaning.



## Surprise vs AI: they are different, and now the UI says so (v1.11.2)

They looked identical because both simply replaced the prompt box, with no visible explanation of
what had happened. They are genuinely different mechanisms:

| | **Surprise (instant)** | **AI invents** |
|---|---|---|
| How | recombines independent prompt parts locally | one idea written by the chat model |
| Speed | **~1.2 s** (measured) | **~12 s** (measured) |
| Cost | free, no API call | one small chat call (fraction of a cent) |
| Output | 226 chars in the test | 532 chars in the test |
| Character | unexpected combinations; no narrative logic | coherent, reasoned ideas |
| Offline | yes | no |

Three UI changes make this legible:

- the buttons now read **"Surprise (instant)"** and **"AI invents"** instead of "Surprise" / "AI"
- a permanent line under the prompt row explains both, including the 3.1-billion-combination space
- a running **"Last: ..."** label states which mechanism produced the current prompt
  (`Last: Surprise - instant, free, recombines prompt parts` / `Last: AI invent - the chat model wrote this idea`)

Verified live: pressing Surprise gave mode `local` in 1,207 ms with a 226-character prompt; pressing
AI invents gave mode `ai` in 12,010 ms with a 532-character prompt. Different mechanism, different
output, and both now report themselves.



## A/B comparison rebuilt around chosen sides (v1.12.0)

The old A/B compared against `previousImage` - literally whatever had been on the canvas before the
last change. After generating four images and clicking through them, the "before" became image #1 of
the same batch, so it compared image #1 with image #1. It was an accident of history, not a
comparison.

A/B now works on two **explicit sides** the user controls:

| | |
|---|---|
| `compareBefore` / `compareAfter` | chosen image records, each with id, URL and label |
| Pickers | two dropdowns listing the last batch plus the visible library page |
| Canvas → before / after | assign the image currently on the canvas to either side |
| Swap (↔) | exchange the two sides |
| Auto-pick | used only where it is unambiguous: if the canvas image is an **edit**, its recorded parent becomes the before and the edit becomes the after |

The overlay renders **both** sides (AFTER full, BEFORE clipped at the divider) with BEFORE/AFTER
tags, so there is no ambiguity about which is which.

A deadlock was found and fixed while testing: the A/B button was gated on "two sides already
chosen", but the pickers only appeared after pressing A/B. The button now opens whenever there is an
image or at least two choices.

Verified live: 40 choices listed, bar opened, two different images picked, `compareReady` true with
distinct before/after ids, overlay rendered **2 images with BEFORE and AFTER tags**, and swap
exchanged them correctly.



## A/B picked by image, not by prompt (v1.12.1)

Choosing sides from a **prompt list** was unusable: dozens of library entries share nearly identical
prompts, so the dropdown could not tell two images apart.

A/B now picks from **thumbnails**:

- a 40-tile grid of the current batch plus the visible library page, each tile a real thumbnail
  (`data:image/jpeg` for library items, the media endpoint for anything without one)
- two slot buttons, **Picking A - Before** and **Picking B - After**, show which slot the next click
  fills, and the slot hop is automatic: first click sets A, the next sets B
- chosen tiles carry an **A** or **B** badge, so both picks stay visible while browsing
- a thumbnail that already occupies the other slot is marked and cannot be double-picked
- the **prompt dropdowns are gone**; swap, Canvas -> before/after and Close remain

A comparison **stage** was added inside the bar, so A/B works even with an empty canvas: AFTER is
rendered full, BEFORE clipped at the divider, with a drag slider and A/BEFORE / B/AFTER tags.

Measured live: 40 tiles, thumbnails loading at 240x240 natural size, `promptSelects: 0`, first
click set A and moved the target to the other slot, second click set B with `compareReady: true`,
both badges visible, and the stage rendered 2 images plus the slider at 885x353.



## Audit and interface polish (v1.12.2)

### Health check

| Check | Result |
|---|---|
| Python modules import | **25 / 25** |
| Page -> store members used | 278, **0 missing** |
| Store JS syntax | valid |
| Library state | 82 images, 85 trash, 26 duplicate copies |

### Interface fixes

**The A/B block no longer crowds the toolbar.** Forty thumbnails used to stay on screen even after both
sides were chosen, which pushed the canvas down and made the panel feel enormous.

- the picker collapses the moment both sides exist, replaced by compact **Change A / Change B** buttons
  plus a one-line `A -> B` summary
- `abPickerOpen` drives that state (`!compareReady || abPicking`), so the grid returns only when you
  ask for it
- thumbnails carry `aria-label` from their prompt, so screen readers announce them instead of
  reading out blank buttons
- the A/B section is forced onto its own row (`flex:1 0 100%; order:50`), keeping the zoom, tabs,
  undo/redo and export controls in one tidy line

### Bug fixed: the model select and the chip disagreed

Live testing exposed a functional bug, not just a cosmetic one. The **Model** dropdown read
`Z-Image Turbo` while the chip beneath it read `Venice SD35`, with the price line following one and
the prompt character limit following the other. Generation uses `activeModels`, so it would have run
the **wrong model** while the UI claimed otherwise.

Two causes, both fixed:

1. `activeModels` returned the stored list as-is. It now **always places the primary model first**,
   because the chip row, the cost line and the request all read that list.
2. A restored `selectedModels` entry could omit the primary entirely. `onOpen` now normalises the
   list once after `restoreSettings()`.

Verified after a hard reload: `model`, the select value, `activeModels[0]` and the cost model all
report `z-image-turbo`, and no horizontal overflow appeared (`scrollWidth == clientWidth`).

### Modernisation

- consistent motion: 150 ms background/border transitions, 80 ms press feedback
- visible focus rings on every interactive control (buttons, tabs, thumbnails, selects, inputs)
- thumbnail lift on hover with a soft shadow instead of a colour-only change
- `@media (prefers-reduced-motion: reduce)` disables both transitions and transforms

Removed the empty "Product Shots" project left over from testing.



## Advanced disclosure (v1.13.0)

The left panel was long: prompt, surprise tools, model, sizing, style preset, a settings button,
then generate. Style preset and the whole settings list now live behind **one Advanced disclosure**.

- the collapsed bar shows the current style at a glance: `Advanced  None - quality - steps - seed`
- expanding reveals Style preset, Resolution, Quality, Steps, Negative prompt, Seed (+ Random/Last/Clear),
  CFG, Output format, watermark / safe / transparent flags - **no control was removed**
- the button is a real disclosure: `aria-expanded` reflects state and `aria-controls` points at
  `#vs-advanced-panel`
- the label summarises what is hidden, so the collapsed state is informative rather than opaque

Measured with the studio open: **1449 px collapsed vs 1812 px expanded**, and collapsing again
returned to 1449 px. Every settings control was confirmed present while expanded (Style preset,
Steps, Negative prompt, Seed, CFG, Output format) and the old *More settings* button no longer exists.



## Full button sweep (v1.13.1)

Every control was exercised on the live UI in five groups, with a global error collector armed the
whole time. **Zero JavaScript errors** across roughly 300 buttons.

| Group | Covered | Result |
|---|---|---|
| Tabs and panels | Chat/Image tabs, Timeline, Tools, Media, Advanced disclosure, Templates menu, A/B, Trash | all toggle correctly, `aria-expanded` tracks the disclosure |
| Prompt tools | Surprise, Remix, Save, Enhance, aspect ratio, image count, theme, sort | prompt changes, `lastSurpriseMode` set, saved prompts persist to localStorage, cost and button labels follow |
| Library and canvas | search, favourites, Next/Prev pagination, open asset, Info, Full size, zoom, 1:1, nav arrows | all work; previously disabled controls enable once an image loads |
| Dialogs | +Project, Rename, Delete, +Folder, Select page, Clean duplicates, export presets, Download | `prompt`/`confirm` stubbed to prove wiring without mutating |
| Editing | Generate, Apply adjust, Reset sliders, Restore original, Remove background, Upscale, Rotate, Flip H/V, Resize, Add text, Crop, Flatten | each produced a real asset; undo enabled afterwards |

Disabled buttons were verified to be disabled **by design** (Video/Audio without A0 support, Generate
without a prompt, Prev on page 1, Rename without a selection).

### Two real bugs found by the sweep

1. **Creating an empty folder vanished.** Folders were derived purely from asset metadata, so a new
   folder with no images disappeared on the next refresh. There is now a persisted registry
   (`data/folders.json`), a `create_folder` API action, and `folder_counts` includes registered
   folders at 0.
2. **A stale folder filter showed an empty library.** The dropdown could read "All images" while the
   store still filtered by a folder that no longer existed, showing *Library 0 images*. `loadLibrary`
   now resets an unknown folder to "".

Both were fixed and re-verified: creating an empty folder now persists and lists in the dropdown,
renaming an empty folder moves its registry entry, and deleting a project no longer touches folders.



## + Project and + Folder did nothing (fixed, v1.14.0)

The buttons were wired correctly and the API worked - the failure was one line: both handlers began
with `window.prompt(...)`, and **native dialogs are silently blocked in this WebUI**. Measured:

```
window.prompt('QA','fallback')  ->  null   (returned in 3 ms)
```

So `const name = (window.prompt(...) || "").trim()` produced `""`, the method returned early, and
nothing happened. `window.confirm` behaved the same way, which also made project Delete silently
cancel.

Replaced with an **inline name editor**:

- `openNameEditor(kind, mode)` for project/folder plus create/rename/delete
- a compact row with a text input, Save, and Cancel, auto-focused and pre-selected
- Enter submits, Escape cancels
- the row labels itself (`New project`, `Rename folder`, `Delete project`) so the action is obvious
- create/rename/delete methods now accept the name directly and fall back to `prompt` only if called
  with no argument

Verified live: `+ Project` opened the editor, typing and pressing Save created the project; the same
flow created a folder, which then listed in the dropdown with count 0. Both were cleaned up after the
test.

A related ghost filter was also fixed: a deleted project id kept filtering the library to zero while
the dropdown read "All projects". `loadLibrary` now clears an unknown project before requesting, just
like the folder guard.



## Info and Full size did nothing (fixed, v1.15.0)

Both buttons set their state correctly (`infoAsset`, `fullView`) but **nothing appeared**. Root cause:
the `.vs-fullview` and `.vs-info-panel` overlays had ended up **inside inert `<template>` content
outside the `.vs-root` Alpine scope**, so `x-show` was never evaluated.

Proved with an HTML parser rather than guessed:

```
v89: .vs-fullview  -> html > body > div > template   (inert, never rendered)
v91: .vs-fullview  -> html > body > div > template > div   (live)
```

The overlays now live in their **own Alpine scope**:

```html
<div x-data>
  <template x-if="$store.agent0StudioStore">
    <div class="vs-overlays"> ...full view + details panel... </div>
```

Verified live: Info renders 8 metadata rows, Full size renders the image at native 1024 px, and
both close cleanly. Zero console errors.

## Same class of bug: blocked native dialogs (v1.15.0)

This sweep found **five more buttons silently dead** for the same reason that broke + Project:
`window.prompt` and `window.confirm` are blocked in this WebUI (measured: prompt returned `null` in
3 ms). Any handler starting with one of them returned early with no feedback.

All converted to an **inline confirmation bar** (`askConfirm` / `runConfirm` / `cancelConfirm`):

| Button | Before | Now |
|---|---|---|
| Clean duplicates | silent no-op | inline bar: *Move 26 duplicate image(s) to the trash?* |
| Empty trash | silent no-op | inline bar: *Empty the trash? 60 image(s) will be deleted forever.* |
| Trash item Delete | silent no-op | inline bar naming the item |
| Thumbnail × | silent no-op | inline bar: *Move to the trash? <label>* |
| Rename folder | silent no-op | inline name editor |

Verified live: each bar appears with the correct kind and message, and Cancel leaves the library,
trash and duplicate counts untouched.


## Architecture

- `helpers/a0_client.py` — the only network surface: `GET /v1/models`, `POST /v1/image/generate`, `POST /v1/chat/completions`. Strict-schema safe (only fields the gateway accepts), retries 429 with backoff.
- `helpers/image_engine.py` — local pixel engine (PIL + numpy + OpenCV).
- `api/*.py` — thin handlers: `models`, `generate`, `edit`, `prompt`, `chat`, `library`.
- `webui/studio.html` + `studio-store-v2.js` — the Alpine UI.
- `data/library/` — generated and edited images (owned plugin data; removed with the plugin).

## Model selector: search, sort and filter (v1.17.0)

The Image tab's model dropdown held all 54 models as one flat, unordered list, and
the only hint that a model accepts style references was a `· refs` suffix buried in
the name. Finding "the cheapest model that takes references" meant reading every row.

The Model card now has a control row above the dropdown — the same pattern the Chat
tab's vision-model picker already used:

| Control | What it does |
|---|---|
| Search box | Matches name, id, and the words refs/reference (so typing `refs` lists the 4 reference-capable models) |
| Filter | All · Favourites · Uses references · Recently used · Cheap (≤ $0.03) · Uncensored |
| Sort | Favourites first · Cheapest first · Most expensive first · Newest first · Recently used first · Name (A–Z) · Catalogue order |
| ★ button | Favourites the model currently selected |
| Count | `N of 54` so a filter that hides everything is obvious |

Both dropdowns (primary model and `+ Add another model…`) read the filtered, sorted
list, and each row now shows `★ name · refs · $price`.

**Price per model** is the cheapest real generation price, taken as the minimum across
the model's resolution/quality tiers — tiered models (gpt-image-2, seedream-v5-5,
nano-banana-pro) have no flat `generation.usd`, and treating them as "no price" would
have sorted exactly the models people compare on cost to the bottom. Verified: all 54
models resolve to a number, from $0.01 to $0.29.

**Newest** sorts on the catalogue's `created` timestamp (39 distinct values, newest
nano-banana-3). The catalogue API (`helpers/a0_client.py:model_catalog`) did not
previously pass `created` or `uncensored` through, so both were added there.

**Cheap** is ≤ $0.03, not ≤ $0.05: at $0.05 it kept 38 of 54 models and filtered
almost nothing; $0.03 keeps 18.

Favourites, recents, sort and filter persist in localStorage beside the other studio
settings, and ids that leave the catalogue are pruned on load so a Favourites filter
cannot be left permanently empty. The primary select pins the current model back in
if a search or filter would otherwise leave it blank.

Files: `webui/studio-v99.html` (controls), `webui/studio-store-v85.js`
(`modelOptions`, `modelMatches`, `_modelCompare`, `_modelPrice`, `toggleModelFavorite`),
`helpers/a0_client.py` (`created`, `uncensored`).

## Honest limitations

The Agent Zero gateway exposes Venice **text-to-image** and **chat** only. It lists 39
`*-edit` models and one `upscaler`, but **no route accepts them** (`/v1/image/generate`
rejects them with "Invalid model ID", and every edit/inpaint/upscale/background-remove
path returns 404). Direct calls to `api.venice.ai` with the A0 key return 401.

Consequences, by design:

1. **Upscale** and **remove background** are local algorithms, not Venice's upscaler model.
3. **Video / Audio** tabs are intentionally disabled — the A0 key cannot do them.
3. **Style references** are accepted only by reference-capable models (`supports_style_references`
   with `maxStyleReferences > 0`). Attaching one narrows the selected-model set to those models
   automatically; models without reference support are deselected (and blocked while refs are
   attached, until the references are cleared).

## Settings

`default_config.yaml` holds `api_base`, `default_model`, `chat_model`, `request_timeout`,
`library_limit`, `max_style_references`. The key is read from `API_KEY_A0_VENICE`.

## Cost

You pay A0 credits per generation only (cheapest models ~$0.01). Editing, upscaling,
adjustment, library and chat-around-the-image cost nothing except chat tokens.
## Reference lineage: parent and child images (v1.18.0)

Every image now remembers what shaped it, and the UI makes that navigable both ways.

- A generation made **with style references** stores the library ids it used in
  `ref_parents` (and the first one as `parent`). The id rides in the existing
  `style_references` payload as `asset_id`; the gateway still gets the bytes.
- `helpers/studio.py` derives relationships instead of storing reverse links, so they
  cannot drift: `lineage_of(id)` returns `parent`, `ref_parents` and `children` (any asset
  citing this one as a parent or reference), and `children_counts()` feeds a `child_count`
  onto every `library list` item.
- The **Image details** panel shows three clickable thumbnail rows — *Source image*,
  *Built from these references* and *Derived images* — and clicking one jumps straight to
  that image's details.
- Grid thumbnails show a `↳N` badge when derived images exist for that asset.

Verified end-to-end against the live index: a child cites its parent ref, the parent lists
that child with the right count, and deleting the child returns the count to 0.
