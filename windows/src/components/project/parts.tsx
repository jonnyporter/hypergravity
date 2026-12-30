import { useEffect, useLayoutEffect, useRef, useState, type ReactNode, type TextareaHTMLAttributes } from "react";
import { number } from "../../model/words";
import { StatusMark, type StatusMarkKind } from "../Icons";
import { ChoiceMark } from "../mac";
import { Marked } from "../SessionRow";
import "../../styles/project.css";

/** The parts of a page of work, from `WorkPage.swift`. */

/** The large title of a page and one line below it. */
export function WorkHead({ title, note, isLooking = false }: { title: string; note?: string | null; isLooking?: boolean }) {
  return (
    <header className="project-head">
      <h1>
        {isLooking && <StatusMark kind="working" size={18} spinner />}
        <span>
          <Marked text={title} />
        </span>
      </h1>
      {note && (
        <p>
          <Marked text={note} />
        </p>
      )}
    </header>
  );
}

/** The heading of a part, with a quiet button at its end. */
/** Puts the keyboard on the last answer of a sheet once it is open. The browser would take its first control. */
export function useAnswer() {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => box.current?.querySelector<HTMLElement>(".project-answers > :last-child")?.focus(), []);
  return box;
}

export function SectionLabel({ children, trailing }: { children: ReactNode; trailing?: ReactNode }) {
  return (
    <div className="project-label">
      <h2>{children}</h2>
      {trailing}
    </div>
  );
}

export function Section({ label, trailing, space, children }: { label: ReactNode; trailing?: ReactNode; space?: number; children: ReactNode }) {
  return (
    <section className="project-section" style={space === undefined ? undefined : { marginTop: space }}>
      <SectionLabel trailing={trailing}>{label}</SectionLabel>
      {children}
    </section>
  );
}

export interface WorkLineProps {
  title: ReactNode;
  note?: ReactNode;
  mark?: StatusMarkKind;
  trailing?: ReactNode;
  /** The note is a command. */
  isCode?: boolean;
  isStrong?: boolean;
  tone?: "bad";
  /** What stands beside the words and is not part of the button. */
  children?: ReactNode;
  onOpen?: () => void;
}

/** One thing in a list: a mark, what it is, and how it stands. */
export function WorkLine({ title, note, mark, trailing, isCode = false, isStrong = false, tone, children, onOpen }: WorkLineProps) {
  const words = (
    <>
      {mark && <StatusMark kind={mark} size={13} />}
      <span className="project-line-words">
        <span className={`project-line-title ${isStrong ? "is-strong" : ""} ${mark === "done" ? "is-muted" : ""}`}>{title}</span>
        {note != null && note !== "" && <span className={`project-line-note ${isCode ? "is-code" : ""} ${tone ? `is-${tone}` : ""}`}>{note}</span>}
      </span>
      {trailing != null && <span className="project-line-end">{trailing}</span>}
    </>
  );
  return (
    <div className="project-line">
      {onOpen ? (
        <button type="button" className="project-line-main" onClick={onOpen}>
          {words}
        </button>
      ) : (
        <div className="project-line-main">{words}</div>
      )}
      {children}
    </div>
  );
}

export function Problem({ text }: { text: string }) {
  return (
    <p className="project-problem" role="alert">
      {text}
    </p>
  );
}

export function Note({ children }: { children: ReactNode }) {
  return <p className="project-note">{children}</p>;
}

/** Something is being read. */
export function Waiting({ text, size = 16 }: { text: string; size?: number }) {
  return (
    <div className="project-waiting" role="status">
      <StatusMark kind="working" size={size} spinner />
      <span>{text}</span>
    </div>
  );
}

/** Two choices or more, of which one or several are on, in the size of a page of work. */
export function PickRow({ title, note, isOn, isOne = false, disabled = false, onPick }: { title: string; note?: string; isOn: boolean; isOne?: boolean; disabled?: boolean; onPick: () => void }) {
  return (
    <button type="button" role={isOne ? "radio" : "checkbox"} aria-checked={isOn} disabled={disabled} className="project-pick" onClick={onPick}>
      <ChoiceMark isOn={isOn} size={18} />
      <span className="project-line-words">
        <span className={`project-pick-title ${isOn ? "is-strong" : ""}`}>{title}</span>
        {note && <span className="project-line-note">{note}</span>}
      </span>
    </button>
  );
}

/** One field for one line or for several, up to `most`. */
export function TextField({ most = 1, isMono = false, value, onEnter, ...rest }: { most?: number; isMono?: boolean; onEnter?: () => void } & TextareaHTMLAttributes<HTMLTextAreaElement>) {
  const field = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => {
    const box = field.current;
    if (!box) return;
    box.style.height = "0";
    // Its border counts as well, or a single line would scroll.
    box.style.height = `${box.scrollHeight + box.offsetHeight - box.clientHeight}px`;
  }, [value]);
  return (
    <textarea
      {...rest}
      ref={field}
      rows={1}
      value={value}
      spellCheck={false}
      autoComplete="off"
      className={`project-field ${isMono ? "is-mono" : ""}`}
      style={{ "--most": most } as React.CSSProperties}
      onKeyDown={(event) => {
        if (event.key !== "Enter" || event.nativeEvent.isComposing || (most > 1 && !onEnter)) return;
        event.preventDefault();
        onEnter?.();
      }}
    />
  );
}

export function Counts({ added, removed }: { added: number; removed: number }) {
  return (
    <span className="project-counts" aria-label={`${number(added)} added, ${number(removed)} removed`}>
      {(added > 0 || removed === 0) && <span className="is-added">+{added}</span>}
      {removed > 0 && <span className="is-removed">-{removed}</span>}
    </span>
  );
}

/** A page of the panel with its buttons below. A line shows that the page goes on behind them. */
export function PanelPage({ foot, children }: { foot?: ReactNode; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  const [goesOn, setGoesOn] = useState(false);
  const look = () => {
    const now = box.current;
    if (now) setGoesOn(now.scrollHeight - now.scrollTop - now.clientHeight > 25);
  };
  useLayoutEffect(() => {
    look();
    const watch = new ResizeObserver(look);
    if (box.current) watch.observe(box.current);
    return () => watch.disconnect();
  }, [children]);
  return (
    <div className="project-panel">
      <div ref={box} className="project-panel-page" onScroll={look}>
        <div>{children}</div>
      </div>
      {foot && <footer className={goesOn ? "has-rule" : ""}>{foot}</footer>}
    </div>
  );
}
