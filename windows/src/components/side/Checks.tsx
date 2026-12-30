import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { count, shortDuration } from "../../model/words";
import { folderName } from "../../model/sessions";
import { wordsOf } from "../../state/app";
import type { ProofSummary } from "../../types/hypergravity";
import { HGIconButton, HGMark } from "../Icons";
import { MacLabel, Quiet, RowText, Rule, Segments, SwitchRow } from "../mac";
import { tidy, useCheckOutput } from "./checkOutput";
import { checksOf, checkWords, commandOf, markOf, outcomeOf, asCommand, type Check, type CheckList, type CheckWords, type RepoChecks } from "./checksWork";
import { stepsOn, take, useRunning, type PanelProps } from "./context";
import type { GuardFinding } from "./diff";
import { namesOf } from "./multi";
import { ShowQuiet } from "./MultiChanges";
import { foldQuiet } from "./multiWork";
import { CodeLines, MainButton, Marked, OutputBox, PlainButton, WorkButtons, WorkHead, WorkLine, WorkPage, WorkProblem } from "./Page";
import { GrowingField, names } from "./parts";
import { Proof, ProofPage } from "./Proof";
import { FileLink, spotIn } from "./spots";
import { Checks as Words, Multi, Review } from "./words";

const FINDINGS = 20;
const FAILURES = 8;

export function Checks(props: PanelProps) {
  const { work } = props;
  return !work?.checks && work?.proof?.has_proof ? <OnlyProof {...props} /> : <ChecksPage {...props} />;
}

/** A folder without checks can still have pictures of before and after. */
function OnlyProof({ session, work }: PanelProps) {
  const [proof, setProof] = useState<ProofSummary | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const status = work?.proof;
  useEffect(() => {
    let isOver = false;
    api.getProof(session.id).then(
      (value) => !isOver && (setProof(value), setProblem(null)),
      (error) => !isOver && setProblem(wordsOf(error))
    );
    return () => {
      isOver = true;
    };
  }, [session.id, status?.has_proof, status?.proof_stale, status?.had_sign_in]);
  return <ProofPage proof={proof} status={status} problem={problem} />;
}

/** The checks of a session: which ones there are, what they print while they run, and what came out. */
function ChecksPage({ session, work, isQuiet, elsewhere }: PanelProps) {
  const checks = checksOf(session.id);
  const { list, isSending, problem, ticked, own } = checks.use((state) => state);
  const running = useRunning();
  const project = folderName(session);
  const path = session.copy_of ?? session.workspace_path;
  const words = checkWords(list, work?.checks, project);
  const isFirst = words.stage === "choose";
  const isChoosing = ticked !== null || isFirst;
  const hasChosen = list?.checks.some((one) => one.isChosen) ?? false;
  const hasChoice = Boolean(ticked?.size || asCommand(own));
  const proof = { proof: list?.proof, status: work?.proof, checks: work?.checks };

  // Each time they start, end or are out of date.
  const news = JSON.stringify([work?.checks, work?.proof]);
  useEffect(() => void checks.look(), [checks, news]);
  useEffect(() => checks.stopChoosing, [checks]);

  const main = (title: string, onClick: () => void, isFilled: boolean, disabled = isSending) => (
    <MainButton title={title} isFilled={isFilled && !isQuiet} disabled={disabled} onClick={onClick} />
  );
  const buttons = () => {
    if (isChoosing) {
      return (
        <WorkButtons>
          {main(hasChoice || !hasChosen ? Words.useThese : Words.useNone, () => void checks.choose(), true, isSending || !(hasChoice || hasChosen))}
          {hasChosen && <PlainButton title={Words.cancel} onClick={checks.stopChoosing} />}
        </WorkButtons>
      );
    }
    switch (words.stage) {
      case "nothing":
        return (
          <WorkButtons>
            {hasChoice && main(Words.useOwn, () => void checks.choose(), true)}
            {hasChoice ? <PlainButton title={Words.lookAgain} onClick={checks.look} /> : main(Words.lookAgain, checks.look, false, false)}
          </WorkButtons>
        );
      case "waiting":
      case "running":
        // The same word above the message box can also stop the agent.
        return (work?.why !== "checking" || !elsewhere.has("stop")) && <WorkButtons>{main(Words.stop, checks.stop, false)}</WorkButtons>;
      case "notRun":
      case "old":
        return !elsewhere.has("check") && <WorkButtons>{main(Words.run, checks.run, true)}</WorkButtons>;
      case "stopped":
      case "passed":
      case "failed": {
        const fix = words.stage === "failed" ? stepsOn("checks", work, elsewhere)[0] : undefined;
        return (
          <WorkButtons>
            {fix && main(fix.title, () => take(session, fix), true, running !== null)}
            {fix ? <PlainButton title={Words.runAgain} disabled={isSending} onClick={checks.run} /> : main(Words.runAgain, checks.run, false)}
          </WorkButtons>
        );
      }
      default:
        return null;
    }
  };
  const foot = buttons();

  return (
    <WorkPage
      scrolls={isChoosing || words.stage !== "running"}
      foot={
        (problem || foot) && (
          <>
            {problem && <WorkProblem text={problem} />}
            {foot}
          </>
        )
      }
    >
      {isChoosing ? (
        <>
          <WorkHead title={isFirst ? words.title : Words.chooseAgain} note={isFirst ? words.note : Words.chooseAgainNote(project)} />
          <div className="side-ticks side-gap">
            {list?.checks.map((check) => (
              <Tick key={check.id} check={check} isOn={ticked?.has(check.id) ?? false} onChange={(isOn) => checks.tick(check.id, isOn)} />
            ))}
            <OwnCommand session={session.id} hasLabel />
          </div>
          {isFirst && !list?.repos.length && <Proof {...proof} />}
        </>
      ) : (
        <>
          <WorkHead title={words.title} note={words.note} isBad={words.isBlocked} since={words.stage === "running" ? work?.checks?.at : null} />
          {words.stage === "nothing" && (
            <div className="side-gap">
              <OwnCommand session={session.id} />
            </div>
          )}
          {words.stage === "waiting" || words.stage === "running" ? (
            <UnderWay session={session.id} list={list} isRunning={words.stage === "running"} />
          ) : (
            <>
              {words.stage !== "nothing" && list && <Results session={session.id} words={words} list={list} path={path} />}
              {!list?.repos.length && <Proof {...proof} />}
            </>
          )}
        </>
      )}
    </WorkPage>
  );
}

// What came out

function Results({ session, words, list, path }: { session: string; words: CheckWords; list: CheckList; path: string }) {
  const checks = checksOf(session);
  const [open, setOpen] = useState<string | null>(null);
  const chosen = list.checks.filter((one) => one.isChosen);
  return (
    <>
      {words.stage !== "old" && list.findings.length > 0 && <Findings findings={list.findings} isBlocked={words.isBlocked === true} />}
      {words.firstFailure && (
        <section className="side-gap">
          <h3 className="side-heading">{chosen.length > 1 ? Words.firstFailureIn(words.firstFailure.check) : Words.firstFailure}</h3>
          <CodeLines text={words.firstFailure.text} />
        </section>
      )}
      {list.repos.length > 0 ? (
        <section className="side-gap-small">
          <PerRepo repos={list.repos} title={words.title} />
          <PlainButton title={Words.chooseOthers(list.checks.length - chosen.length)} isStrong={false} onClick={checks.startChoosing} />
        </section>
      ) : chosen.length > 0 && (
        <section className="side-gap">
          {failedFirst(chosen).map((check) => (
            <CheckRow key={check.id} check={check} title={words.title} isOpen={open === check.id} onOpen={(isOpen) => setOpen(isOpen ? check.id : null)} />
          ))}
          <SwitchRow title={Words.byItself} note={list.byItself ? Words.byItselfOn : Words.byItselfOff} isOn={list.byItself} onChange={(isOn) => void checks.setByItself(isOn, path)} />
          <div className="side-rounds">
            <RowText title={Review.rounds} note={Review.roundsNote} />
            <Segments
              label={Review.rounds}
              options={[
                { value: 0, title: Review.roundsOff },
                { value: 3, title: Review.roundsOn },
              ]}
              value={list.rounds > 0 ? 3 : 0}
              onChange={(rounds) => rounds !== list.rounds && void checks.setRounds(rounds, path)}
            />
          </div>
          <PlainButton title={Words.chooseOthers(list.checks.length - chosen.length)} isStrong={false} onClick={checks.startChoosing} />
        </section>
      )}
    </>
  );
}

const failedFirst = (checks: Check[]) => [...checks].sort((a, b) => Number(markOf(b) === "failed") - Number(markOf(a) === "failed"));

/** The checks of every repository that has changes or something to say. */
function PerRepo({ repos, title }: { repos: RepoChecks[]; title: string }) {
  const [open, setOpen] = useState<string | null>(null);
  const [showsAll, setShowsAll] = useState(false);
  const names = namesOf(repos);
  const chosenOf = (repo: RepoChecks) => repo.checks.filter((one) => one.isChosen);
  const isQuiet = (repo: RepoChecks) => !repo.hasChanges && !chosenOf(repo).some((one) => ["running", "waiting", "failed", "stopped"].includes(one.result?.state ?? ""));
  const folded = foldQuiet(repos, isQuiet, showsAll);
  return (
    <>
      {folded.open.map((repo) => (
        <div key={repo.id}>
          <div className="side-repo-checks">
            <MacLabel trailing={chosenOf(repo).length ? undefined : Words.choose}>{names.get(repo.id)}</MacLabel>
          </div>
          {failedFirst(chosenOf(repo)).map((check) => {
            const key = `${repo.id} ${check.id}`;
            return <CheckRow key={check.id} check={check} title={title} isOpen={open === key} onOpen={(isOpen) => setOpen(isOpen ? key : null)} />;
          })}
        </div>
      ))}
      {folded.quiet.map((repo) => (
        <p key={repo.id} className="side-repo-quiet">
          <span>{names.get(repo.id)}</span>
          <small>{Multi.noChanges}</small>
        </p>
      ))}
      <ShowQuiet hidden={folded.hidden} isLong={folded.isLong} onChange={setShowsAll} />
      <Rule />
    </>
  );
}

function CheckRow({ check, title, isOpen, onOpen }: { check: Check; title: string; isOpen: boolean; onOpen: (isOpen: boolean) => void }) {
  const { result } = check;
  const outcome = outcomeOf(check);
  const time = outcome && result?.seconds !== undefined ? shortDuration(result.seconds) : undefined;
  const lines = result?.output ? result.output.split(/\r\n|[\n\r]/).length : 0;
  const more = (result?.failures.length ?? 0) - FAILURES;
  return (
    <div>
      <WorkLine mark={markOf(check)} title={check.name} note={commandOf(check)} isNoteCode trailing={[outcome, time].filter(Boolean).join(", ")} isStrong />
      {/* Not twice, where it is what the page says on top. */}
      {result?.explanation && result.explanation !== title && (
        <p className="side-explanation">
          <Marked text={result.explanation} />
        </p>
      )}
      {result?.state === "failed" && result.failures.length > 0 && (
        <ul className="side-failures">
          {result.failures.slice(0, FAILURES).map((name, index) => {
            const spot = spotIn(name);
            return (
              <li key={index}>
                <HGMark kind="failed" size={10} />
                {spot ? <FileLink spot={spot}>{name}</FileLink> : <span>{name}</span>}
              </li>
            );
          })}
          {more > 0 && <li className="side-note">{Words.moreFailed(more)}</li>}
        </ul>
      )}
      {lines > 0 && (
        <div className="side-indent">
          <Quiet row onClick={() => onOpen(!isOpen)}>
            {isOpen ? Words.hideOutput : Words.showOutput(count(lines, "line"))}
          </Quiet>
        </div>
      )}
      {isOpen && (
        <div className="side-output-box">
          <OutputBox text={result!.output} limit={60} />
        </div>
      )}
    </div>
  );
}

function Findings({ findings, isBlocked }: { findings: GuardFinding[]; isBlocked: boolean }) {
  const [showsAll, setShowsAll] = useState(false);
  const ordered = [...findings.filter((one) => one.clear), ...findings.filter((one) => !one.clear)];
  const shown = showsAll ? ordered : ordered.slice(0, FINDINGS);
  return (
    <section className="side-findings side-gap">
      {!isBlocked && <h3 className="side-heading is-alone">{Words.guardWarnings}</h3>}
      {shown.map((finding, index) => (
        <Finding key={finding.id} finding={finding} hasRule={index > 0 || !isBlocked} />
      ))}
      {ordered.length > shown.length && <PlainButton title={Words.showMoreFindings(ordered.length - shown.length)} isStrong={false} onClick={() => setShowsAll(true)} />}
    </section>
  );
}

function Finding({ finding, hasRule }: { finding: GuardFinding; hasRule: boolean }) {
  const line = finding.after_line ?? finding.before_line ?? undefined;
  const code = (label: string, text: string) => (
    <div className="side-indent">
      <h4 className="side-heading">{label}</h4>
      <CodeLines text={text} />
    </div>
  );
  return (
    <div className={names("side-finding", hasRule && "has-rule")}>
      <div className="side-finding-head">
        <HGMark kind={finding.clear ? "failed" : "unfinished"} size={12} />
        <div>
          <span className={finding.clear || finding.kind === "reversed" ? "is-bad" : undefined}>{finding.clear ? Words.guardBlockedLabel : Words.guardWarningLabel}</span>
          <FileLink spot={{ path: finding.path, line }} className="side-path">
            <bdi>{line ? `${finding.path}:${line}` : finding.path}</bdi>
          </FileLink>
          {finding.name && <code>{finding.name}</code>}
        </div>
      </div>
      {finding.fact && <p className="side-indent">{finding.fact}</p>}
      {finding.before && code(finding.before_line ? Words.guardBeforeLine(finding.before_line) : Words.guardBefore, finding.before)}
      {finding.after && code(finding.after_line ? Words.guardAfterLine(finding.after_line) : Words.guardAfter, finding.after)}
    </div>
  );
}

// While they run

function UnderWay({ session, list, isRunning }: { session: string; list: CheckList | null; isRunning: boolean }) {
  const chosen = list?.checks.filter((one) => one.isChosen) ?? [];
  const current = chosen.find((one) => one.result?.state === "running");
  return (
    <>
      {list && list.repos.length > 0 ? (
        <div className="side-gap-small">
          <PerRepo repos={list.repos} title="" />
        </div>
      ) : chosen.length > 1 && (
        <div className="side-gap-small">
          {chosen.map((check, index) => (
            <WorkLine key={check.id} mark={markOf(check)} title={check.name} trailing={outcomeOf(check)} hasRule={index > 0} />
          ))}
        </div>
      )}
      {isRunning && <LiveOutput session={session} check={current?.id} before={tidy(current?.result?.output ?? "")} />}
    </>
  );
}

/** What a running check prints. It stays at its end until someone scrolls up. */
function LiveOutput({ session, check, before }: { session: string; check?: string; before: string }) {
  const { printed, latest } = useCheckOutput(session);
  const blocks = printed[check ?? latest ?? ""] ?? [];
  const box = useRef<HTMLDivElement>(null);
  const [isAtEnd, setAtEnd] = useState(true);
  useLayoutEffect(() => {
    if (isAtEnd && box.current) box.current.scrollTop = box.current.scrollHeight;
  });
  const toEnd = () => {
    const isStill = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    box.current?.scrollTo({ top: box.current.scrollHeight, behavior: isStill ? "auto" : "smooth" });
  };
  return (
    <div className="side-live">
      <div
        ref={box}
        tabIndex={0}
        role="log"
        aria-label={Words.output}
        onScroll={({ currentTarget: now }) => setAtEnd(now.scrollHeight - now.scrollTop - now.clientHeight < 8)}
      >
        {blocks.length ? blocks.map((block) => <div key={block.id}>{block.text.replace(/\n$/, "") || " "}</div>) : <div className={before ? undefined : "is-dim"}>{before || Words.printsNothing}</div>}
      </div>
      {!isAtEnd && <HGIconButton icon="toEnd" label={Words.toEnd} boxSize={32} onClick={toEnd} />}
    </div>
  );
}

// Choosing

function Tick({ check, isOn, onChange }: { check: Check; isOn: boolean; onChange: (isOn: boolean) => void }) {
  return (
    <button type="button" role="switch" aria-checked={isOn} className="mac-switch-row has-rule" onClick={() => onChange(!isOn)}>
      <span className="mac-row-text">
        <span className="mac-row-title is-strong">{check.name}</span>
        <code className="side-tick-command">{commandOf(check)}</code>
      </span>
      <span className={names("mac-switch", isOn && "is-on")} aria-hidden="true">
        <span />
      </span>
    </button>
  );
}

/** For what nobody could find in the files of the project. */
function OwnCommand({ session, hasLabel = false }: { session: string; hasLabel?: boolean }) {
  const checks = checksOf(session);
  const own = checks.use((state) => state.own);
  return (
    <div className={names("side-own", hasLabel && "has-rule")}>
      {hasLabel && (
        <span className="side-note" aria-hidden="true">
          {Words.own}
        </span>
      )}
      <GrowingField most={4} value={own} placeholder="make test" aria-label={Words.own} spellCheck={false} autoCapitalize="off" onChange={(event) => checks.set({ own: event.target.value })} />
    </div>
  );
}
