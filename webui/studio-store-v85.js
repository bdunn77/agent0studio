import { createStore } from "/js/AlpineStore.js";
import { callJsonApi } from "/js/api.js";
import {
  toastFrontendError,
  toastFrontendSuccess,
  toastFrontendInfo,
} from "/components/notifications/notification-store.js";

const API = (name) => `/api/plugins/agent0studio/${name}`;
const MEDIA = "/api/plugins/agent0studio/media";

const ASPECT_RATIOS = ["1:1", "3:2", "2:3", "16:9", "9:16", "4:3", "3:4", "21:9", "9:21", "5:4", "4:5"];

const STYLE_PRESETS = [
  "None", "3D Model", "Analog Film", "Anime", "Cinematic", "Comic Book",
  "Craft Clay", "Digital Art", "Enhance", "Fantasy Art", "Isometric Style",
  "Line Art", "Lowpoly", "Neon Punk", "Origami", "Photographic",
  "Pixel Art", "Texture",
];

const ADJUST_NEUTRAL = { brightness: 1, contrast: 1, saturation: 1, sharpness: 1, blur: 0, warmth: 0 };

function money(value) {
  return value < 0.1 ? `$${value.toFixed(3)}` : `$${value.toFixed(2)}`;
}

export const store = createStore("agent0StudioStore", {
  // --------------------------------------------------------------- lifecycle
  ready: false,
  busy: false,
  busyLabel: "",
  // Library mutations (trash / restore / purge / batch / file-into-project) run
  // on their own flag so they keep working while images render. Sharing the
  // generation `busy` flag made every delete a silent no-op during a run.
  libraryBusy: false,
  // Guard against out-of-order list responses: switching folder A -> B quickly
  // could let a slow A response land after B and show the wrong grid.
  _libSeq: 0,
  // Generations are allowed to overlap: a second Generate must not wait for the
  // first render to finish. `jobs` is the in-flight list, `genActive` its count.
  jobs: [],
  jobSeq: 0,
  genActive: 0,
  canvasSeq: 0,
  tab: "image",
  panel: "media",

  // --------------------------------------------------------------- catalogue
  models: [],
  upscaleModels: [],
  fonts: [],
  chatModels: [],
  chatModelInfo: [],
  chatModel: "gemini-3-5-flash-lite",
  // Chat selector view state. Purely local: which models the user starred,
  // which ones they actually used, and how the list is currently ordered.
  chatModelFavorites: [],
  chatRecentModels: [],   // ids, most recent first
  chatModelSort: "price-asc",
  chatModelFilter: "all",
  chatModelQuery: "",
  chatModelSortChoices: ["price-asc", "price-desc", "output-asc", "name", "context", "recent", "favorite"],
  chatModelFilterChoices: ["all", "favorites", "recent", "free", "cheap", "audio", "reasoning", "uncensored", "context"],
  // Image model selector view state: same shape as the chat selector so both
  // lists behave identically (favourites, recents, price, refs, newest).
  modelFavorites: [],
  modelRecent: [],        // ids, most recent first
  modelSort: "favorite",
  modelFilter: "all",
  modelQuery: "",
  modelSortChoices: ["favorite", "price-asc", "price-desc", "newest", "name", "recent", "catalogue"],
  modelFilterChoices: ["all", "favorites", "recent", "refs", "cheap", "uncensored"],
  aspectRatios: ASPECT_RATIOS,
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
  model: "z-image-turbo",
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
  // Reference workflow state: the picker is a first-class surface, not a
  // side door through the info modal.
  refPickerOpen: false,
  refPickerQuery: "",
  promptLimitInfo: null,

  // ----------------------------------------------------------------- canvas
  image: null,
  imageAssetId: null,
  imageUrl: null,
  imageWidth: 0,
  imageHeight: 0,
  hasAlpha: false,
  currentAsset: null,
  displayW: 0,
  displayH: 0,
  lastOpenMs: 0,

  // ------------------------------------------------------------- zoom / view
  zoom: 1,
  fullView: false,
  fullViewFit: true,   // true = scale to screen, false = actual pixels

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
  bgTolerance: 30,
  bgFeather: 2,
  bgModel: "isnet-general-use",
  bgRefine: true,
  bgEngine: "auto",
  rotateDeg: 90,
  resizeWidth: 0,
  resizeHeight: 0,

  // ------------------------------------------------------------ text overlay
  textEdit: false,
  text: { x: 0.12, y: 0.12, sizeFrac: 0.06, value: "", color: "#ffffff",
          font: "inter", stroke: 0, strokeColor: "#000000", align: "left", lineSpacing: 1.2 },
  fontMenuOpen: false,
  starterMenuOpen: false,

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
  _libRestoreScroll: null,     // scroll offset to keep across a reload
  folder: "",
  project: "",          // "" = all projects
  nameKind: "",        // "project" | "folder"
  nameMode: "",        // "create" | "rename" | "delete"
  nameValue: "",
  projects: [],         // [{id, name, count, created}]
  folderList: {},
  favoritesOnly: false,
  sortOrder: "newest",
  libraryQuery: "",
  selection: [],        // asset ids picked for batch actions
  trashItems: [],
  trashCount: 0,
  duplicateCount: 0,
  trashOpen: false,
  exportPreset: "web",
  timelineItems: [],
  infoAsset: null,
  infoLineage: null,   // {parent, ref_parents, children, child_count} for infoAsset
  dragActive: false,

  // -------------------------------------------------------------- undo / redo
  undoStack: [],
  redoStack: [],
  previousImage: null,
  compareMode: false,
  comparePos: 50,
  compareOpen: false,
  compareBefore: null,   // {id, url, label} - chosen, not implied by history
  compareAfter: null,
  comparePair: [],          // two library images opened side by side
  compareBatch: [],         // every image shown in the Compare view
  compareBatchPrompt: "",   // the prompt the batch came from
  compareSelected: [],      // ids ticked inside the Compare view
  infoSamePromptTotal: 0,   // how many images share the info panel prompt

  // -------------------------------------------------------------------- chat
  chatMessages: [],
  chatInput: "",
  chatAttach: true,
  chatPending: false,
  chatElapsedSec: 0,      // seconds since the current chat request started
  // A four-image batch at 2K is two sequential gateway calls, and at 4K it is
  // four; 90s fired while the render was still healthy and left a reply that
  // arrived after the UI had already reported failure.
  chatTimeoutMs: 240000,
  lastBatch: [],
  lastFailures: [],     // models that failed in the most recent run

  // -------------------------------------------------------------------- utils
  _notify(kind, message) {
    if (kind === "error") toastFrontendError(message, "Agent0 Studio");
    else if (kind === "success") toastFrontendSuccess(message, "Agent0 Studio");
    else toastFrontendInfo(message, "Agent0 Studio");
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
        model: this.model,
        selectedModels: [this.model, ...(this.selectedModels || []).filter((id) => id !== this.model)].slice(0, 6),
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
        chatModel: this.chatModel,
        chatModelFavorites: this.chatModelFavorites,
        chatRecentModels: this.chatRecentModels,
        chatModelSort: this.chatModelSort,
        chatModelFilter: this.chatModelFilter,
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

    // Only apply values the current catalogue still recognises, so a stale
    // setting can never put the UI into an impossible state.
    if (saved.model && this.modelById(saved.model)) {
      this.setPrimaryModel(saved.model);
    }
    const extras = (saved.selectedModels || []).filter((id) => this.modelById(id));
    if (extras.length) {
      const rest = extras.filter((id) => id !== this.model);
      this.selectedModels = [this.model, ...rest].slice(0, 6);
    }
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
    if (saved.count) this.count = Math.max(1, Math.min(4, Number(saved.count) || 1));
    if (typeof saved.hideWatermark === "boolean") this.hideWatermark = saved.hideWatermark;
    if (typeof saved.safeMode === "boolean") this.safeMode = saved.safeMode;
    if (typeof saved.autoEnhance === "boolean") this.autoEnhance = saved.autoEnhance;
    if (saved.enhanceThreshold) this.enhanceThreshold = Number(saved.enhanceThreshold) || 200;
    if (saved.chatModel && (this.chatModels || []).includes(saved.chatModel)) {
      this.chatModel = saved.chatModel;
    }
    if (Array.isArray(saved.chatModelFavorites)) {
      this.chatModelFavorites = saved.chatModelFavorites.filter((id) => typeof id === "string");
    }
    if (Array.isArray(saved.chatRecentModels)) {
      this.chatRecentModels = saved.chatRecentModels.filter((id) => typeof id === "string").slice(0, 12);
    }
    if (this.chatModelSortChoices.includes(saved.chatModelSort)) {
      this.chatModelSort = saved.chatModelSort;
    }
    if (this.chatModelFilterChoices.includes(saved.chatModelFilter)) {
      this.chatModelFilter = saved.chatModelFilter;
    }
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
    return true;
  },

  resetSettings() {
    try { localStorage.removeItem(this.settingsKey); } catch (err) {}
    this._notify("success", "Saved settings cleared");
  },

  async onOpen() {
    if (this.ready) return;
    this.installShortcuts();
    this.loadSavedPrompts();
    this.loadSurpriseThemes();
    this.loadProjects();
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
    await this.loadFolders();
    this.ready = true;
  },

  cleanup() {},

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
          if (this._marqueeTs) this._marqueeTs = 0;
          if (this.selection && this.selection.length) { this.clearSelection(); event.preventDefault(); return; }
          if (this.fullView) { this.closeFullView(); event.preventDefault(); return; }
          if (this.infoAsset) { this.closeInfo(); event.preventDefault(); return; }
          if (this.cropMode) { this.cropMode = false; event.preventDefault(); return; }
          if (this.textEdit) { this.textEdit = false; event.preventDefault(); return; }
          if (this.compareMode) { this.compareMode = false; event.preventDefault(); return; }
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
          if (!typing && this.panel === "media" && (this.library || []).length) {
            this.selectPage();
            event.preventDefault();
          }
          return;
        }
        if (key === "enter") {
          if (this.canGenerate) { this.generate(); event.preventDefault(); }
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
    document.addEventListener("keydown", onKey);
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
      this.models = (data.image || []).filter((m) => !m.offline);
      this.upscaleModels = data.upscale || [];
      this.fonts = (data.fonts || []).filter((f) => f.available);
      this.ensureFontFaces();
      this.chatModelInfo = (data.chat_models || []).filter((m) => !m.offline);
      this.chatModels = this.chatModelInfo.map((m) => m.id);
      // Favourites and recents are persisted by id, so a model that leaves the
      // catalogue has to be dropped or the filters silently shrink over time.
      this.chatModelFavorites = this.chatModelFavorites.filter((id) => this.chatModels.includes(id));
      this.chatRecentModels = this.chatRecentModels.filter((id) => this.chatModels.includes(id));
      // Same pruning for the image selector: ids that left the catalogue would
      // otherwise keep a Favourites filter permanently empty.
      const imageIds = this.models.map((m) => m.id);
      this.modelFavorites = (this.modelFavorites || []).filter((id) => imageIds.includes(id));
      this.modelRecent = (this.modelRecent || []).filter((id) => imageIds.includes(id));
      if (this.chatModels.length && !this.chatModels.includes(this.chatModel)) {
        this.chatModel = this.chatModels[0];
      }
      const defaults = data.defaults || {};
      let desired = "";
      if (defaults.model && this.models.some((m) => m.id === defaults.model)) desired = defaults.model;
      else if (this.models.length) desired = this.models[0].id;
      if (defaults.chat_model) this.chatModel = defaults.chat_model;
      this.model = "";
      if (desired) {
        const apply = () => {
          this.model = desired;
          if (!Array.isArray(this.selectedModels) || !this.selectedModels.length) {
            this.selectedModels = [desired];
          }
          this.syncModelConstraints();
        };
        if (window.Alpine && window.Alpine.nextTick) window.Alpine.nextTick(apply);
        else setTimeout(apply, 0);
      }
    } catch (err) {
      this._notify("error", `Could not load models: ${err.message}`);
    }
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
  get promptTightest() {
    const limits = this.promptLimits;
    if (!limits.length) return null;
    return limits.reduce((a, b) => (b.limit < a.limit ? b : a));
  },
  get promptOverLimitModels() { return this.promptLimits.filter((l) => l.over); },
  get promptOverLimit() { return this.prompt.length > this.promptLimit; },
  get promptRemaining() { return Math.max(0, this.promptLimit - this.prompt.length); },
  get supportsTransparent() { return !!(((this.currentModel || {}).constraints || {}).supportsTransparentBackground); },
  get supportsStyleRefs() {
    const c = ((this.currentModel || {}).constraints || {});
    return !!(this.currentModel && this.currentModel.supports_style_references && c.maxStyleReferences);
  },
  get maxStyleRefs() { return (((this.currentModel || {}).constraints || {}).maxStyleReferences) || 0; },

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

  onModelChange() { this.syncModelConstraints(); },

  // ------------------------------------------------------------ multi-model
  get activeModels() {
    // The primary model MUST come first: the chip row, the price line and the
    // request all read this list, and they drifted apart when a restored
    // selectedModels list did not contain the primary.
    const list = (this.selectedModels || []).filter((id) => !!this.modelById(id));
    const primary = this.model && this.modelById(this.model) ? this.model : (list[0] || "");
    if (!primary) return [];
    return [primary, ...list.filter((id) => id !== primary)].slice(0, 6);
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
    return [this.model, ...list.filter((id) => id !== this.model)].filter(Boolean).slice(0, 6);
  },

  // Attached references pin the run to reference-capable models. A non-reference
  // model is unselectable in the UI (isModelBlockedByRefs) and any attempt to
  // bring one back in is refused by the store (_refBlocksModel).
  isModelBlockedByRefs(id) {
    if (!(this.styleRefs || []).length) return false;
    const m = this.modelById(id);
    return !!m && !this._modelRefs(m);
  },

  _refBlocksModel(id) {
    if (!(this.styleRefs || []).length) return false;
    const m = this.modelById(id);
    if (!m) return false;
    if (this._modelRefs(m)) return false;
    this._notify("error", `${m.name || m.id} takes no references - clear the references first`);
    return true;
  },

  setPrimaryModel(id) {
    if (!this.modelById(id)) return;
    if (this._refBlocksModel(id)) return;
    const previous = this.model;
    this.model = id;

    let list = (this.selectedModels || []).filter((x) => this.modelById(x));
    if (!list.length) list = previous ? [previous] : [];

    // Swap the previous primary for the new one; keep any extra models.
    list = list.map((x) => (x === previous ? id : x));
    if (!list.includes(id)) list.unshift(id);
    list = [...new Set(list)].slice(0, 6);

    this.selectedModels = list;
    this.model = id;
    this.syncModelConstraints();
  },

  toggleModel(id) {
    if (!id) return;
    const list = [...this.activeModels];
    const at = list.indexOf(id);
    if (at >= 0) list.splice(at, 1); else {
      if (this._refBlocksModel(id)) return;
      if (list.length >= 6) { this._notify("info", "Up to 6 models per run"); return; }
      list.push(id);
    }
    if (!list.length) list.push(this.model || "z-image-turbo");
    this.selectedModels = list;
    if (!list.includes(this.model)) this.model = list[0];
    this.syncModelConstraints();
  },

  removeModel(id) {
    if ((this.selectedModels || []).length <= 1) return;
    this.toggleModel(id);
  },

  addModelFromSelect(event) {
    const el = event && event.target;
    const id = el ? String(el.value || "") : "";
    const list = [...this.activeModels];
    if (!id || list.includes(id) || !this.modelById(id)) return;
    if (el) el.value = "";
    if (this._refBlocksModel(id)) return;
    if (list.length >= 6) { this._notify("info", "Up to 6 models per run"); return; }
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
    return null;
  },

  get unitCostUsd() { return this.unitCostFor(this.model); },
  get imageCount() { return Math.max(1, Math.min(4, Number(this.count) || 1)); },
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
    const total = this.totalCostUsd;
    if (total === null) return "cost unavailable";
    const images = this.totalImageCount, models = this.activeModels.length;
    if (images > 1) {
      const per = models > 1 ? ` \u00b7 ${models} models` : "";
      return `${money(total)} total \u00b7 ${images} images${per}`;
    }
    return `${money(total)} per image`;
  },

  // Deliberately NOT gated on `busy`: the whole point is to queue a new run
  // while previous ones are still rendering.
  get canGenerate() { return this.prompt.trim().length > 0 && this.activeModels.length > 0; },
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
    if (!this.canGenerate) return;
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
    // A run carrying references can only go to reference-capable models. This
    // is the last line of defence in case the selection drifts after the refs
    // were attached (restored settings, a manual chip add, a stale sync).
    if ((this.styleRefs || []).length) {
      this.pruneNonRefModels();
    }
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
      steps: this.steps,
      cfgScale: this.cfgScale,
      seed: this.seed,
      stylePreset: this.stylePreset,
      loraStrength: this.loraStrength,
      imageCount: this.imageCount,
      hideWatermark: this.hideWatermark,
      safeMode: this.safeMode,
      transparent: this.supportsTransparent && this.transparentBackground,
      imageFormat: this.imageFormat || "webp",
      chatModel: this.chatModel,
      // asset_id rides along so the saved child record can point back at the
      // library images that shaped it (the gateway only needs the bytes).
      styleRefs: this.supportsStyleRefs
        ? this.styleRefs.map((r) => ({
          image: r.dataUrl,
          strength: Math.min(1, Math.max(0.1, Number(r.strength) || 0.5)),
          asset_id: r.assetId || undefined,
        }))
        : [],
    };
    job.label = (run.prompt || "").trim().slice(0, 60);
    try {
      // Optional pre-pass: short prompts benefit from added detail. Unlike
      // Venice's version this keeps the enhanced text visible and undoable.
      const raw = (run.prompt || "").trim();
      if (this.autoEnhance && raw.length > 0 && raw.length < this.enhanceThreshold) {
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
      const data = await this._call("generate", {
        model: models[0],
        models,
        prompt: run.prompt,
        style_references: refs.length ? refs : undefined,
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
        model: img.model || "",
        width: img.width, height: img.height,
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
    if (!meta || (meta.op !== "adjust" && meta.op !== "compare")) {
      this.adjustBase = dataUrl;
    }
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

  measureDisplay() {
    const img = document.querySelector(".vs-canvas-stack img");
    if (!img) return;
    const w = img.clientWidth || img.width || 0;
    const h = img.clientHeight || img.height || 0;
    if (w) this.displayW = w;
    if (h) this.displayH = h;
  },

  overlayRect() {
    const img = document.querySelector(".vs-canvas-stack img");
    return img ? img.getBoundingClientRect() : null;
  },

  // -------------------------------------------------------------- undo / redo
  snapshot() {
    if (!this.image) return;
    this.previousImage = this.image;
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
    this.previousImage = prev.image;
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
  // `previousImage`, i.e. whatever happened to be on the canvas last - after a
  // four-image batch that was image #1 versus image #1, which is why it made no
  // sense.
  get compareBeforeUrl() { return (this.compareBefore && this.compareBefore.url) || ""; },
  get compareAfterUrl() { return (this.compareAfter && this.compareAfter.url) || ""; },

  get compareReady() {
    const before = this.compareBeforeUrl;
    const after = this.compareAfterUrl;
    return !!before && !!after && before !== after;
  },

  get compareAvailable() { return this.compareReady; },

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
  get compareChoices() {
    const batch = (this.lastBatch || []).map((b) => ({
      id: b.id, label: b.label || b.model || b.id, model: b.model || "",
      thumb: b.thumb || "", source: "batch",
    }));
    const seen = new Set(batch.map((b) => b.id));
    const library = (this.library || [])
      .filter((i) => i.id && !seen.has(i.id))
      .map((i) => ({ id: i.id, label: i.label || i.prompt || i.id, model: i.model || "",
        thumb: i.thumb || "", source: "library" }));
    return [...batch, ...library];
  },

  // Visual picking: choose which slot the next thumbnail click fills.
  abTarget: "before",
  abPicking: "",   // "" = collapsed, otherwise the slot being chosen
  setAbTarget(which) { this.abTarget = which === "after" ? "after" : "before"; },
  compareThumb(item) {
    if (item && item.thumb) return `data:image/jpeg;base64,${item.thumb}`;
    const id = item && item.id;
    return id ? `${MEDIA}?id=${encodeURIComponent(id)}&kind=thumb` : "";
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

  abCollapse() {
    if (this.compareReady) this.abPicking = "";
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
    return (this.selection || []).length === 2;
  },

  async openCompare() {
    const ids = (this.selection || []).slice(0, 2);
    if (ids.length !== 2) {
      this._notify("info", "Pick exactly two images to compare");
      return;
    }
    this.comparePair = ids.map((id) => {
      const item = (this.library || []).find((x) => x.id === id) || { id };
      return {
        id,
        url: `${MEDIA}?id=${id}`,
        label: item.label || item.prompt || id,
        model: item.model || "",
        width: item.width, height: item.height,
        prompt: item.prompt || "",
        bytes: item.bytes, mime: item.mime,
      };
    });
    this.compareBatch = this.comparePair;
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
        label: it.label || it.prompt || it.id,
        model: it.model || "",
        prompt: it.prompt || text,
        width: it.width, height: it.height,
        favorite: !!it.favorite,
      }));
    } catch (err) {
      this._notify("error", `Compare: ${err.message}`);
      return [];
    }
  },

  async openCompareBatch(source) {
    const prompt = String((source && (source.prompt || "")) || this.prompt || "").trim();
    if (!prompt) { this._notify("info", "This image has no prompt to match"); return; }
    const items = await this.fetchPromptBatch(prompt);
    if (items.length < 2) {
      this._notify("info", "No other image shares this prompt yet");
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
      label: b.label || b.prompt || b.model || b.id,
      model: b.model || "",
      prompt: prompt || b.prompt || "",
      width: b.width, height: b.height,
    }));
    if (items.length < 2) return;
    this.compareBatch = items;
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
  async keepComparePicks(confirmed) {
    if (this.libraryBusy) { this._notify("info", "Another library action is still running"); return; }
    const keep = new Set(this.compareSelected || []);
    if (!keep.size) { this._notify("info", "Tick the images you want to keep first"); return; }
    const trash = (this.compareBatch || [])
      .filter((i) => i.id && !keep.has(i.id)).map((i) => i.id);
    if (!trash.length) { this._notify("info", "Nothing to delete - every image is ticked"); return; }
    if (!confirmed) {
      this.askConfirm("compare_keep",
        `Keep ${keep.size} and move the other ${trash.length} to the trash?`, { trash });
      return;
    }
    await this._trashCompareIds(trash, `Kept ${keep.size}; ${trash.length} sent to the trash`);
  },

  async deleteComparePicks(confirmed) {
    if (this.libraryBusy) { this._notify("info", "Another library action is still running"); return; }
    const ids = [...(this.compareSelected || [])];
    if (!ids.length) { this._notify("info", "Tick the images you want to delete first"); return; }
    if (!confirmed) {
      this.askConfirm("compare_trash", `Move ${ids.length} image(s) to the trash?`, { trash: ids });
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
      await this._call("library", { action: "batch", verb: "trash", ids });
      const gone = new Set(ids);
      this.compareBatch = (this.compareBatch || []).filter((i) => !gone.has(i.id));
      this.compareSelected = (this.compareSelected || []).filter((id) => !gone.has(id));
      // Keep the strip under the canvas truthful: a trashed image must not
      // stay clickable there.
      this.lastBatch = (this.lastBatch || []).filter((b) => !gone.has(b.id));
      await this.reloadLibrary();
      if (this.trashOpen) await this.loadTrash();
      this._notify("success", message);
      if ((this.compareBatch || []).length < 2) this.closeCompare();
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
  seedCompareFromStrip() {
    const items = (this.lastBatch || []).filter((b) => b && b.id).map((b) => ({
      id: b.id,
      url: b.url || `${MEDIA}?id=${b.id}`,
      label: b.label || b.model || b.id,
      model: b.model || "",
      prompt: b.prompt || this.prompt || "",
      width: b.width, height: b.height,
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
    await this.keepComparePicks(confirmed);
  },

  async deleteStripPicks(confirmed) {
    if (!this.stripPickedCount) { this._notify("info", "Tick the images you want to delete first"); return; }
    this.seedCompareFromStrip();
    await this.deleteComparePicks(confirmed);
  },

  loadCompareSide(item) {
    if (!item || !item.url) return;
    this.snapshot();
    this.setImage(item.url, item);
    this.adjustBase = item.url;
    this.resetAdjust();
    this.closeCompare();
    this.tab = "image";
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
    this.tab = "image";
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

  openFullView() { if (this.image) { this.fullView = true; this.fullViewFit = true; } },

  toggleFullViewFit() { this.fullViewFit = !this.fullViewFit; },
  closeFullView() { this.fullView = false; },

  // ------------------------------------------------------------------- edits
  async runEdit(action, extra) {
    if (!this.image) { this._notify("error", "Load or generate an image first"); return; }
    if (this.busy) { this._notify("info", "Another operation is still running"); return; }
    this.snapshot();
    this.busy = true;
    this.busyLabel = action.replace(/_/g, " ");
    try {
      const payload = Object.assign({ action, image: this.image, format: this.imageFormat || "webp" }, extra || {});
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
    this.runEdit("upscale", { factor: this.upscaleFactor, enhance: this.upscaleEnhance });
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
  },

  restoreAdjustBase() {
    if (!this.adjustBase) return;
    this.snapshot();
    this.resetAdjust();
    this.appliedAdjust = { ...ADJUST_NEUTRAL };
    this.setImage(this.adjustBase, null);
    this._notify("info", "Restored the original image");
  },

  get adjustPreviewFilter() {
    const done = this.appliedAdjust || ADJUST_NEUTRAL;
    const ratio = (want, have) => (Number(want) || 1) / Math.max(1e-3, Number(have) || 1);
    const b = ratio(this.brightness, done.brightness);
    const c = ratio(this.contrast, done.contrast);
    const sat = ratio(this.saturation, done.saturation);
    const blur = Math.max(0, (Number(this.blur) || 0) - (Number(done.blur) || 0));
    const parts = [];
    if (Math.abs(b - 1) > 0.001) parts.push(`brightness(${b.toFixed(3)})`);
    if (Math.abs(c - 1) > 0.001) parts.push(`contrast(${c.toFixed(3)})`);
    if (Math.abs(sat - 1) > 0.001) parts.push(`saturate(${sat.toFixed(3)})`);
    if (blur > 0.001) parts.push(`blur(${blur}px)`);
    return parts.join(" ") || "none";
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
    this.textEdit = !this.textEdit;
    if (this.textEdit) this.measureDisplay();
  },

  clampText() {
    this.text.x = Math.min(0.98, Math.max(0, Number(this.text.x) || 0));
    this.text.y = Math.min(0.98, Math.max(0, Number(this.text.y) || 0));
    this.text.sizeFrac = Math.min(0.6, Math.max(0.01, Number(this.text.sizeFrac) || 0.06));
  },

  get textFontPx() { return Math.max(8, (this.text.sizeFrac || 0.06) * (this.displayW || 320)); },
  get textSizePct() { return Math.round((this.text.sizeFrac || 0) * 1000) / 10; },
  set textSizePct(value) { this.text.sizeFrac = Math.min(0.6, Math.max(0.01, (Number(value) || 6) / 100)); },

  get textAnchorTransform() {
    const align = (this.text && this.text.align) || "left";
    if (align === "center") return "translateX(-50%)";
    if (align === "right") return "translateX(-100%)";
    return "none";
  },

  setTextAlign(value) {
    this.text.align = ["left", "center", "right"].includes(value) ? value : "left";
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

  get refLimit() { return this.supportsStyleRefs ? this.maxStyleRefs : 0; },
  get canAddRef() { return this.supportsStyleRefs && this.styleRefs.length < this.maxStyleRefs; },

  // Models that can take references, newest-first is not meaningful here, so
  // keep catalogue order and let the UI label them.
  get refModelOptions() {
    return (this.models || []).filter(
      (m) => m.supports_style_references && ((m.constraints || {}).maxStyleReferences || 0) > 0,
    );
  },
  get refModelLabel() {
    const names = this.refModelOptions.map((m) => m.name || m.id);
    return names.length ? names.join(", ") : "none available";
  },

  // Uploading several at once is the normal case when building a look.
  addStyleRef(evt) {
    const files = Array.from((evt.target && evt.target.files) || []);
    if (evt.target) evt.target.value = "";
    if (!files.length) return;
    if (!this.supportsStyleRefs) {
      this._notify("error", `This model takes no references - switch to ${this.refModelLabel}`);
      return;
    }
    // A reference narrows the run to reference-capable models only.
    const droppedRefUpload = this.pruneNonRefModels();
    if (droppedRefUpload.length) {
      this._notify("info", `Removed ${droppedRefUpload.join(", ")} - no reference support`);
    }
    let added = 0;
    for (const file of files) {
      if (this.styleRefs.length >= this.maxStyleRefs) break;
      const reader = new FileReader();
      reader.onload = () => {
        if (this.styleRefs.length >= this.maxStyleRefs) {
          this._notify("info", `${this.maxStyleRefs} references is the limit for this model`);
          return;
        }
        this.styleRefs.push({
          id: Math.random().toString(36).slice(2, 9),
          dataUrl: String(reader.result),
          strength: 1,
          label: file.name || "upload",
        });
      };
      reader.readAsDataURL(file);
      added += 1;
    }
    if (added > this.maxStyleRefs) {
      this._notify("info", `Only ${this.maxStyleRefs} reference(s) fit - extra files ignored`);
    }
  },

  removeStyleRef(id) { this.styleRefs = this.styleRefs.filter((r) => r.id !== id); },
  clearStyleRefs() { this.styleRefs = []; },
  setRefStrength(id, value) {
    const n = Math.min(1, Math.max(0.1, Number(value) || 1));
    this.styleRefs = this.styleRefs.map((r) => (r.id === id ? { ...r, strength: n } : r));
  },

  toggleRefPicker() {
    this.refPickerOpen = !this.refPickerOpen;
    if (this.refPickerOpen && !(this.library || []).length) this.loadLibrary(1);
  },

  get refPickableLibrary() {
    const q = (this.refPickerQuery || "").toLowerCase();
    const used = new Set((this.styleRefs || []).map((r) => r.assetId).filter(Boolean));
    return (this.library || []).filter((item) => {
      if (used.has(item.id)) return false;
      if (!q) return true;
      return `${item.label || ""} ${item.prompt || ""} ${item.op || ""}`.toLowerCase().includes(q);
    });
  },

  // Add one library image as a reference, switching model first when needed.
  async addRefFromLibrary(item) {
    if (!item || !item.id) return;
    if (!this.supportsStyleRefs) {
      const switched = await this.enableStyleRefs();
      if (!switched) { this._notify("error", "No available model accepts references"); return; }
    }
    if (this.styleRefs.length >= this.maxStyleRefs) {
      this._notify("info", `${this.maxStyleRefs} references is the limit for this model`);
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
      this.styleRefs.push({
        id: Math.random().toString(36).slice(2, 9),
        assetId: item.id,
        dataUrl,
        strength: 1,
        label: item.label || item.prompt || "library image",
      });
      const droppedLibRef = this.pruneNonRefModels();
      if (droppedLibRef.length) {
        this._notify("info", `Removed ${droppedLibRef.join(", ")} - no reference support`);
      }
      this._notify("success", `Added as reference (${this.styleRefs.length}/${this.maxStyleRefs})`);
    } catch (err) {
      this._notify("error", err.message);
    }
  },

  // Batch path: feed the whole current selection straight in.
  async addRefsFromSelection() {
    const ids = [...(this.selection || [])];
    if (!ids.length) { this._notify("info", "Select images in the library first"); return; }
    const items = (this.library || []).filter((i) => ids.includes(i.id));
    for (const item of items) {
      if (this.styleRefs.length >= this.maxStyleRefs) break;
      await this.addRefFromLibrary(item);
    }
    this.selection = [];
  },

  // ---------------------------------------------------------------- prompt AI
  // ------------------------------------------------------------- Surprise Me
  get lastSurpriseLabel() {
    if (!(this.prompt || "").trim()) return "";
    if (this.lastSurpriseMode === "local") return "Last: Surprise - instant, free, recombines prompt parts";
    if (this.lastSurpriseMode === "ai") return "Last: AI invent - the chat model wrote this idea";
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
  get styleRefModels() {
    return (this.models || []).filter(
      (m) => m.supports_style_references && ((m.constraints || {}).maxStyleReferences || 0) > 0,
    );
  },

  // A reference can only be sent to a model that accepts one, so every other
  // selected model has to go - leaving them chipped in would queue runs that
  // cannot possibly use the reference and fail at the gateway.
  pruneNonRefModels() {
    const capable = new Set(this.styleRefModels.map((m) => m.id));
    const before = this.activeModels;
    const keep = before.filter((id) => capable.has(id));
    const dropped = before.filter((id) => !capable.has(id));
    if (!dropped.length) return [];
    const next = keep.length ? keep : [this.model].filter((id) => capable.has(id));
    if (!next.length) return [];
    this.selectedModels = next;
    if (!next.includes(this.model)) this.model = next[0];
    this.syncModelConstraints();
    return dropped.map((id) => this.modelLabel(id));
  },

  // Only a handful of models accept references, so a dead button is worse than
  // switching to one that works and saying so.
  async enableStyleRefs() {
    const capable = this.styleRefModels;
    if (!capable.length) return false;
    const already = capable.find((m) => this.activeModels.includes(m.id));
    const target = already || capable[0];
    const wasSupports = this.supportsStyleRefs;
    if (!wasSupports) this.setPrimaryModel(target.id);
    // Attaching a reference narrows the run to reference-capable models only.
    const dropped = this.pruneNonRefModels();
    if (!wasSupports) {
      this._notify("info", `Switched to ${target.name || target.id} to use style references`);
    }
    if (dropped.length) {
      this._notify("info", `Removed ${dropped.join(", ")} - no reference support`);
    }
    return true;
  },

  async useAsStyleRef(item) {
    const id = (item && item.id) || this.infoAsset && this.infoAsset.id;
    if (!id) return;
    if (!this.supportsStyleRefs) {
      const switched = await this.enableStyleRefs();
      if (!switched) {
        this._notify("error", "No available model accepts style references");
        return;
      }
    }
    if ((this.styleRefs || []).length >= this.maxStyleRefs) {
      this._notify("info", `This model allows ${this.maxStyleRefs} reference(s)`);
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
      this.styleRefs.push({
        id: Math.random().toString(36).slice(2, 9),
        assetId: id,
        dataUrl,
        strength: 1,
        label: (item && (item.label || item.prompt)) || "library image",
      });
      const droppedUseRef = this.pruneNonRefModels();
      if (droppedUseRef.length) {
        this._notify("info", `Removed ${droppedUseRef.join(", ")} - no reference support`);
      }
      this.closeInfo();
      this.tab = "image";
      this._notify("success", `Added as style reference (${this.styleRefs.length}/${this.maxStyleRefs})`);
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
    const ids = [...(this.selection || [])];
    if (!ids.length) { this._notify("info", "Select images first"); return; }
    this._notify("success", `Exporting ${ids.length} image(s) as ${preset}`);
    for (const id of ids) {
      const link = document.createElement("a");
      link.href = `${MEDIA}?id=${id}&preset=${encodeURIComponent(preset || "web")}`;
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
    this.busy = true;
    this.busyLabel = kind === "describe" ? "Reading image" : "Improving prompt";
    try {
      const data = await this._call("prompt", {
        action: kind, prompt: this.prompt,
        images: kind === "describe" ? [this.image] : (this.image ? [this.image] : []),
        chat_model: this.chatModel, target_model: this.model,
      });
      if (data.prompt) this.prompt = data.prompt;
      this.promptLimitInfo = {
        limit: data.limit || 0, characters: data.characters || 0,
        note: data.note || "", truncated: !!data.truncated_by_model, trimmed: !!data.trimmed_to_limit,
      };
      if (data.note) this._notify("info", data.note);
      else this._notify("success", kind === "describe" ? "Prompt written from image" : "Prompt improved");
    } catch (err) {
      this._notify("error", err.message);
    } finally {
      this.busy = false;
      this.busyLabel = "";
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
    try {
      // Reset a ghost project BEFORE asking: a deleted id used to filter every
      // image out while both dropdowns still read "All".
      if (this.project && !(this.projects || []).some((p) => p.id === this.project)) {
        this.project = "";
      }
      // "" is the dropdown's "All" value, but the backend reads an explicit
      // empty folder/project as "root folder only" / "unassigned only", which
      // hid every filed image. Omit the filter entirely when it is "All".
      const payload = {
        action: "list", page: page || 1, per_page: 40,
        favorites: this.favoritesOnly, sort: this.sortOrder, q: this.libraryQuery || "",
      };
      if (this.folder) payload.folder = this.folder;
      if (this.project) payload.project = this.project;
      const data = await this._call("library", payload);
      // A newer request superseded this one while it was in flight; its result
      // describes an older folder/filter pair, so it must not touch state.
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
      if (!wantAppend && (data.page || 1) === 1) {
        // A fresh filter/sort starts at the top; a reload keeps its place.
        const keep = this._libRestoreScroll;
        this._libRestoreScroll = null;
        requestAnimationFrame(() => {
          const g = document.querySelector('.vs-grid[data-lib-grid]');
          if (g) g.scrollTop = keep != null ? keep : 0;
        });
      }
      this.folderList = data.folders || this.folderList;
      // A stale folder name used to filter every image out while the dropdown
      // still read "All images"; reset it instead.
      if (this.folder && !(this.folder in this.folderList)) this.folder = "";
      // Same failure mode for projects: a deleted id filtered everything out
      // while the dropdown still read "All projects".
      if (Array.isArray(data.projects)) this.projects = data.projects;
      if (this.project && !(data.projects || []).some((p) => p.id === this.project)) this.project = "";
      this.trashCount = data.trash_count || 0;
      this.duplicateCount = data.duplicate_count || 0;
    } catch (err) {
      if (seq !== this._libSeq) return;
      this._notify("error", `Library: ${err.message}`);
    } finally {
      if (this._libSeq === seq) this.libraryLoadingMore = false;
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
    if (!el) return;
    const remaining = el.scrollHeight - el.scrollTop - el.clientHeight;
    if (remaining <= Math.max(240, el.clientHeight * 0.8)) this.libraryLoadMore();
  },

  // Re-fetch every page currently loaded (after a delete / move), so an
  // infinitely scrolled grid keeps its position instead of collapsing to page 1.
  async reloadLibrary() {
    const target = Math.max(1, this.libraryPage || 1);
    const g = document.querySelector('.vs-grid[data-lib-grid]');
    this._libRestoreScroll = g ? g.scrollTop : null;
    await this.loadLibrary(1);
    for (let p = 2; p <= Math.min(target, this.libraryPages || 1); p++) {
      await this.loadLibrary(p, true);
    }
  },

  async loadFolders() {
    try {
      const data = await this._call("library", { action: "folders" });
      this.folderList = data.folders || {};
    } catch (err) { this.folderList = {}; }
  },

  get folderOptions() {
    return ["", ...Object.keys(this.folderList || {}).filter((n) => n !== "")];
  },

  // ------------------------------------------------------ batch -> project
  async batchProject(projectId) {
    if (projectId === "__new__") {
      const entered = (window.prompt("New project name") || "").trim();
      if (!entered) return;
      try {
        const made = await this._call("library", { action: "create_project", name: entered });
        projectId = (made.project && made.project.id) || "";
        await this.loadProjects();
      } catch (err) { this._notify("error", err.message); return; }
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

  // ------------------------------------------------------ batch -> folder
  async batchFolder(name) {
    let folder = String(name || "").trim();
    if (folder === "__new__") {
      const entered = (window.prompt("New folder name") || "").trim();
      if (!entered) return;
      try {
        const made = await this._call("library", { action: "create_folder", name: entered });
        folder = (made.folder || entered).trim();
        this.folderList = made.folders || this.folderList;
      } catch (err) { this._notify("error", err.message); return; }
    }
    const ids = [...(this.selection || [])];
    if (!ids.length) { this._notify("info", "Select images first"); return; }
    if (this.libraryBusy) { this._notify("info", "Another library action is still running"); return; }
    this.libraryBusy = true;
    this.busyLabel = `Moving ${ids.length} image(s)`;
    try {
      const data = await this._call("library", {
        action: "batch", verb: "folder", ids, folder: folder || "",
      });
      this.selection = [];
      await this.loadFolders();
      await this.loadLibrary(1);
      this._notify("success", folder ? `${data.affected || ids.length} image(s) moved to "${folder}"` : `Moved ${data.affected || ids.length} image(s) to the root folder`);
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
    if (!this.prompt.trim()) { this._notify("error", "Write a prompt first"); return; }
    if (this.busy) return;
    this.busy = true;
    this.savePrompt();
    try {
      this.lastBatch = [];
      for (let i = 0; i < rounds; i += 1) {
        this.busyLabel = `Variation ${i + 1} of ${rounds}`;
        const seed = Math.floor(Math.random() * 1000000000);
        const data = await this._call("generate", {
          models: [this.model],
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
        });
        const images = data.images || [];
        for (const img of images) {
          this.lastBatch.push({
            id: img.id, url: img.url || `${MEDIA}?id=${img.id}`,
            model: img.model || this.model, width: img.width, height: img.height,
          });
        }
      }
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

  async setProject(id) {
    this.project = id || "";
    await this.loadLibrary(1);
  },

  get currentProjectName() {
    if (!this.project) return "All projects";
    const found = (this.projects || []).find((p) => p.id === this.project);
    return found ? found.name : "All projects";
  },

  // window.prompt/confirm are silently blocked in this WebUI (measured: prompt
  // returns null in 3 ms), which made + Project and + Folder look dead. The UI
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
    else if (kind === "delete_asset") await this.deleteAsset(target, true);
    else if (kind === "compare_keep") await this.keepComparePicks(true);
    else if (kind === "compare_trash") await this.deleteComparePicks(true);
    else if (kind === "compare_keep_one") await this.keepOneCompare(
      (this.compareBatch || []).find((i) => target && i.id === target.keepId), true);
  },

  get nameEditorOpen() { return !!this.nameMode; },

  openNameEditor(kind, mode) {
    this.nameKind = kind === "folder" ? "folder" : "project";
    this.nameMode = ["create", "rename", "delete"].includes(mode) ? mode : "create";
    let value = "";
    if (this.nameMode === "rename") {
      if (this.nameKind === "project") {
        const found = (this.projects || []).find((p) => p.id === this.project);
        value = found ? found.name : "";
      } else {
        value = this.folder || "";
      }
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
  },

  async submitNameEditor() {
    const kind = this.nameKind, mode = this.nameMode;
    const name = String(this.nameValue || "").trim();
    if (!mode) return;
    if (mode !== "delete" && !name && !(kind === "folder" && mode === "rename")) {
      this._notify("error", "Give it a name");
      return;
    }
    this.cancelNameEditor();
    if (mode === "delete") {
      if (kind === "project") await this.deleteProject(null, true);
      else await this.deleteFolder(null, true);
      return;
    }
    if (kind === "project") {
      if (mode === "create") await this.createProject(name);
      else await this.renameProject(null, name);
    } else {
      if (mode === "create") await this.createFolder(name);
      else await this.renameFolder(this.folder, name);
    }
  },

  async createProject(nameArg) {
    const name = (nameArg !== undefined ? String(nameArg) : (window.prompt("New project name") || "")).trim();
    if (!name) return;
    try {
      const data = await this._call("library", { action: "create_project", name });
      // Do NOT switch the filter to the new (empty) project: that emptied the
      // gallery while the select still rendered "All projects". Stay on the
      // current filter and just refresh the lists.
      await this.loadProjects();
      await this.loadLibrary(1);
      this._notify("success", `Project "${name}" created`);
    } catch (err) {
      this._notify("error", err.message);
    }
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
      `Delete the project "${record.name}"?\n\nIts ${record.count || 0} image(s) stay in the library and become unassigned.`,
    );
    if (!ok) return;
    try {
      const data = await this._call("library", { action: "delete_project", id: record.id });
      if (this.project === record.id) this.project = "";
      await this.loadProjects();
      await this.loadLibrary(1);
      this._notify("success", `Project deleted, ${data.moved || 0} image(s) unassigned`);
    } catch (err) {
      this._notify("error", err.message);
    }
  },

  async assignToProject(record, projectId) {
    const id = record && record.id;
    if (!id) return;
    try {
      await this._call("library", { action: "set_project", id, project: projectId || "" });
      await this.loadProjects();
      await this.reloadLibrary();
      const name = ((this.projects || []).find((p) => p.id === projectId) || {}).name;
      this._notify("success", name ? `Moved to ${name}` : "Removed from the project");
    } catch (err) {
      this._notify("error", err.message);
    }
  },

  async setProjectFilter(id) {
    this.project = id || "";
    await this.loadLibrary(1);
  },

  async setFolder(name) {
    // The "All images" option cannot carry an empty value attribute (Alpine
    // drops falsy bindings), so it uses a sentinel. Map both back to "".
    let next = name || "";
    if (next === "__all__" || next === "All images") next = "";
    this.folder = next;
    await this.loadLibrary(1);
  },

  async createFolder(nameArg) {
    const name = (nameArg !== undefined ? String(nameArg) : (window.prompt("New folder name") || "")).trim();
    if (!name) return;
    try {
      // Persist the folder: they used to be derived from asset metadata, so a
      // new empty folder vanished on the next refresh.
      const data = await this._call("library", { action: "create_folder", name });
      // Same trap as createProject: switching to the brand-new empty folder
      // blanked the grid. Keep the current filter (usually "All images").
      this.folderList = data.folders || this.folderList;
      await this.loadLibrary(1);
      this._notify("success", `Folder "${name}" created - assign images to it`);
    } catch (err) {
      this._notify("error", err.message);
    }
  },

  async assignToFolder(record, name) {
    const id = record && record.id;
    if (!id) return;
    try {
      await this._call("library", { action: "set_folder", id, folder: name || "" });
      await this.loadFolders();
      await this.reloadLibrary();
      this._notify("success", name ? `Moved to "${name}"` : "Moved to the root folder");
    } catch (err) { this._notify("error", err.message); }
  },

  async assignCurrentToFolder(name) {
    if (!this.imageAssetId) { this._notify("error", "Load a library image first"); return; }
    await this.assignToFolder({ id: this.imageAssetId }, name);
  },

  async renameFolder(oldName, nameArg) {
    const next = (nameArg !== undefined ? String(nameArg) : (window.prompt(`Rename "${oldName || "root"}" to`, oldName) || "")).trim();
    if (!next || next === oldName) return;
    try {
      const data = await this._call("library", { action: "rename_folder", old: oldName || "", new: next });
      if (this.folder === oldName) this.folder = next;
      await this.loadFolders();
      await this.loadLibrary(1);
      this._notify("success", `Moved ${data.moved || 0} image(s)`);
    } catch (err) { this._notify("error", err.message); }
  },

  async deleteFolder(nameArg, skipConfirm) {
    const target = (nameArg ? String(nameArg) : (this.folder || "")).trim();
    if (!target) { this._notify("info", "Pick a folder first"); return; }
    const count = (this.folderList || {})[target] || 0;
    const ok = skipConfirm ? true : window.confirm(
      `Delete the folder "${target}"?\n\nIts ${count} image(s) stay in the library and move to the root folder.`,
    );
    if (!ok) return;
    try {
      const data = await this._call("library", { action: "delete_folder", name: target });
      if (this.folder === target) this.folder = "";
      await this.loadFolders();
      await this.loadLibrary(1);
      this._notify("success", `Folder deleted, ${data.moved || 0} image(s) moved to root`);
    } catch (err) { this._notify("error", err.message); }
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
      if (this.infoAsset && this.infoAsset.id === id) this.infoAsset.favorite = next;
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
  },

  // Left-button drag over the library grid draws a marquee and selects every
  // thumbnail it touches. Shift held at drag start adds to the current selection.
  installMarquee() {
    if (this._marqueeBound) return;
    this._marqueeBound = true;
    const self = this;
    let grid = null, box = null, startX = 0, startY = 0, moved = false, base = [];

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
      for (const el of grid.querySelectorAll(".vs-thumb")) {
        const b = el.getBoundingClientRect();
        if (b.right < r.left || b.left > r.right || b.bottom < r.top || b.top > r.bottom) continue;
        const id = el.getAttribute("data-id");
        if (id) hits.push(id);
      }
      const next = [...base];
      for (const id of hits) if (!next.includes(id)) next.push(id);
      self.selection = next;
    };

    const onUp = () => {
      window.removeEventListener("pointermove", onMove, true);
      window.removeEventListener("pointerup", onUp, true);
      if (box && box.parentNode) box.parentNode.removeChild(box);
      box = null;
      if (moved) self._marqueeTs = Date.now();
      grid = null;
      moved = false;
      base = [];
    };

    document.addEventListener("pointerdown", (ev) => {
      try {
        if (ev.button !== 0) return;
        const g = ev.target && ev.target.closest ? ev.target.closest(".vs-grid[data-lib-grid]") : null;
        if (!g) return;
        // Checkboxes and the small overlay buttons must never start a drag.
        if (ev.target.closest(".vs-pick, button, input, select, a")) return;
        grid = g;
        startX = ev.clientX;
        startY = ev.clientY;
        moved = false;
        base = ev.shiftKey ? [...(self.selection || [])] : [];
        window.addEventListener("pointermove", onMove, true);
        window.addEventListener("pointerup", onUp, true);
      } catch (err) {}
    }, true);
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
      await this.loadLibrary(1);
      if (this.trashOpen) await this.loadTrash();
      this._notify("success", `${data.affected || ids.length} image(s) updated`);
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
      const data = await this._call("library", { action: "trash", limit: 60 });
      this.trashItems = data.items || [];
      this.trashCount = this.trashItems.length;
    } catch (err) {
      this._notify("error", `Trash: ${err.message}`);
    }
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
      await this.loadLibrary(1);
      this._notify("success", `${data.trashed || 0} duplicate(s) moved to the trash`);
    } catch (err) {
      this._notify("error", err.message);
    } finally {
      this.libraryBusy = false;
      this.busyLabel = "";
    }
  },

  // -------------------------------------------------- compare: keep a winner
  async keepCompareSide(side) {
    if (!side || !side.id) return;
    const other = (this.comparePair || []).find((p) => p.id !== side.id);
    if (!other) return;
    try {
      await this._call("library", { action: "batch", verb: "trash", ids: [other.id] });
      this.closeCompare();
      this.selection = [];
      await this.loadLibrary(1);
      this._notify("success", `Kept ${side.model || "this image"}; the other went to the trash`);
    } catch (err) {
      this._notify("error", err.message);
    }
  },

  async toggleTrashView() {
    this.trashOpen = !this.trashOpen;
    if (this.trashOpen) await this.loadTrash();
    else await this.reloadLibrary();
  },

  async restoreFromTrash(item) {
    if (!item || !item.id) return;
    if (this.libraryBusy) { this._notify("info", "Another library action is still running"); return; }
    this.libraryBusy = true;
    try {
      await this._call("library", { action: "restore", id: item.id });
      await this.loadTrash();
      await this.loadLibrary(1);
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

  // ---------------------------------------------------------------- export
  exportPresets() {
    return [
      { key: "web", label: "Web (JPEG 82%, 2048px)" },
      { key: "instagram", label: "Instagram (1080 square)" },
      { key: "print", label: "Print (PNG 4096px)" },
      { key: "transparent", label: "Transparent (PNG)" },
      { key: "original", label: "Original (PNG)" },
    ];
  },

  exportAssetPreset(item, preset) {
    const id = (item && item.id) || this.imageAssetId;
    if (!id) { this._notify("error", "Load an image first"); return; }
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

  async openPanel(name) {
    this.panel = name;
    if (name === "timeline") await this.loadTimeline();
    if (name === "media") { await this.loadFolders(); await this.reloadLibrary(); }
  },

  async openTimelineItem(item) {
    if (item && item.id) await this.openAsset({ id: item.id });
  },

  async openAsset(record) {
    const id = record && record.id;
    if (!id) return;
    try {
      const info = await this._call("asset_info", { id });
      const url = (info && info.url) || `${MEDIA}?id=${id}`;
      const asset = info ? info.asset : record;
      this.setImage(url, asset);
      this.adjustBase = url;
      this.resetAdjust();
      this.panel = "media";
      await this.syncBatchForAsset(asset || record);
    } catch (err) {
      this._notify("error", err.message);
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
    // Never leave the previous run's strip sitting under an unrelated image.
    this.lastBatch = [];
    this.lastFailures = [];
    if (!prompt) return;
    const items = (await this.fetchPromptBatch(prompt)).filter((it) => it.id !== id);
    // A newer click won while this lookup was in flight.
    if (this._batchSeq !== seq) return;
    if ((this.imageAssetId || "") !== id) return;
    if (!items.length) return;
    const own = {
      id,
      url: this.imageUrl || `${MEDIA}?id=${id}`,
      label: rec.label || rec.model || id,
      model: rec.model || "",
      prompt: prompt,
      width: rec.width, height: rec.height,
    };
    const batch = [own, ...items];
    if (batch.length < 2) return;
    this.lastBatch = batch;
    this.compareBatchPrompt = prompt;
    this.compareSelected = [];
  },

  async deleteAsset(record, confirmed) {
    if (!record || !record.id) return;
    const label = record.label || record.prompt || record.id;
    if (!confirmed) {
      this.askConfirm("delete_asset", `Move to the trash? ${label}`, record);
      return;
    }
    this.libraryBusy = true;
    try {
      await this._call("library", { action: "delete", id: record.id });
      await this.reloadLibrary();
      if (this.statusOpen) await this.loadTrash();
      if (this.imageAssetId === record.id) { this.image = null; this.imageAssetId = null; }
      this._notify("success", "Image deleted");
    } catch (err) { this._notify("error", err.message); }
    finally { this.libraryBusy = false; }
  },

  async libraryPage_(delta) {
    const next = Math.max(1, Math.min(this.libraryPages, this.libraryPage + delta));
    await this.loadLibrary(next);
  },

  // ------------------------------------------------------------- image details
  async showInfo(record) {
    const id = record && (record.id || record);
    if (!id || typeof id !== "string") return;
    let asset = typeof record === "object" ? { ...record } : { id };
    this.infoLineage = null;
    try {
      const info = await this._call("asset_info", { id });
      if (info && info.asset) asset = { ...info.asset, url: info.url, thumb_url: info.thumb_url };
      if (info && info.lineage) this.infoLineage = info.lineage;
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

  closeInfo() { this.infoAsset = null; this.infoLineage = null; },

  infoRows() {
    const a = this.infoAsset;
    if (!a) return [];
    const rows = [];
    const add = (label, value) => {
      if (value === undefined || value === null || value === "") return;
      rows.push({ label, value: String(value) });
    };
    add("Model", a.model);
    add("Size", a.width && a.height ? `${a.width} x ${a.height}` : null);
    add("Format", (a.mime || "").replace("image/", "").toUpperCase());
    add("File size", a.bytes ? `${Math.round(a.bytes / 1024)} KB` : null);
    add("Operation", a.op || a.kind);
    add("Folder", a.folder || "root");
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
    if (a.model && this.modelById(a.model)) this.model = a.model;
    this.closeInfo();
    this.tab = "image";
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
    const batch = (this.lastBatch || []).filter((b) => b && (b.url || b.id));
    if (batch.length > 1) return batch;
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
    this.tab = "image";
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
      const data = await this._call("generate", {
        models: failed,
        prompt: this.prompt,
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
          model: img.model || "", width: img.width, height: img.height,
        }));
        this.setImage(this.lastBatch[0].url, images[0]);
        this.adjustBase = this.image;
        this.resetAdjust();
      }
      await this.loadLibrary(1);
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
  get hasBatch() { return (this.lastBatch || []).length > 1; },

  // ------------------------------------------------------------------- drag
  onDragOver(event) {
    if (event && event.dataTransfer) { this.dragActive = true; event.preventDefault(); }
  },
  onDragLeave() { this.dragActive = false; },
  onDrop(event) {
    this.dragActive = false;
    if (!event) return;
    const dt = event.dataTransfer;
    const file = dt && dt.files && dt.files[0];
    if (!file) return;
    event.preventDefault();
    if (!String(file.type || "").startsWith("image/")) {
      this._notify("error", "Drop an image file to load it");
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      this.snapshot();
      this.setImage(String(reader.result), null);
      this.adjustBase = this.image;
      this.resetAdjust();
      this._notify("success", "Image dropped onto the canvas");
    };
    reader.readAsDataURL(file);
  },

  uploadImage(evt) {
    const file = evt.target.files && evt.target.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      this.snapshot();
      this.setImage(String(reader.result), null);
      this.adjustBase = this.image;
      this.resetAdjust();
      this._notify("success", "Image loaded");
    };
    reader.readAsDataURL(file);
    evt.target.value = "";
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

  // -------------------------------------------------------------------- chat
  chatModelLabel(info) {
    if (!info) return "";
    const bits = [info.name || info.id];
    if (typeof info.price_in === "number") bits.push(`$${info.price_in}/M in`);
    if (info.audio) bits.push("audio");
    if (info.uncensored) bits.push("uncensored");
    if (this.chatModelFavorites.includes(info.id)) bits.unshift("\u2605");
    return bits.join(" \u00b7 ");
  },

  // Price sorting needs one comparable number per model; unknown prices sort
  // to the end instead of counting as free.
  _chatPrice(info, which) {
    const raw = which === "out" ? info.price_out : info.price_in;
    return typeof raw === "number" && isFinite(raw) ? raw : null;
  },

  chatModelMatches(info) {
    if (!info) return false;
    const query = (this.chatModelQuery || "").trim().toLowerCase();
    if (query) {
      const hay = `${info.name || ""} ${info.id || ""}`.toLowerCase();
      if (!hay.includes(query)) return false;
    }
    const price = this._chatPrice(info, "in");
    switch (this.chatModelFilter) {
      case "favorites": return this.chatModelFavorites.includes(info.id);
      case "recent": return this.chatRecentModels.includes(info.id);
      case "free": return price === 0;
      case "cheap": return price !== null && price <= 1;
      case "audio": return !!info.audio;
      case "reasoning": return !!info.reasoning;
      case "uncensored": return !!info.uncensored;
      case "context": return typeof info.context === "number" && info.context >= 100000;
      default: return true;
    }
  },

  _chatCompare(a, b) {
    const byName = (x, y) => String(x.name || x.id).localeCompare(String(y.name || y.id));
    // Unknown values must sort to the end, never count as zero. Subtracting two
    // unknowns would give NaN, which the sort engine treats as "no opinion" and
    // would leave the list in arbitrary order.
    const num = (x, y, desc) => {
      if (x === null && y === null) return 0;
      if (x === null) return 1;
      if (y === null) return -1;
      return desc ? y - x : x - y;
    };
    const pin = (m) => this._chatPrice(m, "in");
    const pout = (m) => this._chatPrice(m, "out");
    const ctx = (m) => (typeof m.context === "number" ? m.context : null);
    const fav = (m) => (this.chatModelFavorites.includes(m.id) ? 0 : 1);
    const rec = (m) => { const i = this.chatRecentModels.indexOf(m.id); return i === -1 ? null : i; };
    switch (this.chatModelSort) {
      case "price-desc": return num(pin(a), pin(b), true) || byName(a, b);
      case "output-asc": return num(pout(a), pout(b), false) || byName(a, b);
      case "name": return byName(a, b);
      case "context": return num(ctx(a), ctx(b), true) || byName(a, b);
      case "recent": return num(rec(a), rec(b), false) || byName(a, b);
      case "favorite": return (fav(a) - fav(b)) || num(pin(a), pin(b), false) || byName(a, b);
      default: return num(pin(a), pin(b), false) || byName(a, b);
    }
  },

  // The select must never show a blank box. A filter is still allowed to show
  // exactly what it says, so the model in use is only pinned back in when the
  // filter or search would otherwise leave the list completely empty.
  get chatModelOptions() {
    const all = this.chatModelInfo || [];
    let shown = all.filter((m) => this.chatModelMatches(m));
    if (!shown.length) {
      const current = all.find((m) => m.id === this.chatModel);
      if (current) shown = [current];
    }
    return shown.slice().sort((a, b) => this._chatCompare(a, b));
  },

  get chatModelVisibleCount() {
    return (this.chatModelOptions || []).length;
  },

  noteChatModel(id) {
    if (!id) return;
    this.chatRecentModels = [id, ...this.chatRecentModels.filter((x) => x !== id)].slice(0, 12);
    this.saveSettings();
  },

  toggleChatModelFavorite(id) {
    if (!id) return;
    const on = this.chatModelFavorites.includes(id);
    this.chatModelFavorites = on
      ? this.chatModelFavorites.filter((x) => x !== id)
      : [...this.chatModelFavorites, id];
    this.saveSettings();
  },

  setChatModelSortOrder(value) {
    this.chatModelSort = value;
    this.saveSettings();
  },

  setChatModelFilter(value) {
    this.chatModelFilter = value;
    this.saveSettings();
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
    bits.push(this.modelPriceLabel(m));
    return bits.join(" \u00b7 ");
  },

  modelMatches(m) {
    if (!m) return false;
    const query = (this.modelQuery || "").trim().toLowerCase();
    if (query) {
      const hay = `${m.name || ""} ${m.id || ""} ${this._modelRefs(m) ? "refs reference" : ""}`.toLowerCase();
      if (!hay.includes(query)) return false;
    }
    switch (this.modelFilter) {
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

  // The primary select must never render blank, so the model in use is pinned
  // back in when search or filter would hide everything.
  get modelOptions() {
    const all = this.models || [];
    let shown = all.filter((m) => this.modelMatches(m));
    if (!shown.length) {
      const current = all.find((m) => m.id === this.model);
      if (current) shown = [current];
    }
    return shown.slice().sort((a, b) => this._modelCompare(a, b));
  },

  get modelVisibleCount() { return (this.modelOptions || []).length; },

  // A filter that hides the model in use is legitimate (the user asked to see
  // only refs models) but the closed dropdown would then look empty. Say so.
  get currentModelHidden() {
    const m = this.currentModel;
    if (!m) return false;
    if (this.modelMatches(m)) return false;
    return (this.modelOptions || []).some((x) => x.id !== m.id) || !(this.models || []).length;
  },

  noteModel(id) {
    if (!id) return;
    this.modelRecent = [id, ...this.modelRecent.filter((x) => x !== id)].slice(0, 12);
    this.saveSettings();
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

  get selectedChatModelLabel() {
    const found = (this.chatModelInfo || []).find((m) => m.id === this.chatModel);
    return found ? this.chatModelLabel(found) : this.chatModel;
  },

  async sendChat() {
    const text = this.chatInput.trim();
    if (!text || this.busy) return;
    this.chatMessages.push({ role: "user", content: text });
    this.chatInput = "";
    this.busy = true;
    this.chatPending = true;
    this.busyLabel = "AI is looking at your image";
    this.noteChatModel(this.chatModel);

    let timer = null;
    // A batch render can legitimately take minutes, so show the time climbing.
    // A still spinner with no counter is indistinguishable from a hang.
    this.chatElapsedSec = 0;
    const ticker = setInterval(() => { this.chatElapsedSec += 1; }, 1000);
    const timeout = new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error(`No answer after ${Math.round(this.chatTimeoutMs / 1000)}s.`)), this.chatTimeoutMs);
    });

    try {
      const payload = {
        messages: this.chatMessages.map((m) => ({ role: m.role, content: m.content })),
        images: this.chatAttach && this.image ? [this.image] : [],
        model: this.chatModel,
        system: "You are a hands-on image editing assistant inside a design studio. Answer in at most two short sentences, concretely.",
      };
      const data = await Promise.race([this._call("chat", payload), timeout]);
      this.chatMessages.push({
        role: "assistant",
        content: data.text || "(no answer)",
        action: data.action || null,
        image: (data.images && data.images.length ? data.images[0].url : (data.url || data.image)) || null,
        images: (data.images || []).map((x) => x.url || x.image).filter(Boolean),
        imageMeta: data.image_meta || null,
      });
      // Keep the batch panel truthful: show what THIS reply produced, even when
      // it produced one image, instead of leaving the previous run's variants
      // on screen under a new answer.
      if (Array.isArray(data.images) && data.images.length) {
        this.lastBatch = data.images.map((x) => ({ id: x.asset && x.asset.id, url: x.url, model: (x.asset || {}).model }));
        if (this.lastBatch.length > 1) this.openCompareForBatch(this.lastBatch, this.prompt);
      }
      const first = data.images && data.images.length ? data.images[0].url : (data.url || data.image);
      if (first) {
        this.setImage(first, data.asset || null);
        this.adjustBase = first;
        this.resetAdjust();
        await this.loadLibrary(1);
      }
    } catch (err) {
      this.chatMessages.push({ role: "assistant", content: `Error: ${err.message}` });
      this._notify("error", err.message);
    } finally {
      if (timer) clearTimeout(timer);
      clearInterval(ticker);
      this.chatPending = false;
      this.busy = false;
      this.busyLabel = "";
    }
  },

  clearChat() { this.chatMessages = []; },

  chatActionLabel(msg) {
    const a = msg && msg.action;
    if (!a) return "";
    if (a.op === "adjust") {
      const parts = [];
      for (const k of ["brightness", "contrast", "saturation", "sharpness", "blur", "warmth"]) {
        if (a[k] !== undefined) parts.push(`${k} ${a[k]}`);
      }
      return parts.join(", ") || "adjust";
    }
    if (a.op === "upscale") return `upscale ${a.factor}x`;
    if (a.op === "generate") return `${a.op}: ${(a.prompt || "").slice(0, 40)}`;
    return a.op;
  },

  async applyChatAction(msg) {
    const action = msg && msg.action;
    if (!action || this.busy) return;
    try {
      if (action.op === "adjust") {
        for (const k of ["brightness", "contrast", "saturation", "sharpness", "blur", "warmth"]) {
          if (action[k] !== undefined) this[k] = action[k];
        }
        await this.applyAdjust();
      } else if (action.op === "remove_bg") {
        this.bgEngine = "auto";
        await this.removeBackground();
      } else if (action.op === "upscale") {
        this.upscaleFactor = action.factor === 4 ? 4 : 2;
        await this.upscale();
      } else if (action.op === "generate") {
        this.prompt = action.prompt || this.prompt;
        this.tab = "image";
        await this.generate();
      } else {
        this._notify("error", `Unknown action: ${action.op}`);
        return;
      }
      msg.action = null;
      this._notify("success", `Applied: ${action.op}`);
    } catch (err) {
      this._notify("error", err.message);
    }
  },

  openChatImage(msg, src) {
    const target = src || (msg && (msg.image || (msg.images && msg.images[0])));
    if (!target) return;
    this.setImage(target, null);
    this.adjustBase = target;
    this.resetAdjust();
    this.tab = "image";
    this._notify("info", "Loaded the chat image onto the canvas");
  },
});
