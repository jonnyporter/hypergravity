import { useEffect, useRef, useState, type ReactNode } from "react";
import { clock, count, parseTime } from "../../model/words";
import { HGMark, type MarkKind } from "../Icons";
import { Pill, Quiet } from "../mac";
import { names, Problem, Sideways } from "./parts";
import { Linked } from "./spots";
import { Screen } from "./words";

/** Words in which `code` stands in the letters of code. */
export function Marked({ text }: { text: string }) {
  const parts = text.split("`");
  // A mark without a second one is only a character.
  if (parts.length < 3 || parts.length % 2 === 0) return <>{text}</>;
  return <>{parts.map((part, index) => (index % 2 ? <code key={index}>{part}</code> : part))}</>;
}

/** A page about the work of a session: what there is to see, and below it what can be done. */
export function WorkPage({ scrolls = true, foot, children }: { scrolls?: boolean; foot?: ReactNode; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  const [goesOn, setGoesOn] = useState(false);
  const look = () => {
    const now = box.current;
    if (now) setGoesOn(scrolls && now.scrollHeight - now.scrollTop - now.clientHeight > 25);
  };
  useEffect(() => {
    look();
    const watch = new ResizeObserver(look);
    if (box.current) watch.observe(box.current);
    if (box.current?.firstElementChild) watch.observe(box.current.firstElementChild);
    return () => watch.disconnect();
  });
  return (
    <div className="side-page">
      <div ref={box} className={names("side-work", !scrolls && "is-still")} onScroll={look}>
        <div className="side-work-page">{children}</div>
      </div>
      <div className={names("side-foot", goesOn && "has-rule")}>{foot}</div>
    </div>
  );
}

/** The title of such a page and a quieter sentence below it. */
export function WorkHead({ title, note, since, isBad = false }: { title: string; note?: string | null; since?: string | null; isBad?: boolean }) {
  return (
    <header className="side-work-head">
      <h2 className={names("mac-title", isBad && "is-bad")}>
        <Marked text={title} />
        {since && <RunningClock since={since} />}
      </h2>
      {note && (
        <p>
          <Marked text={note} />
        </p>
      )}
    </header>
  );
}

export function RunningClock({ since }: { since: string }) {
  const start = parseTime(since)?.getTime();
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  return start === undefined ? null : <time className="side-clock">{clock((now - start) / 1000)}</time>;
}

/** One line of such a page: how it stands, what it is, and something at the right. */
export function WorkLine({ mark, title, note, isNoteCode = false, trailing, isStrong = false, hasRule = true }: {
  mark?: MarkKind;
  title: string;
  note?: string | null;
  isNoteCode?: boolean;
  trailing?: string | null;
  isStrong?: boolean;
  hasRule?: boolean;
}) {
  return (
    <div className={names("side-work-line", hasRule && "has-rule", mark === "done" && "is-over")}>
      {mark && <HGMark kind={mark} size={13} />}
      <div>
        <span className={isStrong ? "is-strong" : undefined}>
          <Marked text={title} />
        </span>
        {note && <small className={isNoteCode ? "is-code" : undefined}>{note}</small>}
      </div>
      {trailing && <span className="side-work-trailing">{trailing}</span>}
    </div>
  );
}

/** A few lines of code or output in full. */
export function CodeLines({ text }: { text: string }) {
  return (
    <pre className="side-snippet">
      <Linked text={text} />
    </pre>
  );
}

/** The output of a command. Its end says how it went, so that part is shown first. */
export function OutputBox({ text, limit = 12 }: { text: string; limit?: number }) {
  const [showsAll, setShowsAll] = useState(false);
  const lines = text.split(/\r\n|[\n\r]/);
  const isCut = !showsAll && lines.length > limit;
  return (
    <div className="side-box" role="group" aria-label={Screen.labelOutput}>
      {isCut && (
        <div className="side-box-more is-first">
          <Quiet onClick={() => setShowsAll(true)}>{Screen.labelShowAll2(count(lines.length, "line"))}</Quiet>
        </div>
      )}
      <Sideways>
        <pre className="side-output">
          <Linked text={isCut ? lines.slice(-limit).join("\n") : text} />
        </pre>
      </Sideways>
    </div>
  );
}

/** The button of such a page, with plain words beside it. */
export function WorkButtons({ children }: { children: ReactNode }) {
  return <div className="side-work-buttons">{children}</div>;
}

export function MainButton({ title, isFilled, disabled, onClick }: { title: string; isFilled: boolean; disabled?: boolean; onClick: () => void }) {
  return (
    <Pill filled={isFilled} disabled={disabled} onClick={onClick}>
      {title}
    </Pill>
  );
}

export function PlainButton({ title, disabled, isStrong = true, onClick }: { title: string; disabled?: boolean; isStrong?: boolean; onClick: () => void }) {
  return (
    <Quiet row className={isStrong ? "is-strong" : undefined} disabled={disabled} onClick={onClick}>
      {title}
    </Quiet>
  );
}

export function WorkProblem({ text }: { text: string }) {
  return (
    <div className="side-work-problem">
      <Problem text={text} />
    </div>
  );
}
