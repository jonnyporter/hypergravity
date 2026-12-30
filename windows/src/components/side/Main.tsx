import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../../api/client";
import { isInCopy } from "../../model/sessions";
import { shortTime } from "../../model/words";
import { loadSession, wordsOf } from "../../state/app";
import type { GitIncomingResponse, SessionSummary, Work, WorkStep } from "../../types/hypergravity";
import { Pill, ProblemLine, Quiet, Sheet } from "../mac";
import { changesOf } from "./changesWork";
import { stepsOn, take, useRunning, type PanelProps } from "./context";
import { LineRows, numberWidth } from "./LineRows";
import { mainWords, proposed, type Lost, type MainWords, type Piece } from "./mainWork";
import { isMulti, namesOf } from "./multi";
import { ShowQuiet } from "./MultiChanges";
import { MultiSheets, NONE, type MultiSheet } from "./MultiSheets";
import { foldRepos, multiOf, pushable, rowOf, undoPlan } from "./multiWork";
import { MainButton, PlainButton, WorkButtons, WorkHead, WorkLine, WorkPage, WorkProblem } from "./Page";
import { Counts, Sideways } from "./parts";
import { act } from "./sure";
import { Agents, Checks, Main as Words, Multi } from "./words";

/** What became of the work in the main branch, or in the one of each repository. */
export function Main(props: PanelProps) {
  if (!props.work) return null;
  return isMulti(props.work) ? <SeveralMain {...props} work={props.work} /> : <OneMain {...props} work={props.work} />;
}

/** Reads what the server knows of the merge. It asks again only when it stands differently. */
function usePiece({ session, work }: { session: SessionSummary; work: Work }): { piece: Piece | null; problem: string | null; setProblem: (text: string | null) => void } {
  const path = session.copy_of ?? session.workspace_path;
  const [piece, setPiece] = useState<Piece | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const { main } = work;
  useEffect(() => {
    if (!main?.piece) return setPiece(null);
    let isOver = false;
    api.getProjectPiece(path, main.piece).then(
      (value) => !isOver && (setPiece(value as unknown as Piece), setProblem(null)),
      // What is known without it still stands on the page.
      (error) => !isOver && setProblem(main.state === "lost" && (error as ApiError).status !== 404 ? wordsOf(error) : null)
    );
    return () => {
      isOver = true;
    };
  }, [path, JSON.stringify(main)]);
  return { piece, problem, setProblem };
}

const isFirstStep = (step: WorkStep) => ["land", "stop", "fix_clash", "fix_checks"].includes(step.do);

/** What merging will do, how far it is, and afterwards whether every line arrived. */
function OneMain({ session, work, isQuiet, elsewhere }: PanelProps & { work: Work }) {
  const running = useRunning();
  const isOwnCopy = isInCopy(session);
  const path = session.copy_of ?? session.workspace_path;
  const { piece, problem, setProblem } = usePiece({ session, work });
  const [incoming, setIncoming] = useState<GitIncomingResponse | null>(null);
  const [isBusy, setBusy] = useState(false);
  const { main } = work;

  const lookForNew = useCallback(async () => {
    try {
      setIncoming(await api.getGitIncoming(session.id));
    } catch (error) {
      // Without a copy of its own, or where the server of the project can't be asked, there is nothing to offer.
      if (![404, 409].includes((error as ApiError).status ?? 0)) setProblem(wordsOf(error));
    }
  }, [session.id]);
  useEffect(() => {
    if (isOwnCopy) void lookForNew();
  }, [isOwnCopy, lookForNew]);

  const words = mainWords(work, piece, isOwnCopy);
  const steps = stepsOn("main", work, elsewhere);
  const first = steps.find(isFirstStep);
  const branch = main?.branch;
  const canUndo = main?.state === "in_main" && branch && work.landing_id && work.undo_tips?.[branch] && Object.keys(work.undo_tips).length === 1;

  const send = async (run: () => Promise<unknown>) => {
    setBusy(true);
    setProblem(null);
    try {
      await run();
      await loadSession(session.id);
    } catch (error) {
      setProblem(wordsOf(error));
    }
    setBusy(false);
  };
  const takeIn = () =>
    send(async () => {
      try {
        await act({ title: Words.takeIn, confirmLabel: Words.takeIn }, (code) => api.pullGitIncoming(session.id, incoming!, code));
        setIncoming(null);
      } catch (error) {
        void lookForNew();
        throw error;
      }
    });
  const undo = () => send(() => act({ title: Multi.undoMerge, confirmLabel: Multi.undoMerge }, (code) => api.gitUndoMerge(session.id, { landing_id: work.landing_id!, expected_tips: work.undo_tips! }, code)));

  const offer = isOwnCopy && incoming && incoming.count > 0 ? Words.behindNote(incoming.count, incoming.branch) : null;
  const isHeld = isBusy || running !== null;
  return (
    <WorkPage
      foot={
        (offer || problem || canUndo || steps.length > 0) && (
          <>
            {offer && (
              <>
                <p className="side-row-note is-ink">{offer}</p>
                <Pill className="side-start" disabled={isHeld} onClick={() => void takeIn()}>
                  {Words.takeIn}
                </Pill>
              </>
            )}
            {problem && <WorkProblem text={problem} />}
            {canUndo && (
              <Pill className="side-start" disabled={isHeld} onClick={() => void undo()}>
                {Multi.undoMerge}
              </Pill>
            )}
            {steps.length > 0 && (
              <WorkButtons>
                {first && <MainButton title={first.title} isFilled={first.do !== "stop" && !first.quiet && !isQuiet} disabled={isHeld} onClick={() => take(session, first)} />}
                {steps
                  .filter((step) => step !== first)
                  .map((step) => (
                    <PlainButton key={step.do} title={step.title} disabled={isHeld} onClick={() => take(session, step)} />
                  ))}
              </WorkButtons>
            )}
          </>
        )
      }
    >
      <WorkHead title={words.title} note={words.notes.join(" ")} since={words.since} />
      {main?.solutions?.map((note) => (
        <p key={note} className="side-solution">
          {note}
        </p>
      ))}
      <Ways words={words} />
      {main?.state === "lost" && piece && (
        <section className="side-main-part">
          {piece.lost?.length ? (
            <div className="side-lost">
              {piece.lost.map((one, index) => (
                <div key={index}>
                  <LostLines lost={one} />
                  {branch && <MissingLines lost={one} folder={path} branch={branch} session={session.id} />}
                </div>
              ))}
            </div>
          ) : (
            <p className="side-row-note">{Words.linesUnknown}</p>
          )}
        </section>
      )}
      {piece?.commits?.length ? (
        <section className="side-main-part has-end">
          <h3 className="side-heading is-list">{Words.commits}</h3>
          {piece.commits.map((commit) => (
            <div key={commit.commit} className="side-commit">
              <div>
                <span>{commit.title}</span>
                <small>{[commit.commit.slice(0, 7), commit.at && shortTime(commit.at)].filter(Boolean).join(", ")}</small>
              </div>
              <Counts added={commit.added ?? 0} removed={commit.removed ?? 0} />
            </div>
          ))}
        </section>
      ) : null}
    </WorkPage>
  );
}

/** What merging does or did, step by step, and the facts about it. */
function Ways({ words }: { words: MainWords }) {
  return (
    <>
      {words.steps.length > 0 && (
        <section className="side-main-part has-end">
          {!words.since && words.steps.every((step) => !step.mark) && <h3 className="side-heading is-list">{Words.stepsAhead}</h3>}
          {words.steps.map((step) => (
            <WorkLine key={step.title} mark={step.mark} title={step.title} />
          ))}
        </section>
      )}
      {words.facts.length > 0 && (
        <dl className="side-main-part side-facts has-end">
          {words.facts.map((fact) => (
            <div key={fact.title}>
              <dt>{fact.title}</dt>
              <dd>{fact.value}</dd>
            </div>
          ))}
        </dl>
      )}
    </>
  );
}

/** The same for a project of several repositories, with a line for each. */
function SeveralMain({ session, work, isQuiet, elsewhere }: PanelProps & { work: Work }) {
  const running = useRunning();
  const multi = multiOf(session.id);
  const { isBusy, news, problem: failed } = multi.use((state) => state);
  const changes = changesOf(session.id);
  const loaded = changes.use((state) => state.changes?.repos) ?? NONE;
  const { piece, problem } = usePiece({ session, work });
  const [showsAll, setShowsAll] = useState(false);
  const [sheet, setSheet] = useState<MultiSheet | null>(null);
  const opened = multi.use((state) => state.opened);
  const repos = useMemo(() => multi.reposFrom(work, loaded), [multi, work, loaded, opened]);
  useEffect(() => void changes.load(), [changes, JSON.stringify(work.main)]);

  const names = namesOf(repos);
  const folded = foldRepos(repos, showsAll);
  const words = mainWords(work, piece, isInCopy(session));
  const steps = stepsOn("main", work, elsewhere);
  const first = steps.find(isFirstStep);
  const others = steps.filter((step) => step !== first && step.do !== "push_all" && step.do !== "undo_merge");
  const { reason } = undoPlan(work);
  const offersUndo = [work.next, ...(work.also ?? [])].some((step) => step?.do === "undo_merge");
  const isHeld = isBusy || running !== null;
  const wrong = failed ?? problem;
  return (
    <>
      <WorkPage
        foot={
          <>
            {news && <ProblemLine text={news.text} isNote={!news.isProblem} onClose={() => multi.set({ news: null })} />}
            {wrong && <WorkProblem text={wrong} />}
            {offersUndo && reason && <p className="side-note">{reason}</p>}
            <WorkButtons>
              {first && (
                <MainButton
                  title={first.title}
                  isFilled={first.do !== "stop" && !first.quiet && !isQuiet}
                  disabled={isHeld}
                  onClick={() => (first.do === "land" ? setSheet("merge") : take(session, first))}
                />
              )}
              {others.map((step) => <PlainButton key={step.do} title={step.title} disabled={isHeld} onClick={() => take(session, step)} />)}
              {pushable(repos).length > 0 && <PlainButton title={Multi.pushAll} disabled={isHeld} onClick={() => setSheet("push")} />}
              {multi.requestable(repos).length > 0 && <PlainButton title={Multi.openPullRequests} disabled={isHeld} onClick={() => setSheet("requests")} />}
              {(offersUndo || !reason) && <PlainButton title={Multi.undoMerge} disabled={isHeld || reason !== undefined} onClick={() => setSheet("undo")} />}
            </WorkButtons>
          </>
        }
      >
        <WorkHead title={words.title} note={words.notes.join(" ")} since={words.since} />
        <Ways words={words} />
        <section className="side-main-part has-end">
          {folded.shown.map((repo) => {
            const row = rowOf(repo, names.get(repo.id)!);
            return (
              <div key={repo.id}>
                <WorkLine mark={row.mark} title={row.title} note={row.notes.join(". ")} trailing={row.isPlain ? null : row.state} isStrong />
                {row.isPlain && <p className="side-note side-indent">{row.state}</p>}
                {row.request && (
                  <div className="side-indent">
                    <Quiet row tone="accent" onClick={() => void api.openExternalUrl(row.request!.url)}>{Multi.openPullRequestLink(row.request.number)}</Quiet>
                  </div>
                )}
              </div>
            );
          })}
          <ShowQuiet hidden={folded.hidden} isLong={folded.hidden > 0 || showsAll} onChange={setShowsAll} />
        </section>
        {work.main?.state === "lost" && piece?.lost?.length ? (
          <section className="side-main-part side-lost">
            {piece.lost.map((one, index) => <LostLines key={index} lost={one} />)}
          </section>
        ) : null}
      </WorkPage>
      <MultiSheets sheet={sheet} session={session} work={work} repos={repos} onClose={() => setSheet(null)} />
    </>
  );
}

/** Lines of one file that did not arrive, and what took them out. */
export function LostLines({ lost }: { lost: Lost }) {
  const { path, line, lines, lost_in: by, is_back: isBack, more_lines: more = 0 } = lost;
  const rows = lines.map((text, index) => ({ id: index, kind: isBack ? ("added" as const) : ("removed" as const), text, number: line ? line + index : undefined }));
  const at = by?.at ? shortTime(by.at) : undefined;
  return (
    <>
      <h4 className="side-path is-muted" title={path}>
        <bdi>{Words.place(path, line ?? null)}</bdi>
      </h4>
      <div className="side-band is-lines">
        <Sideways>
          <LineRows lines={rows} width={numberWidth((line ?? 0) + lines.length)} />
        </Sideways>
      </div>
      {(more > 0 || by || isBack) && (
        <div className="side-lost-words">
          {more > 0 && <p>{Words.more(more)}</p>}
          {by ? <p>{(isBack ? Words.broughtBack : Words.takenOut)(by.title, by.author, at)}</p> : isBack && <p>{Words.isBack(lines.length + more)}</p>}
        </div>
      )}
    </>
  );
}

/** Puts the lines back into the file, or remembers that they may stay out. */
function MissingLines({ lost, folder, branch, session }: { lost: Lost; folder: string; branch: string; session: string }) {
  const key = `hypergravity.leftOut.${JSON.stringify([folder, session, branch, lost.path, lost.line, lost.is_back, lost.more_lines, lost.lost_in?.commit, lost.lines])}`;
  const [isLeftOut, setLeftOut] = useState(() => localStorage.getItem(key) !== null);
  const [isSaved, setSaved] = useState(false);
  const [open, setOpen] = useState<"return" | "omit" | null>(null);
  const [file, setFile] = useState<{ version: string; text: string } | null>(null);
  const [failed, setFailed] = useState(false);
  const [isBusy, setBusy] = useState(false);

  const begin = async (what: "return" | "omit") => {
    setFile(null);
    setFailed(false);
    setOpen(what);
    if (what === "omit") return;
    setBusy(true);
    try {
      const now = (await api.openFile({ project: folder }, lost.path)) as unknown as { branch?: string; kind: string; can_write?: boolean; text?: string; version: string };
      const text = now.branch === branch && now.kind === "text" && now.can_write !== false && now.text !== undefined ? proposed(now.text, lost) : null;
      if (text === null) setFailed(true);
      else setFile({ version: now.version, text });
    } catch {
      setFailed(true);
    }
    setBusy(false);
  };
  const save = async () => {
    if (open === "omit") {
      localStorage.setItem(key, "1");
      setLeftOut(true);
      return setOpen(null);
    }
    setBusy(true);
    try {
      const answer = await api.saveFile({ project: folder }, { path: lost.path, text: file!.text, based_on: file!.version, base: null });
      if (answer.state !== "saved") throw new Error();
      localStorage.removeItem(key);
      setSaved(true);
      setOpen(null);
    } catch {
      setFailed(true);
    }
    setBusy(false);
  };

  return (
    <div className="side-lost-choice">
      {isSaved ? (
        <span>{Words.savedLines}</span>
      ) : (
        <>
          <Quiet onClick={() => void begin("return")}>{Words.returnLines}</Quiet>
          {isLeftOut ? <span>{Words.omittedHere}</span> : <Quiet onClick={() => void begin("omit")}>{Words.omitLines}</Quiet>}
        </>
      )}
      <Sheet open={open !== null} onClose={() => !isBusy && setOpen(null)} width={520} label={`${branch} / ${lost.path}`}>
        <h2 className="mac-title">{`${branch} / ${lost.path}`}</h2>
        <p className="side-lost-note">{open === "omit" ? Words.reviewOmission : Words.reviewReturn}</p>
        <div className="side-lost-file">
          <LostLines lost={lost} />
          {file && <pre>{file.text}</pre>}
        </div>
        {failed && <WorkProblem text={Words.reviewUnavailable} />}
        <div className="mac-ask-answers">
          <Quiet row disabled={isBusy} onClick={() => setOpen(null)}>
            {Checks.cancel}
          </Quiet>
          <Pill filled disabled={isBusy || (open === "return" && (!file || failed))} onClick={() => void save()}>
            {open === "omit" ? Words.omitLines : Agents.save}
          </Pill>
        </div>
      </Sheet>
    </div>
  );
}
