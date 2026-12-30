import { useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import type { ComposerMode } from "../../types/hypergravity";

const STOPS: Record<ComposerMode, { title: string; words: string }> = {
  ask: { title: "Ask", words: "Reads and answers. Makes no changes." },
  plan: { title: "Plan", words: "Reads and proposes a plan first. Makes no changes." },
  confirm: { title: "Confirm", words: "Works on your project. Asks before editing files or running commands." },
  auto: { title: "Auto", words: "Works on its own with automatic review." },
  bypass: { title: "Bypass", words: "Works without asking and can read anything you can. In other apps it asks which one, and before it sends or deletes." },
};

interface ReachPickerProps {
  label: string;
  mode: ComposerMode;
  /** The helper knows Bypass. */
  hasBypass?: boolean;
  onChoose: (mode: ComposerMode) => void;
}

/** How far a session may go, on one line from Ask to Bypass. The knob slides to the nearest stop. */
export function ReachPicker({ label, mode, hasBypass = false, onChoose }: ReachPickerProps) {
  const line = useRef<HTMLDivElement>(null);
  const [held, setHeld] = useState<number | null>(null);
  const stops = (Object.keys(STOPS) as ComposerMode[]).filter((one) => one !== "bypass" || hasBypass || mode === "bypass");
  const last = stops.length - 1;
  const nearest = held === null ? mode : stops[Math.round(held * last)];
  const place = held ?? stops.indexOf(mode) / last;

  const at = (event: PointerEvent) => {
    const box = line.current!.getBoundingClientRect();
    return Math.min(1, Math.max(0, (event.clientX - box.left) / box.width));
  };
  const step = (by: number) => {
    const next = stops[stops.indexOf(mode) + by];
    if (next) onChoose(next);
  };
  const onKeyDown = (event: KeyboardEvent) => {
    const by = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[event.key];
    if (!by) return;
    event.preventDefault();
    step(by);
  };

  return (
    <div className={`set-reach ${held === null ? "" : "is-held"} ${nearest === "bypass" ? "is-bypass" : ""}`}>
      <div
        role="slider"
        tabIndex={0}
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={last}
        aria-valuenow={stops.indexOf(mode)}
        aria-valuetext={STOPS[mode].title}
        className="set-reach-line"
        onKeyDown={onKeyDown}
        onPointerDown={(event) => {
          event.currentTarget.setPointerCapture(event.pointerId);
          setHeld(at(event));
        }}
        onPointerMove={(event) => held !== null && setHeld(at(event))}
        onPointerUp={() => {
          setHeld(null);
          if (held !== null && nearest !== mode) onChoose(nearest);
        }}
        onPointerCancel={() => setHeld(null)}
      >
        <div ref={line} className="set-reach-track">
          <span className="set-reach-way" style={{ width: `${place * 100}%` }} />
          {stops.map((stop, index) => (
            <span key={stop} className={`set-reach-stop ${index / last <= place ? "is-passed" : ""}`} style={{ left: `${(index / last) * 100}%` }} />
          ))}
          <span className="set-reach-knob" style={{ left: `${place * 100}%` }} />
        </div>
        <div className="set-reach-names" aria-hidden="true">
          {stops.map((stop, index) => (
            <span key={stop} className={`is-${stop} ${stop === nearest ? "is-on" : ""}`} style={index === 0 || index === last ? undefined : { left: `calc(18px + (100% - 36px) * ${index / last})` }}>
              {STOPS[stop].title}
            </span>
          ))}
        </div>
      </div>
      <div className="set-reach-words">
        {stops.map((stop) => (
          <p key={stop} aria-hidden={stop !== nearest} className={stop === nearest ? "is-on" : ""}>
            {STOPS[stop].words}
          </p>
        ))}
      </div>
    </div>
  );
}
