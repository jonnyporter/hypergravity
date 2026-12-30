import { useEffect, useRef, useState } from "react";
import type { CSSProperties, PointerEvent as ReactPointerEvent } from "react";
import { BlackHoleDynamics, BlackHolePace, STATES } from "./dynamics";
import type { HoleOptions, ScreenPull, StillInput } from "./dynamics";
import type { V2 } from "./world";
import { HoleSky } from "./world";
import { BlackHoleRenderer } from "./renderer";
import "./graphics.css";

export interface BlackHoleProps extends HoleOptions {
  touch?: "none" | "turn" | "turnAndRipple";
  covered?: boolean;
  savesPower?: boolean;
  reducedMotion?: boolean;
  pull?: ScreenPull;
  still?: StillInput;
  onTap?: () => void;
  onPhase?: (phase: number) => void;
  onError?: (error: unknown) => void;
  className?: string;
  style?: CSSProperties;
  fallbackSrc?: string;
}

interface Interaction {
  pointer?: number;
  origin?: V2;
  drag?: V2;
  dragged: boolean;
  shock?: number;
  livelyUntil: number;
  lastActivity: number;
}

export function BlackHole(props: BlackHoleProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const rootRef = useRef<HTMLDivElement>(null);

  const latest = useRef(props);
  latest.current = props;

  const dynamics = useRef<BlackHoleDynamics | null>(null);
  if (!dynamics.current) {
    dynamics.current = new BlackHoleDynamics();
  }

  const interaction = useRef<Interaction>({
    dragged: false,
    livelyUntil: 0,
    lastActivity: performance.now() / 1000,
  });

  const invalidate = useRef<() => void>(() => {});
  const [failed, setFailed] = useState(false);

  const wake = () => {
    interaction.current.lastActivity = performance.now() / 1000;
    invalidate.current();
  };

  useEffect(() => {
    const canvas = canvasRef.current;
    const root = rootRef.current;
    if (!canvas || !root) return;

    let renderer: BlackHoleRenderer | undefined;
    let mounted = true;
    let visible = true;
    let dirty = true;
    let animation = 0;
    let timer = 0;
    let previousDraw = -Infinity;
    let previousTouched = false;
    let previousRest = "";

    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");

    const schedule = () => {
      if (!mounted || animation) return;
      window.clearTimeout(timer);
      animation = requestAnimationFrame(tick);
    };

    const refresh = () => {
      dirty = true;
      schedule();
    };

    invalidate.current = refresh;

    const activity = () => {
      interaction.current.lastActivity = performance.now() / 1000;
      refresh();
    };

    const observer = new IntersectionObserver((entries) => {
      visible = entries[0]?.isIntersecting ?? false;
      activity();
    });

    observer.observe(root);

    document.addEventListener("visibilitychange", activity);
    window.addEventListener("focus", activity);
    window.addEventListener("blur", activity);
    window.addEventListener("resize", refresh);
    motion.addEventListener("change", refresh);

    function tick(timestamp: number) {
      animation = 0;
      if (!mounted || !renderer) return;

      const p = latest.current;
      const i = interaction.current;
      const now = timestamp / 1000;

      const reduced = p.reducedMotion ?? motion.matches;
      const seen = visible && document.visibilityState === "visible" && !p.covered;

      if (!seen) {
        canvas!.style.visibility = "hidden";
        return;
      }

      canvas!.style.visibility = "visible";

      const options: HoleOptions = {
        ...p,
        displayScale: p.displayScale ?? Math.max(1, window.devicePixelRatio),
      };

      if (p.still !== undefined) {
        if (dirty) {
          renderer.render(dynamics.current!.still(options, p.still));
          dirty = false;
        }
        return;
      }

      if (i.shock !== undefined && now - i.shock >= BlackHolePace.shockwaveDuration) {
        i.shock = undefined;
      }

      const touched = !!i.drag || i.shock !== undefined || !!p.pull?.busy;

      if (touched) {
        i.livelyUntil = now + BlackHolePace.settlesIn;
        i.lastActivity = now;
      }

      if (previousTouched !== touched) {
        i.lastActivity = now;
        previousTouched = touched;
        dirty = true;
      }

      const state = STATES[p.state ?? "idle"];
      const canRest = !state.working && p.companion?.rests !== false && !touched;
      const inactive = now - i.lastActivity;
      const stopping = canRest && inactive >= BlackHolePace.restsAfter;
      const asleep = stopping && inactive >= BlackHolePace.restsAfter + BlackHolePace.stopsIn;
      const rest = asleep ? "asleep" : stopping ? "stopping" : "awake";

      if (previousRest !== rest) {
        previousRest = rest;
        dirty = true;
      }

      const pace = BlackHolePace.fitting({
        size: p.size,
        isSeen: seen,
        isInFront: document.hasFocus(),
        isWorking: state.working,
        isTouched: touched || now < i.livelyUntil,
        isAsleep: asleep,
        isCircled: !!p.companion,
        reducesMotion: reduced,
        savesPower: !!p.savesPower,
        isHot: !!p.isHot,
      });

      if (pace === BlackHolePace.still) {
        if (dirty) {
          const small = p.size < BlackHolePace.smallest;
          const frame = dynamics.current!.still(
            small ? { ...options, state: "idle" } : options,
            { staysInPlace: asleep && !small }
          );
          renderer.render(frame);
          dirty = false;
        }
        return;
      }

      const interval = pace === BlackHolePace.touched ? 0 : 1000 / pace;
      const elapsed = timestamp - previousDraw;

      if (dirty || elapsed >= interval - 0.5) {
        const frame = dynamics.current!.advance(now, options, {
          drag: i.drag ?? p.pull?.drag,
          push: p.pull?.push ?? 0,
          stopping,
          shockStart: i.shock ?? p.pull?.rippleStart,
        });

        renderer.render(frame);

        if (p.hasSky) {
          p.onPhase?.(dynamics.current!.phase);
        }

        previousDraw = timestamp;
        dirty = false;
      }

      if (interval === 0) {
        schedule();
      } else {
        const delay = Math.max(0, interval - (performance.now() - previousDraw) - 8);
        timer = window.setTimeout(schedule, delay);
      }
    }

    BlackHoleRenderer.create(canvas, () => mounted)
      .then((created) => {
        if (!created) return;
        renderer = created;
        refresh();
      })
      .catch((error) => {
        if (!mounted) return;
        setFailed(true);
        if (latest.current.onError) {
          latest.current.onError(error);
        } else {
          console.error(error);
        }
      });

    return () => {
      mounted = false;
      cancelAnimationFrame(animation);
      window.clearTimeout(timer);
      observer.disconnect();
      document.removeEventListener("visibilitychange", activity);
      window.removeEventListener("focus", activity);
      window.removeEventListener("blur", activity);
      window.removeEventListener("resize", refresh);
      motion.removeEventListener("change", refresh);
      renderer?.destroy();
      invalidate.current = () => {};
    };
  }, []);

  useEffect(() => {
    invalidate.current();
  });

  useEffect(() => {
    interaction.current.lastActivity = performance.now() / 1000;
    invalidate.current();
  }, [props.state, props.covered, props.companion?.rests]);

  function pointerDown(e: ReactPointerEvent<HTMLDivElement>) {
    if (!props.touch || props.touch === "none" || e.button !== 0) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const dx = e.clientX - rect.left - rect.width / 2;
    const dy = e.clientY - rect.top - rect.height / 2;
    if (Math.hypot(dx, dy) > rect.width / 2) return;

    e.currentTarget.setPointerCapture(e.pointerId);
    const i = interaction.current;
    i.pointer = e.pointerId;
    i.origin = [e.clientX, e.clientY];
    i.dragged = false;
    wake();
  }

  function pointerMove(e: ReactPointerEvent<HTMLDivElement>) {
    const i = interaction.current;
    if (i.pointer !== e.pointerId || !i.origin) return;
    const dx = e.clientX - i.origin[0];
    const dy = e.clientY - i.origin[1];
    if (!i.dragged && Math.hypot(dx, dy) < 4) return;

    i.dragged = true;
    if (!props.pull) {
      i.drag = [dx, dy];
    }
    wake();
  }

  function finish(e: ReactPointerEvent<HTMLDivElement>, cancelled: boolean) {
    const i = interaction.current;
    if (i.pointer !== e.pointerId) return;

    const now = performance.now() / 1000;
    if (i.dragged) {
      i.livelyUntil = now + BlackHolePace.settlesIn;
    } else if (!cancelled) {
      props.onTap?.();
      const reduced =
        props.reducedMotion ?? window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      if (props.touch === "turnAndRipple" && !reduced) {
        i.shock = now;
      }
    }

    i.pointer = undefined;
    i.origin = undefined;
    i.drag = undefined;
    i.dragged = false;
    wake();
  }

  const wide = props.hasSky && props.framing !== "ring";
  const width = props.size * (wide ? HoleSky.width : 1);
  const height = props.size * (wide ? HoleSky.height : 1);
  const interactive = !!props.touch && props.touch !== "none";
  const fallback = props.fallbackSrc ?? "/hole-fallback.png";

  return (
    <div
      ref={rootRef}
      aria-hidden="true"
      className={[
        "hg-hole",
        props.framing === "ring" ? "hg-hole--ring" : "",
        props.className ?? "",
      ]
        .filter(Boolean)
        .join(" ")}
      style={{
        width: props.size,
        height: props.size,
        touchAction: interactive ? "none" : "auto",
        cursor: interactive ? "grab" : undefined,
        ...props.style,
      }}
      onPointerDown={pointerDown}
      onPointerMove={pointerMove}
      onPointerUp={(e) => finish(e, false)}
      onPointerCancel={(e) => finish(e, true)}
      onLostPointerCapture={(e) => finish(e, true)}
      onPointerEnter={wake}
      onPointerLeave={wake}
    >
      <canvas
        ref={canvasRef}
        style={{
          width,
          height,
          display: failed ? "none" : "block",
        }}
      />

      {failed && fallback && (
        <img alt="" draggable={false} src={fallback} width={props.size} height={props.size} />
      )}
    </div>
  );
}
