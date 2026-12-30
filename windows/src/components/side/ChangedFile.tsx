import { useState, type ReactNode } from "react";
import { openPath, openWindow, revealPath } from "../../api/native";
import { Chevron, Menu, MenuButton, Quiet, type MenuEntry } from "../mac";
import { diffOf, type ChangedFile } from "./diff";
import { copy, Counts, names, under } from "./parts";
import { Changes as Words, Docs, Files, Places, Screen, WhyLine } from "./words";

export const menuOf = (entries: Array<MenuEntry | false>) => entries.filter((entry): entry is MenuEntry => entry !== false);

/** One file of the changes: its name and how much, and open with the lines and what can be done with it. */
export function File({ file, folder, note, isBlocked = false, isOpen, isSplit, match, notes = [], isStale = false, onToggle, onMark, canMark, onWhy, whyKeys, sessionId, children }: {
  file: ChangedFile;
  folder: string;
  note: string;
  isBlocked?: boolean;
  isOpen: boolean;
  isSplit: boolean;
  /** The first line that holds the words one looks for. */
  match?: string | null;
  notes?: { line?: number | null; text: string }[];
  isStale?: boolean;
  onToggle: () => void;
  onMark?: (fine: boolean) => void;
  canMark?: boolean;
  onWhy?: () => void;
  whyKeys: string;
  sessionId: string;
  children: ReactNode;
}) {
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const diff = diffOf(file.diff);
  const path = under(folder, file.path);
  const isDeleted = file.status.includes("D");
  const isFine = file.is_fine === true;
  const docs = file.doc_diff ?? [];
  const markWords = isFine ? Words.unmark : Words.fine;
  const main = menuOf([
    onMark !== undefined && { title: markWords, disabled: !canMark, onChoose: () => onMark(!isFine) },
    !isDeleted && { title: Screen.labelOpen, onChoose: () => void openWindow("file", { id: sessionId, path, line: diff.firstLine }) },
    { title: Files.copyPath, icon: "copy", onChoose: () => copy(path) },
    diff.places.length > 0 && { title: Screen.labelCopyChanges, icon: "copy", onChoose: () => copy(file.diff) },
  ]);
  const more = isDeleted
    ? []
    : menuOf([
        onWhy !== undefined && { title: WhyLine.menuItem, keys: whyKeys, onChoose: onWhy },
        { title: Files.openOutside, onChoose: () => void openPath(path) },
        { title: Screen.labelShowInFinder, onChoose: () => void revealPath(path) },
      ]);
  return (
    <article data-file={file.path}>
      <div className="side-file-row">
        <button
          type="button"
          aria-expanded={isOpen}
          onClick={onToggle}
          onContextMenu={(event) => {
            event.preventDefault();
            setMenu({ x: event.clientX, y: event.clientY });
          }}
        >
          <span className="side-file-chevron"><Chevron to={isOpen ? "down" : "forward"} width={isOpen ? 9 : 4.5} /></span>
          <span className="side-file-words">
            <code className={names("side-path", isFine && "is-muted")} title={file.path}><bdi>{file.path}</bdi></code>
            <span className={isBlocked ? "is-bad" : undefined}>{note}</span>
            {match && <code className="is-dim">{match}</code>}
          </span>
          <Counts added={diff.added} removed={diff.removed} />
        </button>
        {onMark && !isOpen && <Quiet row disabled={!canMark} onClick={() => onMark(!isFine)}>{markWords}</Quiet>}
      </div>
      {isOpen && (
        <>
          {notes.length > 0 && (
            <div className="side-file-notes">
              {notes.map((one, index) => <p key={index} className={names("side-note", isStale && "is-stale")}>{one.line ? Screen.labelLine(String(one.line), one.text) : one.text}</p>)}
            </div>
          )}
          {docs.length > 0 && (
            <div className="side-file-notes is-doc">
              {docs.map((line, index) => <p key={index}>{line}</p>)}
              {(file.doc_diff_more ?? 0) > 0 && <p>{Docs.moreDiffLines(file.doc_diff_more!)}</p>}
            </div>
          )}
          {diff.places.length > 0 ? <div className={names("side-file-code", isSplit && "is-split")}>{children}</div> : docs.length === 0 && <p className="side-note side-line-pad">{Screen.labelNoLineChangesToShowForThis}</p>}
          <div className="side-file-buttons">
            {main.map((entry) => entry !== "line" && <Quiet key={entry.title} icon={entry.icon} disabled={entry.disabled} onClick={entry.onChoose}>{entry.title}</Quiet>)}
            {more.length > 0 && <MenuButton label={Places.moreActions} entries={more} />}
          </div>
        </>
      )}
      <Menu at={menu} entries={[...main, ...more]} onClose={() => setMenu(null)} />
    </article>
  );
}
