import { useEffect, useState, type ReactNode } from "react";
import { again } from "../../model/again";
import { count, cut, number, parseTime } from "../../model/words";
import { useApp } from "../../state/app";
import type { SessionSummary } from "../../types/hypergravity";
import { StatusMark, type StatusMarkKind } from "../Icons";
import { Pill, ProblemLine, Quiet, Rule, SwitchRow } from "../mac";
import { Issues } from "./Issues";
import { MergeWork, type MergeState } from "./mergeWork";
import type { MergeQueue, Picture, QueueItem } from "./model";
import { Problem, Section, Waiting } from "./parts";
import { Requests } from "./Requests";
import { Rules } from "./Rules";

/** What a branch is called here: the session that works on it, wherever that is found. */
function stackedOn(parent: string | null, queue: MergeQueue, sessions: SessionSummary[]): string | null {
  const raw = parent?.trim();
  if (!raw) return null;
  const title =
    sessions.find((one) => one.branch === raw)?.title ?? queue.items.find((one) => one.session === raw)?.title ?? queue.eligible.find((one) => one.session === raw)?.title;
  return `Stacked on ${title ? cut(title, 40) : raw}`;
}

const isWaiting = (item: QueueItem) => item.step === "wait" || item.place > 1;

function lineOf(item: QueueItem, items: QueueItem[]): string {
  if (item.line.trim()) return item.line.trim();
  if (item.resolveRound > 0) return "Resolving clash";
  const before = isWaiting(item) && items.find((one) => one.place === Math.max(1, item.place - 1) && one.session !== item.session);
  return before ? `Waiting for ${cut(before.title, 40)}` : item.step;
}

function trashWords(raw: string | null): string | null {
  const at = parseTime(raw);
  return at && `Moves to Recycle Bin in ${number(Math.max(0, Math.ceil((at.getTime() - Date.now()) / 3_600_000)))} h`;
}

function Row({ mark, title, note, more, tone, children }: { mark: StatusMarkKind; title: string; note?: string | null; more?: string | null; tone?: "bad"; children?: ReactNode }) {
  return (
    <div className="project-queue-row">
      <StatusMark kind={mark} size={13} />
      <div>
        <span title={title}>{cut(title, 60)}</span>
        {note && <span className={tone ? `is-${tone}` : ""}>{note}</span>}
        {more && <span className="is-dim">{more}</span>}
      </div>
      {children}
    </div>
  );
}

function Queue({ queue, state, work, sessions, isReadOnly }: { queue: MergeQueue; state: MergeState; work: MergeWork; sessions: SessionSummary[]; isReadOnly: boolean }) {
  return (
    <Section
      space={0}
      label="Merge queue"
      trailing={
        queue.batch && (
          <Quiet disabled={isReadOnly || state.isCancelingBatch} onClick={() => void work.cancelBatch()}>
            {state.isCancelingBatch ? "Canceling" : "Cancel"}
          </Quiet>
        )
      }
    >
      <div className="project-rows">
        {queue.items.map((item) => {
          const isCanceling = state.canceling.has(item.session);
          return (
            <Row
              key={item.session}
              mark={item.resolveRound > 0 ? "waiting" : isWaiting(item) ? "ready" : "working"}
              title={item.title}
              note={lineOf(item, queue.items)}
              more={stackedOn(item.parentBranch, queue, sessions)}
            >
              <Quiet
                aria-label={`${isCanceling ? "Canceling" : "Cancel"} ${item.title}`}
                disabled={isReadOnly || isCanceling || item.step === "merge" || item.step === "prove"}
                onClick={() => void work.cancelItem(item.session)}
              >
                {isCanceling ? "Canceling" : "Cancel"}
              </Quiet>
            </Row>
          );
        })}
      </div>
      <Rule />
    </Section>
  );
}

/** In the question itself: what agents may do when two sessions change the same lines. */
function ResolveSwitch({ isOnFirst, onChange }: { isOnFirst: boolean; onChange: (isOn: boolean) => void }) {
  const [isOn, setIsOn] = useState(isOnFirst);
  return (
    <SwitchRow
      title="Ask agents to resolve clashes"
      note="Sends both versions and both goals."
      isOn={isOn}
      onChange={(next) => {
        setIsOn(next);
        onChange(next);
      }}
    />
  );
}

export interface MergingProps {
  path: string;
  picture: Picture;
  /** Something else on the page is what should be done first. */
  isQuiet: boolean;
  isReadOnly: boolean;
  onRemoveCopy: (session: string) => void;
}

/** The merge queue, pull requests, issues and the rules for merging, from `ProjectMergeView.swift`. */
export function Merging({ path, picture, isQuiet, isReadOnly, onRemoveCopy }: MergingProps) {
  const [work] = useState(() => new MergeWork(path));
  const state = work.use((now) => now);
  const sessions = useApp((now) => now.sessions);
  const queue = state.picture?.queue ?? null;
  const follows = !isReadOnly && Boolean(queue?.items.length);

  useEffect(() => {
    if (!isReadOnly) void work.load();
  }, [isReadOnly, work]);
  useEffect(() => {
    if (!follows) return;
    return again(3000, () => work.refresh());
  }, [follows, work]);

  if (!state.picture) {
    if (state.isLoading) {
      return (
        <div className="project-merging-wait">
          <Waiting size={14} text="Scanning project" />
        </div>
      );
    }
    if (!state.problem) return null;
    return (
      <div className="project-merging-wait">
        <Problem text={state.problem} />
        <Quiet tone="accent" onClick={() => void work.load()}>
          Try again
        </Quiet>
      </div>
    );
  }

  const { target, host } = state.picture;
  const queued = new Set(queue?.items.map((one) => one.session));
  const ready = queue?.eligible.filter((one) => !queued.has(one.session)) ?? [];
  const reasons = Object.keys(state.reasons)
    .sort()
    .filter((id) => state.reasons[id].trim() && !ready.some((one) => one.session === id))
    .map((id) => {
      const title = sessions.find((one) => one.id === id)?.title || queue?.items.find((one) => one.session === id)?.title || state.submitted[id] || id;
      return `${cut(title, 60)}: ${state.reasons[id].trim()}`;
    });
  const isRunning = queue !== null && (queue.batch !== null || queue.items.length > 0);
  const lost = isRunning ? picture.pieces.find((one) => one.stage === "lost") : undefined;
  const lostLines = Math.max(1, lost?.lostLines ?? 0);
  const leaving = picture.pieces.filter((one) => one.stage === "landed" && one.liesAround && one.autoTrashAt);

  return (
    <div className="project-merging">
      {(state.problem || reasons.length > 0) && (
        <div className="project-reasons">
          {state.problem && <ProblemLine text={state.problem} onClose={work.dismissProblem} />}
          {reasons.map((one) => (
            <Problem key={one} text={one} />
          ))}
        </div>
      )}
      {lost && <Problem text={`Merge queue stopped because ${count(lostLines, "line is", "lines are")} missing from ${target}.`} />}
      {queue && queue.eligible.length > 0 && (
        <div className="project-merge-all">
          <Pill
            filled={!isQuiet}
            disabled={isReadOnly || picture.isLooking || state.isSubmitting}
            onClick={() => {
              work.dismissProblem();
              void work.mergeAll(target, queue.eligible, (autoResolve, onChange) => ({
                title: `Merge ${count(queue.eligible.length, "session")} into ${target}?`,
                confirmLabel: `Merge ${number(queue.eligible.length)}`,
                editor: (change) => (
                  <ResolveSwitch
                    isOnFirst={autoResolve}
                    onChange={(isOn) => {
                      onChange(isOn);
                      change();
                    }}
                  />
                ),
              }));
            }}
          >
            {queue.eligible.length === 1 ? `Merge into ${target}` : `Merge all ${number(queue.eligible.length)}`}
          </Pill>
        </div>
      )}
      {queue && queue.items.length > 0 && <Queue queue={queue} state={state} work={work} sessions={sessions} isReadOnly={isReadOnly} />}
      {queue && ready.length > 0 && (
        <Section space={0} label="Ready outside queue">
          <div className="project-rows">
            {ready.map((one) => {
              const reason = state.reasons[one.session];
              return <Row key={one.session} mark="ready" title={one.title} note={reason} tone="bad" more={reason ? null : stackedOn(one.parentBranch, queue, sessions)} />;
            })}
          </div>
          <Rule />
        </Section>
      )}
      {leaving.length > 0 && (
        <Section space={0} label={`In ${target}, copies move to Recycle Bin after 1 day.`}>
          <div className="project-rows">
            {leaving.map(({ id, title, autoTrashAt, session }) => (
              <Row key={id} mark="arrived" title={title} note={trashWords(autoTrashAt)}>
                {session && (
                  <Quiet disabled={isReadOnly} onClick={() => onRemoveCopy(session)}>
                    Remove copy
                  </Quiet>
                )}
              </Row>
            ))}
          </div>
          <Rule />
        </Section>
      )}
      {state.knowsRequests && (host?.kind || state.requests.length > 0) && <Requests state={state} work={work} host={host} isReadOnly={isReadOnly} />}
      {state.knowsIssues && <Issues state={state} work={work} isReadOnly={isReadOnly} />}
      <Rules picture={state.picture} state={state} work={work} isReadOnly={isReadOnly} />
    </div>
  );
}
