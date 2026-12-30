import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import { api } from "../../api/client";
import { openWindow, revealPath } from "../../api/native";
import { wordsOf } from "../../state/app";
import { openFile } from "../../state/window";
import type { PlaceTarget } from "../../types/hypergravity";
import type { IconName } from "../../graphics/iconPaths";
import { HGIcon } from "../Icons";
import { Chevron, Menu, Pill, Quiet, type MenuEntry } from "../mac";
import { act as open } from "../project/outside";
import { FileNotice } from "./FileNotice";
import { fileActions } from "./FilePage";
import { isMissingRoute, lookForDropped, useDropped } from "./openFiles";
import { CloseButton, copy, names, under } from "./parts";
import { Docs, Files, Models, Screen } from "./words";

interface Entry {
  name: string;
  path: string;
  is_folder?: boolean;
  is_ignored?: boolean;
  state?: "new" | "changed" | null;
}

interface Row {
  file: Entry;
  depth: number;
}

interface Found {
  path: string;
  /** The places of the letters that matched. */
  at?: number[];
}

/** The folders of a place that are open, also for the next time that the list is shown. */
interface Tree {
  open: Set<string>;
  entries: Map<string, Entry[]>;
}

const trees = new Map<string, Tree>();

function rowsOf({ open, entries }: Tree, folder = "", depth = 0): Row[] {
  return (entries.get(folder) ?? []).flatMap((file) => [{ file, depth }, ...(file.is_folder && open.has(file.path) ? rowsOf({ open, entries }, file.path, depth + 1) : [])]);
}

const KINDS: Array<[RegExp, IconName]> = [
  [/\.(docx?|odt|pages|rtf|txt|md|markdown|epub|pdf)$/i, "document"],
  [/\.(xlsx?|ods|numbers|csv|tsv)$/i, "table"],
  [/\.(pptx?|odp|key)$/i, "slides"],
  [/\.(png|jpe?g|gif|webp|heic|tiff?|bmp|svg)$/i, "picture"],
  [/\.html?$/i, "browser"],
  [/\.(mp3|m4a|wav|aac|flac|aiff|ogg)$/i, "speak"],
  [/\.(mp4|mov|m4v|webm|mkv)$/i, "play"],
  [/\.(zip|tar|gz|tgz|7z|dmg)$/i, "archive"],
];
const iconOf = (file: Entry): IconName => (file.is_folder ? "folder" : (KINDS.find(([ends]) => ends.test(file.name))?.[1] ?? "file"));

type Naming = { is: "file" | "folder" | "rename"; path: string };

/**
 * All files of a place, folder by folder, and a field to find one by its name. Arrows walk
 * through it, Enter opens.
 */
export function FileList({ place, folder }: { place: PlaceTarget; folder: string }) {
  const key = place.session ?? place.project!;
  if (!trees.has(key)) trees.set(key, { open: new Set(), entries: new Map() });
  const tree = trees.get(key)!;
  const [rows, setRows] = useState<Row[] | null>(() => (tree.entries.has("") ? rowsOf(tree) : null));
  const [treeProblem, setTreeProblem] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const words = search.trim();
  const [found, setFound] = useState<{ query: string; files: Found[]; problem: string | null } | null>(null);
  const [tries, setTries] = useState(0);
  const [chosen, setChosen] = useState<string | null>(null);
  const [naming, setNaming] = useState<Naming | null>(null);
  const [trashed, setTrashed] = useState<{ name: string; undo: string } | null>(null);
  const [menu, setMenu] = useState<{ x: number; y: number; row: Entry } | null>(null);
  const list = useRef<HTMLDivElement>(null);
  const dropped = useDropped(place);

  const read = useCallback(async (path: string) => {
    const { entries } = await api.listFiles(place, path);
    tree.entries.set(path, entries as unknown as Entry[]);
  }, [key]);
  const load = useCallback(async () => {
    try {
      await read("");
      setTreeProblem(null);
    } catch (error) {
      if (!tree.entries.has("")) return setTreeProblem(isMissingRoute(error) ? Docs.updateMacForFiles : wordsOf(error));
    }
    // A folder that is gone, or has another name now, is not open any more.
    for (const path of [...tree.open].sort()) await read(path).catch(() => tree.open.delete(path));
    setRows(rowsOf(tree));
  }, [read]);
  useEffect(() => {
    lookForDropped(place);
    void load();
  }, [load]);
  useEffect(() => {
    setChosen(null);
    if (!words) return setFound(null);
    let isOld = false;
    api.searchFileNames(place, words, 60).then(
      (answer) => !isOld && setFound({ query: words, files: (answer as { files: Found[] }).files, problem: null }),
      (error) => !isOld && setFound({ query: words, files: [], problem: wordsOf(error) })
    );
    return () => void (isOld = true);
  }, [words, tries, key]);

  const toggle = async (path: string) => {
    if (!tree.open.delete(path)) {
      tree.open.add(path);
      await read(path).catch(() => {});
    }
    setRows(rowsOf(tree));
  };
  const openOne = (path: string, isAlone = false) => (isAlone ? void openWindow("file", { ...(place.session ? { id: place.session } : {}), path }) : openFile({ path }));
  const openRow = (file: Entry, isAlone: boolean) => (file.is_folder ? void toggle(file.path) : openOne(file.path, isAlone));

  // With the keys

  const matches = found?.query === words ? found.files.map((one) => one.path) : [];
  const move = (step: number) => {
    const ids = words ? matches : (rows ?? []).map((row) => row.file.path);
    if (!ids.length) return;
    if (!words) list.current?.focus({ preventScroll: true });
    const index = chosen === null ? -1 : ids.indexOf(chosen);
    const next = index < 0 ? (step > 0 ? ids[0] : ids.at(-1)!) : ids[Math.min(Math.max(index + step, 0), ids.length - 1)];
    setChosen(next);
    requestAnimationFrame(() => list.current?.querySelector("[aria-selected=true]")?.scrollIntoView({ block: "nearest" }));
  };
  const openMatch = () => {
    const path = matches.find((one) => one === chosen) ?? matches[0];
    if (path) openOne(path);
  };
  const walk = (event: KeyboardEvent) => {
    if (event.target !== event.currentTarget && event.key === "Enter") return;
    const row = rows?.find((one) => one.file.path === chosen)?.file;
    const isOpen = row !== undefined && tree.open.has(row.path);
    if (event.key === "ArrowDown") move(1);
    else if (event.key === "ArrowUp") move(-1);
    else if (words) {
      if (event.key !== "Enter") return;
      openMatch();
    } else if (!row) return;
    else if (event.key === "Enter" || (row.is_folder && ((event.key === "ArrowRight" && !isOpen) || (event.key === "ArrowLeft" && isOpen)))) openRow(row, event.ctrlKey);
    else if (event.key === "ArrowLeft") {
      const up = rows!.findLast((one) => one.file.is_folder && row.path.startsWith(`${one.file.path}/`));
      if (up) setChosen(up.file.path);
    } else return;
    event.preventDefault();
  };

  // Making, naming, deleting

  const attempt = async (work: () => Promise<void>) => {
    setProblem(null);
    try {
      await work();
    } catch (error) {
      setProblem(wordsOf(error));
    }
    await load();
  };
  const finish = ({ is, path: before }: Naming, path: string) =>
    attempt(async () => {
      const made = ((await (is === "rename" ? api.renameFile(place, before, path) : api.createFile(place, path, "", is === "folder"))) as { path: string }).path;
      setNaming(null);
      if (is === "file") return openOne(made);
      if (is === "rename") return setChosen(made);
      const parts = made.split("/");
      parts.forEach((_, index) => tree.open.add(parts.slice(0, index + 1).join("/")));
    });
  const actionsOf = (file: Entry): MenuEntry[] => {
    const path = under(folder, file.path);
    const own: MenuEntry[] = file.is_folder
      ? [
          { title: `${Files.newFile}…`, onChoose: () => setNaming({ is: "file", path: `${file.path}/` }) },
          { title: `${Files.newFolder}…`, onChoose: () => setNaming({ is: "folder", path: `${file.path}/` }) },
          "line",
          { title: Files.showInFinder, onChoose: () => open(revealPath(path)) },
          { title: Files.copyPath, onChoose: () => copy(path) },
        ]
      : [{ title: Files.ownWindow, onChoose: () => openOne(file.path, true) }, ...fileActions(path)];
    return [
      ...own,
      "line",
      { title: Files.renameOne, onChoose: () => setNaming({ is: "rename", path: file.path }) },
      {
        title: Files.toTrash,
        removes: true,
        onChoose: () => void attempt(async () => setTrashed({ name: file.name, undo: ((await api.deleteFile(place, file.path)) as { undo: string }).undo })),
      },
    ];
  };

  return (
    <div className="side-page side-files">
      <div className="side-files-head">
        <input
          type="text"
          data-keys="files"
          value={search}
          placeholder={Files.find}
          aria-label={Files.find}
          autoComplete="off"
          spellCheck={false}
          onChange={(event) => setSearch(event.target.value)}
          onKeyDown={(event) => {
            const go = { ArrowDown: () => move(1), ArrowUp: () => move(-1), Enter: openMatch, Escape: () => setSearch("") }[event.key];
            if (!go || (event.key === "Escape" && !search)) return;
            event.preventDefault();
            event.stopPropagation();
            go();
          }}
        />
        <Quiet onClick={() => setNaming({ is: "file", path: "" })}>{Files.newFile}</Quiet>
      </div>
      {naming && <NameField key={`${naming.is}:${naming.path}`} naming={naming} onDone={(path) => void finish(naming, path)} onCancel={() => setNaming(null)} />}
      {problem && (
        <FileNotice text={problem} isBad>
          <CloseButton label={Files.letGo} onClose={() => setProblem(null)} />
        </FileNotice>
      )}
      {dropped.map((lines) => lines.path && (
        <FileNotice key={lines.id} text={Files.droppedIn(lines.lines.length, lines.who ?? null, lines.path.split("/").pop()!)}>
          <Quiet row tone="accent" onClick={() => openOne(lines.path!)}>{Files.look}</Quiet>
        </FileNotice>
      ))}
      <div ref={list} className="side-files-list" role={words ? "listbox" : "tree"} aria-label={Files.title} tabIndex={0} onKeyDown={walk}>
        {words ? (
          found?.query === words ? (
            <>
              {found.files.map((one) => (
                <button key={one.path} type="button" role="option" aria-selected={one.path === chosen} aria-label={one.path} title={one.path} tabIndex={-1} className="side-found" onClick={(event) => openOne(one.path, event.ctrlKey)}>
                  <bdi>{matched(one)}</bdi>
                </button>
              ))}
              {found.problem && (
                <>
                  <p>{found.problem}</p>
                  <Quiet onClick={() => setTries(tries + 1)}>{Files.tryAgain}</Quiet>
                </>
              )}
              {!found.problem && !found.files.length && <p>{Files.nothing}</p>}
            </>
          ) : (
            <p>{Models.loading}</p>
          )
        ) : treeProblem ? (
          <>
            <p className="is-bad">{treeProblem}</p>
            <Quiet onClick={() => void load()}>{Files.tryAgain}</Quiet>
          </>
        ) : !rows ? (
          <p>{Models.loading}</p>
        ) : !rows.length ? (
          <p>{Files.empty}</p>
        ) : (
          rows.map(({ file, depth }) => {
            const isOpen = tree.open.has(file.path);
            return (
              <button
                key={file.path}
                type="button"
                role="treeitem"
                aria-level={depth + 1}
                aria-selected={file.path === chosen}
                aria-expanded={file.is_folder ? isOpen : undefined}
                aria-description={file.is_folder ? (isOpen ? Screen.labelClosesTheFolder : Screen.labelOpensTheFolder) : Screen.labelOpensTheFile}
                tabIndex={-1}
                className={names("side-tree-row", file.is_ignored && !file.name.startsWith(".env") && "is-ignored")}
                style={{ paddingLeft: 20 + depth * 16 }}
                onClick={(event) => openRow(file, event.ctrlKey)}
                onContextMenu={(event) => {
                  event.preventDefault();
                  setMenu({ x: event.clientX, y: event.clientY, row: file });
                }}
              >
                <i>{file.is_folder && <Chevron to={isOpen ? "down" : "forward"} width={isOpen ? 8 : 4.5} />}</i>
                <HGIcon name={iconOf(file)} size={15} color="var(--hg-dim)" />
                <span>{file.name}</span>
                {file.state && <small className={`is-${file.state}`}>{file.state === "new" ? Files.isNew : Files.isChanged}</small>}
              </button>
            );
          })
        )}
      </div>
      {trashed && (
        <div className="side-files-foot">
          <FileNotice text={Files.trashed(trashed.name)}>
            <Quiet
              row
              tone="accent"
              icon="undo"
              onClick={() => {
                setTrashed(null);
                void attempt(async () => void (await api.undoFileDelete(trashed.undo, place)));
              }}
            >
              {Files.undo}
            </Quiet>
            <CloseButton label={Files.letGo} onClose={() => setTrashed(null)} />
          </FileNotice>
        </div>
      )}
      <Menu at={menu} entries={menu ? actionsOf(menu.row) : []} onClose={() => setMenu(null)} />
    </div>
  );
}

/** A path with the letters that matched. */
function matched({ path, at = [] }: Found) {
  const hits = new Set(at);
  const runs: Array<{ text: string; isHit: boolean }> = [];
  for (let index = 0; index < path.length; index += 1) {
    const isHit = hits.has(index);
    if (runs.at(-1)?.isHit === isHit) runs.at(-1)!.text += path[index];
    else runs.push({ text: path[index], isHit });
  }
  return runs.map((run, index) => (run.isHit ? <b key={index}>{run.text}</b> : run.text));
}

/** A line for a name with its path, so that a file can go into another folder too. */
function NameField({ naming, onDone, onCancel }: { naming: Naming; onDone: (path: string) => void; onCancel: () => void }) {
  const [path, setPath] = useState(naming.path);
  const clean = path.trim();
  const isReady = clean !== "" && !clean.endsWith("/") && clean !== naming.path;
  const title = { file: Files.newFile, folder: Files.newFolder, rename: Files.rename }[naming.is];
  return (
    <div className="side-naming">
      <span>{title}</span>
      <input
        autoFocus
        value={path}
        aria-label={title}
        spellCheck={false}
        autoComplete="off"
        onChange={(event) => setPath(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && isReady) onDone(clean);
          else if (event.key === "Escape") onCancel();
          else return;
          event.preventDefault();
          event.stopPropagation();
        }}
      />
      <Quiet onClick={onCancel}>{Files.cancel}</Quiet>
      <Pill small disabled={!isReady} onClick={() => onDone(clean)}>{naming.is === "rename" ? Files.rename : Files.make}</Pill>
    </div>
  );
}
