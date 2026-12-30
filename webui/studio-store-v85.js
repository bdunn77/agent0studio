import { createStore } from "/js/AlpineStore.js";
import { callJsonApi } from "/js/api.js";
import { applyAdjustPixels } from "./adjust-pipeline.js";
import {
  toastFrontendError,
  toastFrontendSuccess,
  toastFrontendInfo,
} from "/components/notifications/notification-store.js";

const API = (name) => `/api/plugins/agent0studio/${name}`;
// Server clamps per_page to 120. Using the max keeps the library fill to one
// round trip per 120 images instead of one per 40.
const LIB_PAGE = 120;
const MEDIA = "/api/plugins/agent0studio/media";

const ASPECT_RATIOS = ["1:1", "3:2", "2:3", "16:9", "9:16", "4:3", "3:4", "21:9", "9:21", "5:4", "4:5"];

const STYLE_PRESETS = [
  "None", "3D Model", "Analog Film", "Anime", "Cinematic", "Comic Book",
  "Craft Clay", "Digital Art", "Enhance", "Fantasy Art", "Isometric Style",
  "Line Art", "Lowpoly", "Neon Punk", "Origami", "Photographic",
  "Pixel Art", "Texture",
];

const ADJUST_NEUTRAL = { brightness: 1, contrast: 1, saturation: 1, sharpness: 1, blur: 0, warmth: 0 };

// Catalogue auto-refresh timer (module scope: not reactive state).
let catalogTimer = null;
// Disarm timer for the canvas trash button (first press arms, second deletes).
let canvasDeleteTimer = null;

function money(value) {
  return value < 0.1 ? `$${value.toFixed(3)}` : `$${value.toFixed(2)}`;
}

export const store = createStore("agent0StudioStore", {
  // --------------------------------------------------------------- lifecycle
  ready: false,
  busy: false,
  busyLabel: "",
  // Model catalogue refresh: models are released on the key over time, so the
  // catalogue is re-fetched periodically (and on demand) without a reload.
  modelRefreshBusy: false,
  modelsFetchedAt: 0,
  catalogRefreshSeconds: 600,
  newModelsNotice: "",
  // Library mutations (trash / restore / purge / batch / file-into-project) run
  // on their own flag so they keep working while images render. Sharing the
  // generation `busy` flag made every delete a silent no-op during a run.
  libraryBusy: false,
  // Prompt writing (enhance / expand / describe) runs on its own flag so it
  // stays available while images render - a prompt edit cannot disturb a run
  // whose parameters were already snapshotted.
  promptBusy: false,
  // Guard against out-of-order list responses: switching project A -> B quickly
  // could let a slow A response land after B and show the wrong grid.
  _libSeq: 0,
  // Generations are allowed to overlap: a second Generate must not wait for the
  // first render to finish. `jobs` is the in-flight list, `genActive` its count.
  jobs: [],
  jobSeq: 0,
  genActive: 0,
  canvasSeq: 0,
  panel: "media",
  libraryExpanded: false,

  // --------------------------------------------------------------- catalogue
  models: [],
  upscaleModels: [],
  fonts: [],
  chatModel: "gemini-3-5-flash-lite",
  // Image model selector view state (favourites, recents, price, refs, newest).
  modelFavorites: [],
  modelRecent: [],        // ids, most recent first
  modelSort: "favorite",
  modelFilter: "all",
  modelQuery: "",
  modelSortChoices: ["favorite", "price-asc", "price-desc", "newest", "name", "recent", "catalogue"],
  modelFilterChoices: ["all", "editing", "favorites", "recent", "refs", "cheap", "uncensored"],
  stylePresets: STYLE_PRESETS,

  starters: [
    { label: "Cinematic portrait", prompt: "Editorial cinematic portrait of [subject, e.g. a woman in her early 30s with freckles and short auburn hair], framed at the shoulders, shot on an 85mm lens at f/1.4, razor-thin depth of field with creamy bokeh, soft key light from camera left and a subtle warm rim on the hair, gentle fill keeping the shadows open, visible natural skin texture with fine pores, catchlights in both eyes, wearing [wardrobe, e.g. a cream linen shirt], background is [setting, e.g. a dark grey seamless studio backdrop], teal shadows against warm highlights, fine film grain, photorealistic editorial photography, 8k detail" },
    { label: "Product shot", prompt: "Studio product photograph of [product, e.g. a matte black ceramic coffee mug] centred on a seamless [surface, e.g. light grey] sweep, three-point lighting from a large overhead softbox, soft gradient falloff behind the subject, crisp specular highlight tracing the rim, subtle contact shadow grounding the object, [accent prop, e.g. scattered coffee beans], 100mm macro lens, tack-sharp focus edge to edge, neutral white balance, commercial advertising photography, ultra clean, high dynamic range, 8k" },
    { label: "Landscape", prompt: "Wide-angle landscape photograph of [location, e.g. a glacial valley in Patagonia] at [time of day, e.g. golden hour], dramatic layered clouds catching warm side light, foreground of [foreground detail, e.g. mossy granite boulders], a mirror-calm lake reflecting the sky, distant snow-capped peaks fading into aerial haze, 16mm lens, deep focus from foreground to infinity, rich natural palette of teal and amber, ultra detailed rock and cloud texture, documentary landscape photography, 8k resolution" },
    { label: "Anime scene", prompt: "Anime illustration of [scene, e.g. a quiet Japanese town street at dusk], cel-shaded with crisp line art, [mood element, e.g. warm street lamps just flickering on] casting long shadows, vibrant gradient sky of violet and orange, detailed hand-painted background in the style of Makoto Shinkai, gentle lens bloom on the lights, a lone [character, e.g. a schoolgirl with a bicycle] in the mid-ground, clean composition with strong leading lines, high detail, 4k" },
    { label: "Isometric 3D", prompt: "Isometric 3D render of [subject, e.g. a tiny cozy bookshop], cutaway diorama style, soft global illumination with warm interior light spilling out of the windows, pastel palette of [colours, e.g. mint, peach and cream], clean bevels and rounded geometry, miniature-scale details like tiny plants, shelves and mugs, subtle ambient occlusion, matte clay-like materials, seamless [background, e.g. pale lavender] backdrop, perfectly centred composition, octane render, ultra clean, 4k" },
    { label: "Logo mark", prompt: "Minimal geometric logo mark for [brand, e.g. a mountain coffee roastery], flat vector style, constructed from [shapes, e.g. a circle and an upward triangle] with negative space forming [hidden element, e.g. a coffee bean], perfectly symmetric, two-colour palette of [colours, e.g. deep forest green and cream], very high contrast, generous clear margins, centred on a plain white background, no text, crisp vector edges, scalable brand identity design" },
    { label: "Food photography", prompt: "Overhead food photograph of [dish, e.g. a rustic sourdough loaf torn open], presented on [surface, e.g. a dark slate board], soft directional window light from the right, deep shadows and bright highlights, visible crumb structure and a fine flour dusting, [accent, e.g. a linen napkin and scattered wheat stalks], 50mm lens, shallow depth of field, warm natural colour grading, wisps of steam rising, editorial cookbook styling, razor-sharp detail, 8k" },
    { label: "Interior", prompt: "Architectural interior photograph of [room, e.g. a minimalist living room], [style, e.g. mid-century modern] with warm oak flooring and [key feature, e.g. a floor-to-ceiling window], late afternoon sun raking across the floor casting long geometric shadows, [furniture, e.g. a low linen sofa and a travertine coffee table], neutral warm palette, 24mm wide lens with perfectly straight verticals, balanced exposure preserving window detail, uncluttered and calm, architectural magazine style, 8k" },
    { label: "Fantasy art", prompt: "Epic fantasy concept art of [subject, e.g. a floating castle above a stormy sea], dramatic sense of scale with [detail, e.g. waterfalls pouring off the cliffs] into the void below, volumetric god rays breaking through heavy clouds, [character, e.g. a lone figure on a stone bridge] for scale, rich palette of [colours, e.g. deep teal, gold and ember orange], painterly digital brushwork, cinematic composition, high detail, concept art quality, 8k" },
    { label: "Film still", prompt: "Cinematic film still of [scene, e.g. a rain-soaked city street at night], anamorphic lens flares, [subject, e.g. a detective in a long coat] standing beneath a flickering neon sign, wet asphalt reflecting [colour, e.g. magenta and cyan] light, shallow depth of field, 2.39:1 widescreen framing, teal-and-orange colour grade, volumetric fog, subtle film grain, shot on 35mm, moody neo-noir atmosphere, 8k" },
  ],

  // ------------------------------------------------------------------- form
  prompt: "",
  negativePrompt: "",
  model: "",              // no model is pre-selected - the user picks one
  selectedModels: [],
  aspectRatio: "1:1",
  count: 1,
  stylePreset: "None",
  resolution: "",
  quality: "",
  steps: null,
  cfgScale: null,
  seed: null,
  imageFormat: "webp",     // webp | png | jpg
  surpriseTheme: "",
  surpriseThemes: [],
  surpriseSpace: 0,
  surpriseBusy: false,
  lastSurpriseMode: "",   // "local" | "ai" | "remix"
  surpriseHistory: [],
  savedPrompts: [],
  autoEnhance: false,       // Venice has this; ours also shows what changed
  autoEnhanced: false,
  enhanceThreshold: 200,
  lastSeed: null,           // seed of the most recent run, for reproduction
  loraStrength: null,
  hideWatermark: true,
  safeMode: false,
  transparentBackground: false,
  showAdvanced: false,
  styleRefs: [],
  maxRefsGlobal: 4,       // reference cap when the current model cannot use them
  // Reference workflow state: the picker is a first-class surface, not a
  // side door through the info modal.
  refPickerOpen: false,
  refPickerQuery: "",

  // ----------------------------------------------------------------- canvas
  image: null,
  imageAssetId: null,
  imageUrl: null,
  imageWidth: 0,
  imageHeight: 0,
  hasAlpha: false,
  currentAsset: null,
  displayW: 0,

  // ------------------------------------------------------------- zoom / view
  zoom: 1,
  panning: false,      // true while a left-drag pan is in progress
  fullView: false,
  fullViewFit: true,   // true = scale to screen, false = actual pixels
  fullViewScale: 1,    // zoom inside the full size viewer
  fullViewPan: { x: 0, y: 0 },

  // --------------------------------------------------------------- adjustments
  brightness: 1,
  contrast: 1,
  saturation: 1,
  sharpness: 1,
  blur: 0,
  warmth: 0,
  adjustBase: null,
  appliedAdjust: { ...ADJUST_NEUTRAL },

  // -------------------------------------------------------------- other edits
  upscaleFactor: 2,
  upscaleEnhance: false,
  upscaleModel: "",
  bgTolerance: 30,
  bgFeather: 2,
  bgModel: "isnet-general-use",
  bgRefine: true,
  bgEngine: "auto",
  rotateDeg: 90,
  resizeWidth: 0,
  resizeHeight: 0,

  // ----------------------------------------------------------------- AI edit
  // The gateway /v1/image/edit endpoint takes one source image + a text
  // instruction. A painted mask marks the area to change: the backend then
  // sends only the masked crop and blends the answer back through the mask.
  editModels: [],
  editModel: "",
  // Extra editing models run alongside the primary one: one paint/mask,
  // several models, so mask and doodle results can be compared directly.
  editExtras: [],
  editInstruction: "",
  editResolution: "",
  maskOn: false,
  brushSize: 48,
  brushMode: "paint",
  maskDirty: false,
  softness: 8,
  blendColor: true,
  // Mask vs Doodle. Mask = only the painted area is reworked. Doodle = a
  // COLOURED sketch is drawn over the picture and the model is told what each
  // colour means ("a dog in the blue doodle, a bird in the green one").
  paintMode: "mask",         // mask | doodle
  doodleColor: "#3b82f6",
  doodlePalette: [
    "#ffffff", "#000000", "#ef4444", "#f97316", "#eab308",
    "#22c55e", "#14b8a6", "#3b82f6", "#6366f1", "#8b5cf6",
    "#d946ef", "#ec4899", "#f472b6", "#93c5fd", "#a3e635", "#fbbf24",
  ],

  // ------------------------------------------------------------ text overlay
  textEdit: false,
  text: { x: 0.12, y: 0.12, sizeFrac: 0.06, value: "", color: "#ffffff",
          font: "inter", stroke: 0, strokeColor: "#000000", align: "left", valign: "top", lineSpacing: 1.2 },
  fontMenuOpen: false,
  starterMenuOpen: false,
  downloadMenuOpen: false,
  canvasDownloadOpen: false,
  canvasDownloadStyle: "",
  canvasDownloadPresets: [
    { value: "web", label: "Web - JPEG, 2048px", hint: "Small, fast-loading JPEG" },
    { value: "instagram", label: "Instagram - square 1080", hint: "Square 1080px JPEG" },
    { value: "print", label: "Print - PNG 4096px", hint: "Full-resolution PNG" },
    { value: "transparent", label: "Transparent - PNG with alpha", hint: "Keeps the transparent background" },
    { value: "original", label: "Original - PNG, full size", hint: "Untouched full size" },
  ],
  downloadPresets: [
    { value: "web", label: "Web - JPEG, 2048px", hint: "Small, fast-loading JPEG" },
    { value: "instagram", label: "Instagram - square 1080", hint: "Square 1080px JPEG" },
    { value: "print", label: "Print - PNG 4096px", hint: "Full-resolution PNG" },
    { value: "original", label: "Original - PNG, full size", hint: "Untouched full size" },
  ],

  // -------------------------------------------------------------------- crop
  cropMode: false,
  cropRect: { x: 0.1, y: 0.1, w: 0.8, h: 0.8 },
  cropAspect: "free",   // free | 1:1 | 4:3 | 3:4 | 16:9 | 9:16

  // ----------------------------------------------------------------- library
  library: [],
  libraryTotal: 0,
  libraryPage: 1,
  libraryPages: 1,
  libraryLoadingMore: false,   // an infinite-scroll page request is in flight
  // The reference picker scrolls the WHOLE library on its own paged cursor. It
  // used to read the main grid's `library` array, so it could never show more
  // images than the main grid happened to have loaded.
  refPickerItems: [],
  refPickerTotal: 0,
  refPickerPage: 1,
  refPickerPages: 1,
  refPickerLoading: false,
  _refPickSeq: 0,
  _libRestoreScroll: null,     // scroll offset to keep across a reload
  _libRestoring: false,        // a reload is swapping the grid; ignore scroll events
  project: "",          // "" = all projects
  nameKind: "",        // "project"
  nameMode: "",        // "create" | "rename" | "delete"
  nameValue: "",
  nameParent: "",      // parent project id when creating a subproject
  // Set when "+ New project…" is picked from the batch dropdown: the images
  // in the selection are filed as soon as the inline name editor supplies a
  // name. window.prompt is blocked here.
  pendingBatch: null,   // {kind:"project"}
  projects: [],         // [{id, name, count, created}]
  favoritesOnly: false,
  sortOrder: "newest",
  libraryQuery: "",
  selection: [],        // asset ids picked for batch actions
  trashItems: [],
  trashCount: 0,
  trashSelection: [],
  trashAnchor: null,
  duplicateCount: 0,
  trashOpen: false,
  timelineItems: [],
  infoAsset: null,
  infoConfirmTrash: false,
  infoLineage: null,   // {parent, ref_parents, children, child_count} for infoAsset
  dragActive: false,

  // -------------------------------------------------------------- undo / redo
  undoStack: [],
  redoStack: [],
  compareMode: false,
  comparePos: 50,
  compareOpen: false,
  compareBefore: null,   // {id, url, label} - chosen, not implied by history
  compareAfter: null,
  comparePair: [],          // first two of the batch, kept for legacy A/B use
  compareBatch: [],         // every child image shown in the Compare view
  compareBatchPrompt: "",   // the prompt the batch came from
  compareSelected: [],      // ids ticked inside the Compare view
  compareRefInfo: null,     // resolved reference image for this batch

  stripRefInfo: null,       // resolved reference metadata for the strip

  // Shared resolver: the image a list of generations was made FROM.
  // The most-cited outside id wins; an id that is itself in the list is an
  // ancestor result already on screen, not an outside reference.
  _referenceFor(batch, info) {
    const list = batch || [];
    if (!list.length) return null;
    const ids = new Set(list.map((i) => i.id).filter(Boolean));
    const counts = new Map();
    for (const item of list) {
      // A child made by a model that cannot use references never actually used
      // one, even if an older run recorded a link. Do not show a REFERENCE card
      // for it.
      if (item.model) {
        const m = this.modelById(item.model);
        if (m && !this.refModelsFor(m.id)) continue;
      }
      const refs = new Set();
      if (item.parent) refs.add(String(item.parent));
      for (const r of item.ref_parents || []) if (r) refs.add(String(r));
      for (const r of refs) {
        if (ids.has(r)) continue;
        counts.set(r, (counts.get(r) || 0) + 1);
      }
    }
    if (!counts.size) return null;
    const [refId, cited] = [...counts.entries()].sort((a, b) => b[1] - a[1])[0];
    // A reference belongs to the WHOLE batch only when more than half of its
    // images cite it. A stray link (or a coincidence from prompt grouping)
    // must never plant a REFERENCE card above an unrelated picture.
    if (cited * 2 <= list.length) return null;
    const known = info && info.id === refId ? info : null;
    const lib = (this.library || []).find((x) => x.id === refId);
    const meta = known || lib || {};
    return {
      id: refId,
      url: `${MEDIA}?id=${refId}`,
      thumb: meta.thumb || "",
      thumb_url: meta.thumb_url || "",
      label: meta.label || meta.prompt || "reference image",
      model: meta.model || "",
      settings: meta.settings || {},
      width: meta.width, height: meta.height,
      isReference: true,
    };
  },

  // The reference image a batch was generated from. It is shown first in the
  // compare view, framed, and can never be trashed while its children exist.
  get compareReference() {
    return this._referenceFor(this.compareBatch, this.compareRefInfo);
  },

  // The same reference, for the strip under the canvas.
  get stripReference() {
    return this._referenceFor(this.lastBatch, this.stripRefInfo);
  },

  // Children only: the strip already renders the reference as its own card.
  get stripChildren() {
    const ref = this.stripReference;
    return (this.lastBatch || []).filter((b) => b && b.id && (!ref || b.id !== ref.id));
  },

  async _loadStripReference() {
    const ref = this.stripReference;
    if (!ref) { this.stripRefInfo = null; return; }
    if (this.stripRefInfo && this.stripRefInfo.id === ref.id) return;
    const lib = (this.library || []).find((x) => x.id === ref.id);
    if (lib) { this.stripRefInfo = { ...lib, id: ref.id }; return; }
    try {
      const data = await this._call("asset_info", { id: ref.id });
      if (data && data.asset) {
        this.stripRefInfo = {
          ...data.asset, id: ref.id,
          label: data.asset.label || data.asset.prompt || "reference image",
        };
      }
    } catch (err) { /* render the bare reference card */ }
  },

  async _loadCompareReference() {
    const ref = this.compareReference;
    if (!ref) { this.compareRefInfo = null; return; }
    if (this.compareRefInfo && this.compareRefInfo.id === ref.id) return;
    const lib = (this.library || []).find((x) => x.id === ref.id);
    if (lib) { this.compareRefInfo = { ...lib, id: ref.id }; return; }
    try {
      const data = await this._call("asset_info", { id: ref.id });
      if (data && data.asset) {
        this.compareRefInfo = {
          ...data.asset, id: ref.id,
          label: data.asset.label || data.asset.prompt || "reference image",
        };
      }
    } catch (err) { /* render the bare reference card */ }
  },
  canDeleteLibraryItem(item) {
    return !(item && Number(item.child_count || 0) > 0);
  },

  lastBatch: [],
  lastFailures: [],     // models that failed in the most recent run

  // -------------------------------------------------------------------- utils
  // One id per run, stamped on every image the run saves: the only reliable
  // way to regroup a batch later (the prompt alone is not an identity).
  _newBatchId(prefix) {
    return `${prefix || "b"}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  },
  _notify(kind, message) {
    if (kind === "error") toastFrontendError(message, "A0 Studio");
    else if (kind === "success") toastFrontendSuccess(message, "A0 Studio");
    else toastFrontendInfo(message, "A0 Studio");
  },

  async _call(name, payload) {
    const result = await callJsonApi(API(name), payload || {});
    if (!result || result.ok === false) {
      throw new Error((result && result.error) || "Request failed");
    }
    return result;
  },

  // ------------------------------------------------------- settings memory
  // Generation settings are worth remembering: re-picking model, ratio,
  // quality and format every session is pure friction.
  settingsKey: "a0studio.settings",

  saveSettings() {
    try {
      const snapshot = {
        editModel: this.editModel,
        editExtras: this.editExtras,
        aspectRatio: this.aspectRatio,
        resolution: this.resolution,
        quality: this.quality,
        steps: this.steps,
        cfgScale: this.cfgScale,
        stylePreset: this.stylePreset,
        imageFormat: this.imageFormat,
        count: this.count,
        hideWatermark: this.hideWatermark,
        safeMode: this.safeMode,
        autoEnhance: this.autoEnhance,
        enhanceThreshold: this.enhanceThreshold,
        modelFavorites: this.modelFavorites,
        modelRecent: this.modelRecent,
        modelSort: this.modelSort,
        modelFilter: this.modelFilter,
        negativePrompt: this.negativePrompt,
      };
      localStorage.setItem(this.settingsKey, JSON.stringify(snapshot));
    } catch (err) {
      // Storage can be unavailable (private mode); settings memory is optional.
    }
  },

  restoreSettings() {
    let saved = null;
    try {
      const raw = localStorage.getItem(this.settingsKey);
      saved = raw ? JSON.parse(raw) : null;
    } catch (err) {
      saved = null;
    }
    if (!saved || typeof saved !== "object") return false;

    // The image model is deliberately NOT restored: the studio starts with no
    // model pre-selected and the user always chooses one explicitly.
    if (saved.aspectRatio && this.modelAspectRatios.includes(saved.aspectRatio)) {
      this.aspectRatio = saved.aspectRatio;
    }
    if (saved.resolution && this.modelResolutions.includes(saved.resolution)) {
      this.resolution = saved.resolution;
    }
    if (saved.quality && this.modelQualities.includes(saved.quality)) {
      this.quality = saved.quality;
    }
    if (saved.steps !== null && saved.steps !== undefined && this.maxSteps) {
      this.steps = Math.min(Number(saved.steps) || 1, this.maxSteps);
    }
    if (saved.cfgScale !== null && saved.cfgScale !== undefined) {
      this.cfgScale = Number(saved.cfgScale);
    }
    if (saved.stylePreset && this.stylePresets.includes(saved.stylePreset)) {
      this.stylePreset = saved.stylePreset;
    }
    if (["webp", "png", "jpg"].includes(saved.imageFormat)) {
      this.imageFormat = saved.imageFormat;
    }
    if (saved.count) this.count = Math.max(1, Math.min(12, Number(saved.count) || 1));
    if (typeof saved.hideWatermark === "boolean") this.hideWatermark = saved.hideWatermark;
    if (typeof saved.safeMode === "boolean") this.safeMode = saved.safeMode;
    if (typeof saved.autoEnhance === "boolean") this.autoEnhance = saved.autoEnhance;
    if (saved.enhanceThreshold) this.enhanceThreshold = Number(saved.enhanceThreshold) || 200;
    if (Array.isArray(saved.modelFavorites)) {
      this.modelFavorites = saved.modelFavorites.filter((id) => typeof id === "string");
    }
    if (Array.isArray(saved.modelRecent)) {
      this.modelRecent = saved.modelRecent.filter((id) => typeof id === "string").slice(0, 12);
    }
    if (this.modelSortChoices.includes(saved.modelSort)) {
      this.modelSort = saved.modelSort;
    }
    if (this.modelFilterChoices.includes(saved.modelFilter)) {
      this.modelFilter = saved.modelFilter;
    }
    if (typeof saved.negativePrompt === "string") this.negativePrompt = saved.negativePrompt;
    if (saved.editModel && (this.editModels || []).some((m) => m.id === saved.editModel)) {
      this.editModel = saved.editModel;
      this.syncEditDefaults();
    }
    if (Array.isArray(saved.editExtras)) {
      this.editExtras = saved.editExtras.filter(
        (id) => typeof id === "string" && (this.editModels || []).some((m) => m.id === id),
      );
    }
    return true;
  },

  async onOpen() {
    if (this.ready) return;
    // The studio modal fills the Agent Zero window by default; the library
    // expand button only switches to the library-only view inside it.
    try {
      const root = document.querySelector(".vs-root");
      const host = root && root.closest(".modal-inner");
      if (host) host.classList.add("vs-studio-host");
    } catch (err) {}
    this.installShortcuts();
    this.installPaste();
    this.loadSavedPrompts();
    this.loadSurpriseThemes();
    await this.loadModels();
    // Restore only after the catalogue exists, so saved values can be checked
    // against real model constraints instead of trusted blindly.
    this.restoreSettings();
    // A restored list can omit the primary model; that made the select, the
    // chip row and the price line disagree. Normalise once, on open.
    if (this.model && this.modelById(this.model)) {
      this.selectedModels = this.modelsInSync;
    }
    await this.loadLibrary(1);
    this.ready = true;
    this._startCatalogTimer();
    // Owner comes back to the studio: refresh if the catalogue is older than
    // half the refresh window (covers long-open tabs and sleep/resume).
    if (!this._catalogVisBound && typeof document !== "undefined") {
      this._catalogVisBound = true;
      document.addEventListener("visibilitychange", () => {
        try {
          if (document.visibilityState !== "visible") return;
          const age = (Date.now() / 1000) - (this.modelsFetchedAt || 0);
          if (age > Math.max(60, Number(this.catalogRefreshSeconds) || 600) / 2) this.refreshModels(false);
        } catch (err) { /* ignore */ }
      });
    }
  },

  cleanup() {
    if (catalogTimer) { clearInterval(catalogTimer); catalogTimer = null; }
    this.libraryExpanded = false;
    try {
      for (const el of document.querySelectorAll(".modal-inner.vs-lib-host")) el.classList.remove("vs-lib-host");
      for (const el of document.querySelectorAll(".modal-inner.vs-studio-host")) el.classList.remove("vs-studio-host");
    } catch (err) {}
  },

  // -------------------------------------------------------- clipboard paste
  // Ctrl+V anywhere inside the studio: an image on the clipboard is stored
  // in the library and attached as a reference (the same result as Upload).
  // Text paste keeps working - a text field with text on the clipboard wins.
  installPaste() {
    if (this._pasteBound) return;
    this._pasteBound = true;
    document.addEventListener("paste", (event) => {
      try {
        if (!document.querySelector(".vs-root")) return;
        const dt = event.clipboardData;
        if (!dt) return;
        const files = this._pastedFilesFrom(dt);
        if (!files.length) return;
        const el = document.activeElement;
        const typing = el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.isContentEditable);
        const text = typeof dt.getData === "function" ? dt.getData("text/plain") : "";
        if (typing && text) return;   // pasting text into a field is a text paste
        event.preventDefault();
        this.importImageFiles(files, { attach: true, canvas: false, source: "paste" });
      } catch (err) { /* a paste must never break the UI */ }
    });
  },

  _pastedFilesFrom(dt) {
    const out = [];
    const items = Array.from(dt.items || []);
    for (const item of items) {
      if (!item || item.kind !== "file") continue;
      if (!String(item.type || "").startsWith("image/")) continue;
      const file = typeof item.getAsFile === "function" ? item.getAsFile() : null;
      if (file) out.push(file);
    }
    if (!out.length) {
      for (const file of Array.from(dt.files || [])) {
        if (file && String(file.type || "").startsWith("image/")) out.push(file);
      }
    }
    return out;
  },

  // Read the clipboard from a button click (needs a user gesture; the browser
  // may ask for permission once). Falls back to a hint when unavailable.
  async _readClipboardImages() {
    try {
      if (!navigator.clipboard || typeof navigator.clipboard.read !== "function") {
        this._notify("info", "Press Ctrl+V inside the studio to paste an image - this browser cannot read the clipboard from a button");
        return null;
      }
      const entries = await navigator.clipboard.read();
      const files = [];
      for (const entry of entries || []) {
        const type = (entry.types || []).find((t) => String(t).startsWith("image/"));
        if (!type) continue;
        const blob = await entry.getType(type);
        const ext = String(type.split("/")[1] || "png").replace("jpeg", "jpg");
        files.push(new File([blob], `image.${ext}`, { type }));
      }
      if (!files.length) { this._notify("info", "The clipboard has no image"); return null; }
      return files;
    } catch (err) {
      this._notify("info", "Clipboard access was blocked - press Ctrl+V inside the studio to paste the image");
      return null;
    }
  },

  // Images dropped or picked from disk: accept declared images and files with
  // an image extension whose browser MIME type came through empty.
  _imageFiles(files) {
    return Array.from(files || []).filter((f) => {
      if (!f) return false;
      const type = String(f.type || "");
      if (type) return type.startsWith("image/");
      return /\.(png|jpe?g|webp|gif|bmp|avif)$/i.test(String(f.name || ""));
    });
  },

  // One entry point for every user-supplied image (clipboard paste, upload from
  // disk, a drop on the canvas): store it in the library FIRST so it shows in
  // the Library and Timeline, then act on the opts:
  //   canvas=true  -> open the first imported asset on the canvas
  //   attach=true  -> attach it as a style/edit reference
  //   neither      -> it stays in the library only (like "Paste image")
  async importImageFiles(files, opts) {
    const list = this._imageFiles(files);
    if (!list.length) return;
    if (this._importBusy) { this._notify("info", "Still importing the previous image"); return; }
    const o = opts || {};
    const attach = o.attach === true;
    const toCanvas = o.canvas === true;
    const source = o.source || "paste";
    this._importBusy = true;
    const added = [];
    try {
      for (const file of list.slice(0, 8)) {
        const dataUrl = await new Promise((resolve) => {
          const reader = new FileReader();
          reader.onload = () => resolve(String(reader.result));
          reader.onerror = () => resolve("");
          reader.readAsDataURL(file);
        });
        if (!dataUrl) { this._notify("error", "Could not read the image"); continue; }
        const name = String(file.name || "").trim();
        // A clipboard image is named image.png by the browser; keep the
        // backend's timestamped label for those. Real file names are kept.
        const label = name && !/^image\.(png|jpe?g|webp|gif)$/i.test(name)
          ? name.replace(/\.[a-z0-9]+$/i, "")
          : "";
        try {
          const data = await this._call("library", { action: "import", data: dataUrl, label, source });
          if (data.asset && data.asset.id) added.push({ asset: data.asset, dataUrl });
        } catch (err) {
          this._notify("error", `Import: ${err.message}`);
        }
      }
    } finally {
      this._importBusy = false;
    }
    if (!added.length) return;
    // The new assets must appear in the Library AND the Timeline at once.
    await Promise.all([
      this.loadLibrary(1),
      (this.panel === "timeline" || (this.timelineItems || []).length)
        ? this.loadTimeline() : Promise.resolve(),
    ]);
    if (toCanvas) {
      const first = added[0].asset;
      const url = first.url || `${MEDIA}?id=${encodeURIComponent(first.id)}`;
      this.snapshot();
      this.setImage(url, first);
      this.adjustBase = this.image;
      this.resetAdjust();
      this._notify("success", added.length > 1
        ? `${added.length} images added to the library - showing the first on the canvas`
        : "Image added to the library and opened on the canvas");
    }
    if (attach) {
      const replace = this.supportsStyleRefs && this.refReplaceMode;
      const queue = replace ? [added[0]] : added;
      let attached = 0;
      for (const entry of queue) {
        if (this._attachStyleRef(entry.asset, entry.dataUrl)) attached += 1;
      }
      if (attached) {
        this._notify("success", attached > 1
          ? `${attached} images added to the library and attached as references (${this.styleRefs.length}/${this.refLimit})`
          : `Image added to the library and attached as a reference (${this.styleRefs.length}/${this.refLimit})`);
      } else {
        this._notify("info", `Added to the library - ${this.refLimit} reference(s) is the limit, so it was not attached`);
      }
    }
    if (!toCanvas && !attach) {
      this._notify("success", added.length > 1
        ? `${added.length} images added to the library`
        : "Image added to the library");
    }
  },

  // Same checks as addRefFromLibrary, without a round trip: the bytes are
  // already in hand from the paste.
  _attachStyleRef(asset, dataUrl) {
    if (!asset || !asset.id || !dataUrl) return false;
    const limit = this.refLimit;
    const replace = this.supportsStyleRefs && this.refReplaceMode;
    if (!replace && this.styleRefs.length >= limit) return false;
    if ((this.styleRefs || []).some((r) => r.assetId === asset.id)) return false;
    if (replace) this.styleRefs = [];
    this.styleRefs.push({
      id: Math.random().toString(36).slice(2, 9),
      assetId: asset.id,
      dataUrl,
      strength: 1,
      label: asset.label || asset.prompt || "pasted image",
    });
    this._dropNonRefModels();
    return true;
  },

  async pasteReferenceFromClipboard() {
    const files = await this._readClipboardImages();
    if (!files) return;
    await this.importImageFiles(files, { attach: true, canvas: false, source: "paste" });
  },

  async pasteImageToLibrary() {
    const files = await this._readClipboardImages();
    if (!files) return;
    await this.importImageFiles(files, { attach: false, canvas: false, source: "paste" });
  },

  // Library "Upload" button: store picked files in the library only.
  uploadToLibrary(evt) {
    const files = Array.from((evt.target && evt.target.files) || []);
    if (evt.target) evt.target.value = "";
    if (!files.length) return;
    this.importImageFiles(files, { attach: false, canvas: false, source: "upload" });
  },

  // -------------------------------------------------------------- shortcuts
  installShortcuts() {
    if (this._shortcutsBound) return;
    this._shortcutsBound = true;
    this.installMarquee();
    const onKey = (event) => {
      try {
        // Only act while a studio window is on screen.
        if (!document.querySelector(".vs-root")) return;
        const key = String(event.key || "").toLowerCase();
        const mod = event.ctrlKey || event.metaKey;

        if (key === "escape") {
          // The studio owns Escape while one of its layers is open: consume it
          // so the framework modal handler does not close the whole studio.
          const take = () => { event.preventDefault(); event.stopPropagation(); };
          if (this._marqueeTs) this._marqueeTs = 0;
          // Overlays close before the selection is cleared: Escape in the
          // full-size viewer must return to the library, not deselect it.
          if (this.fullView) { this.closeFullView(); take(); return; }
          if (this.infoAsset) { this.closeInfo(); take(); return; }
          if (this.selection && this.selection.length) { this.clearSelection(); take(); return; }
          if (this.cropMode) { this.cropMode = false; take(); return; }
          if (this.textEdit) { this.textEdit = false; take(); return; }
          if (this.maskOn) { this.maskOn = false; take(); return; }
          if (this.compareMode) { this.compareMode = false; take(); return; }
          if (this.libraryExpanded) { this.toggleLibraryExpanded(false); take(); return; }
          return;
        }

        if (key === "arrowleft" || key === "arrowright") {
          const el = document.activeElement;
          const typing = el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA");
          if (!typing && this.navCount > 1) {
            if (key === "arrowleft") this.prevImage(); else this.nextImage();
            event.preventDefault();
          }
          return;
        }

        if (!mod) return;
        if (key === "a") {
          const el = document.activeElement;
          const typing = el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.isContentEditable);
          if (!typing && this.trashOpen && (this.trashItems || []).length) {
            this.trashSelectAll();
            event.preventDefault();
          } else if (!typing && this.panel === "media" && (this.library || []).length) {
            this.selectPage();
            event.preventDefault();
          } else if (!typing && this.panel === "timeline" && (this.timelineItems || []).length) {
            this.selectTimelineAll();
            event.preventDefault();
          }
          return;
        }
        if (key === "enter") {
          // Text fields own their Ctrl+Enter (prompt textarea -> generate,
          // inline inputs -> submit). Acting here
          // too made one keypress start two generations.
          const el = document.activeElement;
          const typing = el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.isContentEditable);
          if (!typing && this.canGenerate) { this.generate(); event.preventDefault(); }
          return;
        }
        if (key === "z") {
          if (event.shiftKey) this.redo(); else this.undo();
          event.preventDefault();
          return;
        }
        if (key === "f") {
          const el = document.querySelector("input.vs-search");
          if (el) { el.focus(); el.select(); event.preventDefault(); }
          return;
        }
        if (key === "s") {
          if (this.imageAssetId) { this.exportAssetPreset(null, "original"); event.preventDefault(); }
        }
      } catch (err) {
        // A shortcut must never break the UI.
      }
    };
    // Captured on the document: the framework mounts a bubble-phase keydown
    // handler that closes the top modal on Escape (modals.js). A studio key
    // handled here (full-size viewer, info panel, selection, the expanded
    // library) must NOT fall through to that, or Escape would close the
    // whole studio instead of stepping back one layer.
    document.addEventListener("keydown", onKey, true);
  },

  closeDuplicateStudios(currentEl) {
    try {
      for (const root of [...document.querySelectorAll(".vs-root")]) {
        if (root === currentEl) continue;
        const scope = root.closest(".modal-body, .modal-content, .modal") || root.parentElement;
        const btn = scope ? [...scope.querySelectorAll("button")].find((b) => (b.textContent || "").trim() === "\u00d7") : null;
        if (btn) btn.click();
      }
    } catch (err) { /* harmless */ }
  },

  // ---------------------------------------------------------------- catalogue
  async loadModels() {
    try {
      const data = await this._call("models", {});
      this._applyCatalogue(data, { initial: true });
    } catch (err) {
      this._notify("error", `Could not load models: ${err.message}`);
    }
  },

  // Re-fetch the catalogue (refresh=true bypasses the gateway's in-memory
  // cache). Newly released models appear automatically with their real
  // constraints; the current selection is preserved when it still exists.
  async refreshModels(manual = false) {
    if (this.modelRefreshBusy) return;
    this.modelRefreshBusy = true;
    try {
      const data = await this._call("models", { refresh: true });
      this._applyCatalogue(data, { initial: false, announceNew: true });
      if (manual) this._notify("success", `Models refreshed (${this.models.length} available)`);
    } catch (err) {
      if (manual) this._notify("error", `Model refresh failed: ${err.message}`);
    } finally {
      this.modelRefreshBusy = false;
    }
  },

  _applyCatalogue(data, opts) {
    const initial = !!(opts && opts.initial);
    const announceNew = !!(opts && opts.announceNew);
    const previousIds = new Set((this.models || []).map((m) => m.id));
    this.editModels = (data.edit || []).filter((m) => !m.offline);
    // Edit models live in the same main selector as image models. They are
    // flagged is_edit: the run then attaches the reference (or canvas) image
    // as the picture to edit and calls /v1/image/edit instead of generate.
    const editTagged = this.editModels.map((m) => ({ ...m, is_edit: true }));
    this.models = [...(data.image || []).filter((m) => !m.offline), ...editTagged];
    this.upscaleModels = data.upscale || [];
    if (!this.editModels.some((m) => m.id === this.editModel)) {
      const usable = this.editModels.filter((m) => !m.unavailable);
      const preferred = usable.find((m) => m.id === "flux-3-1-image-fast-edit")
        || usable.find((m) => (((m.pricing || {}).inpaint) || {}).usd)
        || usable[0] || this.editModels[0];
      this.editModel = preferred ? preferred.id : "";
    }
    this.syncEditDefaults();
    this.editExtras = (this.editExtras || []).filter((id) => this.editModels.some((m) => m.id === id));
    this.fonts = (data.fonts || []).filter((f) => f.available);
    this.ensureFontFaces();
    // Same pruning for the image selector: ids that left the catalogue would
    // otherwise keep a Favourites filter permanently empty.
    const imageIds = this.models.map((m) => m.id);
    this.modelFavorites = (this.modelFavorites || []).filter((id) => imageIds.includes(id));
    this.modelRecent = (this.modelRecent || []).filter((id) => imageIds.includes(id));
    const defaults = data.defaults || {};
    if (defaults.chat_model) this.chatModel = defaults.chat_model;
    if (defaults.max_style_references) {
      this.maxRefsGlobal = Math.max(1, Number(defaults.max_style_references) || 4);
    }
    if (defaults.catalog_refresh_seconds) {
      this.catalogRefreshSeconds = Math.max(60, Number(defaults.catalog_refresh_seconds) || 600);
    }
    this.modelsFetchedAt = data.fetched_at || (Date.now() / 1000);

    // Newly released models (an id we did not have before).
    const fresh = [];
    if (announceNew && previousIds.size) {
      for (const m of this.models) {
        if (!previousIds.has(m.id)) fresh.push(m);
      }
    }
    if (fresh.length) {
      this.newModelsNotice = `${fresh.length} new model(s): ${fresh.map((m) => m.name || m.id).slice(0, 4).join(", ")}${fresh.length > 4 ? "\u2026" : ""}`;
      this._notify("success", this.newModelsNotice);
    }

    if (initial) {
      // No model is pre-selected: the user picks one. The catalogue just loads.
      this.model = "";
      this.selectedModels = [];
      this.syncModelConstraints();
      return;
    }
    // Refresh: keep the selection when the model still exists. A selected
    // model that was retired is dropped instead of replaced by a default, so
    // the studio never silently picks a model for the user.
    if (this.model && !this.modelById(this.model)) {
      this.model = "";
      this.selectedModels = [];
    }
    this.selectedModels = (this.selectedModels || []).filter((id) => this.modelById(id));
    if (this.model && !this.selectedModels.includes(this.model)) {
      this.selectedModels = [this.model, ...this.selectedModels];
    }
    this._dropNonRefModels();
    this.syncModelConstraints();
  },

  _startCatalogTimer() {
    if (catalogTimer) clearInterval(catalogTimer);
    const ms = Math.max(60, Number(this.catalogRefreshSeconds) || 600) * 1000;
    catalogTimer = setInterval(() => {
      try { this.refreshModels(false); } catch (err) { /* auto refresh must never break */ }
    }, ms);
  },

  modelById(id) {
    return (this.models || []).find((m) => m.id === id) || null;
  },

  get currentModel() {
    return this.modelById(this.model) || null;
  },

  get currentModelInfo() {
    const m = this.currentModel;
    if (!m) return "";
    const c = m.constraints || {};
    const parts = [];
    const price = (m.pricing && m.pricing.generation && m.pricing.generation.usd);
    if (typeof price === "number") parts.push(`$${price}`);
    if (c.resolutions && c.resolutions.length) parts.push(`tiers ${c.resolutions.join("/")}`);
    else if (c.aspectRatios && c.aspectRatios.length) parts.push("aspect ratios");
    else parts.push("width/height");
    if (c.qualities && c.qualities.length) parts.push(`quality ${c.qualities.join("/")}`);
    return parts.join(" \u00b7 ");
  },

  get modelResolutions() { return ((this.currentModel || {}).constraints || {}).resolutions || []; },
  get modelQualities() { return ((this.currentModel || {}).constraints || {}).qualities || []; },
  get modelAspectRatios() {
    const c = ((this.currentModel || {}).constraints || {});
    return c.aspectRatios && c.aspectRatios.length ? c.aspectRatios : ASPECT_RATIOS;
  },
  get maxSteps() { return (((this.currentModel || {}).constraints || {}).steps || {}).max || 0; },
  // --- per-model capability gates (the UI must never offer what the model
  // cannot accept; the backend conform also strips these, this is the front
  // line and the honest one).
  // Only generation models take: style preset, negative prompt, seed, CFG,
  // steps, watermark flag, auto-enhance. /v1/image/edit ignores all of them.
  get showGenerationOptions() { return !this.isEditingModel; },
  // /v1/image/edit has no quality parameter at all (only /image/multi-edit).
  get supportsQualityControl() { return !this.isEditingModel && this.modelQualities.length > 0; },
  // Reference strength is ignored by models where this flag is false (Luma).
  get supportsReferenceStrength() {
    const m = this.currentModel;
    if (!m || m.is_edit) return false;
    return !!(((m.constraints || {})).supportsStyleReferenceStrength);
  },
  // Transparent background needs PNG or WEBP output (Venice schema).
  onTransparentChange(value) {
    this.transparentBackground = !!value;
    if (this.transparentBackground && this.imageFormat === "jpg") {
      this.imageFormat = "png";
      this._notify("info", "Transparent background needs PNG or WebP - output format switched to PNG");
    }
  },
  // Character limit per model. Several models can be selected in one run, so the
  // counter must not read the primary model alone: the strictest selected model
  // decides whether the prompt still fits, and each model's own limit is exposed
  // so the offending model can be seen and removed instead of guessed at.
  modelPromptLimit(modelId) {
    const m = this.modelById(modelId) || this.currentModel;
    const c = ((m || {}).constraints || {});
    return c.promptCharacterLimit || 1500;
  },
  get promptLimits() {
    const ids = (this.activeModels && this.activeModels.length)
      ? this.activeModels
      : (this.model ? [this.model] : []);
    return ids.map((id) => {
      const m = this.modelById(id);
      const limit = this.modelPromptLimit(id);
      return {
        id,
        name: m ? (m.name || m.id) : id,
        limit,
        over: this.prompt.length > limit,
        primary: id === this.model,
      };
    });
  },
  // The prompt box defaults to the shape of the loaded image, so the typing
  // area matches what the canvas is working on instead of a fixed 110px strip.
  get promptBoxStyle() {
    const w = this.imageWidth, h = this.imageHeight;
    if (!w || !h) return "min-height:200px";
    const px = Math.round(Math.min(460, Math.max(180, 300 * (h / w))));
    return `min-height:${px}px`;
  },

  get promptLimit() {
    const limits = this.promptLimits;
    if (!limits.length) return this.modelPromptLimit(this.model);
    return Math.min(...limits.map((l) => l.limit));
  },
  get promptOverLimit() { return this.prompt.length > this.promptLimit; },
  get supportsTransparent() { return !!(((this.currentModel || {}).constraints || {}).supportsTransparentBackground); },
  get isEditingModel() { return !!(this.currentModel && this.currentModel.is_edit); },
  get supportsStyleRefs() {
    const m = this.currentModel;
    if (!m) return false;
    // An editing model takes exactly one attached image: the picture to edit.
    if (m.is_edit) return true;
    const c = (m.constraints || {});
    return !!(m.supports_style_references && c.maxStyleReferences);
  },
  get maxStyleRefs() {
    const m = this.currentModel;
    if (m && m.is_edit) return this._editMaxInputs(m);
    return (((m || {}).constraints || {}).maxStyleReferences) || 0;
  },
  // References are held independently of the selected model: they can be added
  // at any time and each selected model later takes what it supports.
  get refLimit() {
    if (this.supportsStyleRefs) return this.maxStyleRefs;
    return this.maxRefsGlobal || 4;
  },
  // How many images an edit model takes: maxInputImages from its constraints
  // (Venice docs: 3 when the field is absent, 1 without combineImages).
  _editMaxInputs(m) {
    const c = (m && m.constraints) || {};
    const cap = Number(c.maxInputImages || 0);
    if (cap > 0) return Math.min(16, cap);
    return c.combineImages === false ? 1 : 3;
  },
  // The attached images an editing model works on (all references, in order).
  get editSourceImages() {
    const refs = (this.styleRefs || []).filter((r) => r && r.dataUrl);
    if (refs.length) return refs.map((r) => ({ image: r.dataUrl, asset_id: r.assetId || undefined }));
    const canvas = this.imageUrl || this.image;
    if (canvas) return [{ image: canvas, asset_id: this.imageAssetId || undefined }];
    return [];
  },

  syncModelConstraints() {
    const res = this.modelResolutions, qua = this.modelQualities, ars = this.modelAspectRatios;
    const c = ((this.currentModel || {}).constraints || {});
    this.resolution = res.length ? (c.defaultResolution || res[0]) : "";
    this.quality = qua.length ? (c.defaultQuality || qua[0]) : "";
    this.aspectRatio = c.defaultAspectRatio && ars.includes(c.defaultAspectRatio)
      ? c.defaultAspectRatio : (ars[0] || "1:1");
    const steps = c.steps || {};
    this.steps = this.maxSteps ? (steps.default || Math.min(20, this.maxSteps)) : null;
    this.transparentBackground = false;
  },

  // ------------------------------------------------------------ multi-model
  get activeModels() {
    // The primary model MUST come first: the chip row, the price line and the
    // request all read this list, and they drifted apart when a restored
    // selectedModels list did not contain the primary.
    const list = (this.selectedModels || []).filter((id) => !!this.modelById(id));
    const primary = this.model && this.modelById(this.model) ? this.model : (list[0] || "");
    if (!primary) return [];
    return [primary, ...list.filter((id) => id !== primary)];
  },

  isModelSelected(id) { return (this.selectedModels || []).includes(id); },

  modelLabel(id) {
    const m = this.modelById(id);
    return m ? (m.name || m.id) : id;
  },

  // Changing the primary model REPLACES it. The old primary must not linger as
  // an extra chip, or picking a model would silently start a multi-model run.
  modelsInSync() {
    const list = (this.selectedModels || []).filter((id) => this.modelById(id));
    return [this.model, ...list.filter((id) => id !== this.model)].filter(Boolean);
  },

  // References are model-independent: they stay attached while the user picks
  // any model. A reference-capable model uses them as style references, an
  // editing model uses them as its source images, and a plain model cannot use
  // them (generationBlockReason names it until it is removed or refs cleared).
  refModelsFor(id) {
    const m = this.modelById(id);
    return !!m && (this._modelRefs(m) || m.is_edit);
  },

  // A reference image is attached: ONLY models that can use it (reference-capable
  // and editing models) may be chosen. Plain generation models are hidden from
  // every selector and refused if requested another way.
  get refsLockModels() { return (this.styleRefs || []).length > 0; },
  get modelPool() {
    const all = this.models || [];
    if (!this.refsLockModels) return all;
    return all.filter((m) => this.refModelsFor(m.id));
  },

  // A reference is attached but the selected model(s) cannot use it (or an old
  // default such as z-image-turbo got restored somehow): drop those models and
  // clear the primary when none remain, so the studio never keeps a model that
  // would silently ignore the reference.
  _dropNonRefModels() {
    const current = this.activeModels;
    if (!current.length) return;
    const kept = current.filter((id) => this.refModelsFor(id));
    if (kept.length === current.length) return;
    this.selectedModels = kept;
    this.model = kept[0] || "";
    this.syncModelConstraints();
  },

  setPrimaryModel(id) {
    // Empty id clears the selection (the "Choose a model…" placeholder).
    if (!id) {
      this.model = "";
      this.selectedModels = [];
      this.syncModelConstraints();
      return;
    }
    const target = this.modelById(id);
    if (!target) return;
    if (this.refsLockModels && !this.refModelsFor(id)) {
      this._notify("info", `${target.name || target.id} cannot use references - choose a reference or editing model, or clear the references`);
      return;
    }
    const previous = this.model;
    this.model = id;
    // An editing model takes up to its maxInputImages: drop any extra.
    if (target.is_edit && (this.styleRefs || []).length > this.maxStyleRefs) {
      this.styleRefs = this.styleRefs.slice(0, this.maxStyleRefs);
    }

    let list = (this.selectedModels || []).filter((x) => this.modelById(x));
    if (!list.length) list = previous ? [previous] : [];

    // Swap the previous primary for the new one; keep any extra models.
    list = list.map((x) => (x === previous ? id : x));
    if (!list.includes(id)) list.unshift(id);
    list = [...new Set(list)];

    this.selectedModels = list;
    this.model = id;
    this.syncModelConstraints();
  },

  toggleModel(id) {
    if (!id) return;
    const list = [...this.activeModels];
    const at = list.indexOf(id);
    if (at >= 0) list.splice(at, 1); else {
      if (this.refsLockModels && !this.refModelsFor(id)) {
        const m = this.modelById(id);
        this._notify("info", `${(m && (m.name || m.id)) || id} cannot use references - choose a reference or editing model, or clear the references`);
        return;
      }
      list.push(id);
    }
    // Deselecting the last model leaves NO model selected (no silent fallback).
    this.selectedModels = list;
    if (!list.includes(this.model)) this.model = list[0] || "";
    this.syncModelConstraints();
  },

  removeModel(id) {
    this.toggleModel(id);
  },

  addModelFromSelect(event) {
    const el = event && event.target;
    const id = el ? String(el.value || "") : "";
    const list = [...this.activeModels];
    if (!id || list.includes(id) || !this.modelById(id)) return;
    if (this.refsLockModels && !this.refModelsFor(id)) return;
    if (el) el.value = "";
    list.push(id);
    list.sort((a, b) => this.models.findIndex((m) => m.id === a) - this.models.findIndex((m) => m.id === b));
    this.selectedModels = list;
    this.syncModelConstraints();
  },

  // ------------------------------------------------------------------- cost
  unitCostFor(modelId) {
    const model = this.modelById(modelId) || this.currentModel;
    if (!model) return null;
    const pricing = model.pricing || {};
    const c = model.constraints || {};
    const tiers = c.resolutions || [];
    const resolution = tiers.includes(this.resolution) ? this.resolution : (c.defaultResolution || tiers[0]);
    const qualities = c.qualities || [];
    const quality = qualities.includes(this.quality) ? this.quality : (c.defaultQuality || qualities[0]);
    const byQuality = pricing.quality;
    if (byQuality && resolution && byQuality[resolution]) {
      const levels = byQuality[resolution] || {};
      const level = quality && levels[quality] ? quality : Object.keys(levels)[0];
      const v = levels[level] && levels[level].usd;
      if (typeof v === "number") return v;
    }
    const byRes = pricing.resolutions;
    if (byRes && typeof byRes === "object") {
      if (resolution && byRes[resolution] && typeof byRes[resolution].usd === "number") return byRes[resolution].usd;
      const first = Object.values(byRes)[0];
      if (first && typeof first.usd === "number") return first.usd;
    }
    const flat = pricing.generation;
    if (flat && typeof flat.usd === "number") return flat.usd;
    const inp = pricing.inpaint;
    if (inp && typeof inp.usd === "number") return inp.usd;
    return null;
  },

  // Up to 12 per model: the gateway takes 4 variants per call, so the backend
  // splits a larger count into parallel batches (it runs 4-at-once already).
  MAX_PER_MODEL: 12,
  MAX_TOTAL_IMAGES: 32,   // backend cap in api/generate.py
  MAX_SEED: 999999999,    // gateway rejects anything above this

  get imageCount() { return Math.max(1, Math.min(this.MAX_PER_MODEL, Number(this.count) || 1)); },
  get totalImageCount() { return this.activeModels.length * this.imageCount; },

  get totalCostUsd() {
    let total = 0, known = false;
    for (const id of this.activeModels) {
      const unit = this.unitCostFor(id);
      if (unit === null) continue;
      total += unit * this.imageCount;
      known = true;
    }
    return known ? total : null;
  },

  get costLabel() {
    if (!this.activeModels.length) return "No model selected";
    const total = this.totalCostUsd;
    if (total === null) return "cost unavailable";
    const images = this.totalImageCount, models = this.activeModels.length;
    if (images > 1) {
      const per = models > 1 ? ` \u00b7 ${models} models` : "";
      return `${money(total)} total \u00b7 ${images} images${per}`;
    }
    const primaryRec = this.modelById(this.model);
    if (primaryRec && primaryRec.is_edit) return `${money(total)} per edit`;
    return `${money(total)} per image`;
  },

  // Rules the backend enforces. Blocking the button here (and saying why) means
  // the user cannot click into an error: no over-cap run, no prompt longer
  // than the strictest selected model allows.
  get overTotalCap() { return this.totalImageCount > this.MAX_TOTAL_IMAGES; },
  get generationBlockReason() {
    if (!this.prompt.trim()) return "Write a prompt first";
    if (!this.activeModels.length) return "Choose at least one model";
    if (this.activeModels.some((id) => (this.modelById(id) || {}).is_edit) && !(this.styleRefs || []).length) {
      return "Attach the image to edit (References → Upload / From library) or load it on the canvas";
    }
    // A reference is attached: every selected model must be able to use it.
    // A plain generation model would silently ignore the reference, so the
    // run is blocked until the user picks a reference-capable or editing model
    // (or clears the references).
    if ((this.styleRefs || []).length) {
      const chosen = this.activeModels.map((id) => this.modelById(id)).filter(Boolean);
      const plain = chosen.filter((m) => !this.refModelsFor(m.id));
      if (plain.length) {
        const names = plain.map((m) => m.name || m.id).join(", ");
        return `${names} cannot use references - choose a reference or editing model, remove ${plain.length > 1 ? "them" : "it"}, or clear the references`;
      }
      const over = chosen.find((m) => this._modelRefs(m)
        && this.styleRefs.length > (((m.constraints || {}).maxStyleReferences) || 0));
      if (over) {
        const cap = ((over.constraints || {}).maxStyleReferences) || 0;
        return `${over.name || over.id} takes ${cap} reference(s) - remove ${this.styleRefs.length - cap} or deselect it`;
      }
    }
    if (this.promptOverLimit) {
      return `Prompt is ${this.prompt.length} chars; the strictest selected model allows ${this.promptLimit}. Shorten it or drop that model.`;
    }
    if (this.overTotalCap) {
      return `${this.activeModels.length} models x ${this.imageCount} images = ${this.totalImageCount}, over the ${this.MAX_TOTAL_IMAGES}-image cap per run. Lower the image count or remove a model.`;
    }
    return "";
  },

  // Deliberately NOT gated on `busy`: the whole point is to queue a new run
  // while previous ones are still rendering.
  get canGenerate() { return !this.generationBlockReason; },

  // References stay attached across model choices, so a selected model may take
  // fewer of them (or none) than are attached. Say so before the run instead of
  // failing it: the run still goes ahead and that model gets what it supports.
  get refModelWarning() {
    if (!(this.styleRefs || []).length) return "";
    const chosen = this.activeModels.map((id) => this.modelById(id)).filter(Boolean);
    const parts = [];
    for (const m of chosen) {
      const name = m.name || m.id;
      if (m.is_edit) {
        const cap = this._editMaxInputs(m);
        if (this.styleRefs.length > cap) parts.push(`${name} uses the first ${cap}`);
        continue;
      }
      const cap = ((m.constraints || {}).maxStyleReferences) || 0;
      if (this._modelRefs(m) && this.styleRefs.length > cap) parts.push(`${name} uses the first ${cap}`);
    }
    return parts.length ? parts.join(" · ") : "";
  },
  get runningJobs() { return (this.jobs || []).length; },
  get jobsLabel() {
    const jobs = this.jobs || [];
    if (!jobs.length) return this.busyLabel || "";
    if (jobs.length === 1) return jobs[0].phase || "Generating image";
    const phases = jobs.map((j) => j.phase).filter(Boolean);
    return `${jobs.length} generations running${phases.length ? " · " + phases[0] : ""}`;
  },
  get generateLabel() {
    const n = this.totalImageCount;
    const primary = this.modelById(this.model);
    if (primary && primary.is_edit) return n > 1 ? `Edit ${n} times` : "Edit image";
    return n > 1 ? `Generate ${n} images` : "Generate image";
  },

  // -------------------------------------------------------------- generation
  // ------------------------------------------------------------------- seed
  randomSeed() {
    this.seed = Math.floor(Math.random() * 1000000000);
    this._notify("info", `Seed ${this.seed} - reuse it to reproduce this image`);
  },

  useLastSeed() {
    if (this.lastSeed === null || this.lastSeed === undefined) {
      this._notify("info", "No seed recorded yet - generate once first");
      return;
    }
    this.seed = this.lastSeed;
    this._notify("success", `Seed ${this.lastSeed} loaded`);
  },

  clearSeed() {
    this.seed = null;
  },

  async generate() {
    if (!this.canGenerate) {
      const reason = this.generationBlockReason;
      if (reason) this._notify("error", reason);
      return;
    }
    this.saveSettings();
    const seq = (this.jobSeq = (this.jobSeq || 0) + 1);
    const job = {
      id: `g${seq}`,
      seq,
      label: "",
      phase: "Generating image",
      startedAt: Date.now(),
    };
    this.jobs = [...(this.jobs || []), job];
    this.genActive = (this.genActive || 0) + 1;
    this.busy = true;
    this.busyLabel = "Generating image";
    this.autoEnhanced = false;
    // Snapshot every parameter this run needs. A second Generate started while
    // this one is awaiting would otherwise rewrite its prompt, models and
    // settings mid-flight, so the first result would not match what was asked.
    const run = {
      prompt: this.prompt,
      models: this.activeModels.slice(),
      negativePrompt: this.negativePrompt,
      aspectRatio: this.aspectRatio,
      resolution: this.resolution,
      quality: this.quality,
      // Typed values can exceed what the gateway accepts; clamp before sending.
      steps: this.maxSteps ? Math.max(1, Math.min(Number(this.steps) || 1, this.maxSteps)) : null,
      // Documented ranges: cfg_scale 0 < x <= 20 (Venice schema).
      cfgScale: (this.cfgScale === null || this.cfgScale === undefined || this.cfgScale === "")
        ? null
        : Math.max(0.1, Math.min(20, Number(this.cfgScale) || 7.5)),
      seed: (() => {
        if (this.seed === null || this.seed === undefined || this.seed === "") return null;
        const n = Number(this.seed);
        if (!Number.isFinite(n)) return null;
        return Math.max(0, Math.min(this.MAX_SEED, Math.trunc(n)));
      })(),
      stylePreset: this.stylePreset,
      loraStrength: this.loraStrength,
      imageCount: this.imageCount,
      hideWatermark: this.hideWatermark,
      safeMode: this.safeMode,
      transparent: this.supportsTransparent && this.transparentBackground,
      imageFormat: this.imageFormat || "webp",
      chatModel: this.chatModel,
      // Editing models work on the attached images (all references, up to the
      // model's maxInputImages) or, when nothing is attached, the canvas.
      editSources: this.activeModels.some((id) => (this.modelById(id) || {}).is_edit)
        ? this.editSourceImages
        : [],
      canvasImage: this.image || null,
      canvasAssetId: this.imageAssetId || null,
      batch: this._newBatchId("g"),
      // asset_id rides along so the saved child record can point back at the
      // library images that shaped it (the gateway only needs the bytes).
      // References go to every model in the run; the client trims or drops
      // them per model that cannot take that many.
      styleRefs: (this.styleRefs || []).filter((r) => r && r.dataUrl).map((r) => ({
        image: r.dataUrl,
        strength: Math.min(1, Math.max(0.1, Number(r.strength) || 0.5)),
        asset_id: r.assetId || undefined,
      })),
    };
    job.label = (run.prompt || "").trim().slice(0, 60);
    try {
      // Optional pre-pass: short prompts benefit from added detail. Unlike
      // Venice's version this keeps the enhanced text visible and undoable.
      const raw = (run.prompt || "").trim();
      const isEditRun = run.models.some((id) => (this.modelById(id) || {}).is_edit);
      if (!isEditRun && this.autoEnhance && raw.length > 0 && raw.length < this.enhanceThreshold) {
        this.busyLabel = "Enhancing prompt";
        job.phase = "Enhancing prompt";
        try {
          const enhanced = await this._call("prompt", {
            action: "enhance",
            prompt: raw,
            chat_model: run.chatModel,
            target_model: run.models[0],
          });
          const next = (enhanced.prompt || "").trim();
          if (next && next.length > raw.length) {
            run.prompt = next;
            if (seq >= (this.canvasSeq || 0)) {
              this.prompt = next;
              this.autoEnhanced = true;
            }
          }
        } catch (err) {
          // Never block generation because enhancement failed.
        }
        this.busyLabel = "Generating image";
        job.phase = "Generating image";
      }
      const refs = run.styleRefs;
      const models = run.models;
      const editSources = run.editSources || [];
      const editImages = editSources.map((s) => s.image).filter(Boolean);
      const editAssets = editSources.map((s) => s.asset_id || '');
      const data = await this._call("generate", {
        model: models[0],
        models,
        batch: run.batch,
        prompt: run.prompt,
        style_references: refs.length ? refs : undefined,
        source_images: editImages.length ? editImages : undefined,
        source_image: editImages[0] || undefined,
        source_asset_ids: editImages.length ? editAssets : undefined,
        source_asset_id: editAssets[0] || undefined,
        negative_prompt: run.negativePrompt,
        aspect_ratio: run.aspectRatio,
        resolution: run.resolution,
        quality: run.quality,
        steps: run.steps,
        cfg_scale: run.cfgScale,
        seed: run.seed,
        style_preset: run.stylePreset === "None" ? "" : run.stylePreset,
        lora_strength: run.loraStrength,
        n: run.imageCount,
        hide_watermark: run.hideWatermark,
        safe_mode: run.safeMode,
        transparent_background: run.transparent,
        format: run.imageFormat,
      });
      const images = data.images || [];
      if (!images.length) throw new Error("No images returned");
      const runSeed = (data.seed !== undefined && data.seed !== null)
        ? data.seed
        : (run.seed === null || run.seed === undefined ? null : run.seed);
      if (seq >= (this.canvasSeq || 0)) this.lastSeed = runSeed;
      if (seq >= (this.canvasSeq || 0)) this.clearCompareSides();
      const batch = images.map((img) => ({
        id: img.id,
        url: img.url || `${MEDIA}?id=${img.id}`,
        thumb_url: img.thumb_url || "",
        model: img.model || "",
        settings: img.settings || {},
        width: img.width, height: img.height,
        prompt: img.prompt || run.prompt || "",
        parent: img.parent || "",
        ref_parents: img.ref_parents || [],
        batch: img.batch || run.batch || "",
      }));
      // Overlapping runs must not fight over the canvas: the most recently
      // started job owns it, so a slow older run cannot yank the view away.
      if (seq >= (this.canvasSeq || 0)) {
        this.canvasSeq = seq;
        this.lastBatch = batch;
        this.snapshot();
        this.setImage(batch[0].url, images[0]);
        this.adjustBase = this.image;
        this.resetAdjust();
      } else if (batch[0]) {
        this.lastBatch = [...batch, ...(this.lastBatch || [])];
      }
      await this.loadLibrary(1);
      this._loadStripReference();
      if (seq >= (this.canvasSeq || 0) && images.length > 1) {
        this.openCompareForBatch(this.lastBatch, run.prompt);
      }
      this.panel = "media";
      this.lastFailures = data.failures || [];
      this._notify("success", images.length > 1 ? `Generated ${images.length} images` : "Image generated");
      if (this.lastFailures.length) {
        // Name every model that failed, with its reason, so a partial run is
        // never a vague count the user cannot act on.
        const lines = this.lastFailures.map((f) => `${f.model}: ${f.error}`).join("; ");
        this._notify(
          "error",
          `${this.lastFailures.length} of ${models.length} models failed - ${lines}`,
        );
      }
    } catch (err) {
      this._notify("error", err.message);
    } finally {
      this.genActive = Math.max(0, (this.genActive || 1) - 1);
      this.jobs = (this.jobs || []).filter((j) => j.id !== job.id);
      if (this.genActive === 0) {
        this.busy = false;
        this.busyLabel = "";
      }
    }
  },

  // ------------------------------------------------------------------- canvas
  setImage(dataUrl, meta) {
    const raw = String(dataUrl || "");
    const isMediaUrl = raw.startsWith("/api/") || raw.startsWith("http");
    if (raw && !raw.startsWith("data:") && !isMediaUrl) {
      dataUrl = "data:image/png;base64," + raw.replace(/^base64,/, "");
    }
    this.image = dataUrl;
    this.imageUrl = isMediaUrl ? raw : null;
    this.imageAssetId = (meta && meta.id) || null;
    this.currentAsset = meta || null;
    this.disarmCanvasDelete();
    if (!meta || (meta.op !== "adjust" && meta.op !== "compare")) {
      this.adjustBase = dataUrl;
    }
    this.invalidateAdjustPreview();
    const img = new Image();
    img.onload = () => {
      this.imageWidth = img.naturalWidth;
      this.imageHeight = img.naturalHeight;
      this.resizeWidth = img.naturalWidth;
      this.resizeHeight = img.naturalHeight;
      this.cropRect = { x: 0.1, y: 0.1, w: 0.8, h: 0.8 };
    };
    img.src = dataUrl;
    try {
      const probe = new Image();
      probe.onload = () => {
        const c = document.createElement("canvas");
        c.width = 8; c.height = 8;
        const ctx = c.getContext("2d");
        ctx.drawImage(probe, 0, 0, 8, 8);
        const d = ctx.getImageData(0, 0, 8, 8).data;
        let transparent = false;
        for (let i = 3; i < d.length; i += 4) if (d[i] < 250) { transparent = true; break; }
        this.hasAlpha = transparent;
      };
      probe.src = dataUrl;
    } catch (err) { /* ignore */ }
  },

  // Empty the canvas without touching the library. Clearing resets every
  // piece of image state so the studio sees a genuinely empty canvas.
  clearCanvas() {
    if (!this.image) return;
    this.image = null;
    this.imageUrl = null;
    this.imageAssetId = null;
    this.imageWidth = 0;
    this.imageHeight = 0;
    this.hasAlpha = false;
    this.currentAsset = null;
    this.adjustBase = null;
    this.lastSeed = null;
    this.cropMode = false;
    this.compareMode = false;
    this.maskOn = false;
    this.maskDirty = false;
    this.undoStack = [];
    this.redoStack = [];
    this.appliedAdjust = { ...ADJUST_NEUTRAL };
    this.resetAdjust();
    this.disarmCanvasDelete();
    this._notify("info", "Canvas cleared");
  },

  // ------------------------------------------------------- canvas trash button
  // Two-press delete for the image on the canvas: the first press arms the
  // button (it turns red and reads "Confirm delete?"), the second press within
  // a few seconds runs the delete. A library image goes to the trash
  // (recoverable, and blocked while it is still a reference); a loose upload
  // or local edit that has no library record is only taken off the canvas.
  canvasDeleteArmed: false,
  get canvasTrashTitle() {
    if (!this.image) return "Nothing on the canvas to delete";
    if (this.canvasDeleteArmed) return "Press again to delete the image on the canvas";
    return this.imageAssetId
      ? "Move the canvas image to the trash (press twice to confirm)"
      : "Take the canvas image off the canvas (press twice to confirm)";
  },
  disarmCanvasDelete() {
    if (canvasDeleteTimer) { clearTimeout(canvasDeleteTimer); canvasDeleteTimer = null; }
    this.canvasDeleteArmed = false;
  },
  armCanvasDelete() {
    if (this.canvasDeleteArmed) {
      this.disarmCanvasDelete();
      return this.deleteCanvasImage();
    }
    if (!this.image) { this._notify("info", "Nothing on the canvas to delete"); return; }
    if (this.libraryBusy) { this._notify("info", "Another library action is still running"); return; }
    const id = this.imageAssetId;
    const a = this.currentAsset || {};
    if (id && a.id === id && Number(a.child_count || 0) > 0) {
      this._notify("error",
        "This image is the reference for other images. Delete its children first - a child cannot outlive its reference image.");
      return;
    }
    this.canvasDeleteArmed = true;
    if (canvasDeleteTimer) clearTimeout(canvasDeleteTimer);
    canvasDeleteTimer = setTimeout(() => {
      canvasDeleteTimer = null;
      this.canvasDeleteArmed = false;
    }, 8000);
  },
  async deleteCanvasImage() {
    const id = this.imageAssetId;
    if (!id) {
      if (this.image) this.clearCanvas();
      return;
    }
    const record = (this.currentAsset && this.currentAsset.id === id)
      ? this.currentAsset
      : ((this.library || []).find((x) => x && x.id === id) || { id });
    const ok = await this.deleteAsset(record, true);
    if (ok) {
      this.imageUrl = null;
      this.imageWidth = 0;
      this.imageHeight = 0;
      this.hasAlpha = false;
      this.currentAsset = null;
      this.adjustBase = null;
      this.undoStack = [];
      this.redoStack = [];
      this.disarmCanvasDelete();
    }
  },

  measureDisplay() {
    const img = document.querySelector(".vs-canvas-stack img");
    if (!img) return;
    const w = img.clientWidth || img.width || 0;
    if (w) this.displayW = w;
  },

  overlayRect() {
    const img = document.querySelector(".vs-canvas-stack img");
    return img ? img.getBoundingClientRect() : null;
  },

  // -------------------------------------------------------------- undo / redo
  snapshot() {
    if (!this.image) return;
    this.undoStack.push({ image: this.image, base: this.adjustBase });
    if (this.undoStack.length > 25) this.undoStack.shift();
    this.redoStack = [];
  },

  get canUndo() { return (this.undoStack || []).length > 0; },
  get canRedo() { return (this.redoStack || []).length > 0; },

  undo() {
    if (!this.canUndo) return;
    const prev = this.undoStack.pop();
    this.redoStack.push({ image: this.image, base: this.adjustBase });
    this.setImage(prev.image, null);
    this.adjustBase = prev.base || prev.image;
    this.resetAdjust();
    this._notify("info", "Undid the last change");
  },

  redo() {
    if (!this.canRedo) return;
    const next = this.redoStack.pop();
    this.undoStack.push({ image: this.image, base: this.adjustBase });
    this.setImage(next.image, null);
    this.adjustBase = next.base || next.image;
    this.resetAdjust();
    this._notify("info", "Redid the change");
  },

  // ------------------------------------------------------- before / after view
  // A/B compares two images the user chose. It used to compare against
  // whatever happened to be on the canvas last - after a four-image batch that
  // was image #1 versus image #1, which is why it made no sense.
  get compareBeforeUrl() { return (this.compareBefore && this.compareBefore.url) || ""; },
  get compareAfterUrl() { return (this.compareAfter && this.compareAfter.url) || ""; },

  get compareReady() {
    const before = this.compareBeforeUrl;
    const after = this.compareAfterUrl;
    return !!before && !!after && before !== after;
  },

  _canvasSide() {
    if (!this.image) return null;
    const meta = this.currentAsset || {};
    return {
      id: this.imageAssetId || "",
      url: this.image,
      label: meta.label || meta.prompt || (this.imageAssetId ? this.imageAssetId.slice(0, 8) : "canvas"),
    };
  },

  setCompareSide(which) {
    const side = this._canvasSide();
    if (!side) { this._notify("info", "Load an image first"); return; }
    const other = which === "before" ? "after" : "before";
    if (which === "before") this.compareBefore = side;
    else this.compareAfter = side;
    // One image cannot be both sides. If the opposite slot already holds this
    // exact image, drop it so that slot is genuinely empty and not left as a
    // duplicate that makes compareReady false while both slots look set.
    const otherSide = other === "before" ? this.compareBefore : this.compareAfter;
    if (otherSide && otherSide.url === side.url) {
      if (other === "before") this.compareBefore = null;
      else this.compareAfter = null;
    }
    // Canvas sent to A means the next thing needed is B, and vice versa.
    this.abTarget = other;
    this.abPicking = other;
    this._notify("success", which === "before"
      ? "Set the image on the canvas as BEFORE - now pick AFTER"
      : "Set the image on the canvas as AFTER - now pick BEFORE");
  },

  // Pickers: choose any image from the last batch or the visible library page.
  // The reference image the batch came from is listed FIRST and marked, so it is
  // never buried among the children and is obvious at a glance.
  get compareChoices() {
    const ref = this.compareReference;
    const batch = (this.lastBatch || [])
      .filter((b) => b && b.id && (!ref || b.id !== ref.id))
      .map((b) => ({
        id: b.id, label: b.label || b.model || b.id, model: b.model || "",
        thumb: b.thumb || "", thumb_url: b.thumb_url || "", source: "batch",
      }));
    const seen = new Set(batch.map((b) => b.id));
    if (ref) seen.add(ref.id);
    const library = (this.library || [])
      .filter((i) => i.id && !seen.has(i.id))
      .map((i) => ({ id: i.id, label: i.label || i.prompt || i.id, model: i.model || "",
        thumb: i.thumb || "", thumb_url: i.thumb_url || "", source: "library" }));
    const first = ref ? [{
      id: ref.id, label: (ref.label || "reference image") + " (reference)",
      model: ref.model || "", thumb: ref.thumb || "", thumb_url: ref.thumb_url || "", source: "reference",
      isReference: true,
    }] : [];
    return [...first, ...batch, ...library];
  },

  // Visual picking: choose which slot the next thumbnail click fills.
  abTarget: "before",
  abPicking: "",   // "" = collapsed, otherwise the slot being chosen
  setAbTarget(which) { this.abTarget = which === "after" ? "after" : "before"; },
  // Thumbnails are served by the cacheable media endpoint (kind=thumb), so the
  // library JSON no longer carries ~16 KB of base64 per image. Legacy inline
  // base64 is still honoured when a record happens to carry it.
  thumbSrc(item) {
    if (!item) return "";
    if (item.thumb_url) return item.thumb_url;
    if (item.thumb) return `data:image/jpeg;base64,${item.thumb}`;
    const id = item.id;
    return id ? `${MEDIA}?id=${encodeURIComponent(id)}&kind=thumb` : "";
  },
  compareThumb(item) {
    return this.thumbSrc(item);
  },
  abPickChoice(choice) {
    if (!choice || !choice.id) return;
    this.pickCompareSide(this.abTarget, choice.id);
    if (this.compareReady) {
      // Both sides chosen: collapse so the bar stays out of the way.
      this.abPicking = "";
      this.abTarget = "before";
    } else {
      // A then B needs no extra clicks.
      this.abTarget = "after";
      this.abPicking = "after";
    }
  },

  get abPickerOpen() {
    return !this.compareReady || !!this.abPicking;
  },

  abOpenPicker(which) {
    this.abTarget = which === "after" ? "after" : "before";
    this.abPicking = this.abTarget;
  },

  pickCompareSide(which, id) {
    if (!id) return;
    const item = this.compareChoices.find((c) => c.id === id) || { id, label: id };
    const side = { id, url: `${MEDIA}?id=${id}`, label: item.label };
    if (which === "before") this.compareBefore = side;
    else this.compareAfter = side;
  },

  swapCompareSides() {
    const before = this.compareBefore;
    this.compareBefore = this.compareAfter;
    this.compareAfter = before;
  },

  clearCompareSides() {
    this.abPicking = "";
    this.compareBefore = null;
    this.compareAfter = null;
    this.compareMode = false;
  },

  // Only auto-pick where it is unambiguous: this image is an edit of a parent,
  // so the parent is genuinely the before and this image is the after.
  autoPickCompare() {
    const parent = this.currentAsset && this.currentAsset.parent;
    const current = this._canvasSide();
    if (parent && current) {
      this.compareBefore = { id: parent, url: `${MEDIA}?id=${parent}`, label: "source image" };
      this.compareAfter = current;
      return true;
    }
    return false;
  },

  toggleCompare() {
    if (this.compareMode) { this.compareMode = false; return; }
    if (!this.compareReady) {
      // Unambiguous case first: this image is an edit, so its parent is the
      // real before.
      this.autoPickCompare();
      if (!this.compareReady) {
        this._notify("info", "Choose a BEFORE and an AFTER in the bar under the canvas");
      }
    }
    // Always open, so the pickers are reachable.
    this.compareMode = true;
  },

  setComparePos(value) { this.comparePos = Math.max(0, Math.min(100, Number(value) || 0)); },

  // ------------------------------------------- compare two library images
  get canCompareSelection() {
    return (this.selection || []).length >= 2;
  },

  get compareSelectionLabel() {
    const n = (this.selection || []).length;
    return n >= 2 ? `Compare ${n}` : "Compare";
  },

  async openCompare() {
    const ids = (this.selection || []);
    if (ids.length < 2) {
      this._notify("info", "Pick at least two images to compare");
      return;
    }
    this.comparePair = ids.map((id) => {
      const item = (this.library || []).find((x) => x.id === id) || { id };
      return {
        id,
        url: `${MEDIA}?id=${id}`,
        label: item.label || item.prompt || id,
        model: item.model || "",
        settings: item.settings || {},
        width: item.width, height: item.height,
        prompt: item.prompt || "",
        bytes: item.bytes, mime: item.mime,
        parent: item.parent || "",
        ref_parents: item.ref_parents || [],
      };
    });
    this.compareBatch = this.comparePair;
    this._loadCompareReference();
    this.compareBatchPrompt = this.comparePair[0] && this.comparePair[0].prompt || "";
    this.compareSelected = [];
    this.compareOpen = true;
  },

  closeCompare() {
    this.compareOpen = false;
    this.comparePair = [];
    this.compareBatch = [];
    this.compareBatchPrompt = "";
    this.compareSelected = [];
  },

  // ----------------------------------------- compare every image of one prompt
  // The strip under the canvas only knows the LAST run. The library keeps
  // every image with its prompt, so the same comparison can be reopened at
  // any time - after Clear, after a reload, after a week.
  // Every image of ONE run by its run id - the exact batch, no guessing.
  async fetchRunBatch(batchId) {
    const id = String(batchId || "").trim();
    if (!id) return [];
    try {
      const data = await this._call("library", {
        action: "list", page: 1, per_page: 120, sort: "newest", batch: id,
      });
      return (data.items || []).filter((it) => String(it.batch || "") === id).map((it) => ({
        id: it.id,
        url: `${MEDIA}?id=${it.id}`,
        thumb_url: it.thumb_url || "",
        label: it.label || it.prompt || it.id,
        model: it.model || "",
        settings: it.settings || {},
        prompt: it.prompt || "",
        width: it.width, height: it.height,
        parent: it.parent || "",
        ref_parents: it.ref_parents || [],
        batch: it.batch || "",
        child_count: it.child_count || 0,
      }));
    } catch (err) { return []; }
  },

  // Legacy images predate run ids. Group them by prompt AND lineage: a
  // generation and an edit that merely share wording are never one batch.
  _legacySameRun(own, other) {
    if (!own || !other || other.id === own.id) return false;
    const p1 = String(own.prompt || "").trim();
    const p2 = String(other.prompt || "").trim();
    if (!p1 || p1 !== p2) return false;
    const isEdit = (x) => x.kind === "edit" || x.kind === "ai_edit" || x.kind === "chat_edit" || x.op === "ai_edit";
    if (isEdit(own) !== isEdit(other)) return false;
    return String(own.parent || "") === String(other.parent || "");
  },

  async fetchPromptBatch(prompt) {
    const text = String(prompt || "").trim();
    if (!text) return [];
    try {
      // Ask for both the exact filter and a plain text search: the search
      // fallback keeps working even when the running backend has not picked up
      // the exact-prompt field yet, and the client-side compare is exact.
      const data = await this._call("library", {
        action: "list", page: 1, per_page: 120, sort: "newest",
        q: text.slice(0, 160), prompt_exact: text,
      });
      const items = (data.items || []).filter(
        (it) => !it.prompt || String(it.prompt).trim() === text,
      );
      return items.map((it) => ({
        id: it.id,
        url: `${MEDIA}?id=${it.id}`,
        thumb_url: it.thumb_url || "",
        label: it.label || it.prompt || it.id,
        model: it.model || "",
        settings: it.settings || {},
        prompt: it.prompt || text,
        width: it.width, height: it.height,
        favorite: !!it.favorite,
        parent: it.parent || "",
        ref_parents: it.ref_parents || [],
        batch: it.batch || "",
        kind: it.kind || "", op: it.op || "",
        child_count: it.child_count || 0,
      }));
    } catch (err) {
      this._notify("error", `Compare: ${err.message}`);
      return [];
    }
  },

  async openCompareBatch(source) {
    const src = source || {};
    const prompt = String(src.prompt || this.prompt || "").trim();
    const srcBatch = String(src.batch || "").trim();
    if (!prompt && !srcBatch) { this._notify("info", "This image has no prompt to match"); return; }
    let items = [];
    if (srcBatch) {
      items = await this.fetchRunBatch(srcBatch);
    } else if (prompt) {
      // Legacy image with no run id: only its own lineage class counts. A
      // generation and an edit that merely share wording are not one batch.
      const own = { id: src.id, prompt, kind: src.kind || "", op: src.op || "", parent: src.parent || "" };
      items = (await this.fetchPromptBatch(prompt)).filter((it) => it.id === own.id || this._legacySameRun(own, it));
    }
    if (items.length < 2) {
      this._notify("info", "No other image shares this run yet");
      return;
    }
    this.compareBatch = items;
    this.compareBatchPrompt = prompt;
    this.compareSelected = [];
    this.comparePair = items.slice(0, 2);
    this.compareOpen = true;
  },

  // Show a just-finished run straight away, with keep/delete available.
  openCompareForBatch(batch, prompt) {
    const items = (batch || []).filter((b) => b && b.id).map((b) => ({
      id: b.id,
      url: b.url || `${MEDIA}?id=${b.id}`,
      thumb_url: b.thumb_url || "",
      label: b.label || b.prompt || b.model || b.id,
      model: b.model || "",
      settings: b.settings || {},
      prompt: prompt || b.prompt || "",
      width: b.width, height: b.height,
      parent: b.parent || "",
      ref_parents: b.ref_parents || [],
      batch: b.batch || "",
      child_count: b.child_count || 0,
    }));
    this.compareBatch = items;
    this._loadCompareReference();
    // With a reference image on screen, a single child is still a comparison
    // (reference vs child). Without one, two images are needed.
    if (items.length < 2 && !this.compareReference) return;
    this.compareBatchPrompt = prompt || "";
    this.compareSelected = [];
    this.comparePair = items.slice(0, 2);
    this.compareOpen = true;
  },

  // ------------------------------------- ticking images inside the compare view
  isComparePicked(id) { return (this.compareSelected || []).includes(id); },

  get comparePickedCount() { return (this.compareSelected || []).length; },

  // The confirm bar normally lives in the library panel, which sits behind the
  // full-screen compare overlay - so the overlay renders its own copy.
  get compareConfirmOpen() {
    return String(this.confirmKind || "").indexOf("compare_") === 0;
  },

  // The strip sits above the canvas, so a confirm raised from it renders inside
  // the strip instead of down in the library panel.
  get stripConfirmOpen() {
    return String(this.confirmKind || "").indexOf("strip_") === 0;
  },

  toggleComparePick(id) {
    if (!id) return;
    const list = [...(this.compareSelected || [])];
    const at = list.indexOf(id);
    if (at >= 0) list.splice(at, 1); else list.push(id);
    this.compareSelected = list;
  },

  selectAllCompare() {
    this.compareSelected = (this.compareBatch || []).map((i) => i.id).filter(Boolean);
  },

  clearComparePicks() { this.compareSelected = []; },

  // Keep the ticked images, send every other image of this batch to the trash.
  async keepComparePicks(confirmed, kind) {
    if (this.libraryBusy) { this._notify("info", "Another library action is still running"); return; }
    const keep = new Set(this.compareSelected || []);
    if (!keep.size) { this._notify("info", "Tick the images you want to keep first"); return; }
    const trash = (this.compareBatch || [])
      .filter((i) => i.id && !keep.has(i.id)).map((i) => i.id);
    if (!trash.length) { this._notify("info", "Nothing to delete - every image is ticked"); return; }
    if (!confirmed) {
      this.askConfirm(kind || "compare_keep",
        `Keep ${keep.size} and move the other ${trash.length} to the trash?`, { trash });
      return;
    }
    await this._trashCompareIds(trash, `Kept ${keep.size}; ${trash.length} sent to the trash`);
  },

  async deleteComparePicks(confirmed, kind) {
    if (this.libraryBusy) { this._notify("info", "Another library action is still running"); return; }
    const ids = [...(this.compareSelected || [])];
    if (!ids.length) { this._notify("info", "Tick the images you want to delete first"); return; }
    if (!confirmed) {
      this.askConfirm(kind || "compare_trash", `Move ${ids.length} image(s) to the trash?`, { trash: ids });
      return;
    }
    await this._trashCompareIds(ids, `${ids.length} image(s) sent to the trash`);
  },

  // Per-card keeper: this one stays, the rest of the batch goes to the trash.
  async keepOneCompare(side, confirmed) {
    if (!side || !side.id) return;
    if (this.libraryBusy) { this._notify("info", "Another library action is still running"); return; }
    const trash = (this.compareBatch || [])
      .filter((i) => i.id && i.id !== side.id).map((i) => i.id);
    if (!trash.length) { this.closeCompare(); return; }
    if (!confirmed) {
      this.askConfirm("compare_keep_one",
        `Keep this one and move the other ${trash.length} to the trash?`, { trash, keepId: side.id });
      return;
    }
    await this._trashCompareIds(trash, `Kept ${side.model || "this image"}; ${trash.length} sent to the trash`);
  },

  async _trashCompareIds(ids, message) {
    this.libraryBusy = true;
    try {
      let blocked = [];
      try {
        const data = await this._call("library", { action: "batch", verb: "trash", ids });
        blocked = (data && data.blocked) || [];
      } catch (err) {
        // The backend refuses a reference image that still has children; fall
        // back to deleting one at a time so the rest of the batch still goes.
        blocked = [];
        for (const id of ids) {
          try {
            await this._call("library", { action: "delete", id });
          } catch (inner) {
            if (inner.message && /child/i.test(inner.message)) blocked.push(id);
            else throw inner;
          }
        }
      }
      const gone = new Set(ids.filter((id) => !blocked.includes(id)));
      this.compareBatch = (this.compareBatch || []).filter((i) => !gone.has(i.id));
      this.compareSelected = (this.compareSelected || []).filter((id) => !gone.has(id));
      // Keep the strip under the canvas truthful: a trashed image must not
      // stay clickable there.
      this.lastBatch = (this.lastBatch || []).filter((b) => !gone.has(b.id));
      await this.reloadLibrary();
      if (this.panel === "timeline" || (this.timelineItems || []).length) await this.loadTimeline();
      if (this.trashOpen) await this.loadTrash();
      this._notify("success", message);
      if ((this.compareBatch || []).length < 2 && !this.compareReference) this.closeCompare();
    } catch (err) {
      this._notify("error", err.message);
    } finally {
      this.libraryBusy = false;
    }
  },

  // ------------------------------------------- strip under the canvas
  // The strip is what the plugin shows automatically after a run, so it gets
  // the same triage as the full compare view instead of only Clear. It is
  // rebuilt from lastBatch on demand rather than seeded reactively, so nothing
  // writes state while Alpine is evaluating it.
  // Compare only the ticked images from the strip in the full-size view.
  compareStripPicks() {
    const picked = new Set(this.compareSelected || []);
    const pickedItems = (this.lastBatch || []).filter((b) => b && b.id && picked.has(b.id));
    if (pickedItems.length < 2) {
      this._notify("info", "Tick at least two images to compare");
      return;
    }
    this.openCompareForBatch(pickedItems, (pickedItems[0] && pickedItems[0].prompt) || this.prompt);
  },

  seedCompareFromStrip() {
    const items = (this.lastBatch || []).filter((b) => b && b.id).map((b) => ({
      id: b.id,
      url: b.url || `${MEDIA}?id=${b.id}`,
      label: b.label || b.model || b.id,
      model: b.model || "",
      settings: b.settings || {},
      prompt: b.prompt || this.prompt || "",
      width: b.width, height: b.height,
      parent: b.parent || "", ref_parents: b.ref_parents || [], batch: b.batch || "",
    }));
    if (!items.length) return [];
    this.compareBatch = items;
    this.compareBatchPrompt = (items[0] && items[0].prompt) || this.prompt || "";
    return items;
  },

  // Only images that are still in this run count as ticked for the strip.
  get stripPickedCount() {
    const live = new Set((this.lastBatch || []).map((b) => b.id).filter(Boolean));
    return (this.compareSelected || []).filter((id) => live.has(id)).length;
  },

  async keepStripPicks(confirmed) {
    if (!this.stripPickedCount) { this._notify("info", "Tick the images you want to keep first"); return; }
    this.seedCompareFromStrip();
    await this.keepComparePicks(confirmed, "strip_keep");
  },

  async deleteStripPicks(confirmed) {
    if (!this.stripPickedCount) { this._notify("info", "Tick the images you want to delete first"); return; }
    this.seedCompareFromStrip();
    await this.deleteComparePicks(confirmed, "strip_trash");
  },

  loadCompareSide(item) {
    if (!item || !item.url) return;
    this.snapshot();
    this.setImage(item.url, item);
    this.adjustBase = item.url;
    this.resetAdjust();
    this.closeCompare();
    this.syncBatchForAsset(item);
  },

  // ------------------------------------ reuse the full settings of an asset
  reuseSettings(item) {
    const rec = item || this.infoAsset;
    if (!rec) return;
    const okay = [];

    // The model must be applied first: syncModelConstraints rewrites the
    // sizing fields with that model's defaults, so anything set before it
    // would be silently overwritten.
    if (rec.model && this.modelById(rec.model)) {
      this.setPrimaryModel(rec.model);
      okay.push("model");
    }
    if (rec.prompt) this.prompt = rec.prompt;

    const st = rec.settings || {};
    const ar = st.aspect_ratio || rec.aspect_ratio;
    if (ar && this.modelAspectRatios.includes(ar)) { this.aspectRatio = ar; okay.push("ratio"); }
    const res = st.resolution || rec.resolution;
    if (res && this.modelResolutions.includes(res)) { this.resolution = res; okay.push("resolution"); }
    const qua = st.quality || rec.quality;
    if (qua && this.modelQualities.includes(qua)) { this.quality = qua; okay.push("quality"); }
    if (st.steps && this.maxSteps) { this.steps = Math.min(Number(st.steps), this.maxSteps); okay.push("steps"); }
    if (st.cfg_scale) { this.cfgScale = Number(st.cfg_scale); okay.push("cfg"); }
    if (st.style_preset && this.stylePresets.includes(st.style_preset)) {
      this.stylePreset = st.style_preset;
      okay.push("style");
    }
    const seed = (rec.seed !== undefined && rec.seed !== null) ? rec.seed : st.seed;
    if (seed !== undefined && seed !== null) { this.seed = Number(seed); okay.push("seed"); }

    this.closeInfo();
    this._notify("success", okay.length ? `Restored: ${okay.join(", ")}` : "Prompt restored");
  },

  // Drag anywhere on a comparison stage. The old A/B bar used a full-area
  // invisible range input, which only moved on the exact thumb; now both
  // surfaces share this pointer-drag path.
  startCompareDragIn(el, evt) {
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const apply = (clientX) => {
      this.setComparePos(((clientX - rect.left) / Math.max(1, rect.width)) * 100);
    };
    if (evt && typeof evt.clientX === "number") apply(evt.clientX);
    const move = (e) => apply(e.clientX);
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  },

  startCompareDrag(evt) {
    const stack = document.querySelector(".vs-canvas-stack");
    if (!stack) return;
    const rect = stack.getBoundingClientRect();
    const move = (event) => {
      const pct = ((event.clientX - rect.left) / Math.max(1, rect.width)) * 100;
      this.setComparePos(pct);
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    evt.preventDefault();
  },

  // -------------------------------------------------------------------- zoom
  get zoomPercent() { return Math.round((Number(this.zoom) || 1) * 100); },
  get maxZoom() { return 16; },
  get canZoomIn() { return (Number(this.zoom) || 1) < this.maxZoom; },
  get canZoomOut() { return (Number(this.zoom) || 1) > 0.25; },

  setZoom(value, silent) {
    const next = Math.min(this.maxZoom, Math.max(0.25, Number(value) || 1));
    this.zoom = Math.round(next * 1000) / 1000;
    if (silent) return;
    const run = () => this.measureDisplay();
    if (typeof requestAnimationFrame === "function") requestAnimationFrame(run);
    else setTimeout(run, 0);
  },

  zoomIn() { this.setZoom((Number(this.zoom) || 1) * 1.25); },
  zoomOut() { this.setZoom((Number(this.zoom) || 1) / 1.25); },
  zoomReset() { this.setZoom(1); },

  zoomToActualSize() {
    const img = document.querySelector(".vs-canvas-stack img");
    const natural = img && img.naturalWidth ? img.naturalWidth : this.imageWidth;
    if (!img || !natural) return;
    const shown = img.getBoundingClientRect().width / (Number(this.zoom) || 1);
    if (!shown) return;
    this.setZoom(natural / shown);
  },

  openFullView() {
    if (!this.image) return;
    this.fullView = true;
    this.fullViewFit = true;
    this.fullViewScale = 1;
    this.fullViewPan = { x: 0, y: 0 };
  },

  toggleFullViewFit() { this.fullViewFit = !this.fullViewFit; this.fullViewPan = { x: 0, y: 0 }; },
  closeFullView() { this.fullView = false; this.fullViewScale = 1; this.fullViewPan = { x: 0, y: 0 }; this.disarmCanvasDelete(); },

  // Zoom inside the full size viewer: the fit mode scales the contained image,
  // so the same - / % / + strip works there as on the canvas.
  get fullViewPercent() { return Math.round((Number(this.fullViewScale) || 1) * 100); },
  fullViewZoomIn() { this.fullViewScale = Math.min(8, Math.round((Number(this.fullViewScale) || 1) * 1.25 * 1000) / 1000); },
  fullViewZoomOut() { this.fullViewScale = Math.max(0.25, Math.round((Number(this.fullViewScale) || 1) * 0.8 * 1000) / 1000); },
  fullViewZoomReset() { this.fullViewScale = 1; this.fullViewPan = { x: 0, y: 0 }; },

  // Drag-to-pan while the viewer is zoomed past its box (fit mode only; the
  // actual-pixels mode pans with scrollbars through startCanvasPan).
  startFullViewPan(evt) {
    if (!evt || evt.button !== 0) return;
    if (this.fullViewFit && (Number(this.fullViewScale) || 1) <= 1) return;
    const t = evt.target;
    if (t && t.closest && t.closest("button, input, select, a, label")) return;
    const sx = evt.clientX, sy = evt.clientY;
    const x0 = this.fullViewPan.x, y0 = this.fullViewPan.y;
    let moved = false;
    const move = (e) => {
      const dx = e.clientX - sx, dy = e.clientY - sy;
      if (Math.abs(dx) + Math.abs(dy) > 3) moved = true;
      this.fullViewPan = { x: x0 + dx, y: y0 + dy };
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      if (moved) this._panMovedAt = Date.now();
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    evt.preventDefault();
  },

  // Trash the image shown in the full size viewer and step on to the next one
  // in the sequence, so the viewer never ends up pointing at a deleted image.
  async fullViewTrash() {
    if (!this.image) return;
    if (!this.canvasDeleteArmed) { this.armCanvasDelete(); return; }
    const idx = this.navIndex;
    const id = this.imageAssetId;
    this.disarmCanvasDelete();
    await this.deleteCanvasImage();
    if (!this.fullView) return;
    const items = this.navItems;
    if (!id || !items.length) { this.closeFullView(); return; }
    const next = items[Math.min(Math.max(idx, 0), items.length - 1)];
    if (!next) { this.closeFullView(); return; }
    this.setImage(next.url, next);
    this.adjustBase = next.url;
    this.resetAdjust();
    this.enrichCurrentAsset();
  },

  // Tools / Info from the full size viewer: close the overlay first so the
  // panel it opens is visible (the expanded library hides the tools panel).
  fullViewTools() {
    this.closeFullView();
    if (this.libraryExpanded) this.toggleLibraryExpanded(false);
    this.panel = "tools";
  },

  fullViewCompare() {
    this.closeFullView();
    if (this.libraryExpanded) this.toggleLibraryExpanded(false);
    this.toggleCompare();
  },

  fullViewShowInfo() {
    const a = this.currentAsset || (this.imageAssetId ? { id: this.imageAssetId } : null);
    if (a) this.showInfo(a);
  },

  // Background click closes the full size viewer, unless it was the tail end
  // of a drag-pan (releasing the mouse over the backdrop must not close it).
  closeFullViewBg() {
    if (this._panMovedAt && Date.now() - this._panMovedAt < 250) return;
    this.closeFullView();
  },

  // Left-click drag panning for any scrollable image box (the canvas wrap
  // and the full size viewer). Works by driving scrollLeft / scrollTop, so it
  // stays in sync with the scrollbars and never fights the zoom transform.
  startCanvasPan(evt) {
    if (!evt || evt.button !== 0 || evt.defaultPrevented) return;
    const wrap = evt.currentTarget;
    if (!wrap) return;
    const t = evt.target;
    if (t && t.closest && t.closest(".vs-mask, .vs-crop-overlay, .vs-text-overlay, .vs-compare-divider, .vs-ab-stage, button, input, select, a, label")) return;
    if (this.cropMode) return;
    const maxX = wrap.scrollWidth - wrap.clientWidth;
    const maxY = wrap.scrollHeight - wrap.clientHeight;
    if (maxX <= 1 && maxY <= 1) return;   // nothing to pan, leave clicks alone
    const sx = evt.clientX, sy = evt.clientY;
    const left0 = wrap.scrollLeft, top0 = wrap.scrollTop;
    this.panning = true;
    let moved = false;
    const move = (e) => {
      wrap.scrollLeft = Math.max(0, Math.min(maxX, left0 - (e.clientX - sx)));
      wrap.scrollTop = Math.max(0, Math.min(maxY, top0 - (e.clientY - sy)));
      if (Math.abs(e.clientX - sx) > 2 || Math.abs(e.clientY - sy) > 2) moved = true;
      if (e.cancelable) e.preventDefault();
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      this.panning = false;
      if (moved) this._panMovedAt = Date.now();
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
    evt.preventDefault();
  },

  // ----------------------------------------------------------------- AI edit
  syncEditDefaults() {
    const m = this.editModelInfo;
    const res = (((m || {}).constraints || {}).resolutions) || [];
    if (res.length) {
      if (!res.includes(this.editResolution)) {
        this.editResolution = (m.constraints || {}).defaultResolution || res[0];
      }
    } else {
      this.editResolution = "";
    }
  },

  get editModelInfo() {
    return (this.editModels || []).find((m) => m.id === this.editModel) || null;
  },
  get editModelUnavailable() { return !!(this.editModelInfo && this.editModelInfo.unavailable); },
  editModelOptionLabel(m) {
    if (!m) return "";
    const price = (m.pricing && m.pricing.inpaint && typeof m.pricing.inpaint.usd === "number")
      ? ` · $${m.pricing.inpaint.usd}` : "";
    return `${m.name || m.id}${price}${m.unavailable ? " · unavailable" : ""}`;
  },
  get editResolutions() {
    return (((this.editModelInfo || {}).constraints || {}).resolutions) || [];
  },
  get editPromptLimit() {
    return (((this.editModelInfo || {}).constraints || {}).promptCharacterLimit) || 32000;
  },
  editUnitCost(modelId) {
    const m = (this.editModels || []).find((x) => x.id === (modelId || this.editModel)) || this.editModelInfo;
    if (!m) return null;
    const pricing = m.pricing || {};
    const constraints = m.constraints || {};
    const res = this.editResolutions.includes(this.editResolution)
      ? this.editResolution
      : (constraints.defaultResolution || (constraints.resolutions || [])[0]);
    if (res && pricing.resolutions && pricing.resolutions[res] && typeof pricing.resolutions[res].usd === "number") {
      return pricing.resolutions[res].usd;
    }
    const flat = pricing.inpaint;
    if (flat && typeof flat.usd === "number") return flat.usd;
    if (pricing.resolutions) {
      const first = Object.values(pricing.resolutions)[0];
      if (first && typeof first.usd === "number") return first.usd;
    }
    return null;
  },
  get editCostLabel() {
    const c = this.editUnitCost(this.editModel);
    return c === null ? "" : `${money(c)} per edit`;
  },
  get editWillMask() { return this.maskOn && this.maskDirty; },
  get canAiEdit() {
    const usable = this.activeEditModels.some((id) => {
      const m = (this.editModels || []).find((x) => x.id === id);
      return m && !m.unavailable;
    });
    return !!this.image && usable
      && !!(this.editInstruction || "").trim() && !this.busy;
  },
  get editBlockReason() {
    if (this.editModelUnavailable) return "This editing model is flagged unavailable by the gateway - pick another one";
    return "";
  },

  // -------------------------------------------------- mask / doodle brush
  // The paint canvas sits over the picture at the image's natural size.
  //  * mask mode:   the ALPHA channel is the mask (the colour is only a tint)
  //  * doodle mode: the RGBA pixels ARE the sketch, exactly as drawn, so the
  //                 colours carry meaning for the prompt.
  setPaintMode(mode) {
    const target = mode === "doodle" ? "doodle" : "mask";
    // Clicking the mode that is already painting turns the mask/doodle off.
    if (this.maskOn && this.paintMode === target) {
      this.toggleMask();
      return;
    }
    const changed = this.paintMode !== target;
    this.paintMode = target;
    if (this.paintMode === "doodle" && this.brushMode !== "paint" && this.brushMode !== "erase") {
      this.brushMode = "paint";
    }
    if (changed && this.maskDirty) {
      // Mask and doodle share one stroke layer and an edit can only use one of
      // them, so switching modes cannot keep the old strokes.
      this._clearStrokes();
      this._notify("info", "Mask and doodle cannot be combined - the earlier strokes were cleared. Use one or the other per edit.");
    }
    if (!this.maskOn && this.image) this.toggleMask();
  },

  setDoodleColor(color) {
    if (typeof color === "string" && color) this.doodleColor = color;
    this.brushMode = "paint";
  },

  _strokeUndo() {
    if (!this._strokeSnaps) this._strokeSnaps = [];
    return this._strokeSnaps;
  },

  // Snapshot the paint canvas before a stroke starts so undo can restore it.
  _pushStrokeUndo() {
    const canvas = this.ensureMaskCanvas();
    if (!canvas) return;
    try {
      const stack = this._strokeUndo();
      stack.push(canvas.toDataURL("image/png"));
      if (stack.length > 12) stack.shift();
    } catch (err) { /* ignore */ }
  },

  async undoStroke() {
    const stack = this._strokeUndo();
    const snap = stack.pop();
    if (!snap) { this._notify("info", "Nothing to undo"); return; }
    const canvas = this.ensureMaskCanvas();
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    await new Promise((resolve) => {
      const img = new Image();
      img.onload = () => { ctx.clearRect(0, 0, canvas.width, canvas.height); ctx.drawImage(img, 0, 0); resolve(); };
      img.onerror = () => resolve();
      img.src = snap;
    });
    this.maskDirty = stack.length > 0 ? this._canvasHasInk() : false;
  },

  _canvasHasInk() {
    const canvas = document.getElementById("vs-mask-canvas");
    if (!canvas) return false;
    try {
      const data = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
      for (let i = 3; i < data.length; i += 400) if (data[i] > 8) return true;
    } catch (err) { /* ignore */ }
    return false;
  },

  ensureMaskCanvas() {
    const canvas = document.getElementById("vs-mask-canvas");
    if (!canvas) return null;
    const img = document.querySelector(".vs-canvas-stack img");
    const w = (img && img.naturalWidth) || this.imageWidth || 0;
    const h = (img && img.naturalHeight) || this.imageHeight || 0;
    if (!w || !h) return null;
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
      canvas.getContext("2d").clearRect(0, 0, w, h);
      this.maskDirty = false;
      this._lastPoint = null;
    }
    return canvas;
  },

  // Called from the canvas image @load: a new picture invalidates the mask.
  syncMaskCanvas() {
    this.maskDirty = false;
    this._lastPoint = null;
    const canvas = document.getElementById("vs-mask-canvas");
    if (!canvas) return;
    const w = this.imageWidth || 0;
    const h = this.imageHeight || 0;
    if (!w || !h) return;
    canvas.width = w;
    canvas.height = h;
    canvas.getContext("2d").clearRect(0, 0, w, h);
  },

  toggleMask() {
    if (!this.image) { this._notify("error", "Load or generate an image first"); return; }
    this.cropMode = false;
    this.textEdit = false;
    this.maskOn = !this.maskOn;
    if (this.maskOn) {
      const run = () => { this.ensureMaskCanvas(); this.measureDisplay(); };
      if (window.Alpine && window.Alpine.nextTick) window.Alpine.nextTick(run);
      else setTimeout(run, 0);
    } else {
      this._painting = false;
      this._lastPoint = null;
    }
  },

  _clearStrokes() {
    const canvas = this.ensureMaskCanvas();
    if (canvas) canvas.getContext("2d").clearRect(0, 0, canvas.width, canvas.height);
    this.maskDirty = false;
    this._lastPoint = null;
    this._strokeSnaps = [];
  },

  clearMask() {
    this._clearStrokes();
    this._notify("info", this.paintMode === "doodle" ? "Doodle cleared" : "Mask cleared");
  },

  _maskPoint(evt) {
    const canvas = document.getElementById("vs-mask-canvas");
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    return {
      x: (evt.clientX - rect.left) * (canvas.width / rect.width),
      y: (evt.clientY - rect.top) * (canvas.height / rect.height),
      scale: canvas.width / rect.width,
    };
  },

  maskDown(evt) {
    if (!this.maskOn) return;
    const canvas = this.ensureMaskCanvas();
    if (!canvas) return;
    this._painting = true;
    this._lastPoint = null;
    this._pushStrokeUndo();
    try { canvas.setPointerCapture(evt.pointerId); } catch (err) { /* ignore */ }
    this._paint(evt);
    evt.preventDefault();
  },
  maskMove(evt) {
    if (!this.maskOn || !this._painting) return;
    this._paint(evt);
  },
  maskUp(evt) {
    this._painting = false;
    this._lastPoint = null;
    const canvas = document.getElementById("vs-mask-canvas");
    if (canvas && evt && evt.pointerId !== undefined) {
      try { canvas.releasePointerCapture(evt.pointerId); } catch (err) { /* ignore */ }
    }
  },

  _paint(evt) {
    const canvas = document.getElementById("vs-mask-canvas");
    if (!canvas) return;
    const p = this._maskPoint(evt);
    if (!p) return;
    const ctx = canvas.getContext("2d");
    const radius = Math.max(1, (Number(this.brushSize) || 48) / 2 * p.scale);
    ctx.globalCompositeOperation = this.brushMode === "erase" ? "destination-out" : "source-over";
    // Mask is one tint (the alpha is the mask). Doodle uses the chosen colour
    // at full opacity so the model can tell the strokes apart by colour.
    const ink = this.paintMode === "doodle" ? (this.doodleColor || "#3b82f6") : "rgb(255,80,120)";
    ctx.fillStyle = ink;
    ctx.strokeStyle = ink;
    ctx.globalAlpha = this.paintMode === "doodle" ? 1 : 1;
    ctx.lineWidth = radius * 2;
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.arc(p.x, p.y, radius, 0, Math.PI * 2);
    ctx.fill();
    if (this._lastPoint) {
      ctx.beginPath();
      ctx.moveTo(this._lastPoint.x, this._lastPoint.y);
      ctx.lineTo(p.x, p.y);
      ctx.stroke();
    }
    this._lastPoint = p;
    this.maskDirty = true;
  },

  get maskDataUrl() {
    const canvas = document.getElementById("vs-mask-canvas");
    return canvas ? canvas.toDataURL("image/png") : null;
  },

  // Every editing model a tool run will use: the primary first, then extras.
  get activeEditModels() {
    const ids = [];
    for (const id of [this.editModel, ...(this.editExtras || [])]) {
      if (id && (this.editModels || []).some((m) => m.id === id) && !ids.includes(id)) ids.push(id);
    }
    return ids;
  },
  get editModelChoices() {
    const used = new Set(this.activeEditModels);
    return (this.editModels || []).filter((m) => !used.has(m.id) && !m.unavailable);
  },
  addEditModel(id) {
    const mid = String(id || "").trim();
    if (!mid || mid === this.editModel || (this.editExtras || []).includes(mid)) return;
    if (!(this.editModels || []).some((m) => m.id === mid)) return;
    this.editExtras = [...(this.editExtras || []), mid];
    this.saveSettings();
  },
  addEditModelFromSelect(event) {
    const el = event && event.target;
    if (el) { this.addEditModel(el.value); el.value = ""; }
  },
  removeEditModel(id) {
    this.editExtras = (this.editExtras || []).filter((x) => x !== id);
    this.saveSettings();
  },
  // Make a model the primary one (its constraints drive resolution/limits).
  setEditPrimary(id) {
    if (!id || !(this.editModels || []).some((m) => m.id === id)) return;
    const prev = this.editModel;
    this.editModel = id;
    this.editExtras = (this.editExtras || []).filter((x) => x !== id && x !== prev);
    if (prev && prev !== id && (this.editModels || []).some((m) => m.id === prev)) {
      this.editExtras = [prev, ...this.editExtras];
    }
    this.syncEditDefaults();
    this.saveSettings();
  },

  async aiEdit() {
    if (!this.image) { this._notify("error", "Load or generate an image first"); return; }
    if (this.busy) { this._notify("info", "Another operation is still running"); return; }
    const prompt = (this.editInstruction || "").trim();
    if (!prompt) { this._notify("error", "Describe the change you want"); return; }
    const models = this.activeEditModels.filter((id) => {
      const m = (this.editModels || []).find((x) => x.id === id);
      return m && !m.unavailable;
    });
    if (!models.length) {
      this._notify("error", this.editModelUnavailable
        ? "This editing model is flagged unavailable by the gateway - pick another one"
        : "Choose an AI editing model");
      return;
    }
    const masked = this.maskOn && this.maskDirty;
    const maskPng = masked ? this.maskDataUrl : null;
    const paintMode = this.paintMode === "doodle" ? "doodle" : "mask";
    const batchId = this._newBatchId("e");
    const sourceId = this.imageAssetId || "";
    const sourceImage = this.image;
    this.snapshot();
    this.busy = true;
    this.busyLabel = masked
      ? (paintMode === "doodle" ? "Applying doodle edit" : "Applying AI patch")
      : "AI editing image";
    try {
      // ONE mask/doodle, several models at once: each gets the same source and
      // the same strokes, so the results are directly comparable.
      const calls = models.map((modelId) => {
        const m = (this.editModels || []).find((x) => x.id === modelId) || {};
        const payload = {
          action: "ai_edit",
          image: sourceImage,
          source_asset_id: sourceId || undefined,
          batch: batchId,
          prompt,
          model: modelId,
          format: this.imageFormat || "webp",
          softness: this.softness,
          blend_color: paintMode === "doodle" ? false : this.blendColor,
          safe_mode: this.safeMode,
          paint_mode: paintMode,
        };
        const res = (((m.constraints || {}).resolutions) || []);
        if (res.length && res.includes(this.editResolution)) payload.resolution = this.editResolution;
        else if (res.length) payload.resolution = (m.constraints || {}).defaultResolution || res[0];
        if (masked && maskPng) payload.mask = maskPng;
        return this._call("edit", payload).then(
          (data) => ({ modelId, data }),
          (err) => ({ modelId, error: err && err.message ? err.message : String(err) }),
        );
      });
      const settled = await Promise.all(calls);
      const ok = settled.filter((r) => r && r.data);
      const bad = settled.filter((r) => r && r.error);
      this.maskOn = false;
      this.maskDirty = false;
      this._strokeSnaps = [];
      if (!ok.length) throw new Error(bad[0] ? bad[0].error : "The edit returned no image");
      const batch = ok.map((r) => {
        const a = r.data.asset || {};
        return {
          id: a.id,
          url: r.data.url || a.url || r.data.image,
          model: a.model || r.modelId,
          settings: a.settings || {},
          prompt: a.prompt || prompt,
          parent: a.parent || sourceId || "",
          ref_parents: a.ref_parents || [],
          batch: a.batch || batchId,
          width: r.data.width, height: r.data.height,
          label: a.label || prompt,
        };
      }).filter((b) => b.id && b.url);
      if (batch.length) {
        this.lastBatch = batch;
        this.compareBatchPrompt = prompt;
        this.compareSelected = [];
        this.setImage(batch[0].url, { ...(ok[0].data.asset || {}), op: "ai_edit" });
        this.adjustBase = this.image;
        this.resetAdjust();
      } else {
        this.setImage(ok[0].data.url || ok[0].data.image, { ...(ok[0].data.asset || {}), op: "ai_edit" });
      }
      await this.loadLibrary(1);
      this._loadStripReference();
      if (batch.length > 1) this.openCompareForBatch(batch, prompt);
      const mm = ok[0].data.meta || {};
      const applied = mm.doodle ? "doodle" : (mm.masked ? "masked patch" : "full image");
      if (bad.length) {
        this._notify("error", `${bad.length} of ${settled.length} model(s) failed - `
          + bad.map((b) => `${b.modelId}: ${b.error}`).join("; "));
      }
      this._notify("success", batch.length > 1
        ? `${batch.length} edit models applied (${applied})`
        : `AI edit applied (${applied})`);
    } catch (err) {
      this._notify("error", err.message);
    } finally {
      this.busy = false;
      this.busyLabel = "";
    }
  },

  // ------------------------------------------------------------------- edits
  async runEdit(action, extra) {
    if (!this.image) { this._notify("error", "Load or generate an image first"); return; }
    if (this.busy) { this._notify("info", "Another operation is still running"); return; }
    this.snapshot();
    this.busy = true;
    this.busyLabel = action.replace(/_/g, " ");
    try {
      const editRunBatch = this._newBatchId("x");
      const payload = Object.assign({
        action, image: this.image, format: this.imageFormat || "webp",
        source_asset_id: this.imageAssetId || undefined,
        batch: editRunBatch,
      }, extra || {});
      const data = await this._call("edit", payload);
      const baked = action === "adjust";
      const src = data.url || data.image;
      this.setImage(src, { ...(data.asset || {}), op: action });
      if (data.url) this.adjustBase = payload.source || data.url;
      if (baked) {
        this.appliedAdjust = {
          brightness: this.brightness, contrast: this.contrast, saturation: this.saturation,
          sharpness: this.sharpness, blur: this.blur, warmth: this.warmth,
        };
      }
      await this.loadLibrary(1);
      const newAsset = data.asset || null;
      if (newAsset && newAsset.id && action !== "adjust") {
        this.syncBatchForAsset({ ...newAsset, url: src });
      }
      if (data.meta && data.meta.note) this._notify("info", data.meta.note);
      this._notify("success", `${action.replace(/_/g, " ")} applied`);
    } catch (err) {
      this._notify("error", err.message);
    } finally {
      this.busy = false;
      this.busyLabel = "";
    }
  },

  removeBackground() {
    this.runEdit("remove_bg", {
      model: this.bgModel, refine_edges: this.bgRefine, engine: this.bgEngine,
      tolerance: this.bgTolerance, feather: this.bgFeather,
    });
  },

  upscale() {
    this.runEdit("upscale", {
      factor: this.upscaleFactor, enhance: this.upscaleEnhance,
      model: this.upscaleModel || undefined,
    });
  },

  applyAdjust() {
    if (!this.adjustBase) this.adjustBase = this.image;
    this.runEdit("adjust", {
      brightness: this.brightness, contrast: this.contrast,
      saturation: this.saturation, sharpness: this.sharpness,
      blur: this.blur, warmth: this.warmth,
      source: this.adjustBase,
    });
  },

  resetAdjust() {
    this.brightness = 1; this.contrast = 1; this.saturation = 1;
    this.sharpness = 1; this.blur = 0; this.warmth = 0;
    // A freshly loaded / restored image is its own baseline: the last committed
    // adjustment no longer describes it, so the preview delta must be neutral
    // too (a stale appliedAdjust previewed the new picture at the old ratio).
    this.appliedAdjust = { ...ADJUST_NEUTRAL };
    this.invalidateAdjustPreview();
  },

  restoreAdjustBase() {
    if (!this.adjustBase) return;
    this.snapshot();
    this.resetAdjust();
    this.appliedAdjust = { ...ADJUST_NEUTRAL };
    this.setImage(this.adjustBase, null);
    this._notify("info", "Restored the original image");
  },

  // ------------------------------------------------------- adjust preview
  // The canvas preview runs the SAME pipeline the commit runs
  // (helpers/image_engine.py :: adjust), mirrored in adjust-pipeline.js.
  // A CSS `filter:` chain was used before and did not match: CSS contrast
  // pivots at 127.5 while PIL pivots at the image mean luminance, CSS
  // saturate uses the Rec.709 matrix while PIL blends against Rec.601 L, blur
  // acted in display pixels instead of source pixels, and sharpness/warmth
  // had no preview at all - so the committed picture looked different from
  // what the sliders showed.
  bindAdjustPreviewCanvas(el) {
    this._previewCanvasEl = el;
    this.scheduleAdjustPreview();
  },

  invalidateAdjustPreview() {
    this._previewBase = null;
    this.scheduleAdjustPreview();
  },

  scheduleAdjustPreview() {
    // Read every reactive input so an Alpine x-effect re-fires on any change.
    void this.brightness; void this.contrast; void this.saturation;
    void this.sharpness; void this.blur; void this.warmth;
    void this.appliedAdjust; void this.image; void this.adjustBase;
    if (typeof requestAnimationFrame !== "function") return;
    if (this._previewRaf) return;
    this._previewRaf = requestAnimationFrame(() => {
      this._previewRaf = null;
      this.renderAdjustPreview();
    });
  },

  _loadPreviewBase() {
    // Sliders are absolute against adjustBase (the untouched source), so the
    // preview is always computed from that baseline - never from the already
    // committed (adjusted) canvas picture.
    const src = this.adjustBase || this.image;
    if (!src) return Promise.resolve(null);
    if (this._previewBase && this._previewBase.src === src) return Promise.resolve(this._previewBase.img);
    return new Promise((resolve) => {
      const img = new Image();
      img.onload = () => { this._previewBase = { src, img }; resolve(img); };
      img.onerror = () => resolve(null);
      img.src = src;
    });
  },

  async renderAdjustPreview() {
    const canvas = this._previewCanvasEl || document.querySelector("canvas.vs-adjust-preview");
    if (!canvas) return;
    if (this.adjustIsDefault || !this.image) { canvas.style.display = "none"; return; }
    const seq = (this._previewSeq = (this._previewSeq || 0) + 1);
    const img = await this._loadPreviewBase();
    if (!img || !img.naturalWidth) return;
    if (seq !== this._previewSeq) return;
    const values = {
      brightness: this.brightness, contrast: this.contrast, saturation: this.saturation,
      sharpness: this.sharpness, blur: this.blur, warmth: this.warmth,
    };
    // Preview at a bounded resolution: the math is per pixel, so the look is
    // identical and a slider drag stays responsive on 4096 px pictures.
    const maxSide = 900;
    const scale = Math.min(1, maxSide / Math.max(img.naturalWidth, img.naturalHeight));
    const w = Math.max(1, Math.round(img.naturalWidth * scale));
    const h = Math.max(1, Math.round(img.naturalHeight * scale));
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, w, h);
    // Blur first, in SOURCE pixels scaled to preview pixels, like PIL
    // GaussianBlur(blur) runs before every other step in image_engine.adjust.
    const blurPx = Math.max(0, Number(values.blur) || 0);
    if (blurPx > 0) ctx.filter = `blur(${(blurPx * scale).toFixed(2)}px)`;
    ctx.drawImage(img, 0, 0, w, h);
    ctx.filter = "none";
    const frame = ctx.getImageData(0, 0, w, h);
    applyAdjustPixels(frame.data, w, h, values);
    ctx.putImageData(frame, 0, 0);
    if (seq !== this._previewSeq) return;
    canvas.style.display = "block";
  },

  get adjustIsDefault() {
    const d = this.appliedAdjust || ADJUST_NEUTRAL;
    const keys = ["brightness", "contrast", "saturation", "sharpness", "blur", "warmth"];
    return keys.every((k) => Math.abs(Number(this[k]) - Number(d[k])) < 0.001);
  },

  rotate() { this.runEdit("rotate", { degrees: this.rotateDeg }); },
  flip(axis) { this.runEdit("flip", { axis }); },
  applyResize() { this.runEdit("resize", { width: this.resizeWidth, height: this.resizeHeight }); },
  flatten() { this.runEdit("flatten", { background: [255, 255, 255] }); },

  // ---------------------------------------------------------------- crop tool
  toggleCrop() {
    this.textEdit = false;
    this.maskOn = false;
    this.cropMode = !this.cropMode;
    if (this.cropMode) this.measureDisplay();
  },

  startCropDrag(evt, dir) {
    const rect = this.overlayRect();
    if (!rect) return;
    const start = { ...this.cropRect };
    const sx = evt.clientX, sy = evt.clientY, min = 0.04;
    const move = (event) => {
      const dx = (event.clientX - sx) / rect.width;
      const dy = (event.clientY - sy) / rect.height;
      let { x, y, w, h } = start;
      if (dir === "move") {
        x = Math.min(1 - w, Math.max(0, start.x + dx));
        y = Math.min(1 - h, Math.max(0, start.y + dy));
      } else {
        if (dir.includes("w")) { const nx = Math.max(0, Math.min(start.x + start.w - min, start.x + dx)); w = start.x + start.w - nx; x = nx; }
        if (dir.includes("e")) w = Math.max(min, Math.min(1 - start.x, start.w + dx));
        if (dir.includes("n")) { const ny = Math.max(0, Math.min(start.y + start.h - min, start.y + dy)); h = start.y + start.h - ny; y = ny; }
        if (dir.includes("s")) h = Math.max(min, Math.min(1 - start.y, start.h + dy));
      }
      this.cropRect = { x, y, w, h };
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    evt.preventDefault();
  },

  resetCropRect() { this.cropRect = { x: 0.1, y: 0.1, w: 0.8, h: 0.8 }; },

  applyCropRect() {
    const W = this.imageWidth || 1024, H = this.imageHeight || 1024, r = this.cropRect;
    this.cropMode = false;
    this.runEdit("crop", {
      x: Math.round(r.x * W), y: Math.round(r.y * H),
      width: Math.max(1, Math.round(r.w * W)), height: Math.max(1, Math.round(r.h * H)),
    });
  },

  // ---------------------------------------------------------------- text tool
  toggleText() {
    this.cropMode = false;
    this.maskOn = false;
    this.textEdit = !this.textEdit;
    if (this.textEdit) this.measureDisplay();
  },

  get textFontPx() { return Math.max(8, (this.text.sizeFrac || 0.06) * (this.displayW || 320)); },
  get textSizePct() { return Math.round((this.text.sizeFrac || 0) * 1000) / 10; },

  // Live preview of the outline: the backend stroke is in full-resolution
  // pixels, so scale it by the same factor as the preview font.
  get textStrokePx() {
    const s = Number(this.text && this.text.stroke) || 0;
    if (s <= 0) return 0;
    const W = this.imageWidth || 1024;
    const dW = this.displayW || 320;
    return Math.max(0, (s * (dW / W)) * 2);
  },
  set textSizePct(value) { this.text.sizeFrac = Math.min(0.6, Math.max(0.01, (Number(value) || 6) / 100)); },

  get textAnchorTransform() {
    const align = (this.text && this.text.align) || "left";
    const valign = (this.text && this.text.valign) || "top";
    const parts = [];
    if (align === "center") parts.push("translateX(-50%)");
    else if (align === "right") parts.push("translateX(-100%)");
    if (valign === "middle") parts.push("translateY(-50%)");
    else if (valign === "bottom") parts.push("translateY(-100%)");
    return parts.length ? parts.join(" ") : "none";
  },

  setTextAlign(value) {
    this.text.align = ["left", "center", "right"].includes(value) ? value : "left";
  },

  setTextValign(value) {
    this.text.valign = ["top", "middle", "bottom"].includes(value) ? value : "top";
  },

  // Centre the whole text box on the image (and set the alignment that makes
  // the anchor point land on the middle of the block).
  centerTextOnImage(axis) {
    if (axis === "h" || axis === "both") {
      this.text.x = 0.5;
      this.text.align = "center";
    }
    if (axis === "v" || axis === "both") {
      this.text.y = 0.5;
      this.text.valign = "middle";
    }
  },

  get textPreviewFontFamily() { return this.fontFamilyFor((this.text && this.text.font) || "inter"); },

  startTextDrag(evt) {
    const rect = this.overlayRect();
    if (!rect) return;
    const el = evt.currentTarget.getBoundingClientRect();
    const offX = evt.clientX - el.left, offY = evt.clientY - el.top;
    const move = (event) => {
      this.text.x = Math.min(0.98, Math.max(0, (event.clientX - rect.left - offX) / rect.width));
      this.text.y = Math.min(0.98, Math.max(0, (event.clientY - rect.top - offY) / rect.height));
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    evt.preventDefault();
  },

  applyTextOverlay() {
    const value = (this.text.value || "").trim();
    if (!value) { this._notify("error", "Type the text you want to place"); return; }
    const W = this.imageWidth || 1024, H = this.imageHeight || 1024;
    this.textEdit = false;
    this.runEdit("text", {
      text: value,
      x: Math.round(this.text.x * W),
      y: Math.round(this.text.y * H),
      size: Math.max(8, Math.round(this.text.sizeFrac * W)),
      color: this.text.color || "#ffffff",
      font_key: this.text.font || "inter",
      stroke: Number(this.text.stroke) || 0,
      stroke_color: this.text.strokeColor || "#000000",
      align: this.text.align || "left",
      valign: this.text.valign || "top",
      line_spacing: Number(this.text.lineSpacing) || 1.2,
    });
  },

  // -------------------------------------------------------------------- fonts
  get fontGroups() {
    const order = ["Sans", "Display", "Serif", "Script", "Mono", "System"];
    const groups = {};
    for (const f of this.fonts || []) (groups[f.category || "Other"] = groups[f.category || "Other"] || []).push(f);
    return order.filter((n) => groups[n]).map((n) => ({ name: n, fonts: groups[n] }));
  },

  get selectedFontLabel() {
    const found = (this.fonts || []).find((f) => f.key === this.text.font);
    return found ? found.label : "";
  },

  ensureFontFaces() {
    if (this._fontFacesDone) return true;
    const rules = [];
    for (const font of this.fonts || []) {
      if (!font.url) continue;
      rules.push(`@font-face{font-family:"vs-${font.key}";src:url("${font.url}") format("truetype");font-display:swap;}`);
    }
    if (!rules.length) return false;
    let el = document.getElementById("agent0studio-fontfaces");
    if (!el) {
      el = document.createElement("style");
      el.id = "agent0studio-fontfaces";
      document.head.appendChild(el);
    }
    el.textContent = rules.join("\n");
    this._fontFacesDone = true;
    return true;
  },

  fontFamilyFor(key) {
    this.ensureFontFaces();
    const font = (this.fonts || []).find((f) => f.key === key);
    if (!font) return '"vs-inter", sans-serif';
    // Bundled TTFs are served by the plugin and registered via @font-face.
    // The system fallback has no file, so preview the real system stack the
    // renderer uses instead of pretending a @font-face exists.
    if (!font.url) return '"DejaVu Sans", Verdana, sans-serif';
    return `"vs-${font.key}", sans-serif`;
  },

  selectFont(key) {
    this.text.font = key;
    this.fontMenuOpen = false;
    this.ensureFontFaces();
  },

  // An editing model holds exactly one reference (the picture to edit), so
  // choosing another one REPLACES it instead of being refused at 1/1.
  get refReplaceMode() { return this.maxStyleRefs === 1; },
  get canAddRef() {
    return this.styleRefs.length < this.refLimit || (this.supportsStyleRefs && this.refReplaceMode);
  },

  // Models that can take references, newest-first is not meaningful here, so
  // keep catalogue order and let the UI label them.
  get refModelOptions() {
    return (this.models || []).filter(
      (m) => m.supports_style_references && ((m.constraints || {}).maxStyleReferences || 0) > 0,
    );
  },
  get refModelLabel() {
    // Editing models take references too (as the picture(s) to edit), so name
    // both families - the hint must not send the user to style models only.
    const names = [...this.refModelOptions, ...(this.editModels || [])]
      .map((m) => m.name || m.id)
      .filter((name, i, all) => all.indexOf(name) === i);
    return names.length ? names.join(", ") : "none available";
  },

  // Uploading several at once is the normal case when building a look.
  addStyleRef(evt) {
    const files = Array.from((evt.target && evt.target.files) || []);
    if (evt.target) evt.target.value = "";
    if (!files.length) return;
    // References are independent of the model: store them in the library and
    // attach them now; the user can pick a reference-capable model afterwards.
    this.importImageFiles(files, { attach: true, canvas: false, source: "upload" });
  },

  removeStyleRef(id) { this.styleRefs = this.styleRefs.filter((r) => r.id !== id); },
  clearStyleRefs() { this.styleRefs = []; },
  setRefStrength(id, value) {
    const n = Math.min(1, Math.max(0.1, Number(value) || 1));
    this.styleRefs = this.styleRefs.map((r) => (r.id === id ? { ...r, strength: n } : r));
  },

  toggleRefPicker() {
    this.refPickerOpen = !this.refPickerOpen;
    if (this.refPickerOpen) this.reloadRefPicker();
  },

  // The picker keeps its own list and page cursor, fetched from the full
  // library via the backend `q` search (which looks at every page, not just
  // the ones the main grid has scrolled in). Kept separate from `library` so
  // scrolling the picker never disturbs the main grid.
  async loadRefPicker(page, append) {
    const seq = ++this._refPickSeq;
    const wantAppend = !!append;
    const targetPage = Math.max(1, Number(page) || 1);
    // A fresh load (open / filter change) starts a new picker view and cancels
    // any fill still running for an older query.
    if (!wantAppend) this._refPickToken = (this._refPickToken || 0) + 1;
    const payload = {
      action: "list", per_page: LIB_PAGE,
      favorites: false, sort: this.sortOrder || "newest",
      q: this.refPickerQuery || "",
    };
    this.refPickerLoading = true;
    try {
      const data = await this._call("library", { ...payload, page: targetPage });
      if (seq !== this._refPickSeq) return;
      const incoming = data.items || [];
      if (wantAppend) {
        const seen = new Set((this.refPickerItems || []).map((i) => i.id));
        this.refPickerItems = [...(this.refPickerItems || []), ...incoming.filter((i) => !seen.has(i.id))];
      } else {
        this.refPickerItems = incoming;
      }
      this.refPickerTotal = data.total || 0;
      this.refPickerPage = data.page || targetPage;
      this.refPickerPages = data.pages || 1;
      // The picker must reach the WHOLE library, not just its first page: keep
      // pulling the remaining pages in the background instead of waiting for
      // the small scroll box to be scrolled.
      if (!wantAppend && (this.refPickerPages || 1) > 1) {
        this._fillRefPickerRest(this._refPickToken, payload);
      }
    } catch (err) {
      if (seq !== this._refPickSeq) return;
      this._notify("error", `Library: ${err.message}`);
    } finally {
      if (seq === this._refPickSeq) this.refPickerLoading = false;
    }
  },

  async _fillRefPickerRest(token, payloadBase) {
    let guard = 0;
    while (token === this._refPickToken && (this.refPickerPage || 1) < (this.refPickerPages || 1) && guard < 20) {
      guard += 1;
      const from = (this.refPickerPage || 1) + 1;
      const to = Math.min(this.refPickerPages || 1, from + 19);
      const calls = [];
      for (let p = from; p <= to; p++) calls.push(this._call("library", { ...payloadBase, page: p }));
      const settled = await Promise.allSettled(calls);
      if (token !== this._refPickToken) return;
      const seen = new Set((this.refPickerItems || []).map((i) => i.id));
      const fresh = [];
      let lastPage = from - 1, pages = this.refPickerPages || 1;
      settled.forEach((r, k) => {
        if (r.status !== "fulfilled" || !r.value) return;
        const data = r.value;
        for (const item of (data.items || [])) {
          if (item && item.id && !seen.has(item.id)) { seen.add(item.id); fresh.push(item); }
        }
        lastPage = Math.max(lastPage, data.page || (from + k));
        if (data.total) this.refPickerTotal = data.total;
        if (data.pages) pages = data.pages;
      });
      if (fresh.length) this.refPickerItems = [...(this.refPickerItems || []), ...fresh];
      this.refPickerPage = Math.max(this.refPickerPage || 1, lastPage);
      this.refPickerPages = pages;
      if (settled.every((r) => r.status !== "fulfilled")) return;
    }
  },

  async reloadRefPicker() {
    this.refPickerItems = [];
    this.refPickerPage = 1;
    this.refPickerPages = 1;
    await this.loadRefPicker(1, false);
  },

  async refPickerLoadMore() {
    if (this.refPickerLoading) return;
    if ((this.refPickerPage || 1) >= (this.refPickerPages || 1)) return;
    await this.loadRefPicker((this.refPickerPage || 1) + 1, true);
  },

  onRefPickerScroll(ev) {
    const el = ev && ev.target;
    if (!el) return;
    const remaining = el.scrollHeight - el.scrollTop - el.clientHeight;
    if (remaining <= Math.max(160, el.clientHeight * 0.8)) this.refPickerLoadMore();
  },

  get refPickableLibrary() {
    // Text filtering happens server-side (q searches the whole library); here
    // we only hide images already attached as references.
    const used = new Set((this.styleRefs || []).map((r) => r.assetId).filter(Boolean));
    return (this.refPickerItems || []).filter((item) => !used.has(item.id));
  },

  // Add one library image as a reference. The model is left alone: the user
  // chooses the reference-capable or editing model afterwards.
  async addRefFromLibrary(item) {
    if (!item || !item.id) return;
    const limit = this.refLimit;
    const replaceLib = this.supportsStyleRefs && this.refReplaceMode;
    if (!replaceLib && this.styleRefs.length >= limit) {
      this._notify("info", `${limit} references is the limit`);
      return;
    }
    if ((this.styleRefs || []).some((r) => r.assetId === item.id)) {
      this._notify("info", "That image is already a reference");
      return;
    }
    try {
      const response = await fetch(`${MEDIA}?id=${item.id}`);
      if (!response.ok) throw new Error(`Could not load the image (${response.status})`);
      const blob = await response.blob();
      const dataUrl = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result));
        reader.onerror = () => reject(new Error("Could not read the image"));
        reader.readAsDataURL(blob);
      });
      if (replaceLib) this.styleRefs = [];
      this.styleRefs.push({
        id: Math.random().toString(36).slice(2, 9),
        assetId: item.id,
        dataUrl,
        strength: 1,
        label: item.label || item.prompt || "library image",
      });
      this._dropNonRefModels();
      this._notify("success", `Added as reference (${this.styleRefs.length}/${limit})`);
    } catch (err) {
      this._notify("error", err.message);
    }
  },

  // Batch path: feed the whole current selection straight in.
  async addRefsFromSelection() {
    const ids = [...(this.selection || [])];
    if (!ids.length) { this._notify("info", "Select images in the library first"); return; }
    const items = (this.library || []).filter((i) => ids.includes(i.id));
    if (this.supportsStyleRefs && this.refReplaceMode) {
      if (items.length) await this.addRefFromLibrary(items[0]);
    } else {
      for (const item of items) {
        if (this.styleRefs.length >= this.refLimit) break;
        await this.addRefFromLibrary(item);
      }
    }
    this.selection = [];
  },

  // ---------------------------------------------------------------- prompt AI
  // ------------------------------------------------------------- Surprise Me
  get lastSurpriseLabel() {
    if (!(this.prompt || "").trim()) return "";
    if (this.lastSurpriseMode === "local") return "Last: Surprise - instant, free, recombines prompt parts";
    if (this.lastSurpriseMode === "ai") return "Last: AI invent - the vision model wrote this idea";
    if (this.lastSurpriseMode === "remix") return "Last: Remix - same subject, one different element";
    return "";
  },

  async loadSurpriseThemes() {
    try {
      const data = await this._call("prompt", { action: "surprise_themes" });
      this.surpriseThemes = data.themes || [];
      this.surpriseSpace = data.space || 0;
    } catch (err) {
      this.surpriseThemes = [];
    }
  },

  async surpriseMe(mode) {
    if (this.surpriseBusy) return;
    this.surpriseBusy = true;
    try {
      const data = await this._call("prompt", {
        action: "surprise",
        mode: mode || "local",
        theme: this.surpriseTheme || "",
        chat_model: this.chatModel,
      });
      const text = (data.prompt || "").trim();
      if (!text) throw new Error("No idea came back");
      this.prompt = text;
      this.surpriseThemes = data.themes || this.surpriseThemes;
      this.surpriseSpace = data.space || this.surpriseSpace;
      const entry = { prompt: text, mode: data.mode || mode || "local", at: Date.now() };
      this.surpriseHistory = [entry, ...(this.surpriseHistory || [])].slice(0, 12);
      this.lastSurpriseMode = entry.mode;
    } catch (err) {
      this._notify("error", `Surprise: ${err.message}`);
    } finally {
      this.surpriseBusy = false;
    }
  },

  // ---------------------------------------- use a library image as a style ref
  async useAsStyleRef(item) {
    const id = (item && item.id) || this.infoAsset && this.infoAsset.id;
    if (!id) return;
    // Just add it as a reference - the model is NOT switched and nothing is
    // pruned. The user chooses the reference or editing model(s) afterwards.
    const limit = this.refLimit;
    const replaceUse = this.supportsStyleRefs && this.refReplaceMode;
    if (!replaceUse && (this.styleRefs || []).length >= limit) {
      this._notify("info", `Up to ${limit} reference(s) can be attached`);
      return;
    }
    if ((this.styleRefs || []).some((r) => r.assetId === id)) {
      this._notify("info", "That image is already a reference");
      this.closeInfo();
      return;
    }
    try {
      // The gateway needs the bytes, not a plugin-relative URL, so fetch and
      // inline them as a data URL.
      const response = await fetch(`${MEDIA}?id=${id}`);
      if (!response.ok) throw new Error(`Could not load the image (${response.status})`);
      const blob = await response.blob();
      const dataUrl = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result));
        reader.onerror = () => reject(new Error("Could not read the image"));
        reader.readAsDataURL(blob);
      });
      if (replaceUse) this.styleRefs = [];
      this.styleRefs.push({
        id: Math.random().toString(36).slice(2, 9),
        assetId: id,
        dataUrl,
        strength: 1,
        label: (item && (item.label || item.prompt)) || "library image",
      });
      this._dropNonRefModels();
      this.closeInfo();
      this._notify("success", `Added as reference (${this.styleRefs.length}/${limit}) - pick a reference-capable or editing model to use it`);
    } catch (err) {
      this._notify("error", err.message);
    }
  },

  // ---------------------------------------------------------- contact sheet
  async makeContactSheet() {
    const ids = [...(this.selection || [])];
    if (!ids.length) { this._notify("info", "Select the images to include"); return; }
    if (ids.length > 24) { this._notify("info", "Up to 24 images per sheet"); return; }
    if (this.busy) return;
    this.busy = true;
    this.busyLabel = "Building contact sheet";
    try {
      const data = await this._call("library", { action: "contact_sheet", ids, columns: 3 });
      this.selection = [];
      await this.loadLibrary(1);
      const url = data.url || (data.asset && data.asset.url);
      if (url) {
        this.setImage(url, data.asset || null);
        this.adjustBase = url;
        this.resetAdjust();
      }
      this._notify("success", `Contact sheet of ${ids.length} image(s) ready`);
    } catch (err) {
      this._notify("error", err.message);
    } finally {
      this.busy = false;
      this.busyLabel = "";
    }
  },

  // ------------------------------------------------------- batch export
  async batchExport(preset) {
    this.downloadMenuOpen = false;
    const ids = [...(this.selection || [])];
    if (!ids.length) { this._notify("info", "Select images first"); return; }
    const mode = preset || "web";
    // More than two images would fire a separate save prompt per file, so the
    // server packs them into one archive and the browser asks exactly once.
    if (ids.length > 2) {
      const link = document.createElement("a");
      link.href = `${MEDIA}?ids=${ids.map(encodeURIComponent).join(",")}&preset=${encodeURIComponent(mode)}`;
      link.download = "";
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      this._notify("info", `Zipping ${ids.length} image(s) as ${mode}...`);
      return;
    }
    this._notify("success", `Exporting ${ids.length} image(s) as ${mode}`);
    for (const id of ids) {
      const link = document.createElement("a");
      link.href = `${MEDIA}?id=${id}&preset=${encodeURIComponent(mode)}`;
      link.download = "";
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      // Browsers throttle rapid download bursts; a short gap keeps them all.
      await new Promise((r) => setTimeout(r, 350));
    }
  },

  async remixPrompt() {
    const text = (this.prompt || "").trim();
    if (!text) { this._notify("info", "Write or Surprise a prompt first"); return; }
    if (this.surpriseBusy) return;
    this.surpriseBusy = true;
    try {
      const data = await this._call("prompt", {
        action: "remix",
        prompt: text,
        theme: this.surpriseTheme || "",
      });
      const next = (data.prompt || "").trim();
      if (!next) throw new Error("No remix came back");
      this.prompt = next;
      const entry = { prompt: next, mode: "remix", at: Date.now() };
      this.surpriseHistory = [entry, ...(this.surpriseHistory || [])].slice(0, 12);
      this.lastSurpriseMode = "remix";
      this._notify("success", `Remixed the ${data.axis || "treatment"}`);
    } catch (err) {
      this._notify("error", `Remix: ${err.message}`);
    } finally {
      this.surpriseBusy = false;
    }
  },

  reuseSurprise(entry) {
    if (entry && entry.prompt) this.prompt = entry.prompt;
  },

  // ------------------------------------------------------------ saved prompts
  savePrompt() {
    const text = (this.prompt || "").trim();
    if (!text) { this._notify("error", "Write a prompt first"); return; }
    if ((this.savedPrompts || []).includes(text)) { this._notify("info", "Already saved"); return; }
    this.savedPrompts = [text, ...(this.savedPrompts || [])].slice(0, 30);
    try { localStorage.setItem("a0studio.savedPrompts", JSON.stringify(this.savedPrompts)); } catch (e) {}
    this._notify("success", "Prompt saved");
  },

  loadSavedPrompts() {
    try {
      const raw = localStorage.getItem("a0studio.savedPrompts");
      if (raw) this.savedPrompts = JSON.parse(raw) || [];
    } catch (e) { this.savedPrompts = []; }
  },

  removeSavedPrompt(text) {
    this.savedPrompts = (this.savedPrompts || []).filter((p) => p !== text);
    try { localStorage.setItem("a0studio.savedPrompts", JSON.stringify(this.savedPrompts)); } catch (e) {}
  },

  async enhancePrompt(kind) {
    if (kind !== "describe" && !this.prompt.trim()) { this._notify("error", "Write a prompt first"); return; }
    if (this.promptBusy) return;
    this.promptBusy = true;
    // Only own the shared busy flag when no generation is in flight, so a
    // prompt edit can neither block on nor clear the generation spinner.
    if (!(this.genActive > 0)) {
      this.busy = true;
      this.busyLabel = kind === "describe" ? "Reading image" : "Improving prompt";
    }
    try {
      const data = await this._call("prompt", {
        action: kind, prompt: this.prompt,
        images: kind === "describe" ? [this.image] : (this.image ? [this.image] : []),
        chat_model: this.chatModel, target_model: this.model,
      });
      if (data.prompt) this.prompt = data.prompt;
      if (data.note) this._notify("info", data.note);
      else this._notify("success", kind === "describe" ? "Prompt written from image" : "Prompt improved");
    } catch (err) {
      this._notify("error", err.message);
    } finally {
      this.promptBusy = false;
      if (!(this.genActive > 0)) {
        this.busy = false;
        this.busyLabel = "";
      }
    }
  },

  applyStarter(template) {
    if (!template) return;
    this.prompt = template.prompt || "";
    this.starterMenuOpen = false;
    // Select the first [placeholder] so the user can type straight over it.
    const focusFirst = () => {
      const el = document.querySelector("textarea.vs-prompt");
      if (!el) return;
      el.focus();
      const match = /\[[^\]]+\]/.exec(el.value || "");
      if (match) el.setSelectionRange(match.index, match.index + match[0].length);
      else el.setSelectionRange(el.value.length, el.value.length);
    };
    if (window.Alpine && window.Alpine.nextTick) window.Alpine.nextTick(focusFirst);
    else setTimeout(focusFirst, 0);
    this._notify("info", `Loaded: ${template.label} - fill in the [bracketed] parts`);
  },

  toggleStarterMenu() {
    this.starterMenuOpen = !this.starterMenuOpen;
  },

  // ------------------------------------------------------------------ library
  // Loads one page of the library. With append=true the page is tacked onto the
  // images already shown (infinite scroll) instead of replacing them.
  async loadLibrary(page, append) {
    const seq = ++this._libSeq;
    const wantAppend = !!append;
    // A fresh (page 1) load starts a new library view: its fill token cancels
    // any fill still running for an older filter/sort.
    if (!wantAppend) this._fillToken = (this._fillToken || 0) + 1;
    try {
      // Reset a ghost project BEFORE asking: a deleted id used to filter every
      // image out while both dropdowns still read "All".
      if (this.project && !(this.projects || []).some((p) => p.id === this.project)) {
        this.project = "";
      }
      // "" is the dropdown's "All" value, but the backend reads an explicit
      // empty project as "unassigned only", which hid every filed image.
      // Omit the filter entirely when it is "All".
      const payload = {
        action: "list", page: page || 1, per_page: LIB_PAGE,
        favorites: this.favoritesOnly, sort: this.sortOrder, q: this.libraryQuery || "",
      };
      if (this.project) payload.project = this.project;
      const data = await this._call("library", payload);
      // A newer request superseded this one while it was in flight; its result
      // describes an older project/filter pair, so it must not touch state.
      if (seq !== this._libSeq) return;
      const incoming = data.items || [];
      if (wantAppend) {
        // Infinite scroll: keep everything already on screen, skip ids that a
        // concurrent change already put in the list so x-for keys stay unique.
        const seen = new Set((this.library || []).map((i) => i.id));
        this.library = [...(this.library || []), ...incoming.filter((i) => !seen.has(i.id))];
      } else {
        this.library = incoming;
      }
      this.libraryTotal = data.total || 0;
      this.libraryPage = data.page || 1;
      this.libraryPages = data.pages || 1;
      if (!wantAppend && (data.page || 1) === 1 && this._libRestoreScroll == null) {
        // A fresh filter/sort starts at the top. reloadLibrary sets
        // _libRestoreScroll itself and restores by anchor after the swap.
        requestAnimationFrame(() => {
          const g = document.querySelector('.vs-grid[data-lib-grid]');
          if (g) g.scrollTop = 0;
        });
      }
      // A deleted project id used to filter every image out
      // while the dropdown still read "All projects".
      if (Array.isArray(data.projects)) this.projects = data.projects;
      if (this.project && !(data.projects || []).some((p) => p.id === this.project)) this.project = "";
      this.trashCount = data.trash_count || 0;
      this.duplicateCount = data.duplicate_count || 0;
      // First page only is not the library: quietly pull the remaining pages so
      // the grid shows every image instead of just the first 40.
      if (!wantAppend && (this.libraryPages || 1) > 1) {
        this._fillLibraryRest(this._fillToken, payload);
      }
    } catch (err) {
      if (seq !== this._libSeq) return;
      this._notify("error", `Library: ${err.message}`);
    } finally {
      if (this._libSeq === seq) this.libraryLoadingMore = false;
    }
  },

  // Page 1 tells us how many pages exist; fetch the rest IN PARALLEL and append
  // them so the grid shows the WHOLE library instead of the first 120. The
  // library is capped (library_limit, default 500), so this is a couple of
  // small local requests. Cancelled only by a new fresh view (token change) -
  // an append load from scrolling does not cancel it, and both paths de-dupe
  // by id, so overlapping pages are harmless.
  async _fillLibraryRest(token, payloadBase) {
    let guard = 0;
    while (token === this._fillToken && (this.libraryPage || 1) < (this.libraryPages || 1) && guard < 20) {
      guard += 1;
      const from = (this.libraryPage || 1) + 1;
      const to = Math.min(this.libraryPages || 1, from + 19);
      const calls = [];
      for (let p = from; p <= to; p++) calls.push(this._call("library", { ...payloadBase, page: p }));
      const settled = await Promise.allSettled(calls);
      if (token !== this._fillToken) return;
      const seen = new Set((this.library || []).map((i) => i.id));
      const fresh = [];
      let lastPage = from - 1, pages = this.libraryPages || 1;
      settled.forEach((r, k) => {
        if (r.status !== "fulfilled" || !r.value) return;
        const data = r.value;
        for (const item of (data.items || [])) {
          if (item && item.id && !seen.has(item.id)) { seen.add(item.id); fresh.push(item); }
        }
        lastPage = Math.max(lastPage, data.page || (from + k));
        if (data.total) this.libraryTotal = data.total;
        if (data.pages) pages = data.pages;
      });
      if (fresh.length) this.library = [...(this.library || []), ...fresh];
      this.libraryPage = Math.max(this.libraryPage || 1, lastPage);
      this.libraryPages = pages;
      if (settled.every((r) => r.status !== "fulfilled")) return;
    }
  },

  // Infinite scroll: fetch the next page and append it to the grid.
  async libraryLoadMore() {
    if (this.libraryLoadingMore) return;
    if ((this.libraryPage || 1) >= (this.libraryPages || 1)) return;
    this.libraryLoadingMore = true;
    await this.loadLibrary((this.libraryPage || 1) + 1, true);
  },

  // Scroll handler for the library grid: pull the next page in before the
  // bottom edge is reached so scrolling never stalls.
  onLibraryScroll(ev) {
    const el = ev && ev.target;
    if (!el || this._libRestoring) return;
    const remaining = el.scrollHeight - el.scrollTop - el.clientHeight;
    if (remaining <= Math.max(240, el.clientHeight * 0.8)) this.libraryLoadMore();
  },

  // Re-fetch every page currently loaded (after a delete / move), so an
  // infinitely scrolled grid keeps its position instead of collapsing to page 1.
  async reloadLibrary() {
    // One atomic swap. Page-by-page loading shrank the grid to 40 items in
    // between, and the browser clamped scrollTop there - which is what made
    // the grid jump when an image was deleted. Instead: remember the top
    // visible card, fetch every page already loaded into one array, assign it
    // once, then put that same card back at the same offset.
    const target = Math.max(1, this.libraryPage || 1);
    const grid = document.querySelector('.vs-grid[data-lib-grid]');
    let anchorId = "", anchorOffset = 0;
    if (grid) {
      const gTop = grid.getBoundingClientRect().top;
      for (const el of grid.querySelectorAll(".vs-thumb[data-id]")) {
        const r = el.getBoundingClientRect();
        if (r.bottom > gTop + 1) {
          anchorId = el.getAttribute("data-id") || "";
          anchorOffset = r.top - gTop;
          break;
        }
      }
    }
    const seq = ++this._libSeq;
    this._libRestoreScroll = 0;   // suppress the fresh-filter reset in loadLibrary
    this._libRestoring = true;
    try {
      const payloadBase = {
        action: "list", per_page: LIB_PAGE,
        favorites: this.favoritesOnly, sort: this.sortOrder, q: this.libraryQuery || "",
      };
      if (this.project) payloadBase.project = this.project;
      let pages = target, first = null;
      const all = [];
      const seen = new Set();
      // Page 1 tells us how many pages exist; the rest load in parallel. The
      // old serial loop made a scrolled-in grid wait one round trip per page
      // on every single delete.
      first = await this._call("library", { ...payloadBase, page: 1 });
      if (seq !== this._libSeq) return;
      pages = Math.min(target, first.pages || 1);
      const rest = [];
      for (let p = 2; p <= pages; p++) {
        rest.push(this._call("library", { ...payloadBase, page: p }));
      }
      const datas = rest.length ? await Promise.all(rest) : [];
      if (seq !== this._libSeq) return;
      for (const data of [first, ...datas]) {
        for (const item of (data.items || [])) {
          if (item && item.id && !seen.has(item.id)) { seen.add(item.id); all.push(item); }
        }
      }
      if (!first || seq !== this._libSeq) return;
      this.library = all;
      this.libraryTotal = first.total || 0;
      this.libraryPage = pages;
      this.libraryPages = first.pages || 1;
      if (Array.isArray(first.projects)) this.projects = first.projects;
      if (this.project && !(first.projects || []).some((p) => p.id === this.project)) this.project = "";
      this.trashCount = first.trash_count || 0;
      this.duplicateCount = first.duplicate_count || 0;

      const restore = () => {
        const el = document.querySelector('.vs-grid[data-lib-grid]');
        if (!el) return;
        if (anchorId) {
          const card = el.querySelector(`.vs-thumb[data-id="${anchorId}"]`);
          if (card) {
            const delta = (card.getBoundingClientRect().top - el.getBoundingClientRect().top) - anchorOffset;
            el.scrollTop = Math.max(0, el.scrollTop + delta);
            return;
          }
        }
        // Anchor card was the one deleted: stay at the same row as the card
        // that now occupies the spot, i.e. keep the pixels where they are.
      };
      requestAnimationFrame(() => {
        restore();
        requestAnimationFrame(() => {
          restore();
          this._libRestoring = false;
          this._libRestoreScroll = null;
        });
      });
      if (pages < (first.pages || 1)) this._fillLibraryRest(this._fillToken, payloadBase);
    } catch (err) {
      if (seq === this._libSeq) this._notify("error", `Library: ${err.message}`);
    } finally {
      if (seq === this._libSeq) { this.libraryLoadingMore = false; }
      setTimeout(() => { this._libRestoring = false; this._libRestoreScroll = null; }, 400);
    }
  },

  // ------------------------------------------------------ batch -> project
  async batchProject(projectId) {
    if (projectId === "__new__") {
      // window.prompt is silently blocked in this WebUI (measured: returns null
      // in ~10 ms), so the "+ New project…" entry used to do nothing. Collect
      // the name in the inline editor and remember the pending batch, so the
      // selected images are still filed once the project exists.
      this.openNameEditor("project", "create");
      this.pendingBatch = { kind: "project" };
      return;
    }
    const ids = [...(this.selection || [])];
    if (!ids.length) { this._notify("info", "Select images first"); return; }
    if (this.libraryBusy) { this._notify("info", "Another library action is still running"); return; }
    this.libraryBusy = true;
    this.busyLabel = `Filing ${ids.length} image(s)`;
    try {
      const data = await this._call("library", {
        action: "batch", verb: "project", ids, project: projectId || "",
      });
      // Keep an open info panel consistent when its asset was in the batch.
      const target = projectId || "";
      const moved = new Set(ids);
      const patch = (obj) => { if (obj && moved.has(obj.id)) obj.project = target; };
      patch(this.infoAsset);
      patch(this.currentAsset);
      this.selection = [];
      await this.loadProjects();
      await this.loadLibrary(1);
      this._notify("success", `${data.affected || ids.length} image(s) filed`);
    } catch (err) {
      this._notify("error", err.message);
    } finally {
      this.libraryBusy = false;
      this.busyLabel = "";
    }
  },

  // ------------------------------------------------------------- variations
  // Same prompt, fresh seeds. Venice has no equivalent: its single-model picker
  // makes you press Generate again and hope for variety.
  async makeVariations(times) {
    const rounds = Math.max(1, Math.min(6, Number(times) || 4));
    if (!this.model) { this._notify("error", "Choose a model first"); return; }
    const block = this.generationBlockReason;
    if (block) { this._notify("error", block); return; }
    if (this.busy) return;
    this.busy = true;
    this.savePrompt();
    try {
      this.lastBatch = [];
      // All rounds fire at once instead of one after another: 4 variations was
      // 4 serial renders; the gateway accepts overlapping renders (measured 8
      // concurrent = 14.5s wall). Results are collected in round order.
      this.busyLabel = `Making ${rounds} variations at once`;
      const roundCalls = [];
      const varBatch = this._newBatchId("v");
      const isEdit = !!((this.currentModel || {}).is_edit);
      const editImgs = isEdit ? this.editSourceImages.map((s) => s.image).filter(Boolean) : [];
      const editIds = isEdit ? this.editSourceImages.map((s) => s.asset_id || '') : [];
      for (let i = 0; i < rounds; i += 1) {
        const seed = Math.floor(Math.random() * 1000000000);
        roundCalls.push(this._call("generate", {
          models: [this.model],
          batch: varBatch,
          prompt: this.prompt,
          negative_prompt: this.negativePrompt,
          aspect_ratio: this.aspectRatio,
          resolution: this.resolution,
          quality: this.quality,
          seed,
          n: 1,
          hide_watermark: this.hideWatermark,
          safe_mode: this.safeMode,
          transparent_background: this.supportsTransparent && this.transparentBackground,
          format: this.imageFormat || "webp",
          source_images: editImgs.length ? editImgs : undefined,
          source_image: editImgs[0] || undefined,
          source_asset_ids: editImgs.length ? editIds : undefined,
          source_asset_id: editIds[0] || undefined,
        }));
      }
      const settled = await Promise.allSettled(roundCalls);
      let roundErrors = 0;
      for (const r of settled) {
        if (r.status !== "fulfilled") { roundErrors += 1; continue; }
        const images = (r.value && r.value.images) || [];
        for (const img of images) {
          this.lastBatch.push({
            id: img.id, url: img.url || `${MEDIA}?id=${img.id}`,
            model: img.model || this.model, width: img.width, height: img.height,
            prompt: img.prompt || this.prompt,
            parent: img.parent || "", ref_parents: img.ref_parents || [],
            batch: img.batch || varBatch,
          });
        }
      }
      if (roundErrors) this._notify("error", `${roundErrors} of ${rounds} variation rounds failed`);
      if (this.lastBatch.length) {
        this.snapshot();
        this.setImage(this.lastBatch[0].url, null);
        this.adjustBase = this.lastBatch[0].url;
        this.resetAdjust();
      }
      await this.loadLibrary(1);
      if (this.lastBatch.length > 1) this.openCompareForBatch(this.lastBatch, this.prompt);
      this._notify("success", `${this.lastBatch.length} variation(s) - compare them below`);
    } catch (err) {
      this._notify("error", `Variations: ${err.message}`);
    } finally {
      this.busy = false;
      this.busyLabel = "";
    }
  },

  // -------------------------------------------------------- crop aspect lock
  setCropAspect(ratio) {
    this.cropAspect = ratio || "free";
    if (this.cropAspect === "free") return;
    const parts = String(this.cropAspect).split(":");
    const ratioValue = (Number(parts[0]) || 1) / (Number(parts[1]) || 1);
    const imageRatio = (this.imageWidth || 1) / (this.imageHeight || 1);
    let w = this.cropRect.w;
    let h = w * (imageRatio / ratioValue);
    if (h > 1) { h = 1; w = h * (ratioValue / imageRatio); }
    this.cropRect = {
      x: Math.max(0, Math.min(1 - w, this.cropRect.x)),
      y: Math.max(0, Math.min(1 - h, this.cropRect.y)),
      w, h,
    };
  },

  // ---------------------------------------------------------------- projects
  async loadProjects() {
    try {
      const data = await this._call("library", { action: "projects" });
      this.projects = data.projects || [];
    } catch (err) {
      this.projects = [];
    }
  },

  // window.prompt/confirm are silently blocked in this WebUI (measured: prompt
  // returns null in 3 ms), which made + Project look dead. The UI
  // now collects the name inline.
  // window.confirm is blocked too (same trap as prompt), so destructive
  // actions confirm inline. First click arms it, the bar runs it.
  confirmKind: "",
  confirmMessage: "",
  confirmTarget: null,
  get confirmOpen() { return !!this.confirmKind; },
  askConfirm(kind, message, target) {
    this.confirmKind = kind;
    this.confirmMessage = message;
    this.confirmTarget = target || null;
  },
  cancelConfirm() { this.confirmKind = ""; this.confirmMessage = ""; this.confirmTarget = null; },
  async runConfirm() {
    const kind = this.confirmKind, target = this.confirmTarget;
    this.cancelConfirm();
    if (kind === "trash_duplicates") await this.trashDuplicates(true);
    else if (kind === "empty_trash") await this.emptyTrash(true);
    else if (kind === "purge") await this.purgeFromTrash(target, true);
    else if (kind === "trash_restore") await this.batchRestoreTrash(true);
    else if (kind === "trash_purge") await this.batchPurgeTrash(true);
    else if (kind === "delete_asset") await this.deleteAsset(target, true);
    else if (kind === "compare_keep") await this.keepComparePicks(true);
    else if (kind === "compare_trash") await this.deleteComparePicks(true);
    else if (kind === "strip_keep") await this.keepStripPicks(true);
    else if (kind === "strip_trash") await this.deleteStripPicks(true);
    else if (kind === "compare_keep_one") await this.keepOneCompare(
      (this.compareBatch || []).find((i) => target && i.id === target.keepId), true);
  },

  get nameEditorOpen() { return !!this.nameMode; },

  // Label for the inline project editor: Delete “X” / Rename project / New
  // project. A getter because the one-line Alpine expression with nested
  // ternaries and a unicode escape was a JS syntax error.
  get nameEditorLabel() {
    const verb = this.nameMode === "delete" ? "Delete " : (this.nameMode === "rename" ? "Rename " : "New ");
    let label = verb + (this.nameKind || "");
    if (this.nameMode === "delete") {
      const p = (this.projects || []).find((x) => x.id === this.project) || {};
      label += " \u201c" + (p.name || "") + "\u201d";
    }
    return label;
  },

  openNameEditor(kind, mode) {
    // Always start clean: a pending batch is armed by the caller AFTER this
    // call, so opening the editor any other way (+ Project or a rename) can
    // never silently move the current selection.
    this.pendingBatch = null;
    this.nameKind = "project";
    this.nameMode = ["create", "rename", "delete"].includes(mode) ? mode : "create";
    // "subproject" mode creates a project nested under the selected project.
    this.nameParent = mode === "subproject" ? (this.project || "") : "";
    if (mode === "subproject") this.nameMode = "create";
    let value = "";
    if (this.nameMode === "rename") {
      const found = (this.projects || []).find((p) => p.id === this.project);
      value = found ? found.name : "";
    }
    this.nameValue = value;
    window.Alpine.nextTick(() => {
      const el = document.querySelector(".vs-name-editor input");
      if (el) { el.focus(); el.select(); }
    });
  },

  cancelNameEditor() {
    this.nameKind = "";
    this.nameMode = "";
    this.nameValue = "";
    this.nameParent = "";
    this.pendingBatch = null;
  },

  async submitNameEditor() {
    const kind = this.nameKind, mode = this.nameMode;
    const name = String(this.nameValue || "").trim();
    if (!mode) return;
    if (mode !== "delete" && !name) {
      this._notify("error", "Give it a name");
      return;
    }
    // Capture the pending batch and parent BEFORE cancelNameEditor() clears them.
    const pending = this.pendingBatch;
    const parent = this.nameParent || "";
    this.cancelNameEditor();
    if (mode === "delete") {
      await this.deleteProject(null, true);
      return;
    }
    if (mode === "create") {
      const made = await this.createProject(name, parent);
      const pid = (made && made.id)
        || (((this.projects || []).find(
          (p) => String(p.name || "").toLowerCase() === name.toLowerCase()) || {}).id);
      if (pending && pending.kind === "project" && pid) await this.batchProject(pid);
    } else {
      await this.renameProject(null, name);
    }
  },

  async createProject(nameArg, parentArg) {
    const name = (nameArg !== undefined ? String(nameArg) : (window.prompt("New project name") || "")).trim();
    if (!name) return;
    const parent = String(parentArg || "");
    try {
      const data = await this._call("library", { action: "create_project", name, parent });
      // Do NOT switch the filter to the new (empty) project: that emptied the
      // gallery while the select still rendered "All projects". Stay on the
      // current filter and just refresh the lists.
      await this.loadLibrary(1);
      this._notify("success", parent ? `Subproject "${name}" created` : `Project "${name}" created`);
      return data.project || null;
    } catch (err) {
      this._notify("error", err.message);
      return null;
    }
  },

  // Dropdown label for a project, indented by its depth in the tree.
  projectLabel(p) {
    if (!p) return "";
    const depth = Number(p.depth || 0);
    const pad = depth > 0 ? "\u00a0\u00a0".repeat(depth) + "\u2514 " : "";
    return pad + (p.name || p.id) + " (" + (p.count || 0) + ")";
  },

  async renameProject(item, nameArg) {
    const record = item || (this.projects || []).find((p) => p.id === this.project);
    if (!record || !record.id) { this._notify("info", "Pick a project first"); return; }
    const name = (nameArg !== undefined ? String(nameArg) : (window.prompt(`Rename "${record.name}" to`, record.name) || "")).trim();
    if (!name || name === record.name) return;
    try {
      await this._call("library", { action: "rename_project", id: record.id, name });
      await this.loadProjects();
      this._notify("success", "Project renamed");
    } catch (err) {
      this._notify("error", err.message);
    }
  },

  async deleteProject(item, skipConfirm) {
    const record = item || (this.projects || []).find((p) => p.id === this.project);
    if (!record || !record.id) { this._notify("info", "Pick a project first"); return; }
    const ok = skipConfirm ? true : window.confirm(
      `Delete the project "${record.name}"?\n\nIts ${record.count || 0} image(s) stay in the library and become unassigned. Any subprojects are kept and move up one level.`,
    );
    if (!ok) return;
    try {
      const data = await this._call("library", { action: "delete_project", id: record.id });
      if (this.project === record.id) this.project = "";
      await this.loadLibrary(1);
      this._notify("success", `Project deleted, ${data.moved || 0} image(s) unassigned`);
    } catch (err) {
      this._notify("error", err.message);
    }
  },

  async assignToProject(record, projectId) {
    const id = record && record.id;
    if (!id) return;
    const target = projectId || "";
    // Serialize the writes: if the user changes the project twice quickly, the
    // second request must not reach the server before the first (out-of-order
    // writes would leave the disk disagreeing with the dropdown). Chaining
    // also means the last choice the user made is the one that sticks.
    const run = async () => {
      await this._call("library", { action: "set_project", id, project: target });
      // Patch every in-memory copy before the library reload so the open info
      // panel reflects the change at once. Without this the x-effect pulled
      // the select back to the old project, and re-picking that old project
      // fired no change event because the select already displayed it.
      const patch = (obj) => { if (obj && obj.id === id) obj.project = target; };
      patch(this.infoAsset);
      patch(this.currentAsset);
      patch(record);
      for (const list of [this.library, this.lastBatch, this.compareBatch]) {
        if (Array.isArray(list)) list.forEach(patch);
      }
      if (this.compareReference) patch(this.compareReference);
      await this.reloadLibrary();
    };
    const prev = this._projectAssignChain || Promise.resolve();
    const link = (this._projectAssignChain = prev.then(run, run));
    try {
      await link;
      const name = ((this.projects || []).find((p) => p.id === target) || {}).name;
      this._notify("success", name ? `Moved to ${name}` : "Removed from the project");
    } catch (err) {
      this._notify("error", err.message);
    }
  },

  async setProjectFilter(id) {
    this.project = id || "";
    await this.loadLibrary(1);
  },

  // While the grid is filtered to favourites only, unfavouriting an image must
  // make it leave the view immediately instead of lingering until a reload.
  pruneFromFavoritesView(id) {
    if (!this.favoritesOnly || !id) return;
    const before = (this.library || []).length;
    this.library = (this.library || []).filter((x) => !x || x.id !== id);
    if (this.library.length !== before) {
      this.libraryTotal = Math.max(0, (this.libraryTotal || 0) - (before - this.library.length));
    }
    this.selection = (this.selection || []).filter((sid) => sid !== id);
    // If the visible page just emptied but more favourites exist, pull the next page.
    if (!this.library.length && (this.libraryPage || 1) < (this.libraryPages || 1)) {
      this.libraryLoadMore();
    }
  },

  async toggleFavorite(record) {
    const id = record && record.id;
    if (!id) return;
    const next = !record.favorite;
    try {
      await this._call("library", { action: "favorite", id, value: next });
      record.favorite = next;
      const local = (this.library || []).find((x) => x.id === id);
      if (local) local.favorite = next;
      if (this.currentAsset && this.currentAsset.id === id) {
        this.currentAsset = { ...this.currentAsset, favorite: next };
      }
      const bat = (this.lastBatch || []).find((x) => x && x.id === id);
      if (bat) bat.favorite = next;
      if (this.infoAsset && this.infoAsset.id === id) this.infoAsset.favorite = next;
      if (!next) this.pruneFromFavoritesView(id);
      this._notify("success", next ? "Marked as favourite" : "Removed from favourites");
    } catch (err) { this._notify("error", err.message); }
  },

  // Favourite state of the image currently on the canvas. The canvas can hold
  // an image whose record is in the library list, the compare strip, or only in
  // currentAsset (opened via asset_info), so check all three.
  get canvasFavorite() {
    const id = this.imageAssetId;
    if (!id) return false;
    // asset_info returns the full stored record, so it is the freshest source.
    const a = this.currentAsset || {};
    if (a.id === id && typeof a.favorite === "boolean") return a.favorite;
    const lib = (this.library || []).find((x) => x && x.id === id);
    if (lib) return !!lib.favorite;
    const bat = (this.lastBatch || []).find((x) => x && x.id === id);
    if (bat) return !!bat.favorite;
    return false;
  },

  async toggleCanvasFavorite() {
    const id = this.imageAssetId;
    if (!id) { this._notify("info", "Open a library image to favourite it"); return; }
    const next = !this.canvasFavorite;
    try {
      await this._call("library", { action: "favorite", id, value: next });
      const a = this.currentAsset;
      if (a && a.id === id) this.currentAsset = { ...a, favorite: next };
      const local = (this.library || []).find((x) => x && x.id === id);
      if (local) local.favorite = next;
      const bat = (this.lastBatch || []).find((x) => x && x.id === id);
      if (bat) bat.favorite = next;
      if (this.infoAsset && this.infoAsset.id === id) this.infoAsset.favorite = next;
      if (!next) this.pruneFromFavoritesView(id);
      this._notify("success", next ? "Marked as favourite" : "Removed from favourites");
    } catch (err) { this._notify("error", err.message); }
  },

  async toggleFavoritesOnly() {
    this.favoritesOnly = !this.favoritesOnly;
    await this.loadLibrary(1);
  },

  // ------------------------------------------------------- batch selection
  isSelected(id) { return (this.selection || []).includes(id); },

  get selectedCount() { return (this.selection || []).length; },

  toggleSelect(item) {
    const id = item && item.id;
    if (!id) return;
    const list = [...(this.selection || [])];
    const at = list.indexOf(id);
    if (at >= 0) list.splice(at, 1); else list.push(id);
    this.selection = list;
  },

  // ------------------------------------------- drag / range multi-select
  _libIds() { return (this.library || []).map((i) => i.id).filter(Boolean); },

  selectRangeTo(item, additive) {
    const ids = this._libIds();
    const idx = ids.indexOf(item && item.id);
    if (idx < 0) return;
    let a = this._selAnchor == null ? idx : ids.indexOf(this._selAnchor);
    if (a < 0) a = idx;
    const lo = Math.min(a, idx), hi = Math.max(a, idx);
    const base = additive ? [...(this.selection || [])] : [];
    for (const id of ids.slice(lo, hi + 1)) if (!base.includes(id)) base.push(id);
    this.selection = base;
  },

  // Timeline tab: same modifier rules and marquee as the library grid. Shares
  // this.selection so batch actions/count stay consistent across both tabs.
  _timelineIds() { return (this.timelineItems || []).map((i) => i && i.id).filter(Boolean); },

  selectTimelineRangeTo(item, additive) {
    const ids = this._timelineIds();
    const idx = ids.indexOf(item && item.id);
    if (idx < 0) return;
    let a = this._tlAnchor == null ? idx : ids.indexOf(this._tlAnchor);
    if (a < 0) a = idx;
    const lo = Math.min(a, idx), hi = Math.max(a, idx);
    const base = additive ? [...(this.selection || [])] : [];
    for (const id of ids.slice(lo, hi + 1)) if (!base.includes(id)) base.push(id);
    this.selection = base;
  },

  selectTimelineAll() {
    const cur = this.selection || [];
    this.selection = cur.concat(this._timelineIds().filter((id) => !cur.includes(id)));
  },

  // A click on a timeline row: Ctrl/Cmd toggle, Shift range, plain opens.
  timelineClick(item, event) {
    if (this._marqueeTs && (Date.now() - this._marqueeTs) < 300) return;
    if (!item || !item.id) return;
    if (event && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      this._tlAnchor = item.id;
      this.toggleSelect(item);
      return;
    }
    if (event && event.shiftKey) {
      event.preventDefault();
      this.selectTimelineRangeTo(item, event.ctrlKey || event.metaKey);
      return;
    }
    this._tlAnchor = item.id;
    this.openTimelineItem(item);
  },

  // A click on a thumbnail: Ctrl/Cmd = toggle, Shift = range, plain = open.
  thumbClick(item, event) {
    if (this._marqueeTs && (Date.now() - this._marqueeTs) < 300) return;
    if (!item || !item.id) return;
    if (event && (event.ctrlKey || event.metaKey)) {
      this._selAnchor = item.id;
      this.toggleSelect(item);
      return;
    }
    if (event && event.shiftKey) {
      this.selectRangeTo(item, event.ctrlKey || event.metaKey);
      return;
    }
    this._selAnchor = item.id;
    this.openAsset(item);
    if (this.libraryExpanded) this.openFullView();
  },

  // Left-button drag over the library grid, the compare grid or the small
  // compare strip draws a marquee and selects every card it touches. Shift
  // held at drag start adds to the current selection. Library -> this.selection,
  // compare view / compare strip -> this.compareSelected.
  installMarquee() {
    if (this._marqueeBound) return;
    this._marqueeBound = true;
    const self = this;
    let grid = null, mode = "lib", box = null, startX = 0, startY = 0, moved = false, base = [];
    const SEL = { lib: ".vs-thumb", cmp: ".vs-compare-card", strip: ".vs-batch-item", timeline: ".vs-timeline-row", trash: ".vs-trash-item" };

    const onMove = (ev) => {
      if (!grid) return;
      const dx = ev.clientX - startX, dy = ev.clientY - startY;
      if (!moved && (Math.abs(dx) + Math.abs(dy)) < 6) return;
      moved = true;
      if (!box) {
        box = document.createElement("div");
        box.className = "vs-marquee";
        document.body.appendChild(box);
      }
      const l = Math.min(startX, ev.clientX), t = Math.min(startY, ev.clientY);
      const w = Math.abs(dx), h = Math.abs(dy);
      box.style.left = l + "px";
      box.style.top = t + "px";
      box.style.width = w + "px";
      box.style.height = h + "px";
      const r = { left: l, top: t, right: l + w, bottom: t + h };
      const hits = [];
      for (const el of grid.querySelectorAll(SEL[mode])) {
        const b = el.getBoundingClientRect();
        if (b.right < r.left || b.left > r.right || b.bottom < r.top || b.top > r.bottom) continue;
        const id = el.getAttribute("data-id");
        if (id) hits.push(id);
      }
      const next = [...base];
      for (const id of hits) if (!next.includes(id)) next.push(id);
      if (mode === "cmp" || mode === "strip") self.compareSelected = next;
      else if (mode === "trash") self.trashSelection = next;
      else self.selection = next;
    };

    const onUp = () => {
      window.removeEventListener("pointermove", onMove, true);
      window.removeEventListener("pointerup", onUp, true);
      if (box && box.parentNode) box.parentNode.removeChild(box);
      box = null;
      if (moved) self._marqueeTs = Date.now();
      grid = null;
      mode = "lib";
      moved = false;
      base = [];
    };

    document.addEventListener("pointerdown", (ev) => {
      try {
        if (ev.button !== 0) return;
        const t = ev.target;
        const closest = (sel) => (t && t.closest ? t.closest(sel) : null);
        let g = closest(".vs-grid[data-lib-grid]");
        let m = "lib";
        if (!g) { g = closest(".vs-compare-grid"); m = "cmp"; }
        if (!g) { g = closest(".vs-batch-grid"); m = "strip"; }
        if (!g) { g = closest(".vs-timeline"); m = "timeline"; }
        if (!g) { g = closest(".vs-trash-grid"); m = "trash"; }
        if (!g) return;
        // Checkboxes and the small overlay buttons must never start a drag.
        if (closest(".vs-pick, button, input, select, a, label")) return;
        grid = g;
        mode = m;
        startX = ev.clientX;
        startY = ev.clientY;
        moved = false;
        const cur = (m === "cmp" || m === "strip") ? self.compareSelected : (m === "trash" ? self.trashSelection : self.selection);
        base = ev.shiftKey ? [...(cur || [])] : [];
        window.addEventListener("pointermove", onMove, true);
        window.addEventListener("pointerup", onUp, true);
      } catch (err) {}
    }, true);
  },

  // Compare-view / strip selection: same modifier rules as the library grid.
  // Ctrl/Cmd click toggles one card, Shift click selects the range from the
  // last anchor, a plain click opens the image on the canvas.
  _compareIds(kind) {
    const list = kind === "strip" ? (this.lastBatch || []) : (this.compareBatch || []);
    const ids = list.map((i) => i && i.id).filter(Boolean);
    const ref = kind === "strip" ? this.stripReference : this.compareReference;
    if (ref && ref.id && !ids.includes(ref.id)) ids.unshift(ref.id);
    return ids;
  },

  _rangeCompareTo(kind, item, additive) {
    const ids = this._compareIds(kind);
    const idx = item && ids.indexOf(item.id);
    if (idx == null || idx < 0) return false;
    let a = ids.indexOf(this._cmpAnchor);
    if (a < 0) a = idx;
    const lo = Math.min(a, idx), hi = Math.max(a, idx);
    const base = additive ? [...(this.compareSelected || [])] : [];
    for (const id of ids.slice(lo, hi + 1)) if (!base.includes(id)) base.push(id);
    this.compareSelected = base;
    return true;
  },

  _compareCardClick(kind, item, event, opener) {
    if (this._marqueeTs && (Date.now() - this._marqueeTs) < 300) return;
    if (!item) return;
    const id = item.id;
    if (!id) { opener(); return; }
    if (event && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      this._cmpAnchor = id;
      this.toggleComparePick(id);
      return;
    }
    if (event && event.shiftKey) {
      event.preventDefault();
      if (this._rangeCompareTo(kind, item, event.ctrlKey || event.metaKey)) return;
    }
    this._cmpAnchor = id;
    opener();
  },

  // Click on a compare card image: a marquee drag just ended -> swallow the
  // click, otherwise open that image on the canvas.
  compareCardClick(item, event) {
    this._compareCardClick("grid", item, event, () => this.loadCompareSide(item));
  },

  // Same guard for the small compare strip: a marquee drag must not open the image.
  batchItemClick(item, event) {
    this._compareCardClick("strip", item, event, () => this.loadBatchItem(item));
  },

  selectPage() {
    this.selection = (this.library || []).map((i) => i.id).filter(Boolean);
  },

  clearSelection() { this.selection = []; },

  async batchVerb(verb, extra) {
    const ids = [...(this.selection || [])];
    if (!ids.length) { this._notify("info", "Select images first"); return; }
    if (this.libraryBusy) { this._notify("info", "Another library action is still running"); return; }
    this.libraryBusy = true;
    this.busyLabel = `Applying ${verb} to ${ids.length} image(s)`;
    try {
      const data = await this._call("library", { action: "batch", verb, ids, ...(extra || {}) });
      this.selection = [];
      await this.reloadLibrary();
      if (this.panel === "timeline") await this.loadTimeline();
      if (this.trashOpen) await this.loadTrash();
      const blocked = (data && data.blocked) || [];
      if (blocked.length) {
        this._notify("error",
          `${data.affected || 0} image(s) updated - ${blocked.length} reference image(s) kept because their children still exist.`);
      } else {
        this._notify("success", `${data.affected || ids.length} image(s) updated`);
      }
    } catch (err) {
      this._notify("error", err.message);
    } finally {
      this.libraryBusy = false;
      this.busyLabel = "";
    }
  },

  // ----------------------------------------------------------------- trash
  async loadTrash() {
    try {
      const data = await this._call("library", { action: "trash", limit: 200 });
      this.trashItems = data.items || [];
      this.trashCount = data.trash_count != null ? data.trash_count : this.trashItems.length;
      const live = new Set(this.trashItems.map((i) => i && i.id).filter(Boolean));
      this.trashSelection = (this.trashSelection || []).filter((id) => live.has(id));
      if (this.trashAnchor && !live.has(this.trashAnchor)) this.trashAnchor = null;
    } catch (err) {
      this._notify("error", `Trash: ${err.message}`);
    }
  },

  // One delete must reach every surface that can still show the image: the
  // library grid, the timeline, the trash count and the strip / compare strip
  // under the canvas, plus any selection holding it. Without this the timeline
  // kept the deleted event and the strip kept a card for a trashed image until
  // the tab was reopened or the grid was reloaded by hand.
  async _afterAssetTrash(ids) {
    const gone = new Set((ids || []).filter(Boolean));
    if (gone.size) {
      this.selection = (this.selection || []).filter((id) => !gone.has(id));
      this.trashSelection = (this.trashSelection || []).filter((id) => !gone.has(id));
      this.lastBatch = (this.lastBatch || []).filter((b) => !(b && gone.has(b.id)));
      this.compareBatch = (this.compareBatch || []).filter((i) => !(i && gone.has(i.id)));
      this.compareSelected = (this.compareSelected || []).filter((id) => !gone.has(id));
      if (this.compareOpen && (this.compareBatch || []).length < 2 && !this.compareReference) this.closeCompare();
    }
    // The three refreshes touch separate state; run them together so one
    // delete waits on one round trip instead of three in sequence.
    await Promise.all([
      this.reloadLibrary(),
      // Refresh the timeline whenever it is on screen or already loaded: the
      // canvas trash used to leave the deleted event sitting in the list.
      (this.panel === "timeline" || (this.timelineItems || []).length)
        ? this.loadTimeline() : Promise.resolve(),
      this.trashOpen ? this.loadTrash() : Promise.resolve(),
    ]);
  },

  // ------------------------------------------------------- duplicate cleanup
  async trashDuplicates(confirmed) {
    if (this.libraryBusy) { this._notify("info", "Another library action is still running"); return; }
    const count = this.duplicateCount || 0;
    if (!count) { this._notify("info", "No duplicates found"); return; }
    if (!confirmed) {
      this.askConfirm("trash_duplicates",
        `Move ${count} duplicate image(s) to the trash? The newest copy of each group is kept.`);
      return;
    }
    this.libraryBusy = true;
    this.busyLabel = "Cleaning duplicates";
    try {
      const data = await this._call("library", { action: "trash_duplicates" });
      await this._afterAssetTrash([]);
      this._notify("success", `${data.trashed || 0} duplicate(s) moved to the trash`);
    } catch (err) {
      this._notify("error", err.message);
    } finally {
      this.libraryBusy = false;
      this.busyLabel = "";
    }
  },

  async toggleTrashView() {
    this.trashOpen = !this.trashOpen;
    if (this.trashOpen) await this.loadTrash();
    else { this.trashSelection = []; this.trashAnchor = null; await this.reloadLibrary(); }
  },

  // ---------------------------------------------------- trash selection
  // Same rules as the library grid: plain click picks one, Ctrl/Cmd toggles,
  // Shift selects the range from the last anchor, drag draws a marquee.
  isTrashSelected(id) { return (this.trashSelection || []).includes(id); },
  get trashSelectedCount() { return (this.trashSelection || []).length; },
  get trashAllSelected() {
    const ids = this._trashIds();
    return ids.length > 0 && ids.every((id) => this.isTrashSelected(id));
  },
  _trashIds() { return (this.trashItems || []).map((i) => i && i.id).filter(Boolean); },
  toggleTrashSelect(item) {
    const id = item && item.id;
    if (!id) return;
    const list = [...(this.trashSelection || [])];
    const at = list.indexOf(id);
    if (at >= 0) list.splice(at, 1); else list.push(id);
    this.trashSelection = list;
  },
  trashSelectRangeTo(item, additive) {
    const ids = this._trashIds();
    const idx = ids.indexOf(item && item.id);
    if (idx < 0) return;
    let a = this.trashAnchor == null ? idx : ids.indexOf(this.trashAnchor);
    if (a < 0) a = idx;
    const lo = Math.min(a, idx), hi = Math.max(a, idx);
    const base = additive ? [...(this.trashSelection || [])] : [];
    for (const id of ids.slice(lo, hi + 1)) if (!base.includes(id)) base.push(id);
    this.trashSelection = base;
  },
  trashSelectAll() {
    const all = this._trashIds();
    this.trashSelection = this.trashAllSelected ? [] : all;
  },
  clearTrashSelection() { this.trashSelection = []; this.trashAnchor = null; },
  trashItemClick(item, event) {
    if (this._marqueeTs && (Date.now() - this._marqueeTs) < 300) return;
    if (!item || !item.id) return;
    if (event && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      this.trashAnchor = item.id;
      this.toggleTrashSelect(item);
      return;
    }
    if (event && event.shiftKey) {
      event.preventDefault();
      this.trashSelectRangeTo(item, event.ctrlKey || event.metaKey);
      return;
    }
    this.trashAnchor = item.id;
    this.trashSelection = [item.id];
  },

  // Batch actions on the selected trash items.
  async batchRestoreTrash(confirmed) {
    const ids = [...(this.trashSelection || [])];
    if (!ids.length) return;
    if (this.libraryBusy) { this._notify("info", "Another library action is still running"); return; }
    if (!confirmed) {
      this.askConfirm("trash_restore", `Restore ${ids.length} image(s) to the library?`, { ids });
      return;
    }
    this.libraryBusy = true;
    try {
      const data = await this._call("library", { action: "batch", verb: "restore", ids });
      this.clearTrashSelection();
      await this.loadTrash();
      await this.reloadLibrary();
      if (this.panel === "timeline" || (this.timelineItems || []).length) await this.loadTimeline();
      const done = Number(data.affected || 0);
      this._notify(done ? "success" : "info", done ? `${done} image(s) restored` : "Nothing was restored - the image may already be in the library");
    } catch (err) {
      this._notify("error", err.message);
    } finally { this.libraryBusy = false; }
  },

  async batchPurgeTrash(confirmed) {
    const ids = [...(this.trashSelection || [])];
    if (!ids.length) return;
    if (this.libraryBusy) { this._notify("info", "Another library action is still running"); return; }
    if (!confirmed) {
      this.askConfirm("trash_purge", `Delete ${ids.length} image(s) forever? This cannot be undone.`, { ids });
      return;
    }
    this.libraryBusy = true;
    try {
      const data = await this._call("library", { action: "batch", verb: "purge", ids });
      this.clearTrashSelection();
      await this.loadTrash();
      if (this.panel === "timeline" || (this.timelineItems || []).length) await this.loadTimeline();
      const blocked = (data.blocked || []).length;
      const done = Number(data.affected || 0);
      if (blocked && done) this._notify("info", `${done} deleted forever; ${blocked} still referenced by live images`);
      else if (blocked) this._notify("error", `Not deleted: ${blocked} image(s) are still referenced by live images`);
      else if (!done) this._notify("info", "Nothing was deleted - the image may already be gone");
      else this._notify("success", `${done} image(s) deleted forever`);
    } catch (err) {
      this._notify("error", err.message);
    } finally { this.libraryBusy = false; }
  },

  async restoreFromTrash(item) {
    if (!item || !item.id) return;
    if (this.libraryBusy) { this._notify("info", "Another library action is still running"); return; }
    this.libraryBusy = true;
    try {
      await this._call("library", { action: "restore", id: item.id });
      await this.loadTrash();
      await this.reloadLibrary();
      if (this.panel === "timeline" || (this.timelineItems || []).length) await this.loadTimeline();
      this._notify("success", "Image restored");
    } catch (err) {
      this._notify("error", err.message);
    } finally {
      this.libraryBusy = false;
    }
  },

  async purgeFromTrash(item, confirmed) {
    if (!item || !item.id) return;
    if (!confirmed) {
      if (this.libraryBusy) { this._notify("info", "Another library action is still running"); return; }
      this.askConfirm("purge", `Delete forever? ${item.label || item.id}`, item);
      return;
    }
    this.libraryBusy = true;
    try {
      await this._call("library", { action: "purge", id: item.id });
      await this.loadTrash();
      if (this.panel === "timeline" || (this.timelineItems || []).length) await this.loadTimeline();
      this._notify("success", "Deleted forever");
    } catch (err) {
      this._notify("error", err.message);
    } finally {
      this.libraryBusy = false;
    }
  },

  async emptyTrash(confirmed) {
    if (!(this.trashItems || []).length) return;
    if (this.libraryBusy) { this._notify("info", "Another library action is still running"); return; }
    if (!confirmed) {
      this.askConfirm("empty_trash", `Empty the trash? ${this.trashItems.length} image(s) will be deleted forever.`);
      return;
    }
    this.libraryBusy = true;
    try {
      const data = await this._call("library", { action: "empty_trash" });
      await this.loadTrash();
      this._notify("success", `${data.purged || 0} image(s) deleted forever`);
    } catch (err) {
      this._notify("error", err.message);
    } finally {
      this.libraryBusy = false;
    }
  },

  // The toolbar row wraps, so a popover anchored to the button can land at the
  // left edge of a second line. Measure the button and clamp the menu inside
  // the viewport so it can never hang off the modal or cover the image.
  toggleCanvasDownload(event) {
    if (this.canvasDownloadOpen) { this.canvasDownloadOpen = false; return; }
    const el = event && event.currentTarget ? event.currentTarget : null;
    const rect = el ? el.getBoundingClientRect() : null;
    const vw = window.innerWidth || 1024;
    const vh = window.innerHeight || 768;
    const width = 220;
    const height = 5 * 32 + 16;
    let left = rect ? rect.left : 16;
    let top = rect ? rect.bottom + 6 : 16;
    if (left + width > vw - 8) left = vw - width - 8;
    if (left < 8) left = 8;
    if (top + height > vh - 8) top = Math.max(8, (rect ? rect.top : 16) - height - 6);
    this.canvasDownloadStyle = `left:${Math.round(left)}px;top:${Math.round(top)}px;`;
    this.canvasDownloadOpen = true;
  },

  exportAssetPreset(item, preset) {
    this.canvasDownloadOpen = false;
    const id = (item && item.id) || this.imageAssetId;
    if (!id) {
      // Unsaved canvas result (adjust / compare / upload): no stored asset to
      // re-encode, so hand the data URL over as-is rather than refusing.
      if (this.image) { this.downloadImage(); return; }
      this._notify("error", "Load an image first"); return;
    }
    const url = `${MEDIA}?id=${id}&preset=${encodeURIComponent(preset || "web")}`;
    const a = document.createElement("a");
    a.href = url;
    a.download = "";
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    this._notify("success", `Exporting ${preset || "web"}`);
  },

  async setLibraryQuery(value) {
    this.libraryQuery = String(value || "");
    await this.loadLibrary(1);
  },

  clearLibraryQuery() {
    this.libraryQuery = "";
    return this.loadLibrary(1);
  },

  async setSortOrder(order) {
    this.sortOrder = order || "newest";
    await this.loadLibrary(1);
  },

  async loadTimeline() {
    try {
      const data = await this._call("library", { action: "timeline", limit: 80 });
      this.timelineItems = data.items || [];
    } catch (err) { this._notify("error", `Timeline: ${err.message}`); }
  },

  // Expand the library (media grid or timeline) to fill the studio window:
  // the card is fixed inside the modal and the tools strip floats at the top.
  toggleLibraryExpanded(force) {
    const next = typeof force === "boolean" ? force : !this.libraryExpanded;
    if (next === this.libraryExpanded) return;
    this.libraryExpanded = next;
    let host = null;
    try {
      const root = document.querySelector(".vs-root");
      host = root ? root.closest(".modal-inner") : null;
    } catch (err) { host = null; }
    if (host) host.classList.toggle("vs-lib-host", next);
    if (next) {
      if (this.panel === "timeline") this.loadTimeline();
      else if (this.panel !== "media") this.openPanel("media");
    } else {
      if (host) host.classList.remove("vs-lib-host");
    }
  },

  async openPanel(name) {
    this.panel = name;
    if (name === "timeline") await this.loadTimeline();
    if (name === "media") { await this.reloadLibrary(); }
  },

  async openTimelineItem(item) {
    // Stay on the Timeline tab after loading the canvas image. Pass the row
    // itself so the canvas has prompt/model/dimensions before asset_info lands.
    if (!item || !item.id) return;
    const pending = this.openAsset(item, { keepPanel: true });
    // openAsset paints the canvas synchronously, so the full-size viewer can
    // open at once while asset_info still resolves in the background.
    if (this.libraryExpanded && this.image) this.openFullView();
    await pending;
  },

  // One asset_info per id per session: re-clicking an image must not pay for
  // another metadata round trip. delete/favourite paths refresh via force.
  _assetInfoCache: null,
  async _assetInfo(id, force) {
    const key = String(id || "");
    if (!key) return null;
    if (!this._assetInfoCache) this._assetInfoCache = {};
    if (!force && this._assetInfoCache[key]) return this._assetInfoCache[key];
    const info = await this._call("asset_info", { id: key });
    if (info && info.ok !== false) this._assetInfoCache[key] = info;
    return info;
  },

  async openAsset(record, opts) {
    const id = record && record.id;
    if (!id) return;
    // Paint the canvas at once from the cacheable media URL, exactly like a
    // media-tab click. asset_info then only enriches the metadata (prompt,
    // chips, model) and the compare strip in the background; the image never
    // waits on a metadata round trip.
    const url = `${MEDIA}?id=${encodeURIComponent(id)}`;
    this.setImage(url, record || { id });
    this.adjustBase = url;
    this.resetAdjust();
    if (!(opts && opts.keepPanel)) this.panel = "media";
    try {
      const info = await this._assetInfo(id);
      if (this.imageAssetId !== id) return;   // a newer click won
      const asset = (info && info.asset) || record || { id };
      this.currentAsset = asset;
      await this.syncBatchForAsset(asset);
    } catch (err) {
      if (this.imageAssetId === id) this._notify("error", err.message);
    }
  },

  // Bring the "Compare N results" strip back for an image opened from the
  // library. The strip only knew the LAST run, so it disappeared for good
  // after Clear or another generation. Every image carries its prompt, so the
  // other images of the same generation can be found again by exact match.
  async syncBatchForAsset(asset) {
    const rec = asset || {};
    const id = rec.id;
    if (!id) return;
    // Already walking this batch (clicked inside the strip): keep it intact.
    if ((this.lastBatch || []).some((b) => b && b.id === id)) return;
    const seq = (this._batchSeq || 0) + 1;
    this._batchSeq = seq;
    const prompt = String(rec.prompt || "").trim();
    const batchId = String(rec.batch || "").trim();
    // Never leave the previous run's strip sitting under an unrelated image.
    this.lastBatch = [];
    this.lastFailures = [];
    if (!prompt && !batchId) return;
    const own = {
      id,
      url: this.imageUrl || `${MEDIA}?id=${id}`,
      thumb_url: `${MEDIA}?id=${id}&kind=thumb`,
      label: rec.label || rec.model || id,
      model: rec.model || "",
      prompt: prompt,
      kind: rec.kind || "", op: rec.op || "",
      parent: rec.parent || "",
      ref_parents: rec.ref_parents || [],
      batch: batchId,
      width: rec.width, height: rec.height,
    };
    let items = [];
    if (batchId) {
      items = (await this.fetchRunBatch(batchId)).filter((it) => it.id !== id);
    } else if (prompt) {
      items = (await this.fetchPromptBatch(prompt)).filter((it) => this._legacySameRun(own, it));
    }
    // A newer click won while this lookup was in flight.
    if (this._batchSeq !== seq) return;
    if ((this.imageAssetId || "") !== id) return;
    if (!items.length) {
      // A lone edit still gets its reference strip: the strip exists whenever
      // the image has a reference, even with no sibling results.
      if (own.parent || (own.ref_parents || []).length) {
        this.lastBatch = [own];
        this.compareBatchPrompt = prompt;
        this.compareSelected = [];
        this._loadStripReference();
      }
      return;
    }
    const batch = [own, ...items];
    this.lastBatch = batch;
    this.compareBatchPrompt = prompt;
    this.compareSelected = [];
    this._loadStripReference();
  },

  async deleteAsset(record, confirmed) {
    if (!record || !record.id) return;
    const label = record.label || record.prompt || record.id;
    if (Number(record.child_count || 0) > 0) {
      this._notify("error",
        "This image is the reference for other images. Delete its children first - a child cannot outlive its reference image.");
      return;
    }
    if (!confirmed) {
      this.askConfirm("delete_asset", `Move to the trash? ${label}`, record);
      return;
    }
    this.libraryBusy = true;
    try {
      await this._call("library", { action: "delete", id: record.id });
      if (this.imageAssetId === record.id) { this.image = null; this.imageAssetId = null; }
      if (this.infoAsset && this.infoAsset.id === record.id) this.closeInfo();
      await this._afterAssetTrash([record.id]);
      this._notify("success", "Image deleted");
      return true;
    } catch (err) {
      this._notify("error", err.message || "Could not delete this image");
      return false;
    } finally { this.libraryBusy = false; }
  },

  // Actions on the image shown in the details panel: favourite, download and
  // move-to-trash with an in-panel confirm (the library confirm bar sits
  // behind this overlay and cannot be clicked).
  get infoFavorite() { return !!(this.infoAsset && this.infoAsset.favorite); },
  toggleInfoFavorite() {
    const a = this.infoAsset;
    if (a) return this.toggleFavorite(a);
  },
  downloadInfoAsset() {
    const a = this.infoAsset;
    if (a && a.id) this.exportAssetPreset(a, "web");
  },
  askInfoTrash() {
    const a = this.infoAsset;
    if (!a) return;
    if (Number(a.child_count || 0) > 0) {
      this._notify("error",
        "This image is the reference for other images. Delete its children first - a child cannot outlive its reference image.");
      return;
    }
    this.infoConfirmTrash = true;
  },
  cancelInfoTrash() { this.infoConfirmTrash = false; },
  async confirmInfoTrash() {
    const a = this.infoAsset;
    this.infoConfirmTrash = false;
    if (!a) return;
    await this.deleteAsset(a, true);
  },

  // ------------------------------------------------------------- image details
  async showInfo(record) {
    const id = record && (record.id || record);
    if (!id || typeof id !== "string") return;
    let asset = typeof record === "object" ? { ...record } : { id };
    this.infoLineage = null;
    try {
      const info = await this._call("asset_info", { id });
      if (info && info.asset) asset = { ...info.asset, url: info.url, thumb_url: info.thumb_url, same_run_count: info.same_run_count };
      else if (info && info.same_run_count !== undefined) asset.same_run_count = info.same_run_count;
      if (info && info.lineage) {
        this.infoLineage = info.lineage;
        asset.child_count = info.lineage.child_count || 0;
      }
    } catch (err) { /* show what we have */ }
    asset.prompt = asset.prompt || "";
    this.infoAsset = asset;
  },

  // Jump to a related image straight from the details panel.
  async openLineageAsset(id) {
    if (!id) return;
    const item = (this.library || []).find((x) => x.id === id);
    await this.showInfo(item || id);
  },

  get infoParentList() {
    const lin = this.infoLineage;
    if (!lin || !lin.parent) return [];
    // A generation's parent IS its first reference, so do not list it twice.
    if ((lin.ref_parents || []).some((r) => r.id === lin.parent.id)) return [];
    return [lin.parent];
  },
  get infoRefParentList() {
    const lin = this.infoLineage;
    return (lin && lin.ref_parents) || [];
  },
  get infoChildrenList() {
    const lin = this.infoLineage;
    return (lin && lin.children) || [];
  },
  get infoChildCount() {
    const lin = this.infoLineage;
    return (lin && lin.child_count) || 0;
  },

  // Show the "Compare same prompt" button only when another image shares
  // this run. same_run_count comes from the asset_info endpoint and counts
  // every live image of the run, itself included.
  get infoCanCompare() {
    const a = this.infoAsset;
    if (!a) return false;
    if (!String(a.prompt || "").trim() && !String(a.batch || "").trim()) return false;
    return Number(a.same_run_count || 0) >= 2;
  },

  closeInfo() { this.infoAsset = null; this.infoLineage = null; this.infoConfirmTrash = false; },

  infoRows() {
    const a = this.infoAsset;
    if (!a) return [];
    const rows = [];
    const add = (label, value) => {
      if (value === undefined || value === null || value === "") return;
      rows.push({ label, value: String(value) });
    };
    add("Model", a.model);
    if (Array.isArray(a.models) && a.models.length) add("Models", a.models.join(", "));
    // Reproducibility: the seed and CFG that actually produced this image.
    const st = a.settings || {};
    const seedVal = (a.seed !== undefined && a.seed !== null && a.seed !== "") ? a.seed : st.seed;
    if (seedVal !== undefined && seedVal !== null && seedVal !== "") add("Seed", seedVal);
    if (st.cfg_scale !== undefined && st.cfg_scale !== null && st.cfg_scale !== "") add("CFG", st.cfg_scale);
    if (st.steps !== undefined && st.steps !== null && st.steps !== "") add("Steps", st.steps);
    if (st.style_preset) add("Style preset", st.style_preset);
    add("Size", a.width && a.height ? `${a.width} x ${a.height}` : null);
    add("Format", (a.mime || "").replace("image/", "").toUpperCase());
    add("File size", a.bytes ? `${Math.round(a.bytes / 1024)} KB` : null);
    add("Operation", a.op || a.kind);
    add("Source", a.source);
    add("Created", a.created ? new Date(a.created * 1000).toLocaleString() : null);
    add("ID", a.id);
    return rows;
  },

  // --------------------------------------------------- canvas info strip
  // Everything the Info modal knows, shown on the canvas itself: prompt,
  // model, generation cost, dimensions, format, size and when it was made.
  // Cost is resolved from the model catalogue using the settings the image was
  // actually generated with (their own resolution/quality, not the current UI).
  assetCostUsd(rec) {
    if (!rec || !rec.model) return null;
    const model = this.modelById(rec.model);
    if (!model) return null;
    const st = rec.settings || {};
    const pricing = model.pricing || {};
    const c = model.constraints || {};
    const tiers = c.resolutions || [];
    const resolution = tiers.includes(st.resolution)
      ? st.resolution : (c.defaultResolution || tiers[0]);
    const qualities = c.qualities || [];
    const quality = qualities.includes(st.quality)
      ? st.quality : (c.defaultQuality || qualities[0]);
    const byQuality = pricing.quality;
    if (byQuality && resolution && byQuality[resolution]) {
      const levels = byQuality[resolution] || {};
      const level = quality && levels[quality] ? quality : Object.keys(levels)[0];
      const v = levels[level] && levels[level].usd;
      if (typeof v === "number") return v;
    }
    const byRes = pricing.resolutions;
    if (byRes && typeof byRes === "object") {
      if (resolution && byRes[resolution] && typeof byRes[resolution].usd === "number") {
        return byRes[resolution].usd;
      }
      const first = Object.values(byRes)[0];
      if (first && typeof first.usd === "number") return first.usd;
    }
    const flat = pricing.generation;
    if (flat && typeof flat.usd === "number") return flat.usd;
    return null;
  },

  // Price of one image as a short string, or "" when the catalogue has no
  // price for that model. The compare cards show it beside the model name.
  assetCostLabel(rec) {
    const usd = this.assetCostUsd(rec);
    return typeof usd === "number" ? money(usd) : "";
  },

  get canvasPrompt() {
    const a = this.currentAsset || {};
    return String(a.prompt || "");
  },

  get canvasChips() {
    const a = this.currentAsset || {};
    const chips = [];
    const w = a.width || this.imageWidth || 0;
    const h = a.height || this.imageHeight || 0;
    if (a.model) {
      chips.push({ label: this.modelLabel(a.model), title: "Model: " + a.model });
    }
    if (w && h) {
      chips.push({ label: `${w} x ${h}`, title: "Dimensions: " + w + " by " + h + " pixels" });
    }
    const cost = this.assetCostUsd(a);
    if (cost !== null) {
      chips.push({ label: money(cost), title: "Cost of this generation" });
    }
    const fmt = String(a.mime || "").replace("image/", "").toUpperCase();
    if (fmt) chips.push({ label: fmt, title: "File format" });
    if (a.bytes) {
      chips.push({ label: `${Math.round(a.bytes / 1024)} KB`, title: "File size" });
    }
    const op = a.op || a.kind;
    if (op) chips.push({ label: String(op).replace(/_/g, " "), title: "Operation" });
    if (a.created) {
      chips.push({ label: new Date(a.created * 1000).toLocaleString(), title: "Created" });
    }
    return chips;
  },

  async copyCanvasPrompt() {
    const text = this.canvasPrompt;
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      this._notify("success", "Prompt copied");
    } catch (err) { this._notify("error", "Could not copy the prompt"); }
  },

  // ------------------------------------------------- clipboard image copy
  // Copies the actual pixels, not a link and not the prompt, so a Ctrl+V lands
  // as an image in X/Twitter, Discord, Slack, a doc or any image editor.
  async _blobForClipboard(src) {
    const url = String(src || "");
    if (!url) throw new Error("no image");
    const resp = await fetch(url, { credentials: "same-origin" });
    if (!resp.ok) throw new Error(`could not read the image (${resp.status})`);
    const blob = await resp.blob();
    if (blob.type === "image/png") return blob;
    // Browsers only accept PNG on the image clipboard, so re-encode WEBP/JPEG.
    const ink = await this._decodeImage(blob);
    const canvas = document.createElement("canvas");
    canvas.width = ink.width;
    canvas.height = ink.height;
    const ctx = canvas.getContext("2d");
    ctx.drawImage(ink, 0, 0);
    return await new Promise((resolve, reject) => {
      canvas.toBlob((out) => (out ? resolve(out) : reject(new Error("could not encode as PNG"))), "image/png");
    });
  },

  async _decodeImage(blob) {
    if (typeof createImageBitmap === "function") {
      try { return await createImageBitmap(blob); } catch (err) { /* fall through */ }
    }
    const href = URL.createObjectURL(blob);
    try {
      return await new Promise((resolve, reject) => {
        const img = new Image();
        img.onload = () => resolve(img);
        img.onerror = () => reject(new Error("could not decode the image"));
        img.src = href;
      });
    } finally {
      URL.revokeObjectURL(href);
    }
  },

  async copyImageToClipboard(src, message) {
    const url = src || this.image;
    if (!url) { this._notify("info", "Nothing to copy yet"); return; }
    if (!navigator.clipboard || typeof ClipboardItem === "undefined") {
      this._notify("error", "This browser cannot copy images - use Download instead");
      return;
    }
    try {
      const png = await this._blobForClipboard(url);
      await navigator.clipboard.write([new ClipboardItem({ "image/png": png })]);
      this._notify("success", message || "Image copied - paste it anywhere with Ctrl+V");
    } catch (err) {
      this._notify("error", `Could not copy the image: ${err.message || err}`);
    }
  },

  copyCanvasImage() {
    return this.copyImageToClipboard(this.image, "Image copied - paste it straight into your post");
  },

  copyInfoImage() {
    const a = this.infoAsset || {};
    const src = a.url || a.thumb_url || (a.id ? `${MEDIA}?id=${a.id}` : "");
    return this.copyImageToClipboard(src, "Image copied - paste it anywhere with Ctrl+V");
  },

  copyLibraryImage(item) {
    const id = item && (item.id || item);
    if (!id) return;
    return this.copyImageToClipboard(`${MEDIA}?id=${id}`,
      "Image copied - paste it anywhere with Ctrl+V");
  },

  // Library pages carry only a trimmed record. Fill in the full one so the
  // canvas strip has the real prompt, settings and byte size for navigation.
  async enrichCurrentAsset() {
    const id = this.imageAssetId;
    if (!id) return;
    try {
      const info = await this._call("asset_info", { id });
      if (this.imageAssetId !== id || !info || !info.asset) return;
      this.currentAsset = { ...(this.currentAsset || {}), ...info.asset };
    } catch (err) { /* keep what we already have */ }
  },

  async copyPrompt() {
    const text = (this.infoAsset && this.infoAsset.prompt) || "";
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      this._notify("success", "Prompt copied");
    } catch (err) { this._notify("error", "Could not copy the prompt"); }
  },

  usePrompt() {
    const a = this.infoAsset || {};
    if (a.prompt) this.prompt = a.prompt;
    if (a.model && this.modelById(a.model)) this.setPrimaryModel(a.model);
    this.closeInfo();
    this._notify("info", "Prompt loaded into the editor");
  },

  openInfoImage() {
    const a = this.infoAsset;
    if (!a || !a.id) return;
    this.closeInfo();
    this.openAsset(a);
  },

  // ------------------------------------------------------- generated batch
  // ------------------------------------------------------ image navigation
  // The list being walked is the last generation batch when there is one,
  // because that is the comparison case, and otherwise the visible library page.
  get navItems() {
    // In the expanded library the sequence being browsed is the library grid
    // itself, not the last generation batch.
    const batch = (this.lastBatch || []).filter((b) => b && (b.url || b.id));
    if (!this.libraryExpanded && batch.length > 1) return batch;
    return (this.library || []).map((item) => ({
      id: item.id,
      url: `${MEDIA}?id=${item.id}`,
      label: item.label || item.prompt || item.id,
      model: item.model || "",
    }));
  },

  get navIndex() {
    const id = this.imageAssetId;
    if (!id) return -1;
    return this.navItems.findIndex((item) => item.id === id);
  },

  get navCount() { return this.navItems.length; },

  get navPosition() {
    if (this.navCount < 2) return "";
    const index = this.navIndex;
    return index < 0 ? `- / ${this.navCount}` : `${index + 1} / ${this.navCount}`;
  },

  get canNavPrev() { return this.navIndex > 0; },

  get canNavNext() {
    // Works even when the image on the canvas is not part of the current list
    // (opened from another page, or produced by a batch that was cleared):
    // pressing next then simply starts at the first item.
    return this.navCount > 0 && this.navIndex < this.navCount - 1;
  },

  stepImage(delta) {
    const items = this.navItems;
    if (items.length < 2) return;
    const current = this.navIndex;
    const next = (current < 0 ? 0 : current) + delta;
    if (next < 0 || next >= items.length) return;
    const item = items[next];
    this.snapshot();
    this.setImage(item.url, item);
    this.adjustBase = item.url;
    this.resetAdjust();
    this.fullViewScale = 1;
    this.fullViewPan = { x: 0, y: 0 };
    this.disarmCanvasDelete();
    this.enrichCurrentAsset();
  },

  prevImage() { this.stepImage(-1); },
  nextImage() { this.stepImage(1); },

  loadBatchItem(item) {
    if (!item || !item.url) return;
    this.snapshot();
    this.setImage(item.url, item);
    this.adjustBase = item.url;
    this.resetAdjust();
    this.enrichCurrentAsset();
  },

  clearBatch() { this.lastBatch = []; this.lastFailures = []; },

  // Re-run only the models that failed, so a partial run can be completed
  // without paying again for the ones that already succeeded.
  async retryFailedModels() {
    const failed = (this.lastFailures || []).map((f) => f.model).filter(Boolean);
    if (!failed.length || this.busy) return;
    if (!this.prompt.trim()) { this._notify("error", "The prompt is empty"); return; }
    this.busy = true;
    this.busyLabel = `Retrying ${failed.length} model(s)`;
    try {
      const failedEdit = failed.some((id) => (this.modelById(id) || {}).is_edit);
      const retryImgs = failedEdit ? this.editSourceImages.map((s) => s.image).filter(Boolean) : [];
      const retryIds = failedEdit ? this.editSourceImages.map((s) => s.asset_id || '') : [];
      const retryBatch = this._newBatchId("g");
      const data = await this._call("generate", {
        models: failed,
        batch: retryBatch,
        prompt: this.prompt,
        source_images: retryImgs.length ? retryImgs : undefined,
        source_image: retryImgs[0] || undefined,
        source_asset_ids: retryImgs.length ? retryIds : undefined,
        source_asset_id: retryIds[0] || undefined,
        negative_prompt: this.negativePrompt,
        aspect_ratio: this.aspectRatio,
        resolution: this.resolution,
        quality: this.quality,
        n: this.imageCount,
        hide_watermark: this.hideWatermark,
        safe_mode: this.safeMode,
        transparent_background: this.supportsTransparent && this.transparentBackground,
        format: "webp",
      });
      const images = data.images || [];
      this.lastFailures = data.failures || [];
      if (images.length) {
        this.lastBatch = images.map((img) => ({
          id: img.id, url: img.url || `${MEDIA}?id=${img.id}`,
          model: img.model || "", settings: img.settings || {},
          width: img.width, height: img.height,
          prompt: img.prompt || this.prompt,
          parent: img.parent || "", ref_parents: img.ref_parents || [],
          batch: img.batch || retryBatch,
        }));
        this.setImage(this.lastBatch[0].url, images[0]);
        this.adjustBase = this.image;
        this.resetAdjust();
      }
      await this.loadLibrary(1);
      this._loadStripReference();
      if (this.lastBatch.length > 1) this.openCompareForBatch(this.lastBatch, this.prompt);
      this._notify(
        this.lastFailures.length ? "error" : "success",
        this.lastFailures.length
          ? `Still failing: ${this.lastFailures.map((f) => `${f.model} (${f.error})`).join("; ")}`
          : `Recovered ${images.length} image(s)`,
      );
    } catch (err) {
      this._notify("error", err.message);
    } finally {
      this.busy = false;
      this.busyLabel = "";
    }
  },
  get hasBatch() {
    const n = (this.lastBatch || []).length;
    return n > 1 || (n >= 1 && !!this.stripReference);
  },

  // ------------------------------------------------------------------- drag
  onDragOver(event) {
    if (event && event.dataTransfer) { this.dragActive = true; event.preventDefault(); }
  },
  onDragLeave() { this.dragActive = false; },
  onDrop(event) {
    this.dragActive = false;
    if (!event) return;
    const dt = event.dataTransfer;
    const files = Array.from((dt && dt.files) || []);
    if (!files.length) return;
    event.preventDefault();
    const images = this._imageFiles(files);
    if (!images.length) {
      this._notify("error", "Drop an image file to load it");
      return;
    }
    // Same path as Upload / paste: the image is filed in the library (and so
    // shows in the Library and Timeline) and opened on the canvas.
    this.importImageFiles(images, { attach: false, canvas: true, source: "drop" });
  },

  uploadImage(evt) {
    const files = Array.from((evt.target && evt.target.files) || []);
    if (evt.target) evt.target.value = "";
    if (!files.length) return;
    this.importImageFiles(files, { attach: false, canvas: true, source: "upload" });
  },

  downloadImage() {
    if (!this.image) return;
    const a = document.createElement("a");
    a.href = this.image;
    a.download = `agent0studio-${Date.now()}.png`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
  },

  // ------------------------------------------------- image model selector
  // Cheapest real generation price for a model. Tiered models price per
  // resolution/quality, so take the minimum across the tiers instead of
  // showing nothing, otherwise every gpt-image/seedream model would sort as
  // 'unknown' and they are exactly the ones people compare on cost.
  // Price the model at the tiers that actually run once it is picked: the
  // model's own default resolution + quality. Taking the minimum across every
  // tier made the selector advertise $0.02 (1K/low) while the estimate line
  // charged the $0.26 default (1K/high) for the very same model.
  _modelPrice(m) {
    if (!m) return null;
    const p = m.pricing || {};
    const c = m.constraints || {};
    const tiers = c.resolutions || [];
    const resolution = c.defaultResolution || tiers[0] || "";
    const qualities = c.qualities || [];
    const quality = c.defaultQuality || qualities[0] || "";
    const byQuality = p.quality;
    if (byQuality && resolution && byQuality[resolution]) {
      const levels = byQuality[resolution] || {};
      const level = quality && levels[quality] ? quality : Object.keys(levels)[0];
      const v = levels[level] && levels[level].usd;
      if (typeof v === "number" && isFinite(v)) return v;
    }
    const byRes = p.resolutions;
    if (byRes && typeof byRes === "object") {
      if (resolution && byRes[resolution] && typeof byRes[resolution].usd === "number") return byRes[resolution].usd;
      const first = Object.values(byRes)[0];
      if (first && typeof first.usd === "number") return first.usd;
    }
    const flat = p.generation;
    if (flat && typeof flat.usd === "number") return flat.usd;
    const inp = p.inpaint;
    if (inp && typeof inp.usd === "number") return inp.usd;
    return null;
  },

  _modelRefs(m) {
    const c = (m && m.constraints) || {};
    return !!(m && m.supports_style_references && c.maxStyleReferences);
  },

  _modelNewest(m) {
    const v = Number(m && m.created);
    return isFinite(v) && v > 0 ? v : null;
  },

  modelPriceLabel(m) {
    const v = this._modelPrice(m);
    return v === null ? "price n/a" : `$${v}`;
  },

  // One row label used by both selects, so the list, the chips and the
  // 'current model' line can never describe the list differently.
  modelOptionLabel(m) {
    if (!m) return "";
    const bits = [m.name || m.id];
    if (this.modelFavorites.includes(m.id)) bits.unshift("\u2605");
    if (this._modelRefs(m)) bits.push("refs");
    if (m.is_edit) bits.push("edit");
    if (m.unavailable) bits.push("unavailable");
    bits.push(this.modelPriceLabel(m));
    return bits.join(" \u00b7 ");
  },

  modelMatches(m) {
    if (!m) return false;
    if (this.refsLockModels && !this.refModelsFor(m.id)) return false;
    const query = (this.modelQuery || "").trim().toLowerCase();
    if (query) {
      const hay = `${m.name || ""} ${m.id || ""} ${this._modelRefs(m) ? "refs reference" : ""} ${m.is_edit ? "edit editing editor" : ""}`.toLowerCase();
      if (!hay.includes(query)) return false;
    }
    switch (this.modelFilter) {
      case "editing": return !!m.is_edit;
      case "favorites": return this.modelFavorites.includes(m.id);
      case "recent": return this.modelRecent.includes(m.id);
      case "refs": return this._modelRefs(m);
      case "cheap": { const p = this._modelPrice(m); return p !== null && p <= 0.03; }
      case "uncensored": return !!m.uncensored;
      default: return true;
    }
  },

  _modelCompare(a, b) {
    const byName = (x, y) => String(x.name || x.id).localeCompare(String(y.name || y.id));
    const num = (x, y, desc) => {
      if (x === null && y === null) return 0;
      if (x === null) return 1;
      if (y === null) return -1;
      return desc ? y - x : x - y;
    };
    const price = (m) => this._modelPrice(m);
    const newest = (m) => this._modelNewest(m);
    const fav = (m) => (this.modelFavorites.includes(m.id) ? 0 : 1);
    const rec = (m) => { const i = this.modelRecent.indexOf(m.id); return i === -1 ? null : i; };
    const cat = (m) => { const i = this.models.findIndex((x) => x.id === m.id); return i === -1 ? null : i; };
    switch (this.modelSort) {
      case "price-asc": return num(price(a), price(b), false) || byName(a, b);
      case "price-desc": return num(price(a), price(b), true) || byName(a, b);
      case "newest": return num(newest(a), newest(b), true) || byName(a, b);
      case "name": return byName(a, b);
      case "recent": return num(rec(a), rec(b), false) || byName(a, b);
      case "catalogue": return num(cat(a), cat(b), false) || byName(a, b);
      default: return (fav(a) - fav(b)) || (b.supports_style_references ? 1 : 0) - (a.supports_style_references ? 1 : 0) || num(price(a), price(b), false) || byName(a, b);
    }
  },

  // Raw filter result: what the search/filter is asking to see, and what the
  // "+ Add another model" list offers. Counted by the visible counter.
  get filteredModelOptions() {
    return (this.modelPool || [])
      .filter((m) => this.modelMatches(m))
      .slice()
      .sort((a, b) => this._modelCompare(a, b));
  },

  // Options for the PRIMARY model select. The model in use is ALWAYS an option,
  // even when a search or filter hides it: a <select> that has no option for
  // the store's value shows its first filtered option instead, so the closed
  // dropdown named a model that was not actually selected and picking that
  // option fired no change event (the switch could not be made). Pin the
  // current model at the top so the dropdown never lies.
  get modelOptions() {
    const shown = this.filteredModelOptions;
    const current = this.currentModel;
    if (!current || shown.some((m) => m.id === current.id)) return shown;
    if (this.refsLockModels && !this.refModelsFor(current.id)) return shown;
    return [current, ...shown];
  },

  get modelVisibleCount() { return (this.filteredModelOptions || []).length; },
  get modelPoolCount() { return (this.modelPool || []).length; },

  // A filter that hides the model in use is legitimate (the user asked to see
  // only refs models) but the closed dropdown would then look empty. Say so.
  get currentModelHidden() {
    const m = this.currentModel;
    if (!m) return false;
    if (this.modelMatches(m)) return false;
    return (this.filteredModelOptions || []).some((x) => x.id !== m.id) || !(this.models || []).length;
  },

  toggleModelFavorite(id) {
    if (!id) return;
    const on = this.modelFavorites.includes(id);
    this.modelFavorites = on
      ? this.modelFavorites.filter((x) => x !== id)
      : [...this.modelFavorites, id];
    this.saveSettings();
  },

  setModelSortOrder(value) {
    if (!this.modelSortChoices.includes(value)) return;
    this.modelSort = value;
    this.saveSettings();
  },

  setModelFilter(value) {
    if (!this.modelFilterChoices.includes(value)) return;
    this.modelFilter = value;
    this.saveSettings();
  },

});
