/**
 * 3D Satin-Metal + Dark-Glass Icons, Round Disc Buttons, Spherical/Orbiting Status Marks,
 * and Drawn Chevrons — exact 1:1 TypeScript/Canvas port of:
 *   - shared/Design/IconBody.swift
 *   - shared/Design/Icons.swift
 *   - shared/Design/IconButton.swift
 *   - shared/Design/MarkBody.swift & Marks.swift
 *   - shared/Design/Buttons.swift (Chevron)
 */

import {
  useEffect,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type CSSProperties,
  type MouseEvent,
} from "react";
import {
  ICON_MARGIN,
  parseColorHex,
  renderIcon,
  type IconForm,
  type IconLie,
} from "../graphics/iconBody";
import { ICON_NAMES, isIconName, type IconName } from "../graphics/iconPaths";
import {
  DEFAULT_MARK_PALETTE,
  drawMarkBody,
  MarkOrbit,
  spokenMarkKind,
  type MarkKind,
  type MarkPalette,
  type MarkSpinnerOptions,
} from "../graphics/markBody";
import { fromHex, mixRgb, toHex } from "../theme/colorStore";
import type { WorkState } from "../types/hypergravity";

export { ICON_MARGIN, ICON_NAMES, isIconName, MarkOrbit, spokenMarkKind };
export type { IconForm, IconLie, IconName, MarkKind, MarkPalette, MarkSpinnerOptions };

// -----------------------------------------------------------------------------
// Shared singleton theme + DPR observer (1 observer across the entire app!)
// -----------------------------------------------------------------------------

interface EnvironmentSnapshot {
  epoch: number;
  dpr: number;
  vars: Record<string, string>;
  palette: MarkPalette;
  highContrast: boolean;
  reducedMotion: boolean;
}

let envEpoch = 0;
let cachedEnv: EnvironmentSnapshot | null = null;
const envSubscribers = new Set<() => void>();
let envObserverInstalled = false;

function readEnvironmentSnapshot(): EnvironmentSnapshot {
  if (typeof window === "undefined" || typeof document === "undefined") {
    return {
      epoch: envEpoch,
      dpr: 2,
      vars: {},
      palette: DEFAULT_MARK_PALETTE,
      highContrast: false,
      reducedMotion: false,
    };
  }
  const root = document.documentElement;
  const cs = getComputedStyle(root);
  const readVar = (name: string, fallback: string) =>
    cs.getPropertyValue(name).trim() || fallback;

  const vars: Record<string, string> = {
    "--hg-bg": readVar("--hg-bg", "#0a0a0e"),
    "--hg-background": readVar("--hg-background", readVar("--hg-bg", "#0a0a0e")),
    "--hg-raised": readVar("--hg-raised", "#15151b"),
    "--hg-rule": readVar("--hg-rule", "#26262d"),
    "--hg-code": readVar("--hg-code", "#101015"),
    "--hg-ink": readVar("--hg-ink", "#eceae3"),
    "--hg-muted": readVar("--hg-muted", "#aba9b0"),
    "--hg-dim": readVar("--hg-dim", "#87858f"),
    "--hg-accent": readVar("--hg-accent", "#9297ff"),
    "--hg-accent-text": readVar("--hg-accent-text", "#9297ff"),
    "--hg-accent-soft": readVar("--hg-accent-soft", "#1f2040"),
    "--hg-on-accent": readVar("--hg-on-accent", "#0a0a0e"),
    "--hg-dot": readVar("--hg-dot", "#ff5a3c"),
    "--hg-bad": readVar("--hg-bad", "#ff7a60"),
    "--hg-bad-soft": readVar("--hg-bad-soft", "#38201d"),
    "--hg-added": readVar("--hg-added", "#6fd394"),
    "--hg-removed": readVar("--hg-removed", "#ff8a87"),
  };

  // HG.glass = palette.raised.mixed(with: palette.ink, 0.12)
  vars["--hg-glass"] = toHex(
    mixRgb(fromHex(vars["--hg-raised"]), fromHex(vars["--hg-ink"]), 0.12)
  );

  const palette: MarkPalette = {
    theme: root.dataset.theme || "night",
    background: vars["--hg-bg"],
    ink: vars["--hg-ink"],
    muted: vars["--hg-muted"],
    dim: vars["--hg-dim"],
    accent: vars["--hg-accent"],
    dot: vars["--hg-dot"],
    bad: vars["--hg-bad"],
  };

  return {
    epoch: ++envEpoch,
    dpr: Math.max(1, window.devicePixelRatio || 1),
    vars,
    palette,
    highContrast: window.matchMedia("(prefers-contrast: more)").matches,
    reducedMotion: window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  };
}

function notifyEnvChange(): void {
  cachedEnv = readEnvironmentSnapshot();
  envSubscribers.forEach((fn) => fn());
}

function ensureEnvObserver(): void {
  if (envObserverInstalled || typeof window === "undefined" || typeof document === "undefined") {
    return;
  }
  envObserverInstalled = true;
  cachedEnv = readEnvironmentSnapshot();

  const obs = new MutationObserver(notifyEnvChange);
  obs.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["style", "data-theme", "class"],
  });

  window.addEventListener("resize", notifyEnvChange);
  window.matchMedia("(prefers-contrast: more)").addEventListener("change", notifyEnvChange);
  window
    .matchMedia("(prefers-reduced-motion: reduce)")
    .addEventListener("change", notifyEnvChange);
}

function getEnv(): EnvironmentSnapshot {
  ensureEnvObserver();
  if (!cachedEnv) cachedEnv = readEnvironmentSnapshot();
  return cachedEnv;
}

function useEnvironmentSnapshot(): EnvironmentSnapshot {
  const [snap, setSnap] = useState<EnvironmentSnapshot>(() => getEnv());
  useEffect(() => {
    ensureEnvObserver();
    const update = () => setSnap(getEnv());
    envSubscribers.add(update);
    return () => {
      envSubscribers.delete(update);
    };
  }, []);
  return snap;
}

function resolveColorToHexInt(
  colorProp: string | undefined,
  env: EnvironmentSnapshot,
  hostEl?: HTMLElement | null
): number {
  if (colorProp && colorProp !== "currentColor" && colorProp !== "inherit") {
    const trimmed = colorProp.trim();
    if (trimmed.startsWith("var(")) {
      const match = trimmed.match(/var\(\s*(--[\w-]+)\s*(?:,\s*([^)]+))?\)/);
      if (match) {
        const varName = match[1];
        const fallback = match[2]?.trim();
        const resolved =
          env.vars[varName] ||
          (typeof document !== "undefined"
            ? getComputedStyle(document.documentElement).getPropertyValue(varName).trim()
            : "") ||
          fallback ||
          env.vars["--hg-muted"] ||
          "#aba9b0";
        return parseColorHex(resolved);
      }
    }
    return parseColorHex(trimmed);
  }

  if (hostEl && typeof window !== "undefined") {
    const computed = getComputedStyle(hostEl).color;
    if (computed) return parseColorHex(computed);
  }

  return parseColorHex(env.vars["--hg-muted"] || "#aba9b0");
}

// -----------------------------------------------------------------------------
// Shared 30 FPS clock for all active `working` marks (0 timers when idle!)
// -----------------------------------------------------------------------------

const workingClockListeners = new Set<(seconds: number) => void>();
let workingRaf = 0;
let workingTimer = 0;
let lastWorkingTick = -Infinity;

function pumpWorkingClock(ts: number): void {
  workingRaf = 0;
  if (
    workingClockListeners.size === 0 ||
    (typeof document !== "undefined" && document.visibilityState !== "visible")
  ) {
    return;
  }

  if (ts - lastWorkingTick >= 1000 / 30 - 1) {
    lastWorkingTick = ts;
    const sec = ts / 1000;
    workingClockListeners.forEach((cb) => cb(sec));
  }

  const delay = Math.max(0, 1000 / 30 - (performance.now() - lastWorkingTick) - 4);
  workingTimer = window.setTimeout(() => {
    if (workingClockListeners.size > 0 && !workingRaf) {
      workingRaf = requestAnimationFrame(pumpWorkingClock);
    }
  }, delay);
}

function subscribeWorkingClock(listener: (seconds: number) => void): () => void {
  workingClockListeners.add(listener);
  if (workingClockListeners.size === 1 && typeof window !== "undefined") {
    lastWorkingTick = -Infinity;
    workingRaf = requestAnimationFrame(pumpWorkingClock);
  }
  return () => {
    workingClockListeners.delete(listener);
    if (workingClockListeners.size === 0 && typeof window !== "undefined") {
      cancelAnimationFrame(workingRaf);
      window.clearTimeout(workingTimer);
      workingRaf = 0;
      workingTimer = 0;
    }
  };
}

if (typeof document !== "undefined") {
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && workingClockListeners.size > 0 && !workingRaf) {
      lastWorkingTick = -Infinity;
      workingRaf = requestAnimationFrame(pumpWorkingClock);
    }
  });
}

// -----------------------------------------------------------------------------
// 1. <HGIcon /> — 3D satin-metal + dark-glass icon
//    Layout box is strictly `size x size` while the 2px drop-shadow margin
//    breathes freely via negative offset (`IconButton.swift` IconPicture).
// -----------------------------------------------------------------------------

export interface HGIconProps {
  name: IconName;
  /** Icon size in CSS points (Mac default: 18, small: 16, tiny: 12). */
  size?: number;
  /** Hex, rgb(), CSS variable `var(--hg-...)`, or `"currentColor"`. */
  color?: string;
  /** Explicit surface lie; overrides `pressed` / `inset` / `flat` booleans. */
  lie?: IconLie;
  pressed?: boolean;
  inset?: boolean;
  flat?: boolean;
  /** Accessible label if standalone informative icon; omit for decorative icons inside buttons. */
  label?: string;
  className?: string;
  style?: CSSProperties;
}

export function HGIcon({
  name,
  size = 18,
  color,
  lie,
  pressed = false,
  inset = false,
  flat = false,
  label,
  className,
  style,
}: HGIconProps) {
  const env = useEnvironmentSnapshot();
  const hostRef = useRef<HTMLSpanElement | null>(null);
  const [inheritedHex, setInheritedHex] = useState<number | null>(null);

  const side = Math.max(8, Math.round(size));
  const resolvedLie: IconLie = env.highContrast
    ? "flat"
    : (lie ?? (flat ? "flat" : inset ? "inset" : pressed ? "pressed" : "resting"));

  const needsInherited = !color || color === "currentColor" || color === "inherit";

  useEffect(() => {
    if (!needsInherited || !hostRef.current) {
      if (inheritedHex !== null) setInheritedHex(null);
      return;
    }
    const next = resolveColorToHexInt(undefined, env, hostRef.current);
    if (next !== inheritedHex) setInheritedHex(next);
  });

  const colorHex = needsInherited
    ? (inheritedHex ?? parseColorHex(env.vars["--hg-muted"] || "#aba9b0"))
    : resolveColorToHexInt(color, env);

  const rendered = renderIcon(name, side, env.dpr, colorHex, resolvedLie);

  return (
    <span
      ref={hostRef}
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : "true"}
      className={["hg-3d-icon", className].filter(Boolean).join(" ")}
      style={{
        position: "relative",
        display: "inline-flex",
        alignItems: "center",
        justifyContent: "center",
        width: side,
        height: side,
        flex: "none",
        verticalAlign: "middle",
        pointerEvents: "none",
        ...style,
      }}
    >
      {rendered.dataUrl && (
        <img
          src={rendered.dataUrl}
          alt=""
          draggable={false}
          width={rendered.cssSide}
          height={rendered.cssSide}
          style={{
            position: "absolute",
            left: -rendered.cssMargin,
            top: -rendered.cssMargin,
            width: rendered.cssSide,
            height: rendered.cssSide,
            maxWidth: "none",
            maxHeight: "none",
            pointerEvents: "none",
            userSelect: "none",
          }}
        />
      )}
    </span>
  );
}

// -----------------------------------------------------------------------------
// 2. <HGDiscButton /> — 3D lit circular button (`RoundButton` / `RoundFace` /
//    `SendButton` / `RemoveMark` from `shared/Design/IconButton.swift`)
// -----------------------------------------------------------------------------

export interface HGDiscButtonProps
  extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "children"> {
  icon: IconName;
  /** Accessible name and tooltip label. */
  label: string;
  /** Optional keyboard shortcut shown in tooltip, e.g. "Enter". */
  shortcut?: string;
  /** Disc diameter in CSS points (Mac Sized.round = 30, roundSmall = 24, RemoveMark = 20). */
  size?: number;
  /** True for accent-filled primary action (icon inset); false for dark-glass disc. */
  filled?: boolean;
  /** Optional explicit disc color override (CSS var or hex). */
  discColor?: string;
  /** Optional explicit icon color override (CSS var or hex). */
  iconColor?: string;
}

export function HGDiscButton({
  icon,
  label,
  shortcut,
  size = 30,
  filled = true,
  discColor,
  iconColor,
  disabled = false,
  className,
  style,
  onClick,
  onPointerDown,
  onPointerUp,
  onPointerLeave,
  onPointerCancel,
  type = "button",
  ...rest
}: HGDiscButtonProps) {
  const env = useEnvironmentSnapshot();
  const [isPressed, setIsPressed] = useState(false);
  const [isOver, setIsOver] = useState(false);

  const side = Math.max(16, Math.round(size));
  const isLit = filled && !disabled;
  const isDown = isPressed && !disabled;
  const discLie: IconLie = env.highContrast ? "flat" : isDown ? "pressed" : "resting";

  const glassDiscHex = resolveColorToHexInt(discColor ?? "var(--hg-glass)", env);
  const accentDiscHex = resolveColorToHexInt(discColor ?? "var(--hg-accent)", env);

  const glassDisc = renderIcon({ kind: "disc" }, side, env.dpr, glassDiscHex, discLie);
  const accentDisc = isLit
    ? renderIcon({ kind: "disc" }, side, env.dpr, accentDiscHex, discLie)
    : null;

  const innerIconSize = Math.round(side * (icon === "send" ? 0.66 : 0.6));
  const resolvedIconColor =
    iconColor ??
    (isLit ? "var(--hg-on-accent)" : disabled ? "var(--hg-dim)" : "var(--hg-ink)");
  const innerLie: IconLie = isLit ? "inset" : isDown ? "pressed" : "resting";

  const tooltip = shortcut ? `${label} (${shortcut})` : label;

  return (
    <button
      {...rest}
      type={type}
      disabled={disabled}
      aria-label={label}
      title={rest.title ?? tooltip}
      className={["hg-disc-btn", isLit ? "is-filled" : "is-glass", className]
        .filter(Boolean)
        .join(" ")}
      style={{
        position: "relative",
        display: "inline-flex",
        alignItems: "center",
        justifyContent: "center",
        width: side,
        height: side,
        minWidth: Math.max(side, 28),
        minHeight: Math.max(side, 28),
        padding: 0,
        border: "none",
        borderRadius: "9999px",
        background: "transparent",
        cursor: disabled ? "default" : "pointer",
        flex: "none",
        transform: isDown && !env.reducedMotion ? "translateY(1px)" : undefined,
        transition: env.reducedMotion ? undefined : "transform 120ms ease-out",
        ...style,
      }}
      onClick={onClick}
      onMouseEnter={(e) => {
        setIsOver(true);
        rest.onMouseEnter?.(e);
      }}
      onMouseLeave={(e) => {
        setIsOver(false);
        setIsPressed(false);
        rest.onMouseLeave?.(e);
      }}
      onPointerDown={(e) => {
        if (e.button === 0 && !disabled) setIsPressed(true);
        onPointerDown?.(e);
      }}
      onPointerUp={(e) => {
        setIsPressed(false);
        onPointerUp?.(e);
      }}
      onPointerLeave={(e) => {
        setIsPressed(false);
        onPointerLeave?.(e);
      }}
      onPointerCancel={(e) => {
        setIsPressed(false);
        onPointerCancel?.(e);
      }}
    >
      <span
        aria-hidden="true"
        style={{
          position: "relative",
          width: side,
          height: side,
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          pointerEvents: "none",
        }}
      >
        {glassDisc.dataUrl && (
          <img
            src={glassDisc.dataUrl}
            alt=""
            draggable={false}
            width={glassDisc.cssSide}
            height={glassDisc.cssSide}
            style={{
              position: "absolute",
              left: -glassDisc.cssMargin,
              top: -glassDisc.cssMargin,
              width: glassDisc.cssSide,
              height: glassDisc.cssSide,
              maxWidth: "none",
              opacity: isLit ? 0 : 1,
              transition: "opacity 160ms ease-out",
            }}
          />
        )}
        {accentDisc?.dataUrl && (
          <img
            src={accentDisc.dataUrl}
            alt=""
            draggable={false}
            width={accentDisc.cssSide}
            height={accentDisc.cssSide}
            style={{
              position: "absolute",
              left: -accentDisc.cssMargin,
              top: -accentDisc.cssMargin,
              width: accentDisc.cssSide,
              height: accentDisc.cssSide,
              maxWidth: "none",
            }}
          />
        )}
        <HGIcon
          name={icon}
          size={innerIconSize}
          color={resolvedIconColor}
          lie={innerLie}
        />
        {isOver && !disabled && !isDown && (
          <span
            style={{
              position: "absolute",
              inset: 0,
              borderRadius: "9999px",
              backgroundColor: "var(--hg-ink)",
              opacity: 0.1,
            }}
          />
        )}
      </span>
    </button>
  );
}

// -----------------------------------------------------------------------------
// 3. <HGIconButton /> — Interactive 28pt Mac toolbar/action icon button
//    (`IconButton` + `IconPlace` from `shared/Design/IconButton.swift`)
// -----------------------------------------------------------------------------

export interface HGIconButtonProps
  extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "children"> {
  icon: IconName;
  label: string;
  shortcut?: string;
  size?: number;
  boxSize?: number;
  color?: string;
  active?: boolean;
  round?: boolean;
}

export function HGIconButton({
  icon,
  label,
  shortcut,
  size = 18,
  boxSize = 28,
  color,
  active = false,
  round = false,
  disabled = false,
  className,
  style,
  onClick,
  type = "button",
  ...rest
}: HGIconButtonProps) {
  const env = useEnvironmentSnapshot();
  const [isOver, setIsOver] = useState(false);
  const [isPressed, setIsPressed] = useState(false);
  const [turns, setTurns] = useState(0);

  const isDown = isPressed && !disabled;
  const tone = active
    ? "var(--hg-accent-text)"
    : (isOver || isDown) && !disabled
      ? "var(--hg-ink)"
      : (color ?? "var(--hg-muted)");

  const radius = round ? boxSize / 2 : 7;
  const tooltip = shortcut ? `${label} (${shortcut})` : label;

  const handleClick = (e: MouseEvent<HTMLButtonElement>) => {
    if (icon === "refresh") setTurns((t) => t + 1);
    onClick?.(e);
  };

  return (
    <button
      {...rest}
      type={type}
      disabled={disabled}
      aria-label={label}
      aria-pressed={active ? true : rest["aria-pressed"]}
      title={rest.title ?? tooltip}
      className={["hg-3d-icon-btn", active ? "is-active" : "", className]
        .filter(Boolean)
        .join(" ")}
      style={{
        position: "relative",
        display: "inline-flex",
        alignItems: "center",
        justifyContent: "center",
        minWidth: boxSize,
        minHeight: boxSize,
        padding: 0,
        border: "none",
        borderRadius: radius,
        background: active ? "var(--hg-accent-soft)" : "transparent",
        cursor: disabled ? "default" : "pointer",
        opacity: disabled ? 0.4 : 1,
        flex: "none",
        ...style,
      }}
      onClick={handleClick}
      onMouseEnter={(e) => {
        setIsOver(true);
        rest.onMouseEnter?.(e);
      }}
      onMouseLeave={(e) => {
        setIsOver(false);
        setIsPressed(false);
        rest.onMouseLeave?.(e);
      }}
      onPointerDown={(e) => {
        if (e.button === 0 && !disabled) setIsPressed(true);
        rest.onPointerDown?.(e);
      }}
      onPointerUp={(e) => {
        setIsPressed(false);
        rest.onPointerUp?.(e);
      }}
      onPointerCancel={(e) => {
        setIsPressed(false);
        rest.onPointerCancel?.(e);
      }}
    >
      {!disabled && (isOver || isDown) && (
        <span
          aria-hidden="true"
          style={{
            position: "absolute",
            inset: 0,
            borderRadius: radius,
            backgroundColor: "var(--hg-ink)",
            opacity: isDown ? 0.12 : 0.07,
            pointerEvents: "none",
          }}
        />
      )}
      <span
        aria-hidden="true"
        style={{
          display: "inline-flex",
          transform: [
            isDown && !env.reducedMotion ? "translateY(1px)" : "",
            turns > 0 && !env.reducedMotion ? `rotate(${turns * 360}deg)` : "",
          ]
            .filter(Boolean)
            .join(" ") || undefined,
          transition: env.reducedMotion ? undefined : "transform 600ms ease-in-out",
          pointerEvents: "none",
        }}
      >
        <HGIcon name={icon} size={size} color={tone} pressed={isDown} />
      </span>
    </button>
  );
}

// -----------------------------------------------------------------------------
// 4. <HGMark /> — 3D lit sphere & relativistic lensed working mark
//    (`MarkBody.swift`, `Marks.swift`, `LiveMark.swift`)
// -----------------------------------------------------------------------------

export interface HGMarkProps {
  kind: MarkKind;
  size?: number;
  /** When false, renders the composed resting still even for `kind="working"`. */
  working?: boolean;
  /** Standalone `OrbitRing` ember + comet tail mode (`true` or explicit options). */
  spinner?: boolean | Partial<MarkSpinnerOptions>;
  stale?: boolean;
  /** Explicit deterministic timestamp (in seconds) for stills or tests. */
  timeSeconds?: number | null;
  /** Accessible label; when omitted, mark is decorative (`aria-hidden="true"`). */
  label?: string;
  className?: string;
  style?: CSSProperties;
}

export function HGMark({
  kind,
  size = 16,
  working,
  spinner = false,
  stale = false,
  timeSeconds,
  label,
  className,
  style,
}: HGMarkProps) {
  const env = useEnvironmentSnapshot();
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const inViewRef = useRef(true);

  const spinnerOpts: MarkSpinnerOptions | null = spinner
    ? {
        diameter:
          typeof spinner === "object" && spinner.diameter !== undefined
            ? Math.min(spinner.diameter, MarkOrbit.diameter(size))
            : MarkOrbit.diameter(size),
        width:
          typeof spinner === "object" && spinner.width !== undefined
            ? spinner.width
            : 1.5,
        color: typeof spinner === "object" ? spinner.color : undefined,
      }
    : null;

  const isAnimated =
    kind === "working" &&
    working !== false &&
    timeSeconds === undefined &&
    !env.reducedMotion;

  const latestRef = useRef({
    kind,
    size,
    dpr: env.dpr,
    palette: env.palette,
    spinnerOpts,
    stale,
    timeSeconds,
    isAnimated,
  });
  latestRef.current = {
    kind,
    size,
    dpr: env.dpr,
    palette: env.palette,
    spinnerOpts,
    stale,
    timeSeconds,
    isAnimated,
  };

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    const paint = (clockSeconds: number | null) => {
      const cur = latestRef.current;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      const px = Math.max(1, Math.ceil(cur.size * cur.dpr));
      if (canvas.width !== px || canvas.height !== px) {
        canvas.width = px;
        canvas.height = px;
      }
      drawMarkBody(ctx, {
        kind: cur.kind,
        size: cur.size,
        scale: px / cur.size,
        palette: cur.palette,
        timeSeconds:
          cur.timeSeconds !== undefined
            ? cur.timeSeconds
            : clockSeconds,
        spinner: cur.spinnerOpts,
        stale: cur.stale,
      });
    };

    paint(isAnimated ? performance.now() / 1000 : null);

    if (!isAnimated) return;

    let observer: IntersectionObserver | null = null;
    if (typeof IntersectionObserver !== "undefined") {
      observer = new IntersectionObserver((entries) => {
        inViewRef.current = entries[0]?.isIntersecting ?? true;
      });
      observer.observe(canvas);
    }

    const unsub = subscribeWorkingClock((sec) => {
      if (inViewRef.current) paint(sec);
    });

    return () => {
      unsub();
      observer?.disconnect();
    };
  }, [
    kind,
    size,
    env.epoch,
    isAnimated,
    stale,
    timeSeconds,
    spinnerOpts?.diameter,
    spinnerOpts?.width,
    spinnerOpts?.color,
  ]);

  return (
    <canvas
      ref={canvasRef}
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : "true"}
      className={[
        "hg-mark",
        kind === "working" ? "hg-mark-working" : "",
        className,
      ]
        .filter(Boolean)
        .join(" ")}
      style={{
        width: size,
        height: size,
        display: "inline-block",
        verticalAlign: "middle",
        flex: "none",
        pointerEvents: "none",
        ...style,
      }}
    />
  );
}

// -----------------------------------------------------------------------------
// 5. <HGChevron /> — Drawn directional chevron (`Buttons.swift` Chevron)
// -----------------------------------------------------------------------------

export type ChevronDirection = "back" | "forward" | "down" | "up";

export interface HGChevronProps {
  direction?: ChevronDirection;
  width?: number;
  lineWidth?: number;
  color?: string;
  className?: string;
  style?: CSSProperties;
}

export function HGChevron({
  direction = "forward",
  width = 6,
  lineWidth = 1.6,
  color = "currentColor",
  className,
  style,
}: HGChevronProps) {
  const isUpright = direction === "down" || direction === "up";
  const w = width;
  const h = isUpright ? width / 2 : width * 2;

  let d: string;
  switch (direction) {
    case "back":
      d = `M ${w} 0 L 0 ${h / 2} L ${w} ${h}`;
      break;
    case "forward":
      d = `M 0 0 L ${w} ${h / 2} L 0 ${h}`;
      break;
    case "down":
      d = `M 0 0 L ${w / 2} ${h} L ${w} 0`;
      break;
    case "up":
      d = `M 0 ${h} L ${w / 2} 0 L ${w} ${h}`;
      break;
  }

  return (
    <svg
      width={w}
      height={h}
      viewBox={`0 0 ${w} ${h}`}
      fill="none"
      aria-hidden="true"
      className={["hg-chevron", className].filter(Boolean).join(" ")}
      style={{
        overflow: "visible",
        flex: "none",
        display: "inline-block",
        verticalAlign: "middle",
        pointerEvents: "none",
        ...style,
      }}
    >
      <path
        d={d}
        stroke={color}
        strokeWidth={lineWidth}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

// -----------------------------------------------------------------------------
// 6. Preserved backward-compatible exports (`StatusMark`, `StatusMarkKind`,
//    `workStateToMark`, `SlingshotGlyph`) upgraded to real 3D engines!
// -----------------------------------------------------------------------------

export type StatusMarkKind = MarkKind;

export function workStateToMark(
  state?: WorkState | null,
  failed?: boolean
): StatusMarkKind {
  if (failed) return "failed";
  switch (state) {
    case "working":
      return "working";
    case "needs_you":
      return "waiting";
    case "ready":
      return "ready";
    case "done":
      return "arrived";
    default:
      return "done";
  }
}

export function StatusMark({
  kind,
  size = 15,
  spinner,
  stale,
  working,
  className,
  style,
}: {
  kind: StatusMarkKind;
  size?: number;
  spinner?: boolean | Partial<MarkSpinnerOptions>;
  stale?: boolean;
  working?: boolean;
  className?: string;
  style?: CSSProperties;
}) {
  return (
    <HGMark
      kind={kind}
      size={size}
      spinner={spinner}
      stale={stale}
      working={working}
      className={className}
      style={style}
    />
  );
}

export function SlingshotGlyph({
  size = 16,
  color,
  lie,
  pressed,
  inset,
  className,
  style,
}: {
  size?: number;
  color?: string;
  lie?: IconLie;
  pressed?: boolean;
  inset?: boolean;
  className?: string;
  style?: CSSProperties;
}) {
  return (
    <HGIcon
      name="sling"
      size={size}
      color={color}
      lie={lie}
      pressed={pressed}
      inset={inset}
      className={className}
      style={style}
    />
  );
}
