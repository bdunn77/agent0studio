// Pixel-for-pixel mirror of helpers/image_engine.py :: adjust().
//
// The canvas used to preview adjustments with a CSS `filter:` chain, which is
// NOT the backend pipeline: the order differed too (CSS put blur last, PIL runs
// it first), CSS contrast pivots at 127.5 while PIL pivots at the image's mean
// luminance, CSS saturate uses the Rec.709 matrix while PIL blends against the
// integer Rec.601 `L` conversion, sharpness and warmth were never previewed at
// all. So the committed picture did not look like the sliders said.
//
// The preview therefore runs this exact mirror instead:
//   blur (caller, source-pixel radius) -> brightness -> contrast -> saturation
//   -> sharpness -> warmth, each stage quantised like PIL's Image.blend.
//
// Verified against PIL (helpers/image_engine.adjust) on random images:
// brightness/contrast/saturation/sharpness/warmth stages match exactly.

export function pilL(r, g, b) {
  // PIL Image.convert("L") integer luminance: (19595r + 38470g + 7471b + 32768) >> 16
  return (Math.imul(r, 19595) + Math.imul(g, 38470) + Math.imul(b, 7471) + 32768) >> 16;
}

export function applyAdjustPixels(px, width, height, values) {
  const n = width * height;
  const b = Number(values.brightness);
  const c = Number(values.contrast);
  const s = Number(values.saturation);
  const sh = Number(values.sharpness);
  const warm = Number(values.warmth) || 0;

  // brightness: blend(black, image, b) = image * b, truncated to int (PIL)
  if (Number.isFinite(b) && Math.abs(b - 1) > 1e-9) {
    const f = Math.max(0.05, b);
    for (let i = 0; i < px.length; i += 4) {
      px[i] = Math.max(0, Math.min(255, Math.floor(px[i] * f)));
      px[i + 1] = Math.max(0, Math.min(255, Math.floor(px[i + 1] * f)));
      px[i + 2] = Math.max(0, Math.min(255, Math.floor(px[i + 2] * f)));
    }
  }

  // contrast: mean of convert("L") rounded to int, then blend(mean, image, c)
  if (Number.isFinite(c) && Math.abs(c - 1) > 1e-9) {
    const f = Math.max(0.05, c);
    let sum = 0;
    for (let i = 0; i < px.length; i += 4) sum += pilL(px[i], px[i + 1], px[i + 2]);
    const mean = Math.floor(sum / Math.max(1, n) + 0.5);
    for (let i = 0; i < px.length; i += 4) {
      px[i] = Math.max(0, Math.min(255, Math.floor(mean + (px[i] - mean) * f)));
      px[i + 1] = Math.max(0, Math.min(255, Math.floor(mean + (px[i + 1] - mean) * f)));
      px[i + 2] = Math.max(0, Math.min(255, Math.floor(mean + (px[i + 2] - mean) * f)));
    }
  }

  // saturation: convert("L").convert("RGB") gives gray = L on all channels,
  // then blend(gray, image, s).
  if (Number.isFinite(s) && Math.abs(s - 1) > 1e-9) {
    const f = Math.max(0, s);
    for (let i = 0; i < px.length; i += 4) {
      const g = pilL(px[i], px[i + 1], px[i + 2]);
      px[i] = Math.max(0, Math.min(255, Math.floor(g + (px[i] - g) * f)));
      px[i + 1] = Math.max(0, Math.min(255, Math.floor(g + (px[i + 1] - g) * f)));
      px[i + 2] = Math.max(0, Math.min(255, Math.floor(g + (px[i + 2] - g) * f)));
    }
  }

  // sharpness: degenerate = image.filter(SMOOTH) where SMOOTH is the 3x3
  // kernel (1,1,1; 1,5,1; 1,1,1) / 13 rounded, and PIL's builtin 3x3 filters
  // leave the 1-pixel border UNTOUCHED. Then blend(smooth, image, sh).
  if (Number.isFinite(sh) && Math.abs(sh - 1) > 1e-9) {
    const f = sh;
    const src = new Uint8Array(px.length);
    for (let i = 0; i < px.length; i++) src[i] = px[i];
    const smooth = new Uint8Array(px.length);
    for (let i = 0; i < px.length; i++) smooth[i] = src[i];
    for (let y = 1; y < height - 1; y++) {
      for (let x = 1; x < width - 1; x++) {
        const i = (y * width + x) * 4;
        for (let ch = 0; ch < 3; ch++) {
          const a = (y - 1) * width * 4 + (x - 1) * 4 + ch;
          const row = width * 4;
          const acc = src[a] + src[a + 4] + src[a + 8]
            + src[a + row] + 5 * src[a + row + 4] + src[a + row + 8]
            + src[a + row * 2] + src[a + row * 2 + 4] + src[a + row * 2 + 8];
          smooth[i + ch] = Math.floor((acc + 6) / 13);
        }
      }
    }
    for (let i = 0; i < px.length; i += 4) {
      px[i] = Math.max(0, Math.min(255, Math.floor(smooth[i] + (src[i] - smooth[i]) * f)));
      px[i + 1] = Math.max(0, Math.min(255, Math.floor(smooth[i + 1] + (src[i + 1] - smooth[i + 1]) * f)));
      px[i + 2] = Math.max(0, Math.min(255, Math.floor(smooth[i + 2] + (src[i + 2] - smooth[i + 2]) * f)));
    }
  }

  // warmth: R + shift, B - shift, shift = int(warmth * 30) (trunc toward 0)
  if (Math.abs(warm) > 1e-9) {
    const shift = Math.trunc(warm * 30);
    if (shift) {
      for (let i = 0; i < px.length; i += 4) {
        px[i] = Math.max(0, Math.min(255, px[i] + shift));
        px[i + 2] = Math.max(0, Math.min(255, px[i + 2] - shift));
      }
    }
  }
  return px;
}
