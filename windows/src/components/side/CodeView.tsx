import { memo, useEffect, useLayoutEffect, useReducer, useRef, useState, type KeyboardEvent } from "react";
import { HGIconButton } from "../Icons";
import type { CodeRun } from "./codeColors";
import { splitUnseen, type FileTarget, type FileText, type LineState } from "./fileText";
import type { FileWork } from "./openFiles";
import { names } from "./parts";
import { moved, movedRange, type TextRange } from "./textChanges";
import { Preview, Screen } from "./words";

const PITCH = 20;
const TOP = 8;
/** Lines above and below the ones in sight, so that quick scrolling shows no gaps. */
const SPARE = 20;
export const isProse = (path: string) => /\.(md|markdown|txt|text|rst)$/i.test(path);

/**
 * The text of a file to read and to type in, with its colors and what changed since the last commit.
 * The letters that one sees lie over a field in which the same letters are clear.
 */
export function CodeView({ work, file, path, canType, label, target, onOrigin }: {
  work: FileWork;
  file: FileText;
  path: string;
  canType: boolean;
  label: string;
  target: FileTarget | null;
  /** Alt with a click asks why a line is there. */
  onOrigin?: (line: number) => void;
}) {
  const wraps = isProse(path);
  const page = useRef<HTMLDivElement>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  const before = useRef<TextRange>({ at: 0, length: 0 });
  const [, draw] = useReducer((count: number) => count + 1, 0);
  const [seen, setSeen] = useState({ from: 0, to: 80 });
  const [caret, setCaret] = useState(0);
  /** A place that was jumped to shines up for a moment. One that was found keeps its color. */
  const [flash, setFlash] = useState<{ range: TextRange; turn: number; stays?: boolean } | null>(null);
  const [isFinding, setFinding] = useState(false);

  const look = () => {
    const box = page.current!;
    const from = Math.max(0, Math.floor((box.scrollTop - TOP) / PITCH) - SPARE);
    const to = Math.ceil((box.scrollTop + box.clientHeight) / PITCH) + SPARE;
    setSeen((now) => (now.from === from && now.to === to ? now : { from, to }));
  };
  const selected = (): TextRange => ({ at: area.current!.selectionStart, length: area.current!.selectionEnd - area.current!.selectionStart });
  const select = ({ at, length }: TextRange) => {
    area.current!.setSelectionRange(at, at + length);
    before.current = { at, length };
    setCaret(file.lineAt(at));
  };
  const topOf = (line: number) => (wraps ? (page.current!.querySelector<HTMLElement>(`[data-line="${line}"]`)?.offsetTop ?? 0) : TOP + line * PITCH);
  const show = (range: TextRange) => {
    const box = page.current!;
    const top = topOf(file.lineAt(range.at));
    if (top < box.scrollTop || top + PITCH > box.scrollTop + box.clientHeight) box.scrollTop = top - Math.round(box.clientHeight / 3);
    if (!wraps) {
      const letter = box.querySelector<HTMLElement>(".side-code-probe")!.offsetWidth / 10;
      const left = (range.at - file.starts[file.lineAt(range.at)]) * letter;
      const room = box.clientWidth - box.querySelector<HTMLElement>(".side-code-gutter")!.offsetWidth - 40;
      if (left < box.scrollLeft) box.scrollLeft = Math.max(0, left - 40);
      else if (left > box.scrollLeft + room) box.scrollLeft = left - room / 2;
    }
  };

  useLayoutEffect(() => {
    const [field, box] = [area.current!, page.current!];
    field.value = file.text;
    const { reading } = work;
    if (reading) {
      field.setSelectionRange(reading.from, reading.to);
      box.scrollTo(reading.left, reading.top);
      setCaret(file.lineAt(reading.from));
    }
    look();
    const watch = new ResizeObserver(look);
    watch.observe(box);
    const off = file.subscribe((changes, selection) => {
      if (changes) {
        const line = Math.min(Math.max(0, Math.floor((box.scrollTop - TOP) / PITCH)), file.count - 1);
        const range = movedRange(changes, selected());
        const oldTop = topPlace;
        field.value = file.text;
        select(selection ?? range);
        if (selection) show(selection);
        else if (!wraps && oldTop !== null) box.scrollTop += (file.lineAt(moved(changes, oldTop, false)) - line) * PITCH;
      }
      topPlace = placeOfTop();
      if (changes) setFlash((now) => (now?.stays ? null : now));
      draw();
    });
    const placeOfTop = () => file.starts[Math.min(Math.max(0, Math.floor((box.scrollTop - TOP) / PITCH)), file.count - 1)] ?? null;
    let topPlace: number | null = placeOfTop();
    const remember = () => (topPlace = placeOfTop());
    box.addEventListener("scroll", remember, { passive: true });
    return () => {
      const { at, length } = selected();
      work.reading = { from: at, to: at + length, top: box.scrollTop, left: box.scrollLeft };
      file.composing(false);
      box.removeEventListener("scroll", remember);
      watch.disconnect();
      off();
    };
  }, [file]);

  useEffect(() => {
    if (!target) return;
    work.set({ target: null });
    if (target.line !== undefined || target.word) {
      const range = file.rangeOf(target);
      select({ at: range.at, length: 0 });
      show(range);
      if (range.length) setFlash((now) => ({ range, turn: (now?.turn ?? 0) + 1 }));
    }
    area.current?.focus({ preventScroll: true });
  }, [target]);

  /** Writes letters in place of others, as if somebody had typed them. */
  const put = (range: TextRange, text: string) => {
    const [field, now] = [area.current!, selected()];
    file.type(file.text.slice(0, range.at) + text + file.text.slice(range.at + range.length), now);
    field.value = file.text;
    select({ at: range.at + text.length, length: 0 });
    show({ at: range.at + text.length, length: 0 });
  };
  const press = (event: KeyboardEvent) => {
    if (event.nativeEvent.isComposing) return;
    const isControl = (event.ctrlKey || event.metaKey) && !event.altKey;
    const key = event.key.toLowerCase();
    if (isControl && key === "f" && !event.shiftKey) setFinding(true);
    else if (!canType) return;
    else if (isControl && (key === "z" || key === "y")) file.step(key === "z" && !event.shiftKey);
    else if (isControl || event.altKey) return;
    else if (event.key === "Tab") {
      const range = selected();
      const lines = file.indentLines(range, event.shiftKey);
      if (lines) {
        file.type(lines.text, range);
        area.current!.value = file.text;
        select(lines.selection);
      } else if (!event.shiftKey) put(range, file.tab(range.at));
    } else if (event.key === "Enter") put(selected(), file.newLine(selected().at));
    else if (event.key === "Backspace" && !event.shiftKey) {
      const { at, length } = selected();
      const count = length ? null : file.stepBack(at);
      if (!count) return;
      put({ at: at - count, length: count }, "");
    } else return;
    event.preventDefault();
    event.stopPropagation();
  };
  useEffect(() => {
    // The menu of the system takes back what the field remembers. The file remembers more.
    const field = area.current!;
    const own = (event: InputEvent) => {
      before.current = selected();
      if (event.inputType !== "historyUndo" && event.inputType !== "historyRedo") return;
      event.preventDefault();
      file.step(event.inputType === "historyUndo");
    };
    field.addEventListener("beforeinput", own);
    return () => field.removeEventListener("beforeinput", own);
  }, [file]);

  const click = (event: React.MouseEvent) => {
    if (!event.altKey || !onOrigin) return;
    onOrigin(file.lineAt(area.current!.selectionStart) + 1);
  };
  const chosen = useRef<number | null>(null);
  const chooseLines = (line: number, isStart: boolean) => {
    if (isStart) chosen.current = line;
    const [from, to] = [Math.min(chosen.current ?? line, line), Math.max(chosen.current ?? line, line)];
    select({ at: file.starts[from], length: (file.starts[to + 1] ?? file.text.length) - file.starts[from] });
    area.current!.focus({ preventScroll: true });
  };

  const [from, to] = wraps ? [0, file.count] : [Math.min(seen.from, file.count), Math.min(seen.to, file.count)];
  const digits = Math.max(3, String(file.count).length);
  const flashLine = flash ? file.lineAt(flash.range.at) : -1;
  const lines = [];
  for (let line = from; line < to; line += 1) {
    lines.push(
      <Line
        key={line}
        line={line}
        text={file.line(line)}
        runs={file.runs(line)}
        top={wraps ? null : TOP + line * PITCH}
        state={file.states[line]}
        gap={file.gaps.has(line) ? "above" : line === file.count - 1 && file.gaps.has(line + 1) ? "below" : null}
        isCurrent={line === caret}
        flash={line === flashLine ? { from: flash!.range.at - file.starts[line], length: flash!.range.length, turn: flash!.turn, stays: flash!.stays } : null}
        onNumber={(event) => {
          if (event.type === "mousemove" && event.buttons !== 1) return;
          event.preventDefault();
          if (event.altKey && onOrigin) return void (event.type === "mousedown" && onOrigin(line + 1));
          chooseLines(line, event.type === "mousedown");
        }}
      />
    );
  }
  return (
    <div className="side-code-page">
      {isFinding && (
        <FindBar
          file={file}
          start={() => selected()}
          onShow={(range) => {
            select(range);
            show(range);
            setFlash((now) => ({ range, turn: (now?.turn ?? 0) + 1, stays: true }));
          }}
          onClose={() => {
            setFinding(false);
            setFlash(null);
            area.current?.focus({ preventScroll: true });
          }}
        />
      )}
      <div ref={page} className={names("side-code", wraps && "is-wrapped")} style={{ "--side-digits": digits } as React.CSSProperties} onScroll={look} onClick={click}>
        <div className="side-code-sheet" style={wraps ? undefined : { height: file.count * PITCH + 2 * TOP, minWidth: `calc(var(--side-gutter) + ${widthOf(file)}ch + 24px)` }}>
          <textarea
            ref={area}
            aria-label={label}
            readOnly={!canType}
            spellCheck={false}
            autoComplete="off"
            autoCorrect="off"
            autoCapitalize="off"
            wrap={wraps ? "soft" : "off"}
            onKeyDown={press}
            onChange={(event) => {
              file.type(event.target.value, before.current);
              setCaret(file.lineAt(event.target.selectionStart));
            }}
            onSelect={() => setCaret(file.lineAt(area.current!.selectionStart))}
            onCompositionStart={() => file.composing(true)}
            onCompositionEnd={() => file.composing(false)}
            onBlur={() => work.save()}
          />
          <div className="side-code-lines" aria-hidden="true">
            {!wraps && <i className="side-code-gutter" />}
            {lines}
            <span className="side-code-probe">0000000000</span>
          </div>
        </div>
      </div>
    </div>
  );
}

/** The width of the longest line in letters. A tab takes up to four, and letters of the far East take two. */
export function widthOf(file: FileText): number {
  let longest = 0;
  for (let line = 0; line < file.count; line += 1) {
    if (file.endOf(line) - file.starts[line] <= longest / 4) continue;
    const text = file.line(line);
    longest = Math.max(longest, text.length + 3 * (text.split("\t").length - 1) + (text.match(/[\u1100-\u{3ffff}]/gu)?.length ?? 0));
  }
  return longest;
}

interface LineProps {
  line: number;
  text: string;
  runs: CodeRun[];
  top: number | null;
  state: LineState;
  gap: "above" | "below" | null;
  isCurrent: boolean;
  flash: { from: number; length: number; turn: number; stays?: boolean } | null;
  onNumber: (event: React.MouseEvent) => void;
}

const Line = memo(
  function Line({ line, text, runs, top, state, gap, isCurrent, flash, onNumber }: LineProps) {
    return (
      <div className="side-code-line" data-line={line} data-number={line + 1} style={top === null ? undefined : { top }}>
        <span className={names("side-code-number", isCurrent && "is-current", state !== "same" && `is-${state}`, gap && `has-gap-${gap}`)} onMouseDown={onNumber} onMouseMove={onNumber}>
          {line + 1}
        </span>
        <span className="side-code-text">
          {runs.map((run, index) => (
            <span key={index} className={run.part && `code-${run.part}`}>
              {splitUnseen(run.text).map((piece, at) => (piece.isUnseen ? <i key={at} className="side-code-unseen">{piece.text}</i> : piece.text))}
            </span>
          ))}
          {flash && (
            <span key={flash.turn} className={names("side-code-flash", flash.stays && "is-found")}>
              {text.slice(0, flash.from)}
              <mark>{text.slice(flash.from, flash.from + flash.length)}</mark>
            </span>
          )}
        </span>
      </div>
    );
  },
  (a, b) =>
    a.line === b.line && a.text === b.text && a.top === b.top && a.state === b.state && a.gap === b.gap && a.isCurrent === b.isCurrent && a.flash?.turn === b.flash?.turn &&
    a.runs.length === b.runs.length && a.runs.every((run, index) => run.text === b.runs[index].text && run.part === b.runs[index].part)
);

/** Finds words in the open file. */
function FindBar({ file, start, onShow, onClose }: { file: FileText; start: () => TextRange; onShow: (range: TextRange) => void; onClose: () => void }) {
  const [begin] = useState(start);
  const [words, setWords] = useState(() => (begin.length && begin.length < 200 ? file.text.slice(begin.at, begin.at + begin.length) : ""));
  const [at, setAt] = useState(begin.at);
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => field.current?.select(), []);
  const places: number[] = [];
  if (words) {
    const [text, wanted] = [file.text.toLowerCase(), words.toLowerCase()];
    for (let place = text.indexOf(wanted); place >= 0 && places.length < 9999; place = text.indexOf(wanted, place + wanted.length)) places.push(place);
  }
  const index = places.findIndex((place) => place >= at);
  const current = places.length ? (index < 0 ? 0 : index) : -1;
  const go = (step: number) => {
    if (!places.length) return;
    const place = places[(current + step + places.length) % places.length];
    setAt(place);
    onShow({ at: place, length: words.length });
  };
  useEffect(() => {
    if (current >= 0) onShow({ at: places[current], length: words.length });
  }, [words]);
  return (
    <div className="side-code-find" role="search">
      <input
        ref={field}
        value={words}
        placeholder={Preview.findPlaceholder}
        aria-label={Preview.find}
        spellCheck={false}
        onChange={(event) => setWords(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter") go(event.shiftKey ? -1 : 1);
          else if (event.key === "Escape") onClose();
          else return;
          event.preventDefault();
          event.stopPropagation();
        }}
      />
      {words && <span aria-live="polite">{places.length ? Screen.labelOf2(String(current + 1), String(places.length)) : Preview.noMatches}</span>}
      <HGIconButton icon="up" label={Preview.previousMatch} shortcut="Shift+Enter" disabled={!places.length} onClick={() => go(-1)} />
      <HGIconButton icon="down" label={Preview.nextMatch} shortcut="Enter" disabled={!places.length} onClick={() => go(1)} />
      <HGIconButton icon="close" label={Preview.closeFind} shortcut="Esc" onClick={onClose} />
    </div>
  );
}
