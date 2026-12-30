import { useState, type KeyboardEvent, type PointerEvent } from "react";
import { Chevron, Switch } from "../mac";
import { names } from "../side/parts";
import { cutMiddle } from "./choices";
import { effortWord, isSwitch, movedEffort, nearestEffort, type Effort } from "./efforts";
import { lengthWords, type LengthScale } from "./lengths";

/** What can be set for the chosen model, below the list of them. */
export interface DialsState {
  name: string;
  levels: Effort[];
  effort: Effort;
  /** What the faster service costs, and null where there is none. */
  price: string | null;
  isFast: boolean;
  /** Only a model on this PC has one. */
  scale: LengthScale | null;
  length: number;
  isWorking: boolean;
  onEffort: (effort: Effort) => void;
  onFast: (isFast: boolean) => void;
}

const hasLine = (dials: DialsState) => dials.levels.length > 1 && !isSwitch(dials.levels);
export const dialsHeight = (dials: DialsState): number => {
  const settings = [isSwitch(dials.levels), dials.price !== null, dials.scale !== null].filter(Boolean).length;
  const all = (hasLine(dials) ? 48 : 0) + settings * 36;
  return all ? all + 8 + 1 : 0;
};

export function Dials({ dials, showsLength, onLength }: { dials: DialsState; showsLength: boolean; onLength: () => void }) {
  if (!dialsHeight(dials)) return null;
  const chosen = nearestEffort(dials.effort, dials.levels);
  return (
    <div className="pick-dials">
      {hasLine(dials) && (
        <div className="pick-level">
          <div>
            <span>{cutMiddle(dials.name, 24)}</span>
            <strong>{effortWord(chosen)}</strong>
          </div>
          <span aria-hidden="true">Faster</span>
          <EffortSlider levels={dials.levels} effort={dials.effort} onChange={dials.onEffort} />
          <span aria-hidden="true">Deeper</span>
        </div>
      )}
      {isSwitch(dials.levels) && (
        <div className="pick-setting">
          <span>Thinking</span>
          <Switch label="Thinking" isOn={chosen === "on"} onChange={(isOn) => dials.onEffort(isOn ? "on" : "none")} />
        </div>
      )}
      {dials.price !== null && (
        <div className="pick-setting">
          <span>Fast</span>
          <small title={dials.price}>{dials.price}</small>
          <Switch label="Fast" isOn={dials.isFast} disabled={dials.isWorking} onChange={dials.onFast} />
        </div>
      )}
      {dials.scale && (
        <button type="button" className="pick-setting" aria-expanded={showsLength} onClick={onLength}>
          <span>Conversation length</span>
          <small>{lengthWords(dials.scale, dials.length)}</small>
          <Chevron to={showsLength ? "down" : "up"} width={9} />
        </button>
      )}
    </div>
  );
}

/** One stop for each level, from the fastest to the deepest. */
function EffortSlider({ levels, effort, onChange }: { levels: Effort[]; effort: Effort; onChange: (effort: Effort) => void }) {
  const [isHeld, setIsHeld] = useState(false);
  const at = levels.indexOf(nearestEffort(effort, levels) ?? levels[0]);
  const last = levels.length - 1;
  const aim = (event: PointerEvent<HTMLDivElement>) => {
    const { left, width } = event.currentTarget.getBoundingClientRect();
    const next = levels[Math.min(Math.max(Math.round(((event.clientX - left - 10) / (width - 20)) * last), 0), last)];
    if (next !== levels[at]) onChange(next);
  };
  const onKeyDown = (event: KeyboardEvent) => {
    const step = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    event.stopPropagation();
    const next = movedEffort(effort, levels, step);
    if (next) onChange(next);
  };
  return (
    <div
      className={names("pick-slider", isHeld && "is-held")}
      role="slider"
      tabIndex={0}
      aria-label="Thinking level"
      aria-valuemin={0}
      aria-valuemax={last}
      aria-valuenow={at}
      aria-valuetext={effortWord(levels[at])}
      onKeyDown={onKeyDown}
      onPointerDown={(event) => {
        event.currentTarget.setPointerCapture(event.pointerId);
        setIsHeld(true);
        aim(event);
      }}
      onPointerMove={(event) => event.currentTarget.hasPointerCapture(event.pointerId) && aim(event)}
      onPointerUp={() => setIsHeld(false)}
      onPointerCancel={() => setIsHeld(false)}
    >
      <i className="pick-slider-passed" style={{ width: `${(at / last) * 100}%` }} />
      {levels.map((level, index) => (
        <i key={level} className={names("pick-slider-stop", index <= at && "is-passed")} style={{ left: `${(index / last) * 100}%` }} />
      ))}
      <i className="pick-slider-knob" style={{ left: `${(at / last) * 100}%` }} />
    </div>
  );
}
