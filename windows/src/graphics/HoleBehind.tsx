import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { BlackHole } from "./BlackHole";
import { HolePhotograph, NightPhotographPalette, photographs } from "./photograph";
import type { PhotographPalette } from "./photograph";

export interface LeavingWay {
  since: number;
  from?: DOMRect;
  phase?: number;
  middle?: number;
  ring?: number;
  width?: number;
}

export const HoleLeaving = {
  from: undefined as DOMRect | undefined,
  phase: undefined as number | undefined,
  last: undefined as LeavingWay | undefined,

  begin(): LeavingWay {
    const way = {
      since: performance.now() / 1000,
      from: this.from,
      phase: this.phase,
    };
    this.last = way;
    return way;
  },

  recent(): LeavingWay | undefined {
    if (!this.last) return undefined;
    return performance.now() / 1000 - this.last.since < 20 ? this.last : undefined;
  },
};

export interface HoleBehindProps {
  way?: LeavingWay;
  leaves?: boolean;
  isRead: boolean;
  reducedMotion?: boolean;
  increasedContrast?: boolean;
  palette?: PhotographPalette;
}

interface Geometry {
  width: number;
  height: number;
  left: number;
  top: number;
}

export function HoleBehind({
  way,
  leaves = false,
  isRead,
  reducedMotion: reducedMotionProp,
  increasedContrast: increasedContrastProp,
  palette = NightPhotographPalette,
}: HoleBehindProps) {
  const root = useRef<HTMLDivElement>(null);
  const alone = useRef<HTMLCanvasElement>(null);
  const behind = useRef<HTMLCanvasElement>(null);

  const [sysReducedMotion, setSysReducedMotion] = useState(() =>
    typeof window !== "undefined"
      ? window.matchMedia("(prefers-reduced-motion: reduce)").matches
      : false
  );
  const [sysHighContrast, setSysHighContrast] = useState(() =>
    typeof window !== "undefined" ? window.matchMedia("(prefers-contrast: more)").matches : false
  );

  useEffect(() => {
    const mqMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const mqContrast = window.matchMedia("(prefers-contrast: more)");
    const onMotion = () => setSysReducedMotion(mqMotion.matches);
    const onContrast = () => setSysHighContrast(mqContrast.matches);
    mqMotion.addEventListener("change", onMotion);
    mqContrast.addEventListener("change", onContrast);
    return () => {
      mqMotion.removeEventListener("change", onMotion);
      mqContrast.removeEventListener("change", onContrast);
    };
  }, []);

  const reducedMotion = reducedMotionProp ?? sysReducedMotion;
  const increasedContrast = increasedContrastProp ?? sysHighContrast;

  const [geometry, setGeometry] = useState<Geometry>({
    width: 0,
    height: 0,
    left: 0,
    top: 0,
  });

  const [seconds, setSeconds] = useState(() =>
    way && !reducedMotion
      ? Math.max(0, performance.now() / 1000 - way.since)
      : HolePhotograph.settles
  );

  useLayoutEffect(() => {
    const element = root.current;
    if (!element || increasedContrast) return;

    const measure = () => {
      const rect = element.getBoundingClientRect();
      setGeometry((previous) => ({
        width: rect.width,
        height: rect.width === previous.width ? Math.max(previous.height, rect.height) : rect.height,
        top: rect.top,
        left: rect.left,
      }));
    };

    const observer = new ResizeObserver(measure);
    observer.observe(element);
    measure();

    window.addEventListener("resize", measure);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [increasedContrast]);

  useEffect(() => {
    if (increasedContrast) return;
    const pair = photographs(palette);

    function copy(target: HTMLCanvasElement | null, source: HTMLCanvasElement) {
      if (!target) return;
      target.width = source.width;
      target.height = source.height;
      const ctx = target.getContext("2d");
      if (!ctx) return;
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = "high";
      ctx.drawImage(source, 0, 0);
    }

    copy(alone.current, pair.alone);
    copy(behind.current, pair.behind);
  }, [palette, increasedContrast]);

  useEffect(() => {
    if (!way || reducedMotion || increasedContrast) {
      setSeconds(HolePhotograph.settles);
      return;
    }

    let frame = 0;
    let previous = -Infinity;

    function tick(timestamp: number) {
      const elapsed = Math.max(0, timestamp / 1000 - way!.since);
      if (timestamp - previous >= 1000 / 30 - 0.5 || elapsed >= HolePhotograph.settles) {
        previous = timestamp;
        setSeconds(elapsed);
      }
      if (elapsed < HolePhotograph.settles) {
        frame = requestAnimationFrame(tick);
      }
    }

    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [way, reducedMotion, increasedContrast]);

  const taken =
    !leaves && way && Math.abs((way.width ?? geometry.width) - geometry.width) <= 1
      ? way
      : undefined;

  const ring = taken?.ring ?? HolePhotograph.ring(geometry.width, geometry.height);
  const middle = taken?.middle ?? geometry.top + geometry.height * (leaves ? 0.44 : 0.5);

  useLayoutEffect(() => {
    if (leaves && way && geometry.width > 0) {
      way.middle = middle;
      way.ring = ring;
      way.width = geometry.width;
      HoleLeaving.last = way;
    }
  }, [leaves, way, middle, ring, geometry.width]);

  if (increasedContrast) return null;

  const from = way?.from;
  const size = from?.width ?? 230;
  const departure = HolePhotograph.departure(seconds, ring, size, !!from);

  const dx = from ? from.left + from.width / 2 - (geometry.left + geometry.width / 2) : 0;
  const dy = from ? from.top + from.height / 2 - middle : 0;

  const photoSize = ring * HolePhotograph.side;
  const liveSize = size * 3.4;

  const mask = `radial-gradient(circle ${departure.reach}px at center, black 0%, black ${
    departure.maskStart * 100
  }%, transparent 100%)`;

  const transition = reducedMotion ? "none" : "opacity 1.2s ease-in-out";

  return (
    <div ref={root} className="hg-behind" aria-hidden="true">
      <div
        className="hg-behind-center"
        style={{
          top: middle - geometry.top,
          left: "50%",
        }}
      >
        <canvas
          ref={behind}
          className="hg-photograph"
          style={{
            width: photoSize,
            height: photoSize,
            opacity: isRead ? 1 : 0,
            transition,
          }}
        />

        <div
          className="hg-behind-center"
          style={{
            opacity: isRead ? 0 : 1,
            transition,
          }}
        >
          <canvas
            ref={alone}
            className="hg-photograph"
            style={{
              width: photoSize,
              height: photoSize,
              opacity: departure.photoOpacity,
            }}
          />

          {!departure.finished && !reducedMotion && (
            <div
              style={{
                position: "absolute",
                width: liveSize,
                height: liveSize,
                left: -liveSize / 2,
                top: -liveSize / 2,
                opacity: departure.liveOpacity,
                transform: `translate(${dx * departure.offsetFactor}px, ${
                  dy * departure.offsetFactor
                }px) scale(${departure.scale})`,
                transformOrigin: "center",
                filter: `blur(${departure.blur}px)`,
              }}
            >
              <div
                style={{
                  position: "absolute",
                  inset: 0,
                  display: "grid",
                  placeItems: "center",
                  maskImage: mask,
                  WebkitMaskImage: mask,
                }}
              >
                <BlackHole
                  state="opening"
                  size={size}
                  hasSky
                  kelvin={palette.kelvin}
                  light={departure.light}
                  still={{
                    seconds: departure.gasTime,
                    begin: way?.phase,
                    above: departure.above,
                  }}
                />
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
