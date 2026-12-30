/**
 * Exact 1:1 TypeScript port of shared/Design/IconBody.swift.
 * What an icon is made of: one thin piece of satin metal with dark glass in its frames,
 * under the upper-left lamp L = (-0.62, -0.52, 0.59) of docs/plan/depth.md.
 * Worked out once per (form, pixels, scale, color, lie) at 4x supersampling and kept in
 * an 800-entry LRU cache so a long list of 3D icons costs no more than a list of letters.
 */

import { drawIcon, IconPen, roundAway, VectorPath, type IconName } from "./iconPaths";

export type IconLie = "resting" | "pressed" | "inset" | "flat";

export type IconForm = { kind: "icon"; icon: IconName } | { kind: "disc" };

export interface IconPiece {
  form: IconForm;
  /** Pixels of the square it stands in (size * scale). */
  pixels: number;
  /** Integer pixels per CSS point. */
  scale: number;
  /** 24-bit sRGB integer 0xRRGGBB. */
  color: number;
  lie: IconLie;
}

export interface RenderedIcon {
  readonly key: string;
  /** Total bitmap width & height in physical pixels (pixels + 2 * room). */
  readonly side: number;
  /** Inner icon width & height in physical pixels. */
  readonly pixels: number;
  /** Shadow margin in physical pixels. */
  readonly room: number;
  /** Integer display scale used for rasterization. */
  readonly scale: number;
  /** Total CSS width & height in points (side / scale). */
  readonly cssSide: number;
  /** CSS shadow margin in points (room / scale). */
  readonly cssMargin: number;
  /** Straight-alpha sRGB RGBA8 buffer (length = side * side * 4). */
  readonly rgba: Uint8ClampedArray;
  /** Cached HTMLCanvasElement in browser environments. */
  canvas?: HTMLCanvasElement;
  /** Cached PNG data URL in browser environments. */
  dataUrl?: string;
}

/** The free edge around an icon for its shadow, in points. */
export const ICON_MARGIN = 2;

const CACHE_CAP = 800;
const iconCache = new Map<string, RenderedIcon>();

/** About as heavy as the letters beside it: 1.5 points at 16, 2 at 24. */
export function iconLineWidth(size: number, scale: number): number {
  return Math.max(1, roundAway((0.6 + size * 0.055) * scale));
}

export function parseColorHex(input: string | number): number {
  if (typeof input === "number") return input & 0xffffff;
  const clean = input.trim();
  if (clean.startsWith("#")) {
    const hex = clean.slice(1);
    const full =
      hex.length === 3
        ? hex[0] + hex[0] + hex[1] + hex[1] + hex[2] + hex[2]
        : hex.slice(0, 6);
    const parsed = Number.parseInt(full, 16);
    return Number.isNaN(parsed) ? 0xaba9b0 : parsed & 0xffffff;
  }
  const rgbMatch = clean.match(/rgba?\(\s*([\d.]+)\s*[,\s]\s*([\d.]+)\s*[,\s]\s*([\d.]+)/i);
  if (rgbMatch) {
    const r = Math.max(0, Math.min(255, Math.round(Number(rgbMatch[1]))));
    const g = Math.max(0, Math.min(255, Math.round(Number(rgbMatch[2]))));
    const b = Math.max(0, Math.min(255, Math.round(Number(rgbMatch[3]))));
    return (r << 16) | (g << 8) | b;
  }
  return 0xaba9b0;
}

function pieceKey(piece: IconPiece): string {
  const formId = piece.form.kind === "disc" ? "disc" : `icon:${piece.form.icon}`;
  return `${formId}|${piece.pixels}|${piece.scale}|${piece.color.toString(16)}|${piece.lie}`;
}

/**
 * Renders or retrieves from the 800-entry LRU cache a 3D satin-metal + dark-glass icon.
 */
export function renderIcon(
  iconOrForm: IconName | IconForm,
  size: number,
  scale: number,
  color: number | string,
  lie: IconLie = "resting"
): RenderedIcon {
  const form: IconForm =
    typeof iconOrForm === "string" ? { kind: "icon", icon: iconOrForm } : iconOrForm;
  const whole = Math.max(1, Math.ceil(scale));
  const pixels = Math.max(1, roundAway(size * whole));
  const colorInt = parseColorHex(color);

  const piece: IconPiece = {
    form,
    pixels,
    scale: whole,
    color: colorInt,
    lie,
  };
  const key = pieceKey(piece);

  const found = iconCache.get(key);
  if (found) {
    // Refresh LRU order.
    iconCache.delete(key);
    iconCache.set(key, found);
    ensureBrowserSurface(found);
    return found;
  }

  const made = makePiece(piece, key);
  ensureBrowserSurface(made);

  if (iconCache.size >= CACHE_CAP) {
    const oldest = iconCache.keys().next().value;
    if (oldest !== undefined) iconCache.delete(oldest);
  }
  iconCache.set(key, made);
  return made;
}

export function clearIconCache(): void {
  iconCache.clear();
}

export function getIconCacheSize(): number {
  return iconCache.size;
}

function ensureBrowserSurface(item: RenderedIcon): void {
  if (item.dataUrl || typeof document === "undefined") return;
  const canvas = document.createElement("canvas");
  canvas.width = item.side;
  canvas.height = item.side;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const imgData = ctx.createImageData(item.side, item.side);
  imgData.data.set(item.rgba);
  ctx.putImageData(imgData, 0, 0);
  item.canvas = canvas;
  item.dataUrl = canvas.toDataURL("image/png");
}

// -----------------------------------------------------------------------------
// Scratch buffer & Canvas mask rasterization
// -----------------------------------------------------------------------------

let scratchCanvas: HTMLCanvasElement | OffscreenCanvas | null = null;
let scratchCtx:
  | CanvasRenderingContext2D
  | OffscreenCanvasRenderingContext2D
  | null = null;

function getScratch2D(
  n: number
): CanvasRenderingContext2D | OffscreenCanvasRenderingContext2D | null {
  if (!scratchCtx) {
    if (typeof OffscreenCanvas !== "undefined") {
      scratchCanvas = new OffscreenCanvas(Math.max(256, n), Math.max(256, n));
      scratchCtx = scratchCanvas.getContext("2d", { willReadFrequently: true });
    } else if (typeof document !== "undefined") {
      scratchCanvas = document.createElement("canvas");
      scratchCanvas.width = Math.max(256, n);
      scratchCanvas.height = Math.max(256, n);
      scratchCtx = scratchCanvas.getContext("2d", { willReadFrequently: true });
    }
  }
  if (!scratchCanvas || !scratchCtx) return null;
  if (scratchCanvas.width < n || scratchCanvas.height < n) {
    const grown = Math.max(n, scratchCanvas.width * 2);
    scratchCanvas.width = grown;
    scratchCanvas.height = grown;
  }
  return scratchCtx;
}

function rasterizeMaskBrowser(
  ctx: CanvasRenderingContext2D | OffscreenCanvasRenderingContext2D,
  n: number,
  fine: number,
  room: number,
  draw: (c: CanvasRenderingContext2D | OffscreenCanvasRenderingContext2D) => void
): Float32Array {
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, n, n);
  ctx.save();
  ctx.scale(fine, fine);
  ctx.translate(room, room);
  ctx.fillStyle = "#ffffff";
  ctx.strokeStyle = "#ffffff";
  draw(ctx);
  ctx.restore();

  const raw = ctx.getImageData(0, 0, n, n).data;
  const out = new Float32Array(n * n);
  const inv255 = 1 / 255;
  for (let i = 0, len = n * n; i < len; i++) {
    out[i] = raw[i * 4 + 3] * inv255;
  }
  return out;
}

/**
 * Pure-TypeScript supersampled fallback mask rasterizer for headless Node verification
 * (used only when neither OffscreenCanvas nor HTMLCanvasElement is available).
 */
function rasterizeMaskHeadless(
  n: number,
  fine: number,
  room: number,
  strokes: VectorPath | null,
  lineWidth: number,
  fills: VectorPath | null
): Float32Array {
  const out = new Float32Array(n * n);

  const transformPoint = (x: number, y: number) => ({
    x: (x + room) * fine,
    y: (y + room) * fine,
  });

  if (strokes && !strokes.isEmpty) {
    const subpaths = strokes.flatten(fine);
    const halfW = (lineWidth * fine) / 2;
    for (let s = 0; s < subpaths.length; s++) {
      const sub = subpaths[s];
      const pts = sub.points.map((p) => transformPoint(p.x, p.y));
      if (pts.length === 0) continue;
      if (pts.length === 1) {
        const p = pts[0];
        const minX = Math.max(0, Math.floor(p.x - halfW - 1));
        const maxX = Math.min(n - 1, Math.ceil(p.x + halfW + 1));
        const minY = Math.max(0, Math.floor(p.y - halfW - 1));
        const maxY = Math.min(n - 1, Math.ceil(p.y + halfW + 1));
        for (let py = minY; py <= maxY; py++) {
          const cy = py + 0.5;
          for (let px = minX; px <= maxX; px++) {
            const d = Math.hypot(px + 0.5 - p.x, cy - p.y);
            const cov = Math.max(0, Math.min(1, halfW + 0.5 - d));
            const idx = py * n + px;
            if (cov > out[idx]) out[idx] = cov;
          }
        }
        continue;
      }
      const segCount = sub.closed ? pts.length : pts.length - 1;
      for (let k = 0; k < segCount; k++) {
        const a = pts[k];
        const b = pts[(k + 1) % pts.length];
        const minX = Math.max(0, Math.floor(Math.min(a.x, b.x) - halfW - 1));
        const maxX = Math.min(n - 1, Math.ceil(Math.max(a.x, b.x) + halfW + 1));
        const minY = Math.max(0, Math.floor(Math.min(a.y, b.y) - halfW - 1));
        const maxY = Math.min(n - 1, Math.ceil(Math.max(a.y, b.y) + halfW + 1));
        const abx = b.x - a.x;
        const aby = b.y - a.y;
        const abLenSq = abx * abx + aby * aby;

        for (let py = minY; py <= maxY; py++) {
          const cy = py + 0.5;
          const ay = cy - a.y;
          const rowOff = py * n;
          for (let px = minX; px <= maxX; px++) {
            const cx = px + 0.5;
            const ax = cx - a.x;
            const t =
              abLenSq > 1e-9
                ? Math.max(0, Math.min(1, (ax * abx + ay * aby) / abLenSq))
                : 0;
            const dx = ax - t * abx;
            const dy = ay - t * aby;
            const d = Math.sqrt(dx * dx + dy * dy);
            const cov = Math.max(0, Math.min(1, halfW + 0.5 - d));
            if (cov > out[rowOff + px]) out[rowOff + px] = cov;
          }
        }
      }
    }
  }

  if (fills && !fills.isEmpty) {
    const subpaths = fills.flatten(fine);
    const edges: Array<{ x0: number; y0: number; x1: number; y1: number }> = [];
    let minY = n;
    let maxY = 0;

    for (let s = 0; s < subpaths.length; s++) {
      const pts = subpaths[s].points.map((p) => transformPoint(p.x, p.y));
      if (pts.length < 3) continue;
      for (let k = 0; k < pts.length; k++) {
        const a = pts[k];
        const b = pts[(k + 1) % pts.length];
        if (Math.abs(a.y - b.y) < 1e-9) continue;
        edges.push({ x0: a.x, y0: a.y, x1: b.x, y1: b.y });
        if (a.y < minY) minY = a.y;
        if (b.y < minY) minY = b.y;
        if (a.y > maxY) maxY = a.y;
        if (b.y > maxY) maxY = b.y;
      }
    }

    const yStart = Math.max(0, Math.floor(minY));
    const yEnd = Math.min(n - 1, Math.ceil(maxY));
    const crossings: Array<{ x: number; dir: number }> = [];

    for (let py = yStart; py <= yEnd; py++) {
      const sy = py + 0.5;
      crossings.length = 0;
      for (let e = 0; e < edges.length; e++) {
        const edge = edges[e];
        if ((edge.y0 <= sy && edge.y1 > sy) || (edge.y1 <= sy && edge.y0 > sy)) {
          const dir = edge.y1 > edge.y0 ? 1 : -1;
          const t = (sy - edge.y0) / (edge.y1 - edge.y0);
          crossings.push({ x: edge.x0 + t * (edge.x1 - edge.x0), dir });
        }
      }
      if (crossings.length < 2) continue;
      crossings.sort((a, b) => a.x - b.x);

      let winding = 0;
      let spanStart = 0;
      for (let c = 0; c < crossings.length; c++) {
        const prev = winding;
        winding += crossings[c].dir;
        if (prev === 0 && winding !== 0) {
          spanStart = crossings[c].x;
        } else if (prev !== 0 && winding === 0) {
          const spanEnd = crossings[c].x;
          const x0 = Math.max(0, Math.floor(spanStart));
          const x1 = Math.min(n - 1, Math.ceil(spanEnd));
          const rowOff = py * n;
          for (let px = x0; px <= x1; px++) {
            const left = Math.max(px, spanStart);
            const right = Math.min(px + 1, spanEnd);
            const cov = Math.max(0, Math.min(1, right - left));
            if (cov > out[rowOff + px]) out[rowOff + px] = cov;
          }
        }
      }
    }
  }

  return out;
}

// -----------------------------------------------------------------------------
// Exact height-field bevel & lighting math from IconBody.swift
// -----------------------------------------------------------------------------

function makePiece(piece: IconPiece, key: string): RenderedIcon {
  const scale = piece.scale;
  const size = piece.pixels / scale;
  const baseLine = iconLineWidth(size, scale);
  // The arrow is alone on a filled body and carries a little more.
  const line =
    piece.form.kind === "icon" && piece.form.icon === "send"
      ? roundAway(baseLine * 1.3)
      : baseLine;

  const pen = new IconPen(piece.pixels, line);
  if (piece.form.kind === "icon") {
    drawIcon(piece.form.icon, pen);
  }

  const room = Math.ceil(ICON_MARGIN * scale);
  const side = piece.pixels + 2 * room;
  const fine = side > 200 ? 2 : 4;
  const n = side * fine;

  const solidsAndDisc = new VectorPath();
  solidsAndDisc.append(pen.solids);
  if (piece.form.kind === "disc") {
    const r = piece.pixels / 2;
    solidsAndDisc.addEllipse(r, r, r, r);
  }

  const ctx2d = getScratch2D(n);
  let body: Float32Array;
  if (ctx2d) {
    body = rasterizeMaskBrowser(ctx2d, n, fine, room, (ctx) => {
      if (!pen.strokes.isEmpty) {
        ctx.lineWidth = line;
        ctx.lineCap = "round";
        ctx.lineJoin = "round";
        ctx.beginPath();
        pen.strokes.replay(ctx);
        ctx.stroke();
      }
      if (!solidsAndDisc.isEmpty) {
        ctx.beginPath();
        solidsAndDisc.replay(ctx);
        ctx.fill();
      }
    });
  } else {
    body = rasterizeMaskHeadless(n, fine, room, pen.strokes, line, solidsAndDisc);
  }

  if (piece.lie === "flat") {
    const rgba = renderFlat(body, side, fine, piece.color);
    return {
      key,
      side,
      pixels: piece.pixels,
      room,
      scale,
      cssSide: side / scale,
      cssMargin: room / scale,
      rgba,
    };
  }

  let glass: Float32Array;
  if (pen.panes.isEmpty) {
    glass = new Float32Array(n * n);
  } else if (ctx2d) {
    glass = rasterizeMaskBrowser(ctx2d, n, fine, room, (ctx) => {
      ctx.beginPath();
      pen.panes.replay(ctx);
      ctx.fill();
    });
  } else {
    glass = rasterizeMaskHeadless(n, fine, room, null, 0, pen.panes);
  }

  const rgba = renderLit(body, glass, side, fine, scale, line, piece);
  return {
    key,
    side,
    pixels: piece.pixels,
    room,
    scale,
    cssSide: side / scale,
    cssMargin: room / scale,
    rgba,
  };
}

/** A box blur twice over, in both directions: the slope of the edge. */
export function softBlur(values: Float32Array, n: number, radius: number): Float32Array {
  if (radius <= 0) return new Float32Array(values);
  let from = new Float32Array(values);
  let to = new Float32Array(n * n);
  const invWidth = 1 / (2 * radius + 1);
  const minR = Math.min(radius, n);

  for (let pass = 0; pass < 2; pass++) {
    // Horizontal pass (step = 1, row = n)
    for (let rowIdx = 0; rowIdx < n; rowIdx++) {
      const start = rowIdx * n;
      let sum = 0;
      for (let i = 0; i < minR; i++) {
        sum += from[start + i];
      }
      for (let i = 0; i < n; i++) {
        if (i + radius < n) sum += from[start + i + radius];
        if (i - radius - 1 >= 0) sum -= from[start + i - radius - 1];
        to[start + i] = sum * invWidth;
      }
    }
    let tmp = from;
    from = to;
    to = tmp;

    // Vertical pass (step = n, row = 1)
    for (let colIdx = 0; colIdx < n; colIdx++) {
      let sum = 0;
      for (let i = 0; i < minR; i++) {
        sum += from[colIdx + i * n];
      }
      for (let i = 0; i < n; i++) {
        if (i + radius < n) sum += from[colIdx + (i + radius) * n];
        if (i - radius - 1 >= 0) sum -= from[colIdx + (i - radius - 1) * n];
        to[colIdx + i * n] = sum * invWidth;
      }
    }
    tmp = from;
    from = to;
    to = tmp;
  }

  return from;
}

function srgbToLinear(v: number): number {
  return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
}

function linearToSrgb(v: number): number {
  return v <= 0.0031308 ? v * 12.92 : 1.055 * Math.pow(v, 1 / 2.4) - 0.055;
}

function wide(pixels: number, fine: number): number {
  return Math.max(1, roundAway((pixels * fine) / 2));
}

interface Look {
  sheen: number;
  turn: number;
  shine: number;
  shadow: number;
  lip: number;
}

function makeLook(lie: IconLie): Look {
  switch (lie) {
    case "resting":
      return { sheen: 0.42, turn: 1, shine: 0.85, shadow: 0.45, lip: 0 };
    case "pressed":
      return { sheen: 0.16, turn: 1, shine: 0.3, shadow: 0, lip: 0 };
    case "inset":
      return { sheen: 0, turn: -1, shine: 0.1, shadow: 0, lip: 0.34 };
    case "flat":
      return { sheen: 0, turn: 0, shine: 0, shadow: 0, lip: 0 };
  }
}

/** How much a surface leans towards the lamp: 1 at an edge that faces it, -1 at one that turns away. */
class Slope {
  readonly height: Float32Array;
  readonly n: number;
  readonly reach: number;

  constructor(height: Float32Array, n: number, radius: number) {
    this.height = height;
    this.n = n;
    this.reach = (2 * radius + 1) * 0.5;
  }

  at(x: number, y: number): number {
    const n = this.n;
    if (x <= 0 || y <= 0 || x >= n - 1 || y >= n - 1) return 0;
    const i = y * n + x;
    const h = this.height;
    const across = h[i + 1] - h[i - 1];
    const down = h[i + n] - h[i - n];
    const val = (across * 0.62 + down * 0.78) * this.reach;
    return val > 1 ? 1 : val < -1 ? -1 : val;
  }
}

function renderLit(
  body: Float32Array,
  glass: Float32Array,
  side: number,
  fine: number,
  scale: number,
  line: number,
  piece: IconPiece
): Uint8ClampedArray {
  const n = side * fine;

  const roundR = wide(0.42 * line, fine);
  const edgeR = wide(Math.max(0.55, 0.13 * line), fine);
  const paneR = wide(0.75 * line, fine);

  const roundSlope = new Slope(softBlur(body, n, roundR), n, roundR);
  const edgeSlope = new Slope(softBlur(body, n, edgeR), n, edgeR);
  const look = makeLook(piece.lie);
  // A large face carries less of a gradient than a thin line.
  if (piece.form.kind === "disc") {
    look.sheen *= 0.45;
  }
  const paneSlope = new Slope(softBlur(glass, n, paneR), n, paneR);

  const fall = fine * scale;
  const dropX = roundAway(0.35 * fall);
  const dropY = roundAway(0.8 * fall);
  const lipX = roundAway(0.35 * fine);
  const lipY = roundAway(0.9 * fine);
  const shade =
    look.shadow > 0
      ? softBlur(body, n, Math.max(1, roundAway(0.45 * fall)))
      : null;

  const rSrgb = ((piece.color >>> 16) & 0xff) / 255;
  const gSrgb = ((piece.color >>> 8) & 0xff) / 255;
  const bSrgb = (piece.color & 0xff) / 255;
  const baseR = srgbToLinear(rSrgb);
  const baseG = srgbToLinear(gSrgb);
  const baseB = srgbToLinear(bSrgb);

  // Premultiplied RGBA accumulator across fine x fine subpixels (length = side * side * 4).
  const sum = new Float32Array(side * side * 4);
  const invN = 1 / n;

  for (let y = 0; y < n; y++) {
    const rowN = y * n;
    const outRow = Math.floor(y / fine) * side;
    const yAlong = 0.6 * y;
    const hasLipY = look.lip > 0 && y >= lipY;
    const hasDropY = shade !== null && y >= dropY;
    const lipRow = hasLipY ? (y - lipY) * n : 0;
    const dropRow = hasDropY ? (y - dropY) * n : 0;

    for (let x = 0; x < n; x++) {
      const i = rowN + x;
      const c = body[i];
      const g = glass[i];

      let pr = 0;
      let pg = 0;
      let pb = 0;
      let pa = 0;

      // 0 at the upper left corner, 1 at the lower right one.
      const along = (0.4 * x + yAlong) * invN;

      if (g > 0) {
        const pSlope = -paneSlope.at(x, y);
        const a = g * (0.17 - 0.15 * along + 0.1 * (pSlope > 0 ? pSlope : 0));
        if (a > 0) {
          pr = a;
          pg = a;
          pb = a;
          pa = a;
        }
      }

      if (hasLipY && x >= lipX) {
        // The far edge of the cut catches the light.
        const l = body[lipRow + x - lipX] * look.lip * (1 - pa);
        if (l > 0) {
          pr += l;
          pg += l;
          pb += l;
          pa += l;
        }
      }

      if (hasDropY && x >= dropX) {
        const s = shade![dropRow + x - dropX] * look.shadow;
        if (s > 0) {
          const keep = 1 - s;
          pr *= keep;
          pg *= keep;
          pb *= keep;
          pa = pa * keep + s;
        }
      }

      if (c > 0) {
        const sheenMul = 1 + look.sheen * (0.5 - along) * 2;
        let tr = baseR * sheenMul;
        let tg = baseG * sheenMul;
        let tb = baseB * sheenMul;

        const turn = roundSlope.at(x, y) * look.turn;
        const turnMul = turn > 0 ? 1 + 0.42 * turn : 1 + 0.72 * turn;
        tr *= turnMul;
        tg *= turnMul;
        tb *= turnMul;

        const bevel = edgeSlope.at(x, y) * look.turn;
        const b2 = bevel * bevel;
        if (bevel > 0) {
          const k = look.shine * b2;
          tr += (1 - tr) * k;
          tg += (1 - tg) * k;
          tb += (1 - tb) * k;
        } else if (bevel < 0) {
          const k = 1 - look.shine * 0.55 * b2;
          tr *= k;
          tg *= k;
          tb *= k;
        }

        const sr = linearToSrgb(tr < 0 ? 0 : tr > 1 ? 1 : tr);
        const sg = linearToSrgb(tg < 0 ? 0 : tg > 1 ? 1 : tg);
        const sb = linearToSrgb(tb < 0 ? 0 : tb > 1 ? 1 : tb);

        const keep = 1 - c;
        pr = pr * keep + sr * c;
        pg = pg * keep + sg * c;
        pb = pb * keep + sb * c;
        pa = pa * keep + c;
      }

      if (pa > 0) {
        const dst = (outRow + Math.floor(x / fine)) * 4;
        sum[dst] += pr;
        sum[dst + 1] += pg;
        sum[dst + 2] += pb;
        sum[dst + 3] += pa;
      }
    }
  }

  return unpremultiplyToImageData(sum, side, fine * fine);
}

function renderFlat(
  body: Float32Array,
  side: number,
  fine: number,
  colorInt: number
): Uint8ClampedArray {
  const n = side * fine;
  const r = ((colorInt >>> 16) & 0xff) / 255;
  const g = ((colorInt >>> 8) & 0xff) / 255;
  const b = (colorInt & 0xff) / 255;
  const sum = new Float32Array(side * side * 4);

  for (let y = 0; y < n; y++) {
    const rowN = y * n;
    const outRow = Math.floor(y / fine) * side;
    for (let x = 0; x < n; x++) {
      const c = body[rowN + x];
      if (c > 0) {
        const dst = (outRow + Math.floor(x / fine)) * 4;
        sum[dst] += r * c;
        sum[dst + 1] += g * c;
        sum[dst + 2] += b * c;
        sum[dst + 3] += c;
      }
    }
  }

  return unpremultiplyToImageData(sum, side, fine * fine);
}

/**
 * Downsamples premultiplied subpixel sums by `parts = fine * fine` and converts
 * from CoreGraphics premultiplied RGBA to straight-alpha RGBA for HTML5 Canvas ImageData.
 */
function unpremultiplyToImageData(
  sum: Float32Array,
  side: number,
  parts: number
): Uint8ClampedArray {
  const total = side * side;
  const bytes = new Uint8ClampedArray(total * 4);
  const invParts = 1 / parts;

  for (let i = 0; i < total; i++) {
    const o = i * 4;
    const aRaw = sum[o + 3] * invParts;
    const a = aRaw <= 0 ? 0 : aRaw >= 1 ? 1 : aRaw;
    if (a <= 1e-5) continue;

    const pr = Math.min(a, Math.max(0, sum[o] * invParts));
    const pg = Math.min(a, Math.max(0, sum[o + 1] * invParts));
    const pb = Math.min(a, Math.max(0, sum[o + 2] * invParts));

    bytes[o] = Math.round((pr / a) * 255);
    bytes[o + 1] = Math.round((pg / a) * 255);
    bytes[o + 2] = Math.round((pb / a) * 255);
    bytes[o + 3] = Math.round(a * 255);
  }

  return bytes;
}
