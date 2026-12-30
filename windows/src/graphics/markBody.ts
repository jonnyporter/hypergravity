/**
 * Exact 1:1 TypeScript/Canvas port of shared/Design/MarkBody.swift & shared/Design/Marks.swift.
 * Draws 3D lit spherical marks with contact shadows and specular highlights, lensed working
 * black-hole photon ring + perspective orbit + Doppler-shifted plasma ember + cooling comet tail,
 * bevel-lit ready ring, 3D crossed shadow failed mark, and broken-arc unfinished mark.
 */

import { fromHex, mixRgb, toHex, type RGB } from "../theme/colorStore";

export type MarkKind =
  | "working"
  | "waiting"
  | "ready"
  | "arrived"
  | "done"
  | "unfinished"
  | "failed";

export interface MarkSpinnerOptions {
  diameter: number;
  width: number;
  color?: string;
}

export interface MarkPalette {
  theme?: string;
  background: string;
  ink: string;
  muted: string;
  dim: string;
  accent: string;
  dot: string;
  bad: string;
}

export const DEFAULT_MARK_PALETTE: MarkPalette = {
  theme: "night",
  background: "#0a0a0e",
  ink: "#eceae3",
  muted: "#aba9b0",
  dim: "#87858f",
  accent: "#9297ff",
  dot: "#ff5a3c",
  bad: "#ff7a60",
};

const TAU = Math.PI * 2;

export function spokenMarkKind(kind: MarkKind): string {
  switch (kind) {
    case "working":
      return "Working";
    case "waiting":
      return "Needs you";
    case "ready":
      return "Ready";
    case "arrived":
    case "done":
      return "Done";
    case "unfinished":
      return "Stopped";
    case "failed":
      return "Failed";
  }
}

/**
 * Relativistic perspective orbit kinematics for the 3-second working mark companion.
 * Exact 1:1 port of `MarkOrbit` in `shared/Design/MarkBody.swift`.
 */
export class MarkOrbit {
  static readonly depthRatio = 5.0 / 26.0;

  /** The hot core grows much more slowly than the orbit. */
  static diameter(size: number): number {
    if (size < 18) return 0.25 * size + 0.5;
    if (size < 24) return 5 + (size - 18) / 6;
    if (size < 40) return 6 + (size - 24) / 16;
    return Math.min(8, 7 + (size - 40) / 20);
  }

  readonly x: number;
  readonly y: number;
  readonly scale: number;
  readonly brightness: number;
  readonly shift: number;

  get opacity(): number {
    return Math.min(0.055, 0.044 * this.brightness);
  }

  get isNear(): boolean {
    return this.y >= 0;
  }

  constructor(seconds: number) {
    const wrapped = ((seconds % 3) + 3) % 3;
    const angle = wrapped * (TAU / 3);
    const depth = Math.cos(angle);
    const r = MarkOrbit.depthRatio;
    this.scale = 1 / (1 - r * depth);
    this.x = Math.sin(angle) * this.scale * Math.sqrt(1 - r * r);
    this.y = depth * this.scale;
    this.shift = 1 / (1 + 0.35 * Math.sin(angle));
    this.brightness = this.scale * Math.pow(this.shift, 1.5);
  }
}

function rgbInt(hex: number): RGB {
  return {
    r: ((hex >>> 16) & 0xff) / 255,
    g: ((hex >>> 8) & 0xff) / 255,
    b: (hex & 0xff) / 255,
  };
}

function rgbaStr(c: RGB, alpha: number): string {
  const r = Math.round(Math.min(1, Math.max(0, c.r)) * 255);
  const g = Math.round(Math.min(1, Math.max(0, c.g)) * 255);
  const b = Math.round(Math.min(1, Math.max(0, c.b)) * 255);
  const a = Math.min(1, Math.max(0, alpha));
  return `rgba(${r}, ${g}, ${b}, ${a})`;
}

const BLACK: RGB = { r: 0, g: 0, b: 0 };

function makeLightGradient(
  ctx: CanvasRenderingContext2D,
  size: number,
  color: RGB
): CanvasGradient {
  const grad = ctx.createLinearGradient(
    -0.38 * size,
    -0.32 * size,
    0.38 * size,
    0.32 * size
  );
  grad.addColorStop(0, toHex(color));
  grad.addColorStop(1, toHex(mixRgb(color, BLACK, 0.26)));
  return grad;
}

/**
 * 3D lit sphere under L = (-0.62, -0.52, 0.59) with contact shadow ellipse
 * (1.1r x 0.35r at 45% black), 5-stop radial falloff, and specular highlight when r >= 5.
 */
export function drawLitSphere(
  ctx: CanvasRenderingContext2D,
  r: number,
  color: RGB
): void {
  // Contact shadow: CGRect(x: -0.45 * r, y: 0.82 * r, width: 1.1 * r, height: 0.35 * r)
  const footCx = (-0.45 + 0.55) * r;
  const footCy = (0.82 + 0.175) * r;
  ctx.beginPath();
  ctx.ellipse(footCx, footCy, 0.55 * r, 0.175 * r, 0, 0, TAU);
  ctx.fillStyle = "rgba(0, 0, 0, 0.45)";
  ctx.fill();

  // 5-stop radial gradient centered at (-0.61r, -0.51r) out to 1.8r
  const levels = [0.99, 0.94, 0.83, 0.65, 0.58];
  const grad = ctx.createRadialGradient(
    -0.61 * r,
    -0.51 * r,
    0,
    -0.61 * r,
    -0.51 * r,
    1.8 * r
  );
  for (let i = 0; i < levels.length; i++) {
    grad.addColorStop(i / 4, toHex(mixRgb(color, BLACK, 1 - levels[i])));
  }
  ctx.beginPath();
  ctx.arc(0, 0, r, 0, TAU);
  ctx.fillStyle = grad;
  ctx.fill();

  // Specular highlight from 10pt diameter (r >= 5) up
  if (r >= 5) {
    const spec = ctx.createRadialGradient(
      -0.35 * r,
      -0.29 * r,
      0,
      -0.35 * r,
      -0.29 * r,
      0.44 * r
    );
    spec.addColorStop(0, "rgba(255, 255, 255, 0.22)");
    spec.addColorStop(1, "rgba(255, 255, 255, 0)");
    ctx.beginPath();
    ctx.arc(0, 0, r, 0, TAU);
    ctx.fillStyle = spec;
    ctx.fill();
  }
}

function drawPhotonRing(
  ctx: CanvasRenderingContext2D,
  r: number,
  size: number,
  scale: number,
  hasSpinner: boolean,
  palette: MarkPalette
): void {
  const width = Math.max(1 / scale, Math.min(1.25, size * (hasSpinner ? 0.055 : 0.085)));
  ctx.beginPath();
  ctx.arc(0, 0, r, 0, TAU);
  ctx.fillStyle = palette.background;
  ctx.fill();

  const grad = ctx.createLinearGradient(-r, -0.28 * r, r, 0.28 * r);
  grad.addColorStop(0, palette.ink);
  grad.addColorStop(0.5, palette.muted);
  grad.addColorStop(1, rgbaStr(fromHex(palette.dim), 0.5));

  ctx.beginPath();
  ctx.arc(0, 0, Math.max(0.1, r - width / 2), 0, TAU);
  ctx.strokeStyle = grad;
  ctx.lineWidth = width;
  ctx.stroke();
}

/**
 * Doppler-shifted hot orange companion body with 6-radius halo and hole-facing lamp glow.
 */
export function drawOrbitEmber(
  ctx: CanvasRenderingContext2D,
  r: number,
  point: MarkOrbit,
  dotColor: RGB
): void {
  const gas = (right: number, middle: number, left: number): RGB => {
    const delta = point.shift - 1;
    const amount = Math.min(1, Math.abs(delta) / (delta > 0 ? 0.54 : 0.26));
    return mixRgb(rgbInt(middle), rgbInt(delta > 0 ? left : right), amount);
  };

  const center = gas(0xf38120, 0xffac6f, 0xffdcc7);
  const core = gas(0xf9ad55, 0xffc587, 0xffe2c0);
  const edge = gas(0xd62c04, 0xe7422b, 0xfc6a48);
  const lit = gas(0xfdbf65, 0xffd599, 0xffefd0);
  const custom = toHex(dotColor).toLowerCase() !== "#ff5a3c";

  // 6-radius glow halo falling as (1 - d/6)^5
  const halo = ctx.createRadialGradient(0, 0, 0, 0, 0, 6 * r);
  for (let i = 0; i <= 6; i++) {
    const falloff = Math.pow(1 - i / 6, 5);
    halo.addColorStop(i / 6, rgbaStr(dotColor, 0.035 * point.brightness * falloff));
  }
  ctx.beginPath();
  ctx.arc(0, 0, 6 * r, 0, TAU);
  ctx.fillStyle = halo;
  ctx.fill();

  // Plasma body
  const bodyGrad = ctx.createRadialGradient(0, 0, 0, 0, 0, r);
  const darken = Math.max(0, 1 - point.scale);
  for (let step = 0; step <= 6; step++) {
    const dist = step / 6;
    const heat = Math.sqrt(Math.max(0, 1 - dist * dist));
    const plasma = mixRgb(mixRgb(edge, center, heat), core, heat * heat * heat);
    const chosen = custom ? mixRgb(dotColor, lit, heat * 0.6) : plasma;
    bodyGrad.addColorStop(step / 6, toHex(mixRgb(chosen, BLACK, darken)));
  }
  ctx.beginPath();
  ctx.arc(0, 0, r, 0, TAU);
  ctx.fillStyle = bodyGrad;
  ctx.fill();

  // Side turned toward the central hole is hottest
  const lampX = -0.64 * point.x * r;
  const lampY = -0.44 * point.y * r;
  const lampGrad = ctx.createRadialGradient(lampX, lampY, 0, lampX, lampY, r * 0.85);
  lampGrad.addColorStop(0, rgbaStr(lit, 0.77));
  lampGrad.addColorStop(1, rgbaStr(lit, 0));
  ctx.beginPath();
  ctx.arc(0, 0, r, 0, TAU);
  ctx.fillStyle = lampGrad;
  ctx.fill();
}

function drawOrbitTail(
  ctx: CanvasRenderingContext2D,
  seconds: number,
  radius: number,
  tilt: number,
  width: number,
  scale: number,
  dotColor: RGB
): void {
  const points: Array<{ x: number; y: number }> = [];
  for (let i = 0; i <= 12; i++) {
    const part = new MarkOrbit(seconds - i / 30);
    points.push({ x: radius * part.x, y: radius * tilt * part.y });
  }

  const energy = Math.min(1, new MarkOrbit(seconds).brightness);
  const left: Array<{ x: number; y: number }> = [];
  const right: Array<{ x: number; y: number }> = [];
  const stops: string[] = [];
  const coolOrange = rgbInt(0xb34f12);

  for (let i = 0; i <= 12; i++) {
    const p = points[i];
    const age = (i * Math.PI) / 45;
    const a = points[Math.max(0, i - 1)];
    const b = points[Math.min(12, i + 1)];
    const len = Math.max(0.001, Math.hypot(b.x - a.x, b.y - a.y));
    const span = width * 0.5 * Math.exp(-age / 0.3);
    const half = Math.max(1 / scale, span) / 2;
    const dx = ((a.y - b.y) * half) / len;
    const dy = ((b.x - a.x) * half) / len;
    left.push({ x: p.x - dx, y: p.y - dy });
    right.push({ x: p.x + dx, y: p.y + dy });

    const heat = mixRgb(dotColor, coolOrange, Math.min(1, age));
    const alpha = energy * Math.exp(-age / 0.26) * Math.min(1, span * scale);
    stops.push(rgbaStr(heat, alpha));
  }

  const p0 = points[0];
  const p12 = points[12];
  if (Math.hypot(p12.x - p0.x, p12.y - p0.y) < 1e-4) return;

  const grad = ctx.createLinearGradient(p0.x, p0.y, p12.x, p12.y);
  for (let i = 0; i <= 12; i++) {
    grad.addColorStop(i / 12, stops[i]);
  }

  ctx.beginPath();
  ctx.moveTo(left[0].x, left[0].y);
  for (let i = 1; i < left.length; i++) {
    ctx.lineTo(left[i].x, left[i].y);
  }
  for (let i = right.length - 1; i >= 0; i--) {
    ctx.lineTo(right[i].x, right[i].y);
  }
  ctx.closePath();
  ctx.fillStyle = grad;
  ctx.fill();
}

export interface DrawMarkOptions {
  kind: MarkKind;
  size: number;
  scale?: number;
  palette?: MarkPalette;
  /** Live clock in seconds, or null/undefined for the composed resting still. */
  timeSeconds?: number | null;
  spinner?: MarkSpinnerOptions | null;
  stale?: boolean;
}

/**
 * Draws any of the 7 3D status marks directly into a 2D Canvas context.
 * Expects `ctx` to be sized to `ceil(size * scale)` physical pixels.
 */
export function drawMarkBody(
  ctx: CanvasRenderingContext2D,
  options: DrawMarkOptions
): void {
  const {
    kind,
    size,
    scale = 2,
    palette = DEFAULT_MARK_PALETTE,
    timeSeconds = null,
    spinner = null,
    stale = false,
  } = options;

  ctx.save();
  ctx.setTransform(scale, 0, 0, scale, 0, 0);
  ctx.clearRect(0, 0, size, size);
  ctx.translate(size / 2, size / 2);

  const line = Math.max(1.5, size / 7.8);
  const accentRgb = fromHex(palette.accent);
  const dimRgb = fromHex(palette.dim);
  const mutedRgb = fromHex(palette.muted);
  const badRgb = fromHex(palette.bad);
  const dotRgb = fromHex(palette.dot);

  switch (kind) {
    case "working": {
      const wLine = Math.max(
        1 / scale,
        spinner ? spinner.width * 0.55 : size * 0.064
      );
      const radius = (size - (spinner ? spinner.diameter : wLine)) * 0.49;
      const tilt = size < 16 ? 0.44 : 0.34;
      const seconds = timeSeconds ?? 1.125;
      const point = new MarkOrbit(seconds);
      const core = size * (spinner === null ? 0.325 : 0.263);
      const ratio = MarkOrbit.depthRatio;
      const edge = radius * Math.sqrt(1 - ratio * ratio);
      const arch = Math.min(size * 0.44, core + Math.max(1.35 * wLine, 0.072 * size));
      const tintRgb = fromHex(spinner?.color ?? palette.ink);

      ctx.rotate(0.16);

      const drawOrbitHalf = (front: boolean) => {
        ctx.save();
        ctx.beginPath();
        if (front) {
          const height = (tilt * radius) / (1 - ratio * ratio);
          const aSin = Math.asin(ratio);
          ctx.ellipse(0, height * ratio, radius, height, 0, -aSin, Math.PI + aSin, false);
        } else {
          ctx.moveTo(-edge, 0);
          ctx.bezierCurveTo(-edge * 0.67, 0, -arch * 0.92, -arch, 0, -arch);
          ctx.bezierCurveTo(arch * 0.92, -arch, edge * 0.67, 0, edge, 0);
        }
        const diskGrad = ctx.createLinearGradient(-edge, 0, edge, 0);
        diskGrad.addColorStop(0, rgbaStr(tintRgb, front ? 0.89 : 0.75));
        diskGrad.addColorStop(1, rgbaStr(tintRgb, front ? 0.49 : 0.26));
        ctx.strokeStyle = diskGrad;
        ctx.lineWidth = wLine;
        ctx.lineCap = "round";
        ctx.stroke();

        if (timeSeconds !== null && timeSeconds !== undefined) {
          if (spinner && front === new MarkOrbit(seconds - 0.2).isNear) {
            drawOrbitTail(ctx, seconds, radius, tilt, spinner.diameter, scale, dotRgb);
          }
          if (front === point.isNear) {
            ctx.translate(radius * point.x, radius * tilt * point.y);
            if (spinner) {
              drawOrbitEmber(ctx, spinner.diameter * 0.5 * point.scale, point, dotRgb);
            } else {
              // In a list only a subtle reflection moves along the disk.
              ctx.beginPath();
              ctx.arc(0, 0, wLine * point.scale, 0, TAU);
              ctx.fillStyle = `rgba(255, 255, 255, ${point.opacity})`;
              ctx.fill();
            }
          }
        }
        ctx.restore();
      };

      drawOrbitHalf(false);
      drawPhotonRing(ctx, core, size, scale, spinner !== null, palette);
      drawOrbitHalf(true);
      break;
    }

    case "waiting": {
      drawLitSphere(ctx, size * 0.46, accentRgb);
      break;
    }

    case "ready": {
      const outerR = Math.max(0.5, (size - line) / 2);
      ctx.beginPath();
      ctx.arc(0, 0, outerR, 0, TAU);
      ctx.strokeStyle = makeLightGradient(ctx, size, accentRgb);
      ctx.lineWidth = line;
      ctx.stroke();

      const innerR = Math.max(0.2, size / 2 - line * 0.78);
      ctx.beginPath();
      ctx.arc(0, 0, innerR, 0, TAU);
      ctx.strokeStyle = "rgba(0, 0, 0, 0.22)";
      ctx.lineWidth = 0.42 * line;
      ctx.stroke();
      break;
    }

    case "done": {
      const radius = size * 0.35;
      ctx.beginPath();
      ctx.arc(0, 0, radius, 0, TAU);
      ctx.strokeStyle = makeLightGradient(ctx, size, dimRgb);
      ctx.lineWidth = Math.max(1 / scale, size * 0.084);
      ctx.stroke();

      drawLitSphere(ctx, radius * 0.42, dimRgb);
      break;
    }

    case "arrived": {
      ctx.beginPath();
      ctx.moveTo(-0.33 * size, 0.03 * size);
      ctx.lineTo(-0.115 * size, 0.245 * size);
      ctx.lineTo(0.33 * size, -0.23 * size);
      ctx.strokeStyle = makeLightGradient(ctx, size, mutedRgb);
      ctx.lineWidth = line;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.stroke();
      break;
    }

    case "failed": {
      const a = 0.27 * size;
      const grad = makeLightGradient(ctx, size, badRgb);

      // Back bar (\)
      ctx.beginPath();
      ctx.moveTo(-a, -a);
      ctx.lineTo(a, a);
      ctx.strokeStyle = grad;
      ctx.lineWidth = line;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.stroke();

      // Contact shadow of front bar (/) clipped strictly to back bar's stroked capsule
      const hr = line / 2;
      const diag = Math.PI / 4;
      ctx.save();
      ctx.beginPath();
      ctx.arc(-a, -a, hr, diag + Math.PI / 2, diag - Math.PI / 2, false);
      ctx.arc(a, a, hr, diag - Math.PI / 2, diag + Math.PI / 2, false);
      ctx.closePath();
      ctx.clip();

      ctx.beginPath();
      ctx.moveTo(-a, a);
      ctx.lineTo(a, -a);
      ctx.strokeStyle = "rgba(0, 0, 0, 0.4)";
      ctx.lineWidth = line * 1.8;
      ctx.lineCap = "round";
      ctx.stroke();
      ctx.restore();

      // Front bar (/)
      ctx.beginPath();
      ctx.moveTo(-a, a);
      ctx.lineTo(a, -a);
      ctx.strokeStyle = grad;
      ctx.lineWidth = line;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.stroke();
      break;
    }

    case "unfinished": {
      const r = Math.max(0.5, (size - line) / 2);
      const tint = makeLightGradient(ctx, size, stale ? badRgb : mutedRgb);
      ctx.strokeStyle = tint;
      ctx.lineWidth = line;
      ctx.lineCap = "round";
      for (const start of [0.07, 0.57]) {
        ctx.beginPath();
        ctx.arc(0, 0, r, start * TAU, (start + 0.36) * TAU, false);
        ctx.stroke();
      }
      break;
    }
  }

  ctx.restore();
}
