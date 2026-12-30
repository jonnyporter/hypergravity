import { useEffect, useMemo, useRef, useState } from "react";
import { useApp } from "../../state/app";
import { useKeys } from "../../state/keymap";
import { setPreferences, usePreferences } from "../../state/preferences";
import { clearChangesTarget, putDraft, useWindow } from "../../state/window";
import { Chevron, MenuButton, Pill, ProblemLine, Quiet, Rule } from "../mac";
import { File, menuOf } from "./ChangedFile";
import { changesOf, totalsOf } from "./changesWork";
import type { PanelProps } from "./context";
import { diffOf, noteOf, type ChangesAnswer } from "./diff";
import { DiffBody, SPLIT } from "./DiffBody";
import { GitField } from "./GitBox";
import { hasRemote, namesOf, reposOf } from "./multi";
import { MultiSheets, targetOf, type MultiSheet } from "./MultiSheets";
import { foldChanges, isPlain, multiOf, needsMerge, needsMessage, pushable, troubleOf, type RepoChanges } from "./multiWork";
import { Counts, under } from "./parts";
import { RestoreSheet } from "./Restore";
import { WhyLinePopover, type WhyTarget } from "./WhyLine";
import { Changes, Multi, Places, Screen } from "./words";

/** Nothing of it is said about single files here. */
const ALONE: ChangesAnswer = { is_git_repo: true, files: [], guard_findings: [], comments: [] };
const inFolder = (repo: RepoChanges, path: string) => [(repo.rel_path ?? "").replace(/^[/ ]+|[/ ]+$/g, "").replace(/^\.$/, ""), path].filter(Boolean).join("/");

/** The changes of a session that works in several repositories, one after the other. */
export function MultiChanges({ session, live, work, width, widest, isQuiet, repos }: PanelProps & { repos: RepoChanges[] }) {
  const changes = changesOf(session.id);
  const multi = multiOf(session.id);
  const { isLoading, hidesSpaces, problem: loadProblem } = changes.use((state) => state);
  const { messages, isBusy, problem, news, opened } = multi.use((state) => state);
  const { isConnected } = useApp((state) => state);
  const { sideBySide } = usePreferences();
  const whyKeys = useKeys("whyLine");
  const [closed, setClosed] = useState<ReadonlySet<string>>(new Set());
  const [open, setOpen] = useState<string | null>(null);
  const [showsAll, setShowsAll] = useState(false);
  const [sheet, setSheet] = useState<MultiSheet | null>(null);
  const [isRestoring, setRestoring] = useState(false);
  const [why, setWhy] = useState<WhyTarget | null>(null);
  const [hasWhy, setHasWhy] = useState(true);
  const page = useRef<HTMLDivElement>(null);

  // Among several repositories a place is only told by its file.
  const wanted = useWindow((now) => now.changesAt);
  useEffect(() => {
    if (!wanted) return;
    const repo = repos.find((one) => one.files.some((file) => [file.path, inFolder(one, file.path)].includes(wanted.path)));
    const file = repo?.files.find((one) => [one.path, inFolder(repo, one.path)].includes(wanted.path));
    if (repo && file) {
      setClosed((now) => new Set([...now].filter((id) => id !== repo.id)));
      setOpen(`${repo.id} ${file.path}`);
    }
    clearChangesTarget();
  }, [wanted, repos]);

  useEffect(() => multi.suggest(repos, session.title), [multi, repos, session.title]);
  const names = useMemo(() => namesOf(repos), [repos]);
  const known = reposOf(work);
  const workRepos = useMemo(() => multi.reposFrom(work, repos), [multi, work, repos, opened]);
  const folded = foldChanges(repos, showsAll);
  const changed = repos.filter((one) => one.files.length > 0);
  const taking = repos.filter((one) => needsMerge(one, known.find((each) => each.id === one.id)));
  const branch = targetOf(work, taking);
  const ready = taking.filter((one) => {
    const { checks, clash } = { ...one, ...known.find((each) => each.id === one.id) };
    return !["failed", "stopped"].includes(checks?.state ?? "") && !checks?.guard_blocked && clash?.state !== "lines";
  });
  const isHeld = !isConnected || isBusy;
  const canCommit = changed.some(needsMessage) && multi.withoutMessage(repos).length === 0;
  const isSplit = sideBySide && width >= SPLIT;
  const commit = (chosen: RepoChanges[]) => void multi.commit(chosen, repos);

  return (
    <div className="side-page">
      <div ref={page} className="side-scroll" data-keys="changes">
        <header className="side-head">
          <h2 className="mac-title">{Multi.changesSummary(changed.length, repos.length - changed.length)}</h2>
          <div className="side-actions">
            {changed.some(needsMessage) && <Quiet row disabled={isHeld || !canCommit} onClick={() => commit(repos)}>{isBusy ? Multi.committing : Multi.commitAll}</Quiet>}
            {pushable(workRepos).length > 0 && <Quiet row disabled={isHeld} onClick={() => setSheet("push")}>{Multi.pushAll}</Quiet>}
            {multi.requestable(workRepos).length > 0 && <Quiet row disabled={isHeld} onClick={() => setSheet("requests")}>{Multi.openPullRequests}</Quiet>}
            <MenuButton
              label={Places.moreActions}
              entries={menuOf([
                { title: hidesSpaces ? Changes.showSpaces : Changes.hideSpaces, icon: hidesSpaces ? "eye" : "eyeOff", disabled: !isConnected || isLoading, onChoose: () => void changes.toggleSpaces() },
                changed.length > 0 && { title: Multi.askAboutChanges, icon: "ask", onChoose: () => putDraft(Screen.labelReviewTheChangesInThisFolderAnd) },
                changed.length > 0 && widest >= SPLIT && {
                  title: isSplit ? Multi.singleColumn : Multi.sideBySide,
                  icon: "panel",
                  onChoose: () => setPreferences({ sideBySide: !isSplit, ...(!isSplit && width < SPLIT ? { sideWidth: SPLIT } : {}) }),
                },
                "line",
                { title: Multi.restore, icon: "undo", onChoose: () => setRestoring(true) },
              ])}
            />
          </div>
        </header>
        {(problem ?? loadProblem) && <div className="side-line-pad"><ProblemLine text={(problem ?? loadProblem)!} onClose={() => (problem ? multi.set({ problem: null }) : void changes.load())} /></div>}
        {news && <div className="side-line-pad"><ProblemLine text={news.text} isNote={!news.isProblem} onClose={() => multi.set({ news: null })} /></div>}

        {folded.open.map((repo) => {
          const isOpen = !closed.has(repo.id);
          const name = names.get(repo.id)!;
          const plain = isPlain(repo);
          const notes = [!plain && !hasRemote(repo) && Multi.noRemote, ...troubleOf(repo), repo.main?.state === "lost" && Multi.stateMissing(repo.main.missing ?? 0, repo.main.branch ?? "main")].filter(Boolean);
          const totals = totalsOf(repo.files);
          return (
            <section key={repo.id}>
              <button
                type="button"
                className="side-repo-head"
                aria-expanded={isOpen}
                onClick={() => setClosed((now) => (now.has(repo.id) ? new Set([...now].filter((id) => id !== repo.id)) : new Set([...now, repo.id])))}
              >
                <span className="side-file-chevron"><Chevron to={isOpen ? "down" : "forward"} width={isOpen ? 9 : 4.5} /></span>
                <span>
                  <span>
                    <strong title={repo.rel_path}>{plain ? Multi.plainRow(name, repo.files.length) : name}</strong>
                    {!plain && repo.branch && <code title={repo.branch}>{repo.branch}</code>}
                  </span>
                  {(repo.read_only || notes.length > 0) && <small>{repo.read_only ? Multi.readOnlyNote : notes.join(", ")}</small>}
                </span>
                {!plain && <Counts {...totals} />}
              </button>
              {isOpen && plain && (
                <ul className="side-repo-files">
                  {repo.files.map((file) => <li key={file.path} title={file.path}>{file.path}</li>)}
                </ul>
              )}
              {isOpen && !plain && repo.files.map((file) => {
                const key = `${repo.id} ${file.path}`;
                const path = inFolder(repo, file.path);
                const askWhy = (line: number) => setWhy({ path: session.copy_of ?? session.workspace_path, file: path, line, sessionId: session.id });
                const { places, firstLine, isNewFile } = diffOf(file.diff);
                const canAsk = hasWhy && isConnected && !file.status.includes("D");
                return (
                  <File
                    key={key}
                    file={file}
                    folder={under(session.workspace_path, inFolder(repo, ""))}
                    note={noteOf(file, ALONE)}
                    isOpen={open === key}
                    isSplit={isSplit}
                    onToggle={() => setOpen(open === key ? null : key)}
                    onWhy={canAsk && firstLine ? () => askWhy(firstLine) : undefined}
                    whyKeys={whyKeys}
                    sessionId={session.id}
                  >
                    <DiffBody places={places} path={file.path} isSplit={isSplit && !isNewFile} />
                  </File>
                );
              })}
              {isOpen && needsMessage(repo) && (
                <div className="side-repo-commit">
                  <GitField label={Multi.commitMessageFor(name)} value={messages[repo.id] ?? ""} onChange={(next) => multi.write(repo.id, next)} most={4} />
                  <Pill small disabled={isHeld || !messages[repo.id]?.trim()} onClick={() => commit([repo])}>{isBusy ? Multi.committing : Multi.commit}</Pill>
                </div>
              )}
            </section>
          );
        })}
        {folded.quiet.map((repo) => (
          <p key={repo.id} className="side-repo-quiet">
            <span>{repo.read_only ? Multi.readOnlyRow(names.get(repo.id)!) : isPlain(repo) ? Multi.plainRow(names.get(repo.id)!, repo.files.length) : Multi.cleanRow(names.get(repo.id)!, repo.branch)}</span>
            {!isPlain(repo) && !repo.read_only && !hasRemote(repo) && <small>{Multi.noRemoteShort}</small>}
          </p>
        ))}
        <ShowQuiet hidden={folded.hidden} isLong={folded.isLong} onChange={setShowsAll} />
        <Rule />
      </div>
      {(taking.length > 0 || ready.length > 0) && (
        <footer className="side-repo-foot">
          {taking.length > 1 && <span>{Multi.readyToMerge(ready.length, taking.length, branch)}</span>}
          <Pill filled={!isQuiet} disabled={isHeld} onClick={() => setSheet("merge")}>{Multi.mergeInto(branch)}</Pill>
        </footer>
      )}
      <MultiSheets sheet={sheet} session={session} work={work} repos={workRepos} onClose={() => setSheet(null)} />
      {why && <WhyLinePopover target={why} page={page.current} onClose={() => setWhy(null)} onUnsupported={() => setHasWhy(false)} />}
      {isRestoring && <RestoreSheet sessionId={session.id} messages={live.messages} onChanged={() => void changes.load()} onClose={() => setRestoring(false)} />}
    </div>
  );
}

/** More than a few repositories without anything to see stay behind one line. */
export function ShowQuiet({ hidden, isLong, onChange }: { hidden: number; isLong: boolean; onChange: (showsAll: boolean) => void }) {
  if (!isLong) return null;
  return (
    <div className="side-repo-more">
      <Quiet row onClick={() => onChange(hidden > 0)}>{hidden > 0 ? Multi.unchangedShowAll(hidden) : Multi.showFewer}</Quiet>
    </div>
  );
}
