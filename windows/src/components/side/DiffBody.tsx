import { Fragment, memo, useMemo, useState, type ReactNode } from "react";
import { HGIconButton } from "../Icons";
import { Quiet } from "../mac";
import { CodeReader, languageOf, type CodeRun } from "./codeColors";
import { CommentDrafts } from "./comments";
import {
  anchorAt, anchorOf, bindParts, isAt, sideOf, splitRows,
  type ChangedFile, type CommentAnchor, type DiffLine, type DiffPlace, type FilePart, type LineComment, type SplitRow, type Target,
} from "./diff";
import { GrowingField, names, Problem, Sideways } from "./parts";
import { Changes, Review } from "./words";

export interface DiffActions {
  isInReach: boolean;
  drafts: CommentDrafts;
  busyParts?: Record<string, boolean>;
  onDiscard?: (part: FilePart) => void;
  onInclude?: (part: FilePart, included: boolean) => void;
  /** Each answers what went wrong, and then the draft stays open. */
  onCreate: (anchor: CommentAnchor, body: string) => Promise<string | null>;
  onUpdate: (comment: LineComment, body: string) => Promise<string | null>;
  onDelete: (comment: LineComment) => Promise<string | null>;
  /** Alt and a click on a line that is still in the file. */
  onWhyLine?: (line: number) => void;
}

/** Below this there is no room for two halves. */
export const SPLIT = 760;
const BLOCK = 120;
const noDrafts = new CommentDrafts();

interface DiffBodyProps {
  places: DiffPlace[];
  path: string;
  isSplit?: boolean;
  /** Only so many lines. */
  limit?: number;
  file?: ChangedFile;
  comments?: LineComment[];
  actions?: DiffActions;
  /** The line that the page scrolls to. */
  target?: Target | null;
  /** 14 in a box, else 20. */
  side?: number;
}

/** The lines of a change with what is said about them. `UnifiedDiffLines` and `SplitDiffLines` on the Mac. */
export function DiffBody({ places, path, isSplit = false, limit = Infinity, file, comments = [], actions, target, side = 20 }: DiffBodyProps) {
  const editing = (actions?.drafts ?? noDrafts).use((state) => state.editing);
  const editor = editing?.path === path ? editing : null;
  const { items, numberWidth } = useMemo(() => {
    const bound = file ? bindParts(places, file) : new Map<number, FilePart>();
    return layOut(places, isSplit, limit, path, bound, comments, editor, file !== undefined);
  }, [places, isSplit, limit, path, file, comments, editor]);
  const halves = isSplit ? (["old", "new"] as const) : (["all"] as const);

  return (
    <div className={names("side-diff", isSplit && "is-split")} style={{ ["--side" as string]: `${side}px`, ["--number" as string]: `${numberWidth}px`, gridTemplateRows: `repeat(${items.length}, auto)` }}>
      {items.map((item, index) => {
        const place = { gridRow: index + 1 };
        if (item.is === "rule") return <div key={item.key} className="side-diff-rule" style={place} />;
        if (item.is === "lines") return null;
        return (
          <div key={item.key} className="side-diff-over" style={place}>
            {item.is === "head" && <PartHead part={item.part} place={item.place} path={path} hasRule={index > 0} actions={actions} />}
            {item.is === "comment" && <CommentRow comment={item.comment} label={item.label} actions={actions} />}
            {item.is === "editor" && actions && <CommentEditor anchor={item.anchor} actions={actions} />}
          </div>
        );
      })}
      {halves.map((half) => (
        <Sideways key={half} className="side-diff-half" style={{ gridRow: `1 / span ${items.length}`, gridColumn: half === "new" ? 3 : 1 }}>
          {items.map((item, index) =>
            item.is === "lines" ? (
              <Lines key={item.key} rows={item.rows} half={half} row={index + 1} path={path} part={item.part} actions={actions} target={target?.path === path ? target : null} />
            ) : null
          )}
        </Sideways>
      ))}
    </div>
  );
}

type Item = { key: string } & (
  | { is: "rule" }
  | { is: "head"; part: FilePart; place: DiffPlace }
  | { is: "lines"; rows: SplitRow[]; part?: FilePart }
  | { is: "comment"; comment: LineComment; label: string }
  | { is: "editor"; anchor: CommentAnchor }
);

function layOut(
  places: DiffPlace[], isSplit: boolean, limit: number, path: string, bound: Map<number, FilePart>,
  comments: LineComment[], editor: CommentAnchor | null, isReviewed: boolean
): { items: Item[]; numberWidth: number } {
  const items: Item[] = [];
  const seen = new Set<string>();
  let isPlaced = false;
  let left = limit;
  let highest = 0;
  // Read as a whole, so that the numbers of the old side stay right in later places.
  const all = isSplit ? splitRows(places) : [];
  let from = 0;

  for (const place of places) {
    if (left <= 0) break;
    let rows: SplitRow[];
    if (isSplit) {
      if (all[from]?.isGap) from += 1;
      const end = all.findIndex((row, index) => index >= from && row.isGap);
      rows = all.slice(from, end < 0 ? undefined : end);
      from = end < 0 ? all.length : end;
    } else rows = place.lines.map((line) => ({ new: line }));
    rows = rows.slice(0, left);
    left -= rows.length;

    const part = bound.get(place.id);
    if (part) items.push({ is: "head", key: `head:${place.id}`, part, place });
    else if (items.length > 0) {
      if (isReviewed) items.push({ is: "rule", key: `rule:${place.id}` });
      else items.push({ is: "lines", key: `gap:${place.id}`, rows: [{ isGap: true }] });
    }
    if (editor && editor.line === undefined && part && editor.partId === part.id) {
      items.push({ is: "editor", key: "editor", anchor: editor });
      isPlaced = true;
    }
    let pending: SplitRow[] = [];
    const flush = () => {
      for (let start = 0; start < pending.length; start += BLOCK)
        items.push({ is: "lines", key: `lines:${place.id}:${items.length}`, rows: pending.slice(start, start + BLOCK), part });
      pending = [];
    };
    for (const row of rows) {
      pending.push(row);
      highest = Math.max(highest, row.old?.number ?? 0, row.new?.number ?? 0);
      const lines = [row.old?.kind === "removed" ? row.old : undefined, row.new].filter((line) => line !== undefined);
      const here = comments.filter((one) => !seen.has(one.id) && lines.some((line) => isAt(one, path, line)));
      const isEdited = !isPlaced && editor?.line !== undefined && lines.some((line) => line.number === editor.line && sideOf(line) === editor.side);
      if (here.length === 0 && !isEdited) continue;
      flush();
      for (const comment of here) {
        seen.add(comment.id);
        items.push({ is: "comment", key: comment.id, comment, label: Changes.comment });
      }
      if (isEdited) {
        items.push({ is: "editor", key: "editor", anchor: editor });
        isPlaced = true;
      }
    }
    flush();
  }
  for (const comment of comments)
    if (comment.path === path && !seen.has(comment.id) && limit === Infinity)
      items.push({ is: "comment", key: comment.id, comment, label: comment.line ? Changes.commentOnLine(comment.line) : Changes.comment });
  if (editor && !isPlaced) items.push({ is: "editor", key: "editor", anchor: editor });
  return { items, numberWidth: Math.max(42, String(highest).length * 8.4 + 12.6) };
}

const spoken = (line: DiffLine) => (line.kind === "added" ? Changes.added(line.text) : line.kind === "removed" ? Changes.removed(line.text) : line.text);
const isNew = (line: DiffLine) => sideOf(line) === "new" && line.number !== undefined;

/** Where a click on this side of a row leads. An unchanged line is the same one on both sides. */
function pointed(row: SplitRow, half: "old" | "new" | "all"): DiffLine | undefined {
  if (half !== "old") return row.new;
  return row.old?.kind === "context" ? row.new : row.old;
}

const Lines = memo(function Lines({ rows, half, row, path, part, actions, target }: {
  rows: SplitRow[];
  half: "old" | "new" | "all";
  row: number;
  path: string;
  part?: FilePart;
  actions?: DiffActions;
  target: Target | null;
}) {
  const code = useMemo(() => colored(rows, half, path), [rows, half, path]);
  const isTarget = ({ old, new: now }: SplitRow) => {
    if (!target?.line || half === "old") return false;
    if (target.side === "old") return (half === "all" ? now?.kind === "removed" && now.number : old?.number) === target.line;
    return now?.number === target.line && now.kind !== "removed";
  };
  return (
    <div className={names("side-lines", part?.excluded && "is-out")} style={{ gridRow: row, containIntrinsicBlockSize: `${rows.length * 21}px` }}>
      {rows.map((one, index) => {
        const line = half === "old" ? one.old : one.new;
        const click = pointed(one, half);
        const canOpen = actions && click && click.number !== undefined && click.kind !== "note";
        return (
          <div
            key={index}
            className={names("side-line", line && `is-${line.kind}`, one.isGap && "is-gap", !one.isGap && !line && "is-blank", canOpen && "can-open")}
            data-target={isTarget(one) || undefined}
            data-number={click && isNew(click) ? click.number : undefined}
            aria-label={line ? spoken(line) : undefined}
            onClick={canOpen ? (event) => {
              if (event.altKey && actions.onWhyLine) {
                if (isNew(click)) actions.onWhyLine(click.number!);
              } else if (window.getSelection()?.isCollapsed) {
                const anchor = anchorAt(path, click, part);
                if (anchor) actions.drafts.open(anchor);
              }
            } : undefined}
          >
            <span className="side-line-number">{line?.number ?? (one.isGap ? "···" : "")}</span>
            <span className="side-line-sign">{line?.kind === "added" ? "+" : line?.kind === "removed" ? "-" : ""}</span>
            <span className="side-line-text">{line ? <Runs runs={code[index]} /> : null}</span>
          </div>
        );
      })}
    </div>
  );
});

export function Runs({ runs }: { runs: CodeRun[] }): ReactNode {
  return runs.map((run, index) => (run.part ? <span key={index} className={`code-${run.part}`}>{run.text}</span> : <Fragment key={index}>{run.text}</Fragment>));
}

/** What changed is in color, what stands around it is quiet. Each side is read for itself. */
function colored(rows: SplitRow[], half: "old" | "new" | "all", path: string): CodeRun[][] {
  const language = languageOf(path);
  let [old, now] = [new CodeReader(language), new CodeReader(language)];
  return rows.map((row) => {
    const line = half === "old" ? row.old : row.new;
    if (row.isGap) [old, now] = [new CodeReader(language), new CodeReader(language)];
    if (!line) return [];
    const text = line.text.replace(/\t/g, "    ");
    if (line.kind === "added") return now.line(text);
    if (line.kind === "removed") return old.line(text);
    if (line.kind === "context") {
      old.line(text);
      now.line(text);
    }
    return [{ text }];
  });
}

/** "@@ -10,7 +10,9 @@ func parse()" says nothing to most people. This is the line where the part begins now, and what it stands in. */
function spotOf(header: string): { line?: number; inside: string } {
  const found = header.match(/^@@+\s*(.*?)\s@@+(.*)$/);
  if (!found) return { inside: header.trim() };
  const start = (sign: string) => Number(found[1].split(" ").reverse().find((one) => one.startsWith(sign))?.match(/\d+/)?.[0] ?? 0) || undefined;
  return { line: start("+") ?? start("-"), inside: found[2].trim() };
}

function PartHead({ part, place, path, hasRule, actions }: { part: FilePart; place: DiffPlace; path: string; hasRule: boolean; actions?: DiffActions }) {
  const spot = spotOf(part.header);
  const isBusy = actions?.busyParts?.[part.id] ?? false;
  return (
    <div className={names("side-part", hasRule && "has-rule")}>
      <div className="side-part-spot">
        {spot.line !== undefined && <span>{Review.noteOnLine(spot.line)}</span>}
        {part.excluded && <span className="is-out">{Changes.leftOutPart}</span>}
        {spot.inside && <code>{spot.inside}</code>}
      </div>
      {actions && (
        <div className="side-part-buttons">
          {actions.onDiscard && <HGIconButton icon="undo" size={16} label={Changes.takeBack} disabled={!actions.isInReach || isBusy} onClick={() => actions.onDiscard?.(part)} />}
          <HGIconButton icon="talk" size={16} label={Changes.comment} disabled={!actions.isInReach} onClick={() => actions.drafts.open(anchorOf(path, part, place.lines))} />
          {actions.onInclude && (
            <HGIconButton
              icon="check"
              size={16}
              label={part.excluded ? Changes.include : Changes.leaveOut}
              color={part.excluded ? "var(--hg-dim)" : "var(--hg-accent-text)"}
              disabled={!actions.isInReach || isBusy}
              onClick={() => actions.onInclude?.(part, part.excluded)}
            />
          )}
        </div>
      )}
    </div>
  );
}

function CommentEditor({ anchor, actions }: { anchor: CommentAnchor; actions: DiffActions }) {
  const { drafts, isInReach, onCreate } = actions;
  const { text, problem, isSaving } = drafts.of(anchor, drafts.use((state) => state));
  return (
    <div className="side-comment">
      {anchor.line !== undefined && <p>{Changes.commentOnLine(anchor.line)}</p>}
      <GrowingField
        most={6}
        autoFocus
        value={text}
        disabled={isSaving}
        placeholder={Changes.commentPlaceholder}
        aria-label={Changes.commentPlaceholder}
        onChange={(event) => drafts.type(anchor, event.target.value)}
        onEscape={() => drafts.cancel(anchor)}
      />
      {problem && <Problem text={problem} />}
      <div className="side-comment-buttons">
        <Quiet row tone="accent" className="is-strong" disabled={!isInReach || isSaving || !text.trim()} onClick={() => void drafts.save(anchor, onCreate)}>
          {isSaving ? Changes.commentSaving : Changes.commentSave}
        </Quiet>
        <Quiet row disabled={isSaving} onClick={() => drafts.cancel(anchor)}>{Changes.commentCancel}</Quiet>
      </div>
    </div>
  );
}

function CommentRow({ comment, label, actions }: { comment: LineComment; label: string; actions?: DiffActions }) {
  const [text, setText] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [isBusy, setBusy] = useState(false);
  const isInReach = actions?.isInReach ?? true;
  const run = async (work: () => Promise<string | null>) => {
    if (isBusy) return;
    setBusy(true);
    const failure = await work();
    setBusy(false);
    setProblem(failure);
    if (!failure) setText(null);
  };
  const close = () => {
    setText(null);
    setProblem(null);
  };
  if (text === null || !actions)
    return (
      <div className="side-comment">
        <button type="button" className="side-comment-text" disabled={!actions} title={actions && Changes.commentEditHint} onClick={() => setText(comment.body)}>
          <span>{label}</span>
          {comment.body}
        </button>
        {problem && <Problem text={problem} />}
      </div>
    );
  return (
    <div className="side-comment">
      <p>{label}</p>
      <GrowingField most={6} autoFocus value={text} disabled={isBusy} placeholder={Changes.commentPlaceholder} aria-label={Changes.commentPlaceholder} onChange={(event) => setText(event.target.value)} onEscape={close} />
      {problem && <Problem text={problem} />}
      <div className="side-comment-buttons">
        <Quiet row tone="accent" className="is-strong" disabled={!isInReach || isBusy || !text.trim()} onClick={() => void run(() => actions.onUpdate(comment, text.trim()))}>
          {isBusy ? Changes.commentSaving : Changes.commentSave}
        </Quiet>
        <Quiet row disabled={isBusy} onClick={close}>{Changes.commentCancel}</Quiet>
        <Quiet row tone="bad" disabled={!isInReach || isBusy} onClick={() => void run(() => actions.onDelete(comment))}>{Changes.commentRemove}</Quiet>
      </div>
    </div>
  );
}
