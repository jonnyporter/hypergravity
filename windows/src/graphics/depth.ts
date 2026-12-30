/**
 * Exact 1:1 TypeScript port of shared/Design/SurfaceDepth.swift & docs/plan/depth.md.
 * Provides the single-lamp 3D surface physics (Lift critically-damped 280ms response,
 * 0.8% max 1.25px retreat, fall / rise / settle / merge / wave timing laws) plus
 * reusable React Canvas depth visuals:
 *   - GravityWellMeter: bent spacetime grid plane for conversation context fullness
 *   - MergeWaveOverlay: 900ms 2-body inspiral merge (540ms) + gravitational ring-down wave (360ms)
 *   - PairingOrbitBackdrop: 14s inclined 3D companion orbit around the pairing card (1 -> 2 bodies)
 */

import {
  createElement,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type ReactElement,
} from "react";
import { fromHex, mixRgb, type RGB } from "../theme/colorStore";
import { drawLitSphere, drawOrbitEmber, MarkOrbit } from "./markBody";

const TAU = Math.PI * 2;

/** Direction to the single lamp: upper-left, slightly in front of the glass. */
export const LAMP_DIRECTION: readonly [number, number, number] = [-0.62, -0.52, 0.59];
export const HIGHLIGHT_DIRECTION: readonly [number, number, number] = [-0.35, -0.29, 0.89];

/** Universal orbit inclination across all views: 9.2 deg (0.16 rad), short axis 0.34. */
export const ORBIT_TILT_RAD = 0.16;
export const ORBIT_SHORT_AXIS = 0.34;

function clamp01(t: number): number {
  return t <= 0 ? 0 : t >= 1 ? 1 : t;
}

/**
 * Critically damped response, cut off cleanly at 280ms instead of running an infinite spring.
 * Exact 1:1 port of `Lift` in `shared/Design/SurfaceDepth.swift`.
 */
export class Lift {
  static readonly duration = 0.28;

  readonly start: number;
  readonly from: number;
  readonly to: number;

  constructor(startSeconds: number, from: number, to: number) {
    this.start = startSeconds;
    this.from = from;
    this.to = to;
  }

  value(atSeconds: number): number {
    const t = clamp01((atSeconds - this.start) / Lift.duration);
    return this.from + (this.to - this.from) * DepthCurves.settle(t);
  }

  isDone(atSeconds: number): boolean {
    return atSeconds - this.start >= Lift.duration;
  }

  /** Inset each edge by at most 0.8% and keep even a corner under two points (max 1.25px). */
  static retreat(extent: number, depth: number): number {
    return Math.min(1.25, 0.008 * extent) * Math.max(0, depth);
  }
}

/**
 * Exact mathematical motion laws from `docs/plan/depth.md` §3.
 */
export const DepthCurves = {
  /** Free fall from rest far away: 1 - (1 - t)^(2/3). */
  fall(t: number): number {
    return 1 - Math.pow(1 - clamp01(t), 2 / 3);
  },

  /** Time-reversed free fall: t^(2/3). */
  rise(t: number): number {
    return Math.pow(clamp01(t), 2 / 3);
  },

  /** Critically damped 280ms response with zero bounce, normalized to [0, 1]. */
  settle(t: number): number {
    const u = clamp01(t);
    const end = 2 * Math.PI;
    const x = u * end;
    const denom = 1 - (1 + end) * Math.exp(-end);
    return (1 - (1 + x) * Math.exp(-x)) / denom;
  },

  /** Two bodies inspiral over 540ms: distance (1 - t)^(1/4), angle 1 - (1 - t)^(5/8). */
  merge(t: number): { distance: number; angle: number } {
    const rem = 1 - clamp01(t);
    return {
      distance: Math.pow(rem, 0.25),
      angle: 1 - Math.pow(rem, 0.625),
    };
  },

  /**
   * Black-hole ring-down wave behind wavefront:
   * sin(2pi * x / lambda) * exp(-x / (0.67 * lambda)), lambda = 44pt, speed = 1050 pt/s.
   * Each swing has ~22% of the amplitude of the one before.
   */
  wave(distanceBehindFront: number): number {
    if (distanceBehindFront < 0) return 0;
    const lambda = 44;
    return (
      Math.sin((TAU * distanceBehindFront) / lambda) *
      Math.exp(-distanceBehindFront / (0.67 * lambda))
    );
  },

  MERGE_DURATION: 0.54,
  WAVE_DURATION: 0.36,
  EVENT_DURATION: 0.9,
  WAVE_WAVELENGTH: 44,
  WAVE_SPEED: 1050,

  CSS_EASE_FALL: "cubic-bezier(0.90, 0.60, 1, 0.94)",
  CSS_EASE_RISE: "cubic-bezier(0, 0.06, 0.10, 0.40)",
  CSS_EASE_SETTLE: "cubic-bezier(0.16, 1, 0.30, 1)",
} as const;

/**
 * Computes CSS shadow and lamp rim border style for a raised surface at lift `z`
 * (card: z = 1, held: z = 2, sheet: z = 3), matching `Surface` in `SurfaceDepth.swift`.
 */
export function surfaceDepthStyle(z: number, radius?: number): CSSProperties {
  const clampedZ = Math.max(0, z);
  const rimAlpha = Math.min(1, 0.45 + 0.25 * clampedZ);
  return {
    ...(radius !== undefined ? { borderRadius: radius } : {}),
    boxShadow:
      clampedZ > 0.01
        ? `${(1.05 * clampedZ).toFixed(2)}px ${(0.88 * clampedZ).toFixed(2)}px ${(2.4 * clampedZ).toFixed(2)}px rgba(0, 0, 0, 0.40)`
        : "none",
    borderColor: `rgba(255, 255, 255, ${(0.09 * rimAlpha).toFixed(4)})`,
  };
}

/**
 * React hook that settles `level` along the 280ms critically-damped `Lift` curve,
 * picking up seamlessly mid-flight when retargeted and resting at 0 FPS once settled.
 */
export function useSettledDepth(targetLevel: number, arrives = false): number {
  const [value, setValue] = useState(arrives ? 0 : targetLevel);
  const currentRef = useRef(arrives ? 0 : targetLevel);
  const liftRef = useRef<Lift | null>(
    arrives && targetLevel !== 0 ? new Lift(performance.now() / 1000, 0, targetLevel) : null
  );

  useEffect(() => {
    const reduced =
      typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduced) {
      liftRef.current = null;
      currentRef.current = targetLevel;
      setValue(targetLevel);
      return;
    }

    const now = performance.now() / 1000;
    const from = liftRef.current ? liftRef.current.value(now) : currentRef.current;
    if (Math.abs(targetLevel - from) < 1e-4) {
      liftRef.current = null;
      currentRef.current = targetLevel;
      setValue(targetLevel);
      return;
    }

    const lift = new Lift(now, from, targetLevel);
    liftRef.current = lift;

    let raf = 0;
    const step = (ts: number) => {
      const t = ts / 1000;
      const next = lift.value(t);
      currentRef.current = next;
      setValue(next);
      if (!lift.isDone(t)) {
        raf = requestAnimationFrame(step);
      } else {
        liftRef.current = null;
        currentRef.current = targetLevel;
        setValue(targetLevel);
      }
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [targetLevel]);

  return value;
}

function readThemeColors(): {
  accent: RGB;
  dot: RGB;
  ink: RGB;
  muted: RGB;
  dim: RGB;
  bad: RGB;
  bg: RGB;
} {
  if (typeof document === "undefined") {
    return {
      accent: fromHex("#9297ff"),
      dot: fromHex("#ff5a3c"),
      ink: fromHex("#eceae3"),
      muted: fromHex("#aba9b0"),
      dim: fromHex("#87858f"),
      bad: fromHex("#ff7a60"),
      bg: fromHex("#0a0a0e"),
    };
  }
  const cs = getComputedStyle(document.documentElement);
  const pick = (name: string, fallback: string) =>
    fromHex(cs.getPropertyValue(name).trim() || fallback);
  return {
    accent: pick("--hg-accent", "#9297ff"),
    dot: pick("--hg-dot", "#ff5a3c"),
    ink: pick("--hg-ink", "#eceae3"),
    muted: pick("--hg-muted", "#aba9b0"),
    dim: pick("--hg-dim", "#87858f"),
    bad: pick("--hg-bad", "#ff7a60"),
    bg: pick("--hg-bg", "#0a0a0e"),
  };
}

function rgba(c: RGB, a: number): string {
  return `rgba(${Math.round(c.r * 255)}, ${Math.round(c.g * 255)}, ${Math.round(c.b * 255)}, ${Math.max(0, Math.min(1, a))})`;
}

// -----------------------------------------------------------------------------
// 1. <GravityWellMeter /> — Bent spacetime grid plane for context usage
//    (docs/plan/depth.md §4 & §5: "A plane of thin lines, bent deeper the fuller
//    it is. Only when the number changes, with settle. No line ends hard: fades
//    out over 12 points.")
// -----------------------------------------------------------------------------

export interface GravityWellMeterProps {
  /** Context fullness ratio in [0, 1]. */
  ratio: number;
  width?: number;
  height?: number;
  /** Optional hardware memory cap mark in (0, 1). */
  capRatio?: number;
  className?: string;
  style?: CSSProperties;
}

export function GravityWellMeter({
  ratio,
  width = 200,
  height = 52,
  capRatio,
  className,
  style,
}: GravityWellMeterProps): ReactElement {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const settled = useSettledDepth(clamp01(ratio), false);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const draw = () => {
      const dpr = typeof window !== "undefined" ? Math.max(1, window.devicePixelRatio || 1) : 2;
      const pw = Math.max(1, Math.round(width * dpr));
      const ph = Math.max(1, Math.round(height * dpr));
      if (canvas.width !== pw || canvas.height !== ph) {
        canvas.width = pw;
        canvas.height = ph;
      }

      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);

      const theme = readThemeColors();
      const fullness = clamp01(settled);
      const overCap = capRatio !== undefined && fullness > capRatio + 0.01;
      const wellTint = overCap || fullness > 0.92 ? theme.bad : theme.accent;

      const cx = width * 0.5;
      const planeTopY = height * 0.34;
      const halfSpanX = width * 0.46;
      const halfSpanZ = height * 0.24;
      const maxSag = height * 0.48;
      const throatSigma = 0.34 + 0.1 * (1 - fullness);

      // Project normalized grid coordinates (u in [-1, 1], v in [-1, 1]) onto screen
      const project = (u: number, v: number): { x: number; y: number; well: number } => {
        // Rotate slightly by universal 0.16 rad plane lean in screen projection
        const r2 = u * u + v * v;
        const potential = 1 / Math.pow(1 + r2 / (throatSigma * throatSigma), 1.35);
        const sag = fullness * maxSag * potential;
        const px = cx + u * halfSpanX - v * halfSpanZ * 0.32;
        const py = planeTopY + v * halfSpanZ + sag - u * halfSpanX * 0.04;
        return { x: px, y: py, well: potential };
      };

      const fadeEdge = Math.min(12, width * 0.15);
      const linePx = Math.max(1 / dpr, 1);
      ctx.lineWidth = linePx;
      ctx.lineCap = "round";

      const drawGridCurve = (
        sampleFn: (t: number) => { u: number; v: number },
        steps: number,
        emphasis: number
      ) => {
        const pts: Array<{ x: number; y: number; well: number }> = [];
        for (let i = 0; i <= steps; i++) {
          const s = -1 + (2 * i) / steps;
          const { u, v } = sampleFn(s);
          pts.push(project(u, v));
        }
        // Draw piecewise with soft 12pt endpoint fade and potential-well accent warmth
        for (let i = 0; i < steps; i++) {
          const a = pts[i];
          const b = pts[i + 1];
          const midX = (a.x + b.x) * 0.5;
          const edgeDist = Math.min(midX, width - midX);
          const endFade = clamp01(edgeDist / fadeEdge);
          const sNorm = Math.abs(-1 + (2 * (i + 0.5)) / steps);
          const paramFade = clamp01((1 - sNorm) / 0.18);
          const fade = endFade * paramFade;
          if (fade <= 0.005) continue;

          const w = (a.well + b.well) * 0.5 * fullness;
          const col = mixRgb(theme.dim, wellTint, Math.min(1, w * 0.95));
          // Upper-left lamp boost
          const lampBoost = 1 + 0.14 * (-((i / steps) - 0.5) * 2);
          const alpha = (0.18 + 0.24 * emphasis + 0.32 * w) * fade * lampBoost;

          ctx.beginPath();
          ctx.moveTo(a.x, a.y);
          ctx.lineTo(b.x, b.y);
          ctx.strokeStyle = rgba(col, alpha);
          ctx.stroke();
        }
      };

      // Transverse lines (constant v, running left-to-right)
      const vLines = [-0.75, -0.38, 0, 0.38, 0.75];
      for (let k = 0; k < vLines.length; k++) {
        const v = vLines[k];
        drawGridCurve((u) => ({ u, v }), 36, 1 - Math.abs(v) * 0.65);
      }

      // Longitudinal lines (constant u, running back-to-front)
      const uLines = [-0.78, -0.52, -0.26, 0, 0.26, 0.52, 0.78];
      for (let k = 0; k < uLines.length; k++) {
        const u = uLines[k];
        drawGridCurve((v) => ({ u, v }), 20, 1 - Math.abs(u) * 0.7);
      }

      // Optional hardware memory cap horizon contour
      if (capRatio !== undefined && capRatio > 0 && capRatio < 1) {
        const capR = 0.22 + 0.55 * (1 - capRatio);
        ctx.save();
        ctx.setLineDash([2.5, 3.5]);
        ctx.beginPath();
        const ringSteps = 32;
        for (let i = 0; i <= ringSteps; i++) {
          const a = (TAU * i) / ringSteps;
          const p = project(Math.cos(a) * capR, Math.sin(a) * capR);
          if (i === 0) ctx.moveTo(p.x, p.y);
          else ctx.lineTo(p.x, p.y);
        }
        ctx.strokeStyle = rgba(theme.muted, 0.35);
        ctx.lineWidth = 1;
        ctx.stroke();
        ctx.restore();
      }

      // Subtle glowing mass point at the bottom of the throat when non-empty
      if (fullness > 0.02) {
        const bottom = project(0, 0);
        const glowR = 3 + 7 * fullness;
        const g = ctx.createRadialGradient(
          bottom.x,
          bottom.y,
          0,
          bottom.x,
          bottom.y,
          glowR
        );
        g.addColorStop(0, rgba(wellTint, 0.22 * fullness));
        g.addColorStop(1, rgba(wellTint, 0));
        ctx.beginPath();
        ctx.arc(bottom.x, bottom.y, glowR, 0, TAU);
        ctx.fillStyle = g;
        ctx.fill();
      }

      ctx.restore();
    };

    draw();

    if (typeof MutationObserver === "undefined" || typeof document === "undefined") return;
    const obs = new MutationObserver(draw);
    obs.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["style", "data-theme"],
    });
    return () => obs.disconnect();
  }, [settled, width, height, capRatio]);

  return createElement("canvas", {
    ref: canvasRef,
    "aria-hidden": "true",
    className: ["hg-gravity-well-meter", className].filter(Boolean).join(" "),
    style: {
      width,
      height,
      display: "block",
      pointerEvents: "none",
      ...style,
    },
  });
}

// -----------------------------------------------------------------------------
// 2. <MergeWaveOverlay /> — 900ms binary inspiral merge (540ms) + gravitational
//    ring-down wave (360ms) across a card surface (docs/plan/depth.md §3, §4, §5)
// -----------------------------------------------------------------------------

export interface MergeWaveOverlayProps {
  /** Triggers the 900ms merge + ring-down event when true. */
  active: boolean;
  /** Optional key to re-trigger even while active remains true. */
  triggerKey?: string | number;
  /** Optional origin [0..1, 0..1] within the card; defaults to [0.5, 0.5]. */
  origin?: readonly [number, number];
  onComplete?: () => void;
  className?: string;
  style?: CSSProperties;
}

export function MergeWaveOverlay({
  active,
  triggerKey,
  origin,
  onComplete,
  className,
  style,
}: MergeWaveOverlayProps): ReactElement {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const onCompleteRef = useRef(onComplete);
  onCompleteRef.current = onComplete;
  const originX = origin?.[0] ?? 0.5;
  const originY = origin?.[1] ?? 0.5;

  useEffect(() => {
    if (!active) return;
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const reduced =
      typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduced) {
      onCompleteRef.current?.();
      return;
    }

    const start = performance.now() / 1000;
    let raf = 0;
    let finished = false;

    const tick = (nowMs: number) => {
      const elapsed = nowMs / 1000 - start;
      const rect = canvas.getBoundingClientRect();
      const w = Math.max(1, rect.width || canvas.clientWidth || 320);
      const h = Math.max(1, rect.height || canvas.clientHeight || 80);
      const dpr = Math.max(1, window.devicePixelRatio || 1);
      const pw = Math.round(w * dpr);
      const ph = Math.round(h * dpr);
      if (canvas.width !== pw || canvas.height !== ph) {
        canvas.width = pw;
        canvas.height = ph;
      }

      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);

      if (elapsed >= DepthCurves.EVENT_DURATION) {
        ctx.restore();
        if (!finished) {
          finished = true;
          onCompleteRef.current?.();
        }
        return;
      }

      const theme = readThemeColors();
      const cx = w * originX;
      const cy = h * originY;

      if (elapsed < DepthCurves.MERGE_DURATION) {
        // Phase 1 (0..540ms): two small bodies circle and coalesce
        const t = elapsed / DepthCurves.MERGE_DURATION;
        const { distance, angle } = DepthCurves.merge(t);
        const r0 = Math.min(22, Math.min(w, h) * 0.34);
        const r = r0 * distance;
        const theta = angle * TAU * 1.75;
        const fadeIn = clamp01(elapsed / 0.08);

        ctx.save();
        ctx.translate(cx, cy);
        ctx.rotate(ORBIT_TILT_RAD);

        // Faint inspiral wake threads behind both bodies (<= 4% contrast behind text)
        for (const parity of [0, Math.PI]) {
          ctx.beginPath();
          const wakeSteps = 14;
          for (let s = 0; s <= wakeSteps; s++) {
            const tp = Math.max(0, t - (s / wakeSteps) * 0.18);
            const m = DepthCurves.merge(tp);
            const wr = r0 * m.distance;
            const wa = m.angle * TAU * 1.75 + parity;
            const wx = Math.cos(wa) * wr;
            const wy = Math.sin(wa) * wr * ORBIT_SHORT_AXIS;
            if (s === 0) ctx.moveTo(wx, wy);
            else ctx.lineTo(wx, wy);
          }
          ctx.strokeStyle = rgba(theme.accent, 0.04 * fadeIn);
          ctx.lineWidth = 1.25;
          ctx.lineCap = "round";
          ctx.stroke();
        }

        // Draw back-to-front sorted pair of 3D spheres
        const bodies = [
          { a: theta, col: theme.accent },
          { a: theta + Math.PI, col: mixRgb(theme.accent, theme.ink, 0.3) },
        ]
          .map((b) => ({
            x: Math.cos(b.a) * r,
            y: Math.sin(b.a) * r * ORBIT_SHORT_AXIS,
            z: Math.sin(b.a),
            col: b.col,
          }))
          .sort((a, b) => a.z - b.z);

        const bodyRadius = 2.4 * (1 + 0.15 * t);
        ctx.globalAlpha = 0.72 * fadeIn;
        for (const b of bodies) {
          ctx.save();
          ctx.translate(b.x, b.y);
          drawLitSphere(ctx, bodyRadius * (1 + 0.1 * b.z), b.col);
          ctx.restore();
        }
        ctx.restore();
      } else {
        // Phase 2 (540..900ms): gravitational wave ring-down through the card ground
        // wave: sin(2pi * x / 44) * exp(-x / (0.67 * 44)), speed = 1050 pt/s, <= 4% behind text
        const waveTime = elapsed - DepthCurves.MERGE_DURATION;
        const front = DepthCurves.WAVE_SPEED * waveTime;
        const tailFade = 1 - clamp01((waveTime - 0.24) / 0.12);
        const maxR = Math.hypot(Math.max(cx, w - cx), Math.max(cy, h - cy)) + 16;

        // Coalesced remnant fading softly at center during first 140ms of ring-down
        if (waveTime < 0.16) {
          const remFade = 1 - waveTime / 0.16;
          ctx.save();
          ctx.translate(cx, cy);
          ctx.globalAlpha = 0.45 * remFade;
          drawLitSphere(ctx, 3.1 * (1 - 0.3 * (1 - remFade)), theme.accent);
          ctx.restore();
        }

        // Concentric ring-down wave crests sampled behind `front`
        const stepR = 2.5;
        const startR = Math.max(2, front - DepthCurves.WAVE_WAVELENGTH * 2.5);
        const endR = Math.min(maxR, front);

        for (let r = startR; r <= endR; r += stepR) {
          const x = front - r;
          const amp = DepthCurves.wave(x);
          if (Math.abs(amp) < 0.02) continue;
          // Strictly capped <= 0.04 (4% behind text, per depth.md §4)
          const alpha = Math.min(0.04, Math.abs(amp) * 0.04 * tailFade);
          const col = amp >= 0 ? theme.ink : theme.accent;

          ctx.beginPath();
          ctx.arc(cx, cy, r, 0, TAU);
          ctx.strokeStyle = rgba(col, alpha);
          ctx.lineWidth = stepR * 1.15;
          ctx.stroke();
        }
      }

      ctx.restore();
      raf = requestAnimationFrame(tick);
    };

    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [active, triggerKey, originX, originY]);

  return createElement("canvas", {
    ref: canvasRef,
    "aria-hidden": "true",
    className: ["hg-merge-wave-overlay", className].filter(Boolean).join(" "),
    style: {
      position: "absolute",
      inset: 0,
      width: "100%",
      height: "100%",
      pointerEvents: "none",
      ...style,
    },
  });
}

// -----------------------------------------------------------------------------
// 3. <PairingOrbitBackdrop /> — Inclined 14s 3D companion orbit around the
//    pairing QR card (depth.md §5 & §8.2, PairView.swift: distance 6.8 r_s,
//    tilt 0.74 rad; 1 orbiting orange body while waiting, 2 bodies when paired!)
// -----------------------------------------------------------------------------

export interface PairingOrbitBackdropProps {
  /** False while awaiting a device (1 orbiting body); true once connected (2 bodies). */
  paired: boolean;
  /** Overall square backdrop size in CSS pixels (default 340, matching PairView.swift). */
  size?: number;
  /** Central QR card width to occlude back-passing orbit & avoid crossing front of QR. */
  cardWidth?: number;
  /** Central QR card height. */
  cardHeight?: number;
  className?: string;
  style?: CSSProperties;
}

export function PairingOrbitBackdrop({
  paired,
  size = 340,
  cardWidth = 232,
  cardHeight = 232,
  className,
  style,
}: PairingOrbitBackdropProps): ReactElement {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const secondPresence = useSettledDepth(paired ? 1 : 0, false);
  const secondRef = useRef(secondPresence);
  secondRef.current = secondPresence;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let mounted = true;
    let raf = 0;
    let timer = 0;
    let lastDraw = -Infinity;
    const period = 14; // 14s per revolution (depth.md §2 & §8.2)
    const tilt = Math.sin(0.74); // ~0.674 short-to-long axis ratio around card
    const depthRatio = 6.8 / 26.0;

    const motionQuery = window.matchMedia("(prefers-reduced-motion: reduce)");

    const renderFrame = (seconds: number | null) => {
      const dpr = Math.max(1, window.devicePixelRatio || 1);
      const px = Math.round(size * dpr);
      if (canvas.width !== px || canvas.height !== px) {
        canvas.width = px;
        canvas.height = px;
      }

      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, size, size);

      const theme = readThemeColors();
      const half = size / 2;
      const orbitR = size * 0.43;

      // Subtle central dark-hole ambient aura behind the QR card
      const aura = ctx.createRadialGradient(half, half, orbitR * 0.15, half, half, orbitR * 1.12);
      aura.addColorStop(0, rgba(theme.accent, 0.08));
      aura.addColorStop(0.55, rgba(theme.dot, 0.035));
      aura.addColorStop(1, rgba(theme.bg, 0));
      ctx.fillStyle = aura;
      ctx.fillRect(0, 0, size, size);

      ctx.translate(half, half);
      ctx.rotate(ORBIT_TILT_RAD);

      // 1px faint perspective orbit ellipse (0.8% of dot light + soft rim visibility)
      ctx.beginPath();
      ctx.ellipse(0, 0, orbitR, orbitR * tilt, 0, 0, TAU);
      ctx.strokeStyle = rgba(mixRgb(theme.ink, theme.dot, 0.35), 0.12);
      ctx.lineWidth = 1;
      ctx.stroke();

      // Turn fraction: starts on right (angle=0), goes behind -> left -> front (depth.md §8.2)
      // Still picture stands at 45 deg upper-right (turn = 0.125)
      const turn = seconds === null ? 0.125 : ((seconds / period) % 1 + 1) % 1;

      const bodyState = (t: number) => {
        const angle = t * TAU;
        // Right (+cos), behind (-sin in depth), up on screen (-sin * tilt)
        const depth = -Math.sin(angle); // -1 behind, +1 front
        const persp = 1 / (1 - depthRatio * depth);
        const bx = Math.cos(angle) * orbitR * persp * Math.sqrt(1 - depthRatio * depthRatio);
        const by = -Math.sin(angle) * orbitR * tilt * persp;
        // s = +1 on left (approaching, cos(angle) == -1 -> -cos(angle)), -1 on right (receding)
        const s = -Math.cos(angle);
        const k = 1 / (1 - 0.35 * s);
        // Synthetic MarkOrbit-compatible sample for drawOrbitEmber
        const sample = Object.create(MarkOrbit.prototype) as MarkOrbit;
        Object.assign(sample, {
          x: Math.cos(angle),
          y: -Math.sin(angle),
          scale: persp,
          shift: k,
          brightness: persp * Math.pow(k, 1.5),
        });
        return { bx, by, depth, persp, k, sample };
      };

      const drawCompanion = (baseTurn: number, color: RGB, alphaScale: number) => {
        if (alphaScale <= 0.01) return;
        const cur = bodyState(baseTurn);
        const bodyR = Math.max(3.6, size * 0.0145) * cur.persp;

        ctx.save();
        ctx.globalAlpha = alphaScale;

        // Cooling 50-degree comet tail behind body (when in motion)
        if (seconds !== null) {
          const maxTailRad = (50 * Math.PI) / 180;
          const tailSteps = 14;
          const cool = fromHex("#b34f12");
          for (let i = 0; i < tailSteps; i++) {
            const a0 = (maxTailRad * i) / tailSteps;
            const a1 = (maxTailRad * (i + 1)) / tailSteps;
            const p0 = bodyState(baseTurn - a0 / TAU);
            const p1 = bodyState(baseTurn - a1 / TAU);
            const age = (a0 + a1) * 0.5;
            const w = bodyR * Math.exp(-age / 0.3);
            const light = Math.min(1, cur.sample.brightness) * Math.exp(-age / 0.26);
            const segCol = mixRgb(color, cool, Math.min(1, age / maxTailRad));

            ctx.beginPath();
            ctx.moveTo(p0.bx, p0.by);
            ctx.lineTo(p1.bx, p1.by);
            ctx.strokeStyle = rgba(segCol, 0.55 * light);
            ctx.lineWidth = Math.max(1 / dpr, w);
            ctx.lineCap = "round";
            ctx.stroke();
          }
        }

        ctx.translate(cur.bx, cur.by);
        drawOrbitEmber(ctx, bodyR, cur.sample, color);
        ctx.restore();
      };

      // Note: PairView places the QR card centered on top of this backdrop (`cardWidth x cardHeight`),
      // while the 0.74 rad tilted orbit extends well above, below, left, and right of the card!
      // If no physical card sits on top, we still softly mask the central QR sanctuary on the back pass.
      const companions = [
        { t: turn, col: theme.dot, alpha: 1 },
        { t: (turn + 0.5) % 1, col: theme.accent, alpha: secondRef.current },
      ].sort((a, b) => -Math.sin(a.t * TAU) - -Math.sin(b.t * TAU));

      for (const c of companions) {
        drawCompanion(c.t, c.col, c.alpha);
      }

      // Keep central QR sanctuary crisp if cardWidth/cardHeight > 0 so orbiting glow never muddies QR modules
      if (!paired && cardWidth > 0 && cardHeight > 0) {
        ctx.rotate(-ORBIT_TILT_RAD);
        const pad = 2;
        const cw = cardWidth - pad * 2;
        const ch = cardHeight - pad * 2;
        if (cw > 0 && ch > 0 && cw < size * 0.78) {
          ctx.save();
          ctx.globalCompositeOperation = "destination-out";
          ctx.fillStyle = "rgba(0, 0, 0, 0.35)";
          ctx.beginPath();
          ctx.roundRect(-cw / 2, -ch / 2, cw, ch, 10);
          ctx.fill();
          ctx.restore();
        }
      }

      ctx.restore();
    };

    const loop = (ts: number) => {
      raf = 0;
      if (!mounted) return;
      if (motionQuery.matches || document.visibilityState !== "visible") {
        renderFrame(null);
        return;
      }
      // 30 FPS budget per depth.md §4 ("30 at most when something moves by itself")
      if (ts - lastDraw >= 1000 / 30 - 1) {
        renderFrame(ts / 1000);
        lastDraw = ts;
      }
      const delay = Math.max(0, 1000 / 30 - (performance.now() - lastDraw) - 4);
      timer = window.setTimeout(() => {
        if (mounted && !raf) raf = requestAnimationFrame(loop);
      }, delay);
    };

    const restart = () => {
      window.clearTimeout(timer);
      cancelAnimationFrame(raf);
      lastDraw = -Infinity;
      raf = requestAnimationFrame(loop);
    };

    restart();
    document.addEventListener("visibilitychange", restart);
    motionQuery.addEventListener("change", restart);

    return () => {
      mounted = false;
      window.clearTimeout(timer);
      cancelAnimationFrame(raf);
      document.removeEventListener("visibilitychange", restart);
      motionQuery.removeEventListener("change", restart);
    };
  }, [paired, size, cardWidth, cardHeight, secondPresence]);

  return createElement("canvas", {
    ref: canvasRef,
    "aria-hidden": "true",
    className: ["hg-pairing-orbit-backdrop", className].filter(Boolean).join(" "),
    style: {
      width: size,
      height: size,
      display: "block",
      pointerEvents: "none",
      ...style,
    },
  });
}
