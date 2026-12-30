import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { api } from "../../api/client";
import { count } from "../../model/words";
import { useApp, wordsOf } from "../../state/app";
import { onCommand, useKeys } from "../../state/keymap";
import { setPreferences, usePreferences } from "../../state/preferences";
import { clearChangesTarget, putDraft, useWindow, win } from "../../state/window";
import type { ChatMessage } from "../../types/hypergravity";
import { HGIconButton, HGMark } from "../Icons";
import { Field, MacLabel, MenuButton, Pill, ProblemLine, Quiet, Rule } from "../mac";
import { useAsked } from "./asked";
import { File, menuOf } from "./ChangedFile";
import { changesOf, knowsParts, reviewerFor, totalsOf } from "./changesWork";
import type { PanelProps } from "./context";
import {
  bucketOf, diffOf, firstMatch, groupsOf, isFound, linesToReadFirst, noteOf, stopAfter, stopsOf,
  type Bucket, type ChangedFile, type ChangesAnswer, type GuardFinding, type Target,
} from "./diff";
import { DiffBody, SPLIT, type DiffActions } from "./DiffBody";
import { bringsBackInto, gitOf, type GitFacts } from "./git";
import { GitBox } from "./GitBox";
import { MultiChanges } from "./MultiChanges";
import { CloseButton, copy, names, Problem } from "./parts";
import { summaryOf, useReading } from "./reading";
import { RestoreSheet } from "./Restore";
import { act } from "./sure";
import { TestComparison } from "./TestComparison";
import { WhyLinePopover, type WhyTarget } from "./WhyLine";
import { Changes as Words, Checks, Finished, Multi, Places, Review, Screen, Speaking } from "./words";

/** So many are listed before one asks for the others. */
const LISTED = 20;
const TITLES: Record<Bucket, string> = {
  blocked: Words.bucketBlocked, flagged: Words.bucketFlagged, other: Words.bucketOther, fine: Words.bucketFine, folded: Words.bucketFolded,
};

/** The changes of a session, of one repository or of all that it works in. */
export function Changes(props: PanelProps) {
  const { session, live, work } = props;
  useReloads(session.id, live.messages, live.state, JSON.stringify(work?.changes ?? null));
  const repos = changesOf(session.id).use((state) => state.changes?.repos);
  return repos && repos.length > 1 ? <MultiChanges {...props} repos={repos} /> : <OneRepo {...props} />;
}

function OneRepo({ session, live, work, width, widest, isQuiet }: PanelProps) {
  const changesWork = changesOf(session.id);
  const git = gitOf(session.id);
  const state = changesWork.use((now) => now);
  const { changes, hidesSpaces } = state;
  const { isConnected, agents, models } = useApp((now) => now);
  const facts = git.use((now) => now.facts);
  const { sideBySide } = usePreferences();
  const { asked, check } = useAsked(session.id, work);
  const reading = useReading();
  const findKeys = useKeys("findWords");
  const whyKeys = useKeys("whyLine");

  const [open, setOpen] = useState<string | null>(null);
  const [stop, setStop] = useState<Target | null>(null);
  const [query, setQuery] = useState<string | null>(null);
  const [showsAll, setShowsAll] = useState({ findings: false, places: false, notes: false });
  const [why, setWhy] = useState<WhyTarget | null>(null);
  const [hasWhy, setHasWhy] = useState(true);
  const [isRestoring, setRestoring] = useState(false);
  const page = useRef<HTMLDivElement>(null);
  const findField = useRef<HTMLInputElement>(null);

  const tree = changes && (changes.tree ?? changes.files.map((file) => file.path).join("\n"));
  useEffect(() => void git.look(), [git, tree]);
  useEffect(() => page.current?.focus({ preventScroll: true }), []);

  const files = useMemo(() => (changes ? changes.files.filter((file) => !query?.trim() || isFound(file, query, changes)) : []), [changes, query]);
  const groups = useMemo(() => (changes ? groupsOf(files, changes) : []), [changes, files]);
  const ordered = groups.flatMap((group) => group.files);
  const stops = useMemo(() => stopsOf(ordered, changes?.read_first), [groups, changes]);
  const isNewer = changes ? knowsParts(changes) : false;
  const isSplit = sideBySide && width >= SPLIT;

  const jump = useCallback((target: Target) => {
    setQuery((now) => (now?.trim() && !files.some((file) => file.path === target.path) ? null : now));
    setOpen(target.path);
    setStop(target);
  }, [files]);
  // The first file is open, or the one that something else asked for.
  useEffect(() => {
    if (!changes || open !== null) return;
    const file = win.get().file;
    if (file && changes.files.some((one) => one.path === file.path)) jump({ path: file.path, line: file.line, side: "new" });
    else setOpen(ordered[0]?.path ?? "");
  }, [changes]);
  const wanted = useWindow((now) => now.changesAt);
  useEffect(() => {
    if (!wanted || !changes) return;
    jump(wanted);
    clearChangesTarget();
  }, [wanted, changes]);
  useEffect(() => {
    if (!stop) return;
    const file = page.current?.querySelector(`[data-file="${CSS.escape(stop.path)}"]`);
    const line = file?.querySelector("[data-target]");
    (line ?? file)?.scrollIntoView({ block: line ? "center" : "start" });
    // The box below comes with the facts and takes room away.
  }, [stop, facts === null]);

  const find = () => {
    if (!changes?.is_git_repo || changes.files.length === 0) return false;
    setQuery((now) => now ?? "");
    requestAnimationFrame(() => findField.current?.focus());
  };
  const closeFind = () => {
    setQuery(null);
    page.current?.focus();
  };
  const file = changes?.files.find((one) => one.path === open);
  const canMark = (one: ChangedFile) => typeof one.is_fine === "boolean" && Boolean(one.content_hash) && changes !== null && bucketOf(one, changes) !== "blocked";
  const mark = async (one: ChangedFile, fine: boolean) => {
    if ((await changesWork.markFine(one, fine)) && fine && open === one.path) setOpen("");
  };
  const askWhy = (one: ChangedFile, line: number) => setWhy({ path: session.copy_of ?? session.workspace_path, file: one.path, line, sessionId: session.id });
  const lineFor = (one: ChangedFile) => {
    if (!hasWhy || !isConnected || one.status.includes("D")) return undefined;
    const here = stop?.path === one.path && stop.side !== "old" ? stop.line : undefined;
    return here ?? diffOf(one.diff).places.flatMap((place) => place.lines).find((line) => (line.kind === "added" || line.kind === "context") && line.number !== undefined)?.number;
  };
  const commands = useRef({ find, why: () => false as boolean | void });
  commands.current = {
    find,
    why: () => {
      const line = file && lineFor(file);
      if (!file || !line) return false;
      askWhy(file, line);
    },
  };
  useEffect(() => {
    const offs = [onCommand("findWords", () => commands.current.find()), onCommand("whyLine", () => commands.current.why())];
    return () => offs.forEach((off) => off());
  }, []);
  const press = (event: KeyboardEvent) => {
    if ((event.target as HTMLElement).closest("input, textarea")) return;
    if (event.ctrlKey && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "f") {
      if (find() !== false) event.preventDefault();
      return;
    }
    if (event.ctrlKey || event.altKey || event.metaKey) return;
    const key = event.key.toLowerCase();
    if ("]j[k".includes(key)) {
      const next = stopAfter(stops, "]j".includes(key) ? 1 : -1, open || undefined, stop?.path === open ? stop.line : undefined);
      if (next) jump(next);
    } else if (key === "f" && file && canMark(file) && isConnected && !state.isLoading) void mark(file, !file.is_fine);
    else return;
    event.preventDefault();
  };

  const review = changes?.review;
  const isStale = Boolean(review && (review.is_stale || (review.tree && changes?.tree && review.tree !== changes.tree)));
  const reviewer = reviewerFor(session, agents as { id: string; name: string; state: string }[], models?.models ?? []);
  const reviewerWords = reviewer?.name ? Review.reviewWith(reviewer.name) : Review.reviewLocal;
  const actions = (one: ChangedFile): DiffActions => ({
    isInReach: isConnected,
    drafts: changesWork.drafts,
    busyParts: state.busyParts,
    onDiscard: one.content_hash ? (part) => void changesWork.discard(one, part) : undefined,
    onInclude: (part, included) => void changesWork.include(one, part, included),
    onCreate: changesWork.createComment,
    onUpdate: changesWork.updateComment,
    onDelete: changesWork.deleteComment,
    onWhyLine: hasWhy && isConnected && !one.status.includes("D") ? (line) => askWhy(one, line) : undefined,
  });

  const head = changes && (
    <Head
      changes={changes}
      hidesSpaces={hidesSpaces}
      facts={facts}
      leftOut={work?.changes?.left_out as { files: number; places?: string[] } | undefined}
      onReadFirst={stops.length > 0 ? () => jump(stops[0]) : undefined}
    >
      {changes.is_git_repo && changes.files.length > 0 && isNewer && !state.isReviewUnsupported && review?.state !== "running" && (
        asked?.with ? (
          <Quiet row title={Finished.reads(asked.with.name)} disabled={!isConnected || asked.asked?.state === "running"} onClick={() => void check()}>{Finished.check}</Quiet>
        ) : (
          reviewer && <Quiet row disabled={!isConnected || state.isReviewBusy} onClick={() => void changesWork.review(reviewer.id)}>{reviewerWords}</Quiet>
        )
      )}
      <span className="side-icons">
        {changes.is_git_repo && changes.files.length > 0 && <HGIconButton icon="search" label={Words.find} shortcut={findKeys || "Ctrl+F"} onClick={() => find()} />}
        {reading.isReading && <HGIconButton icon="speak" label={Speaking.stopReading} active onClick={() => reading.toggle("")} />}
        <MenuButton
          label={Places.moreActions}
          entries={menuOf([
            changes.files.length > 0 && { title: reading.isReading ? Speaking.stopReading : Speaking.readSummary, icon: reading.isReading ? "stop" : "speak", onChoose: () => reading.toggle(summaryOf(changes.files)) },
            changes.is_git_repo && changes.files.length > 0 && { title: Multi.askAboutChanges, icon: "ask", onChoose: () => putDraft(Screen.labelReviewTheChangesInThisFolderAnd) },
            changes.is_git_repo && changes.files.length > 0 && { title: Screen.labelCopyChanges, icon: "copy", onChoose: () => copy(changes.files.map((one) => one.diff).join("\n")) },
            changes.is_git_repo && (hidesSpaces || (isNewer && changes.files.length > 0)) && {
              title: hidesSpaces ? Words.showSpaces : Words.hideSpaces, icon: hidesSpaces ? "eye" : "eyeOff", disabled: !isConnected || state.isLoading, onChoose: () => void changesWork.toggleSpaces(),
            },
            changes.is_git_repo && changes.files.length > 0 && widest >= SPLIT && {
              title: isSplit ? Screen.labelSingleColumn : Screen.labelSideBySide,
              icon: "panel",
              onChoose: () => setPreferences({ sideBySide: !isSplit, ...(!isSplit && width < SPLIT ? { sideWidth: SPLIT } : {}) }),
            },
            changes.is_git_repo && "line",
            changes.is_git_repo && { title: Screen.labelRestore, icon: "undo", onChoose: () => setRestoring(true) },
          ])}
        />
      </span>
    </Head>
  );

  return (
    <div className="side-page">
      <div ref={page} className="side-scroll" data-keys="changes" tabIndex={-1} onKeyDown={press}>
        {!changes && !state.problem && <p className="side-row-note side-pad" role="status">{Words.checking}</p>}
        {!changes && state.problem && (
          <div className="side-stack side-pad">
            <Problem text={state.problem} />
            <Pill small onClick={() => void changesWork.load()}>{Words.tryAgain}</Pill>
          </div>
        )}
        {changes && (
          <>
            {head}
            {changes.is_git_repo && changes.files.length > 0 && isNewer && !reviewer && !asked?.with && <p className="side-note side-line-pad">{Review.noAgent}</p>}
            {reading.problem && <div className="side-line-pad"><ProblemLine text={reading.problem} onClose={reading.dismiss} /></div>}
            {state.problem && <div className="side-line-pad"><ProblemLine text={state.problem} onClose={() => void changesWork.load()} /></div>}
            {state.partProblem && <div className="side-line-pad"><ProblemLine text={state.partProblem} onClose={() => changesWork.set({ partProblem: null })} /></div>}
            {state.undo && <Undo text={Words.partUndone(state.undo.path)} disabled={!isConnected || state.isUndoing} onUndo={changesWork.undoDiscard} onClose={() => changesWork.set({ undo: null })} />}
            {state.removedComment && <Undo text={Words.commentRemoved} disabled={!isConnected || state.isUndoing} onUndo={changesWork.putCommentBack} onClose={() => changesWork.set({ removedComment: null })} />}

            {state.reviewProblem && !review && <div className="side-section"><ProblemLine text={state.reviewProblem} onClose={() => changesWork.set({ reviewProblem: null })} /></div>}
            {review && (state.reviewProblem || review.state === "running" || review.state === "failed" || review.summary || review.notes.length > 0) && (
              <section className="side-section is-review">
                {state.reviewProblem && <ProblemLine text={state.reviewProblem} onClose={() => changesWork.set({ reviewProblem: null })} />}
                {review.state === "running" ? (
                  <div className="side-working" role="status">
                    <HGMark kind="working" size={12} />
                    <span>{Review.reviewing}</span>
                    <HGIconButton icon="stop" size={16} label={Review.stop} disabled={!isConnected || state.isReviewBusy} onClick={() => void changesWork.stopReview()} />
                  </div>
                ) : (
                  <>
                    {asked && review.summary && <MacLabel>{Finished.code}</MacLabel>}
                    {review.summary && <p className={names("side-note", review.state === "failed" && "is-bad", isStale && "is-stale")}>{review.summary}</p>}
                    {isStale && (
                      <div className="side-row">
                        <span className="side-note is-stale">{Review.stale}</span>
                        {reviewer && <Quiet row title={reviewerWords} disabled={!isConnected || state.isReviewBusy} onClick={() => void changesWork.review(reviewer.id)}>{Review.reviewAgain}</Quiet>}
                      </div>
                    )}
                    {review.notes.length > 0 && (
                      <Listed all={review.notes} showsAll={showsAll.notes} onShowAll={() => setShowsAll({ ...showsAll, notes: true })}>
                        {(note, index) => (
                          <button key={index} type="button" className={names("side-place", isStale && "is-stale")} onClick={() => jump({ path: note.path, line: note.line ?? undefined })}>
                            <code className="side-path is-dim"><bdi>{note.line ? `${note.path}:${note.line}` : note.path}</bdi></code>
                            <span>{note.text}</span>
                          </button>
                        )}
                      </Listed>
                    )}
                  </>
                )}
              </section>
            )}

            {query !== null && (
              <div className="side-find">
                <Field inputRef={findField} value={query} placeholder={Words.findPlaceholder} aria-label={Words.findPlaceholder} spellCheck={false} onChange={(event) => setQuery(event.target.value)} onKeyDown={(event) => {
                  if (event.key !== "Escape") return;
                  event.stopPropagation();
                  closeFind();
                }} />
                <CloseButton onClose={closeFind} />
              </div>
            )}

            {changes.files.length > 0 && changes.guard_findings.length > 0 && (
              <Findings sessionId={session.id} findings={changes.guard_findings} showsAll={showsAll.findings} onShowAll={() => setShowsAll({ ...showsAll, findings: true })} onOpen={jump} />
            )}
            {changes.files.length > 0 && changes.read_first && changes.read_first.places.length > 0 && (
              <section className="side-list">
                <h3>{Words.placesToRead}</h3>
                <Listed all={changes.read_first.places} showsAll={showsAll.places} onShowAll={() => setShowsAll({ ...showsAll, places: true })}>
                  {(place, index) => (
                    <button key={index} type="button" className="side-place" onClick={() => jump({ path: place.path, line: place.first, side: place.side === "base" ? "old" : "new" })}>
                      <code className="side-path"><bdi>{`${place.path}:${place.first}${place.first === place.last ? "" : `-${place.last}`}`}</bdi></code>
                      {place.reason && <span>{place.reason}</span>}
                    </button>
                  )}
                </Listed>
              </section>
            )}

            {groups.map((group) => (
              <div key={group.bucket}>
                {isNewer && (groups.length > 1 || group.bucket !== "other") && <div className="side-bucket"><MacLabel>{TITLES[group.bucket]}</MacLabel></div>}
                {group.files.map((one) => (
                  <File
                    key={one.path}
                    file={one}
                    folder={session.workspace_path}
                    note={noteOf(one, changes)}
                    isBlocked={group.bucket === "blocked"}
                    isOpen={open === one.path}
                    isSplit={isSplit}
                    match={query?.trim() ? firstMatch(one, query) : null}
                    notes={(review?.notes ?? []).filter((note) => note.path === one.path)}
                    isStale={isStale}
                    onToggle={() => {
                      setOpen(open === one.path ? "" : one.path);
                      if (stop) setStop(null);
                      page.current?.focus({ preventScroll: true });
                    }}
                    onMark={canMark(one) ? (fine) => void mark(one, fine) : undefined}
                    canMark={isConnected && !state.isLoading && !state.busyFiles[one.path]}
                    onWhy={lineFor(one) ? () => askWhy(one, lineFor(one)!) : undefined}
                    whyKeys={whyKeys}
                    sessionId={session.id}
                  >
                    <DiffBody
                      places={diffOf(one.diff).places}
                      path={one.path}
                      isSplit={isSplit && !diffOf(one.diff).isNewFile}
                      file={isNewer ? one : undefined}
                      comments={isNewer ? changes.comments : undefined}
                      actions={isNewer ? actions(one) : undefined}
                      target={stop}
                    />
                  </File>
                ))}
              </div>
            ))}
            {files.length > 0 && <Rule />}
            {files.length === 0 && query?.trim() && <p className="side-row-note side-pad">{Words.noMatches}</p>}
          </>
        )}
      </div>
      {work && <UndoMerge sessionId={session.id} work={work} onDone={() => { void changesWork.load(); void git.look(); }} />}
      <GitBox git={git} title={session.title} hasChanges={Boolean(changes?.files.length)} isQuiet={isQuiet} onDone={() => void changesWork.load()} />
      {why && <WhyLinePopover target={why} page={page.current} onClose={() => setWhy(null)} onUnsupported={() => setHasWhy(false)} />}
      {isRestoring && <RestoreSheet sessionId={session.id} messages={live.messages} onChanged={() => void changesWork.load()} onClose={() => setRestoring(false)} />}
    </div>
  );
}

/** Something may have been written to disk, or a message may have taken the comments along. */
function useReloads(id: string, messages: ChatMessage[], state: string, changes: string): void {
  const { load } = changesOf(id);
  const written = messages.reduce((sum, message) => sum + (message.role === "user" ? 1 : 0) + (message.tool_calls ?? []).filter((call) => call.status === "completed").length, 0);
  const isIdle = state === "idle";
  useEffect(() => void load(), [load, written, isIdle, changes]);
}

/** Commits that are here and nowhere further. */
function aheadOf(facts: GitFacts | null): { count: number; of: string } | null {
  if (!facts) return null;
  const into = bringsBackInto(facts);
  if (into) return { count: facts.ahead_of_original ?? 0, of: into };
  return facts.main_branch && facts.branch !== facts.main_branch && facts.ahead_of_main > 0 ? { count: facts.ahead_of_main, of: facts.main_branch } : null;
}

export function changeWords(added: number, removed: number): string {
  if (added > 0 && removed > 0) return `${count(added, "line")} added and ${removed.toLocaleString("en-US")} removed`;
  if (added > 0) return `${count(added, "line")} added`;
  return removed > 0 ? `${count(removed, "line")} removed` : "No lines changed";
}

function Head({ changes, hidesSpaces, facts, leftOut, onReadFirst, children }: {
  changes: ChangesAnswer;
  hidesSpaces: boolean;
  facts: GitFacts | null;
  leftOut?: { files: number; places?: string[] };
  onReadFirst?: () => void;
  children: ReactNode;
}) {
  const { is_git_repo: isRepo, files, branch, read_first: first } = changes;
  const ahead = aheadOf(facts);
  const on = branch ? Screen.labelOn(branch) : "";
  const { added, removed } = totalsOf(files);
  const [title, note] = !isRepo
    ? [Screen.labelNoGitHere, Screen.labelThisFolderIsnTTrackedByGit]
    : files.length > 0
      ? [Screen.labelChanged(count(files.length, "file")), Screen.labelUncommittedChanges2(on, changeWords(added, removed))]
      : hidesSpaces
        ? [Words.onlyWhitespace, Words.onlyWhitespaceNote]
        : ahead
          ? [Screen.labelAllChangesCommitted, Screen.labelNotInYet(ahead.count, count(ahead.count, "commit"), on, ahead.of)]
          : [Screen.labelNoChanges, Screen.labelAllChangesAreCommitted2(on)];
  const lines = first ? linesToReadFirst(first) : 0;
  const summary = [lines > 0 && first!.total > 0 && Review.readFirst(lines, first!.total), [...new Set((first?.touches ?? []).map((touch) => touch.label))].join(", ")].filter(Boolean).join(". ");
  return (
    <header className="side-head">
      <h2 className="mac-title">{title}</h2>
      <p>{note}</p>
      {leftOut && leftOut.files > 0 && <p>{Words.leftOut(leftOut.files, leftOut.places ?? [])}</p>}
      {isRepo && files.length > 0 && summary && <button type="button" className="side-first" disabled={!onReadFirst} onClick={onReadFirst}>{summary}</button>}
      {(isRepo || files.length > 0) && <div className="side-actions">{children}</div>}
    </header>
  );
}

function Undo({ text, disabled, onUndo, onClose }: { text: string; disabled: boolean; onUndo: () => Promise<void>; onClose: () => void }) {
  return (
    <div className="side-row side-line-pad" role="status">
      <span className="side-note">{text}</span>
      <Quiet row tone="accent" icon="undo" className="is-strong side-end" disabled={disabled} onClick={() => void onUndo()}>{Words.undoPart}</Quiet>
      <CloseButton label={Words.dismiss} onClose={onClose} />
    </div>
  );
}

function Listed<T>({ all, showsAll, onShowAll, children }: { all: T[]; showsAll: boolean; onShowAll: () => void; children: (one: T, index: number) => ReactNode }) {
  const shown = showsAll ? all : all.slice(0, LISTED);
  return (
    <>
      {shown.map(children)}
      {shown.length < all.length && <Quiet row onClick={onShowAll}>{Checks.showMoreFindings(all.length - shown.length)}</Quiet>}
    </>
  );
}

function Findings({ sessionId, findings, showsAll, onShowAll, onOpen }: { sessionId: string; findings: GuardFinding[]; showsAll: boolean; onShowAll: () => void; onOpen: (target: Target) => void }) {
  const ids = findings.map((one) => one.id).join(" ");
  useEffect(() => void api.markSessionSeen(sessionId, ids.split(" ")).catch(() => {}), [sessionId, ids]);
  return (
    <section className="side-list">
      <h3>{Words.guardFindings}</h3>
      <Listed all={[...findings.filter((one) => one.clear), ...findings.filter((one) => !one.clear)]} showsAll={showsAll} onShowAll={onShowAll}>
        {(finding) => (
          <button
            key={finding.id}
            type="button"
            className="side-place"
            title={finding.fact}
            onClick={() => onOpen({ path: finding.path, line: finding.after_line ?? finding.before_line ?? undefined, side: finding.after_line ? "new" : finding.before_line ? "old" : undefined })}
          >
            <TestComparison finding={finding} />
          </button>
        )}
      </Listed>
    </section>
  );
}

/** Takes one merge back out of the main branch, as long as nothing came after it. */
function UndoMerge({ sessionId, work, onDone }: { sessionId: string; work: NonNullable<PanelProps["work"]>; onDone: () => void }) {
  const [isBusy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const branch = work.main?.branch;
  const tip = branch && work.undo_tips?.[branch];
  if (work.main?.state !== "in_main" || !work.landing_id || !tip || Object.keys(work.undo_tips!).length !== 1) return null;
  const undo = async () => {
    setBusy(true);
    setProblem(null);
    try {
      const answer = await act({ title: Multi.undoMerge, confirmLabel: Multi.undoMerge }, (code) => api.gitUndoMerge(sessionId, { landing_id: work.landing_id!, expected_tips: work.undo_tips! }, code));
      if (answer) onDone();
    } catch (error) {
      setProblem(wordsOf(error) || null);
    }
    setBusy(false);
  };
  return (
    <div className="side-undo-merge">
      {problem && <Problem text={problem} />}
      <Pill disabled={isBusy} onClick={() => void undo()}>{Multi.undoMerge}</Pill>
    </div>
  );
}
