import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { ChoiceMark } from "../mac";
import { endOf, fits, isCapped, lengthAt, lengthLabel, lengthWords, memoryWhenFull, placeOf, quickLengths, readLength, settled, steppedLength, type LengthScale } from "./lengths";

const INSET = 11;

/** How much a model on this PC can keep in mind: typed, by itself, one of the usual sizes, or anything between them. */
export function LengthPanel({ value, scale, onChange }: { value: number; scale: LengthScale; onChange: (tokens: number) => void }) {
  const [text, setText] = useState(value ? lengthLabel(value) : "");
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (document.activeElement !== field.current) setText(value ? lengthLabel(value) : "");
  }, [value]);

  const choose = (tokens: number) => onChange(settled(scale, tokens));
  const takeText = () => {
    const read = text.trim() ? readLength(text) : 0;
    if (read === null) setText(value ? lengthLabel(value) : "");
    else {
      choose(read);
      setText(read ? lengthLabel(settled(scale, read)) : "");
    }
  };
  const most = scale.possible;
  const memory = memoryWhenFull(scale, value);
  const note = scale.most === null
    ? "This model doesn’t list a limit."
    : isCapped(scale) && most !== null && (value || (scale.automatic ?? 0)) >= most
      ? `Up to ${lengthLabel(most)} fits on this computer with this model.`
      : memory && `Needs ${memory} of memory when full.`;

  return (
    <div className="pick-length">
      <div className="pick-length-head">
        <span>Conversation length</span>
        <input
          ref={field}
          value={text}
          placeholder={scale.automatic ? lengthLabel(scale.automatic) : ""}
          aria-label="Conversation length"
          spellCheck={false}
          onChange={(event) => setText(event.target.value)}
          onBlur={takeText}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              takeText();
            } else if (event.key === "ArrowUp" || event.key === "ArrowDown") {
              event.preventDefault();
              const next = settled(scale, steppedLength(scale, value, event.key === "ArrowUp" ? 1 : -1));
              onChange(next);
              setText(lengthLabel(next));
            }
          }}
        />
      </div>
      <button type="button" className="pick-length-auto" role="radio" aria-checked={!value} onClick={() => choose(0)}>
        <ChoiceMark isOn={!value} />
        <span>
          <b>Automatic</b>
          {scale.automatic && <small>{lengthLabel(scale.automatic)} with this model</small>}
        </span>
      </button>
      <div className="pick-length-sizes" role="radiogroup" aria-label="Conversation length">
        {quickLengths(scale).map((size) => (
          <button key={size} type="button" role="radio" aria-checked={value === size} disabled={!fits(scale, size)} onClick={() => choose(size)}>
            {lengthLabel(size)}
          </button>
        ))}
      </div>
      {endOf(scale) >= 16_384 && <LengthSlider value={value} scale={scale} onChange={choose} />}
      {note && <p className="pick-length-note">{note}</p>}
    </div>
  );
}

function LengthSlider({ value, scale, onChange }: { value: number; scale: LengthScale; onChange: (tokens: number) => void }) {
  const at = placeOf(scale, value);
  const cap = isCapped(scale) && scale.possible !== null ? placeOf(scale, scale.possible) : null;
  const drag = (event: PointerEvent<HTMLDivElement>) => {
    const { left, width } = event.currentTarget.getBoundingClientRect();
    onChange(lengthAt(scale, Math.min(Math.max((event.clientX - left - INSET) / (width - 2 * INSET), 0), 1)));
  };
  const onKeyDown = (event: KeyboardEvent) => {
    const step = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[event.key] as 1 | -1 | undefined;
    if (!step) return;
    event.preventDefault();
    event.stopPropagation();
    onChange(steppedLength(scale, value, step));
  };
  return (
    <div className="pick-length-slide">
      <div
        className="pick-length-line"
        role="slider"
        tabIndex={0}
        aria-label="Conversation length"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(at * 100)}
        aria-valuetext={lengthWords(scale, value)}
        onKeyDown={onKeyDown}
        onPointerDown={(event) => {
          event.currentTarget.setPointerCapture(event.pointerId);
          drag(event);
        }}
        onPointerMove={(event) => event.currentTarget.hasPointerCapture(event.pointerId) && drag(event)}
      >
        <i className="pick-length-all" style={{ width: `${(cap ?? 1) * 100}%` }} />
        {cap !== null && <i className="pick-length-over" style={{ left: `${cap * 100}%` }} />}
        <i className="pick-length-passed" style={{ width: `${at * 100}%` }} />
        <i className="pick-length-knob" style={{ left: `${at * 100}%` }} />
      </div>
      <div className="pick-length-ends" aria-hidden="true">
        <span>8K</span>
        {cap !== null && cap > 0.12 && cap < 0.88 && scale.possible && <span className="is-cap" style={{ left: `${cap * 100}%` }}>{lengthLabel(scale.possible)}</span>}
        <span>{lengthLabel(endOf(scale))}</span>
      </div>
    </div>
  );
}
