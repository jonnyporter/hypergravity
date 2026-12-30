import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { ChoiceMark } from "../../mac";
import {
  endOf,
  fits,
  isCapped,
  lengthAt,
  lengthLabel,
  lengthWords,
  memoryWhenFull,
  placeOf,
  quickLengths,
  readLength,
  settled,
  steppedLength,
  type LengthScale,
} from "../../composer/lengths";

const SLIDER_FROM = 16_384;
const INSET = 11;

function noteOf(scale: LengthScale, tokens: number, askedTooLong: boolean): string | null {
  if (askedTooLong && scale.possible) return `Up to ${lengthLabel(scale.possible)} fits on this computer with this model.`;
  const memory = memoryWhenFull(scale, tokens);
  const hasNoLimit = scale.most === null && (scale.possible !== null || scale.automatic !== null || scale.memory.length > 0);
  return [memory && `Needs ${memory} of memory when full.`, hasNoLimit && "This model doesn’t list a limit."].filter(Boolean).join(" ") || null;
}

export interface LengthChooserProps {
  /** 0 is automatic. */
  value: number;
  scale: LengthScale;
  onChange: (tokens: number) => void;
  disabled?: boolean;
}

/** How long a conversation this model gets room for, as `ContextChooser.swift`. */
export function LengthChooser({ value, scale, onChange, disabled = false }: LengthChooserProps) {
  const written = value ? lengthLabel(value) : "";
  const [text, setText] = useState(written);
  const [draft, setDraft] = useState<number | null>(null);
  const [askedTooLong, setAskedTooLong] = useState(false);
  const isCancelled = useRef(false);
  const shown = draft ?? value;
  useEffect(() => setText(written), [written]);

  const choose = (tokens: number) => {
    setAskedTooLong(tokens > 0 && isCapped(scale) && !fits(scale, tokens));
    const next = settled(scale, tokens);
    if (next !== value) onChange(next);
    setText(next ? lengthLabel(next) : "");
  };
  const takeText = () => {
    const read = text.trim() ? readLength(text) : 0;
    if (isCancelled.current || text === written || read === null) setText(written);
    else choose(read);
    isCancelled.current = false;
  };
  const drag = (tokens: number) => {
    setAskedTooLong(false);
    setDraft(tokens);
    setText(lengthLabel(tokens));
  };
  const note = noteOf(scale, shown, askedTooLong || (draft === null && isCapped(scale) && !fits(scale, shown)));

  return (
    <fieldset className="pc-length" disabled={disabled}>
      <div className="pc-length-head">
        <h3>Conversation length</h3>
        <input
          value={text}
          placeholder={scale.automatic ? lengthLabel(scale.automatic) : "Auto"}
          aria-label="Conversation length"
          autoComplete="off"
          spellCheck={false}
          onChange={(event) => setText(event.target.value)}
          onBlur={takeText}
          onKeyDown={(event) => {
            if (event.key !== "Enter" && event.key !== "Escape") return;
            event.preventDefault();
            event.stopPropagation();
            isCancelled.current = event.key === "Escape";
            event.currentTarget.blur();
          }}
        />
      </div>
      <button type="button" className="pc-length-auto" role="radio" aria-checked={shown === 0} onClick={() => choose(0)}>
        <ChoiceMark isOn={shown === 0} />
        <span>
          <span className={shown === 0 ? "is-strong" : undefined}>Automatic</span>
          {scale.automatic && <small>{lengthLabel(scale.automatic)} with this model</small>}
        </span>
      </button>
      <div className="pc-length-sizes" role="radiogroup" aria-label="Conversation length">
        {quickLengths(scale).map((size) => (
          <button
            key={size}
            type="button"
            role="radio"
            aria-checked={shown === size}
            className={fits(scale, size) ? undefined : "is-over"}
            title={!fits(scale, size) && scale.possible ? `Uses ${lengthLabel(scale.possible)}, the most that fits` : undefined}
            onClick={() => choose(size)}
          >
            {lengthLabel(size)}
          </button>
        ))}
      </div>
      {endOf(scale) >= SLIDER_FROM && (
        <LengthSlider
          value={shown}
          isDragging={draft !== null}
          scale={scale}
          disabled={disabled}
          onDrag={drag}
          onEnd={(isTaken) => {
            if (draft === null) return;
            setDraft(null);
            if (isTaken) choose(draft);
            else setText(written);
          }}
          onStep={(step) => choose(steppedLength(scale, value, step))}
        />
      )}
      {note && <p>{note}</p>}
    </fieldset>
  );
}

interface LengthSliderProps {
  value: number;
  isDragging: boolean;
  scale: LengthScale;
  disabled: boolean;
  onDrag: (tokens: number) => void;
  /** Taken when the pointer is let go, not when something else ends it. */
  onEnd: (isTaken: boolean) => void;
  onStep: (step: 1 | -1) => void;
}

function LengthSlider({ value, isDragging, scale, disabled, onDrag, onEnd, onStep }: LengthSliderProps) {
  const at = placeOf(scale, value);
  const cap = isCapped(scale) && scale.possible ? placeOf(scale, scale.possible) : null;
  const along = (place: number) => `calc(${INSET}px + (100% - ${2 * INSET}px) * ${place})`;
  const memory = memoryWhenFull(scale, value);
  const move = (event: PointerEvent<HTMLDivElement>) => {
    const { left, width } = event.currentTarget.getBoundingClientRect();
    onDrag(lengthAt(scale, Math.min(Math.max((event.clientX - left - INSET) / (width - 2 * INSET), 0), 1)));
  };
  const onKeyDown = (event: KeyboardEvent) => {
    const step = ({ ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 } as const)[event.key as "ArrowUp"];
    if (!step || disabled) return;
    event.preventDefault();
    onStep(step);
  };
  return (
    <div className="pc-length-slide">
      <div
        className={isDragging ? "pc-length-line is-dragging" : "pc-length-line"}
        role="slider"
        tabIndex={disabled ? -1 : 0}
        aria-disabled={disabled}
        aria-label="Conversation length"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(at * 100)}
        aria-valuetext={[lengthWords(scale, value), memory && `needs ${memory} when full`].filter(Boolean).join(", ")}
        onKeyDown={onKeyDown}
        onPointerDown={(event) => {
          if (disabled) return;
          event.currentTarget.setPointerCapture(event.pointerId);
          move(event);
        }}
        onPointerMove={(event) => event.currentTarget.hasPointerCapture(event.pointerId) && move(event)}
        onPointerUp={() => onEnd(true)}
        onPointerCancel={() => onEnd(false)}
      >
        <i className="is-track" style={{ left: INSET, right: `calc(100% - ${along(cap ?? 1)})` }} />
        <i className="is-passed" style={{ left: INSET, right: `calc(100% - ${along(at)})` }} />
        {cap !== null && <i className="is-over" style={{ left: along(cap), right: INSET }} />}
        <b style={{ left: along(at) }} />
      </div>
      <div className="pc-length-ends" aria-hidden="true">
        <span>8K</span>
        {cap !== null && cap > 0 && scale.possible && <span style={{ left: `clamp(48px, ${along(cap)}, 100% - 58px)` }}>{lengthLabel(scale.possible)}</span>}
        <span>{lengthLabel(endOf(scale))}</span>
      </div>
    </div>
  );
}
