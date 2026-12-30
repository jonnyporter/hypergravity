import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError, api } from "../../api/client";
import { number, parseTime, shortTime } from "../../model/words";
import { wordsOf } from "../../state/app";
import type { PlaceTarget } from "../../types/hypergravity";
import { bytes } from "../composer/GivenRow";
import { HGIconButton, HGMark } from "../Icons";
import { Pill, Quiet, RowText, Segments } from "../mac";
import { isMissingRoute, type OpenedFile } from "./openFiles";
import { names } from "./parts";
import { Docs, Files, Screen } from "./words";

interface Meta {
  sheets?: string[];
  duration_seconds?: number | null;
  can_edit_as_text?: boolean;
}

interface PreviewProps {
  place: PlaceTarget;
  path: string;
  file: OpenedFile;
  onOutside: () => void;
  onEditAsText: () => void;
}

/** A file that is shown and not typed in. */
export function FilePreview(props: PreviewProps) {
  const { kind } = props.file;
  if (kind === "table") return <Table {...props} />;
  if (kind === "archive") return <Archive {...props} />;
  if (kind === "audio" || kind === "video") return <Media {...props} />;
  if (kind === "pdf") return <Pdf {...props} />;
  return (
    <Page>
      <p>{Files.noText}</p>
      <Quiet row tone="accent" icon="outside" onClick={props.onOutside}>{Docs.openInDefaultApp}</Quiet>
    </Page>
  );
}

const messageOf = (error: unknown) => (isMissingRoute(error) ? Docs.updateMacForPreviews : wordsOf(error));

function Page({ children }: { children: ReactNode }) {
  return <div className="side-preview-page">{children}</div>;
}

function Loading({ text }: { text: string }) {
  return (
    <p className="side-waiting">
      <HGMark kind="working" size={16} />
      {text}
    </p>
  );
}

/** Whether something takes longer than a moment. */
function useLate(isOn: boolean, time = 400): boolean {
  const [isLate, setLate] = useState(false);
  useEffect(() => {
    setLate(false);
    if (!isOn) return;
    const wait = setTimeout(() => setLate(true), time);
    return () => clearTimeout(wait);
  }, [isOn]);
  return isLate;
}

const AUTO_LIMIT = 50 * 1024 * 1024;
const HARD_LIMIT = 250 * 1024 * 1024;

/** The bytes of a file as an address that the page can show. */
function useBytes(place: PlaceTarget, path: string, isWanted: boolean, type?: string) {
  const [url, setUrl] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [turn, setTurn] = useState(0);
  useEffect(() => {
    if (!isWanted) return;
    let made: string | null = null;
    let isOld = false;
    setProblem(null);
    api.getRawFile(place, path).then(
      async (raw) => {
        const data = Uint8Array.from(atob(raw.data_base64), (letter) => letter.charCodeAt(0));
        if (isOld) return;
        made = URL.createObjectURL(new Blob([data], { type: type ?? raw.mime_type }));
        setUrl(made);
      },
      (error) => !isOld && setProblem(messageOf(error))
    );
    return () => {
      isOld = true;
      setUrl(null);
      if (made) URL.revokeObjectURL(made);
    };
  }, [path, isWanted, turn]);
  return { url, problem, again: () => setTurn((now) => now + 1) };
}

function Pdf({ place, path, file, onOutside }: PreviewProps) {
  const size = file.size ?? 0;
  const [isWanted, setWanted] = useState(size <= AUTO_LIMIT);
  const { url, problem, again } = useBytes(place, path, isWanted, "application/pdf");
  const outside = (look: "accent" | "muted") => <Quiet row tone={look} icon="outside" onClick={onOutside}>{Docs.openInDefaultApp}</Quiet>;
  if (size > HARD_LIMIT) {
    return (
      <Page>
        <p className="is-bad">{Docs.previewTooLarge}</p>
        {outside("accent")}
      </Page>
    );
  }
  if (!isWanted || problem) {
    return (
      <Page>
        <p className={problem ? "is-bad" : "is-muted"}>{problem ?? Docs.loadingPreview}</p>
        <div>
          <Pill small onClick={problem ? again : () => setWanted(true)}>{problem ? Docs.tryAgain : Docs.download(bytes(size))}</Pill>
          {outside(problem ? "accent" : "muted")}
        </div>
      </Page>
    );
  }
  if (!url) {
    return (
      <Page>
        <Loading text={Docs.openingDocument} />
      </Page>
    );
  }
  return <iframe className="side-pdf" title={path} src={`${url}#navpanes=0`} />;
}

function Media({ place, path, file, onOutside }: PreviewProps) {
  const isVideo = file.kind === "video";
  const [isWanted, setWanted] = useState(false);
  const { url, problem } = useBytes(place, path, isWanted);
  const [isUnreadable, setUnreadable] = useState(false);
  const isLate = useLate(isWanted && !url && !problem);
  const seconds = (file.doc_meta as Meta | null)?.duration_seconds;
  const about = [seconds ? `${Math.floor(seconds / 60)}:${String(Math.round(seconds % 60)).padStart(2, "0")}` : "", file.size ? bytes(file.size) : ""].filter(Boolean).join(", ");
  const trouble = (file.size ?? 0) > HARD_LIMIT ? Docs.previewTooLarge : isUnreadable ? Docs.couldNotOpenFile : problem;
  const Player = isVideo ? "video" : "audio";
  return (
    <Page>
      {url && !trouble ? (
        <Player src={url} controls autoPlay className="side-player" onError={() => setUnreadable(true)} />
      ) : (
        !trouble && (
          <div className={names("side-player-idle", isVideo && "is-video")}>
            <p className="is-muted">{Docs.pressPlay}</p>
            <Pill small icon="play" disabled={isWanted} onClick={() => setWanted(true)}>{Docs.play}</Pill>
          </div>
        )
      )}
      {trouble && <p className="is-bad is-note">{trouble}</p>}
      <div className="side-player-foot">
        {about && <span>{about}</span>}
        {isLate && <Loading text={Docs.loadingPreview} />}
        <Quiet row tone="accent" icon="outside" onClick={onOutside}>{Docs.openInDefaultApp}</Quiet>
      </div>
    </Page>
  );
}

// Tables

interface TablePage {
  sheet?: string;
  sheets?: string[];
  headers?: string[];
  offset?: number;
  rows?: string[][];
  total_rows?: number;
  total_cols?: number;
  is_complete?: boolean;
}

const PAGE = 200;
const ROW = 30;
const MOST_LETTERS = 2000;
const clamped = (value: string) => (value.length > MOST_LETTERS ? `${value.slice(0, MOST_LETTERS)}…` : value);

function Table({ place, path, file, onEditAsText }: PreviewProps) {
  const meta = file.doc_meta as Meta | null;
  const [sheet, setSheet] = useState<string | undefined>();
  const [about, setAbout] = useState<TablePage | null>(null);
  const [rows, setRows] = useState<Map<number, string[]>>(new Map());
  const [problem, setProblem] = useState<string | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);
  const [seen, setSeen] = useState({ from: 0, to: 40 });
  const asked = useRef(new Set<number>());
  const box = useRef<HTMLDivElement>(null);
  const load = useCallback(async (page: number) => {
    if (asked.current.has(page)) return;
    const mine = asked.current;
    mine.add(page);
    try {
      const answer = (await api.getFileTable(place, path, { sheet, offset: page * PAGE, limit: PAGE })) as TablePage;
      if (mine !== asked.current) return;
      setAbout((now) => ({ ...now, ...answer, headers: answer.headers?.length ? answer.headers : now?.headers }));
      setRows((now) => new Map([...now, ...(answer.rows ?? []).map((row, index) => [(answer.offset ?? page * PAGE) + index, row.map(clamped)] as const)]));
      setProblem(null);
    } catch (error) {
      if (mine !== asked.current) return;
      mine.delete(page);
      setProblem(messageOf(error));
    }
  }, [path, sheet]);
  useEffect(() => {
    asked.current = new Set();
    setRows(new Map());
    box.current?.scrollTo(0, 0);
    void load(0);
  }, [load]);

  const total = about?.total_rows ?? 0;
  const look = () => {
    const from = Math.floor(box.current!.scrollTop / ROW);
    setSeen({ from, to: Math.min(total, from + Math.ceil(box.current!.clientHeight / ROW)) });
  };
  useEffect(() => {
    if (!about) return;
    for (let page = Math.floor(seen.from / PAGE); page <= Math.floor((seen.to + PAGE / 2) / PAGE); page += 1) if (page * PAGE < total || !about.is_complete) void load(page);
  }, [seen, about?.total_rows]);
  useEffect(() => void (about && box.current && look()), [about?.total_rows]);
  const isLate = useLate(!about && !problem);
  const sheets = about?.sheets ?? meta?.sheets ?? [];
  const open = about?.sheet ?? sheet ?? sheets[0] ?? "";
  const headers = about?.headers ?? [];
  const columns = Math.max(1, about?.total_cols ?? 0, headers.length);
  const sample = [...rows.entries()].filter(([index]) => index < 30).map(([, row]) => row);
  const widths = Array.from({ length: columns }, (_, column) => Math.min(300, Math.max(64, Math.max(headers[column]?.length ?? 0, ...sample.map((row) => row[column]?.length ?? 0)) * 7.4 + 4)));
  const numbers = Math.max(3, String(total).length) * 9 + 20;
  const grid = `${numbers + 10}px ${widths.map((width) => `${width + 16}px`).join(" ")}`;
  const edit = meta?.can_edit_as_text === true && (() => ((file.size ?? 0) > 2 * 1024 * 1024 ? setRefusal(Docs.tooLargeToEditAsText) : onEditAsText()));
  const from = Math.max(0, seen.from - 10);
  const shown = Array.from({ length: Math.max(0, Math.min(total, seen.to + 10) - from) }, (_, index) => from + index);
  return (
    <div className="side-table-page">
      {(sheets.length > 1 || edit) && (
        <div className="side-table-head">
          {sheets.length > 1 && (sheets.length <= 4 ? (
            <Segments label={Docs.sheets} options={sheets.map((value) => ({ value, title: value }))} value={open} onChange={setSheet} />
          ) : (
            <div className="side-sheets" role="group" aria-label={Docs.sheets}>
              {sheets.map((name) => (
                <button key={name} type="button" aria-pressed={name === open} title={name} onClick={() => setSheet(name)}>{name}</button>
              ))}
            </div>
          ))}
          <span />
          {edit && <Quiet row tone="accent" onClick={edit}>{Docs.editAsText}</Quiet>}
        </div>
      )}
      {[refusal, problem].map((text, index) => text && (
        <div key={index} className="side-table-problem" role="alert">
          <span>{text}</span>
          {index === 1 && <Quiet row tone="accent" onClick={() => void load(Math.floor(seen.from / PAGE))}>{Docs.tryAgain}</Quiet>}
        </div>
      ))}
      {about && total === 0 ? (
        <Page>
          <p className="is-muted">{Docs.emptySheet}</p>
          {edit && <Pill small onClick={edit}>{Docs.editAsText}</Pill>}
        </Page>
      ) : !about ? (
        <Page>{isLate && <Loading text={Docs.readingRows} />}</Page>
      ) : (
        <div ref={box} className="side-table" role="table" aria-rowcount={total + 1} onScroll={look} tabIndex={0}>
          <div className="side-table-row is-head" role="row" style={{ gridTemplateColumns: grid }}>
            <span role="columnheader">{Docs.rowColumn}</span>
            {widths.map((_, column) => (
              <span key={column} role="columnheader" title={headers[column]} aria-label={headers[column] || Screen.labelColumn(String(column + 1))}>{headers[column] || column + 1}</span>
            ))}
          </div>
          <div style={{ height: total * ROW, position: "relative" }}>
            {shown.map((index) => (
              <div key={index} className="side-table-row" role="row" aria-rowindex={index + 2} style={{ gridTemplateColumns: grid, top: index * ROW }}>
                <span role="rowheader">{number(index + 1)}</span>
                {widths.map((_, column) => (
                  <span key={column} role="cell" title={rows.get(index)?.[column]}>{rows.get(index)?.[column]}</span>
                ))}
              </div>
            ))}
          </div>
          {!about.is_complete && <p className="side-table-more">{Docs.readingRows}</p>}
        </div>
      )}
      {total > 0 && <footer className="side-preview-foot">{Docs.rowsRange(Math.min(seen.from + 1, total), Math.max(1, seen.to), total)}</footer>}
    </div>
  );
}

// Archives

interface Entry {
  path: string;
  size?: number;
  compressed_size?: number | null;
  modified_at?: string | null;
  is_dir?: boolean;
  is_safe?: boolean;
  unsafe_reason?: string | null;
}

interface EntryText {
  content: string;
  is_truncated?: boolean;
  is_secret_masked?: boolean;
}

const MOST_ENTRIES = 200;
const MOST_ENTRY_BYTES = 256 * 1024;

/** Why an entry is not opened, or null where it is. */
function refusalOf({ is_safe, is_dir, unsafe_reason, size = 0, compressed_size }: Entry): string | null {
  if (is_safe === false) return unsafe_reason === "bomb" ? Docs.entryTooLarge : Docs.unsafeEntry;
  if (is_dir) return null;
  const isSqueezed = compressed_size != null && size > 0 && size > compressed_size * 100;
  return size > MOST_ENTRY_BYTES || isSqueezed ? Docs.entryTooLarge : null;
}

function noteOf(entry: Entry): string {
  if (entry.is_safe === false) return refusalOf(entry)!;
  const size = entry.is_dir ? [] : [bytes(entry.size ?? 0), entry.compressed_size != null && `(${bytes(entry.compressed_size)})`];
  return [...size, entry.modified_at && (parseTime(entry.modified_at) ? shortTime(entry.modified_at) : entry.modified_at)].filter(Boolean).join("  ");
}

function Archive({ place, path, onOutside }: PreviewProps) {
  const [entries, setEntries] = useState<Entry[] | null>(null);
  const [total, setTotal] = useState(0);
  const [isExpanded, setExpanded] = useState(false);
  const [isLoading, setLoading] = useState(false);
  const [problem, setProblem] = useState<{ text: string; canRetry: boolean } | null>(null);
  const [opened, setOpened] = useState<Entry | null>(null);
  const load = useCallback(async (offset: number) => {
    setLoading(true);
    setProblem(null);
    try {
      const page = (await api.getFileArchive(place, path, { offset, limit: MOST_ENTRIES })) as { entries?: Entry[]; total_entries?: number };
      setEntries((now) => [...(offset ? (now ?? []) : []), ...(page.entries ?? [])]);
      setTotal(Math.max(page.total_entries ?? 0, offset + (page.entries?.length ?? 0)));
      if (offset) setExpanded(true);
    } catch (error) {
      const isUnknown = error instanceof ApiError && error.status === 415;
      setProblem({ text: isUnknown ? Docs.unsupportedArchive : messageOf(error), canRetry: !isUnknown && !isMissingRoute(error) });
    }
    setLoading(false);
  }, [path]);
  useEffect(() => void load(0), [load]);
  const isLate = useLate(!entries && !problem);
  if (opened) return <ArchiveEntry place={place} path={path} entry={opened} onClose={() => setOpened(null)} />;
  if (!entries) {
    return (
      <Page>
        {problem ? (
          <>
            <p className="is-bad">{problem.text}</p>
            <div>
              {problem.canRetry && <Pill small onClick={() => void load(0)}>{Docs.tryAgain}</Pill>}
              <Quiet row tone="accent" icon="outside" onClick={onOutside}>{Docs.openInDefaultApp}</Quiet>
            </div>
          </>
        ) : (
          isLate && <Loading text={Docs.openingDocument} />
        )}
      </Page>
    );
  }
  if (!entries.length) {
    return (
      <Page>
        <p className="is-muted">{Docs.emptyArchive}</p>
      </Page>
    );
  }
  const shown = isExpanded ? entries : entries.slice(0, MOST_ENTRIES);
  return (
    <div className="side-table-page">
      <div className="side-entries">
        {shown.map((entry, index) => (
          <button key={index} type="button" title={entry.path} disabled={entry.is_dir && entry.is_safe !== false} onClick={() => setOpened(entry)}>
            <RowText title={<bdi>{entry.path}</bdi>} note={noteOf(entry)} tone={entry.is_safe === false ? "bad" : undefined} />
          </button>
        ))}
        {problem && (
          <div className="side-table-problem" role="alert">
            <span>{problem.text}</span>
            <Quiet row tone="accent" disabled={isLoading} onClick={() => void load(entries.length)}>{Docs.tryAgain}</Quiet>
          </div>
        )}
        {(shown.length < total || isExpanded) && (
          <div className="side-table-head">
            {shown.length < total && <Quiet row tone="accent" disabled={isLoading} onClick={() => (shown.length < entries.length ? setExpanded(true) : void load(entries.length))}>{Docs.showMore}</Quiet>}
            {isExpanded && entries.length > MOST_ENTRIES && <Quiet row onClick={() => setExpanded(false)}>{Docs.showFewer}</Quiet>}
          </div>
        )}
      </div>
      <footer className="side-preview-foot">{Docs.archiveItems(shown.length, total)}</footer>
    </div>
  );
}

function ArchiveEntry({ place, path, entry, onClose }: { place: PlaceTarget; path: string; entry: Entry; onClose: () => void }) {
  const [text, setText] = useState<EntryText | null>(null);
  const [problem, setProblem] = useState(() => refusalOf(entry));
  useEffect(() => {
    if (problem) return;
    let isOld = false;
    api.getFileArchiveEntry(place, path, entry.path).then(
      (answer) => !isOld && setText(answer as unknown as EntryText),
      (error) => !isOld && setProblem(messageOf(error))
    );
    return () => void (isOld = true);
  }, []);
  const isLate = useLate(!text && !problem);
  return (
    <div className="side-table-page">
      <div className="side-entry-head">
        <HGIconButton icon="back" label={Docs.closeEntry} color="var(--hg-ink)" onClick={onClose} />
        <code title={entry.path}>
          <bdi>{entry.path}</bdi>
        </code>
      </div>
      {problem ? (
        <Page>
          <p className="is-bad">{problem}</p>
        </Page>
      ) : !text ? (
        <Page>{isLate && <Loading text={Docs.openingEntry} />}</Page>
      ) : (
        <>
          {(text.is_secret_masked || text.is_truncated) && (
            <div className="side-entry-notes">
              {text.is_secret_masked && <p>{Docs.secretMaskedNote}</p>}
              {text.is_truncated && <p>{Docs.entryTruncated}</p>}
            </div>
          )}
          <pre className="side-entry" tabIndex={0}>{text.content}</pre>
        </>
      )}
    </div>
  );
}
