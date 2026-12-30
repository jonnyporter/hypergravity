import { useCallback, useEffect, useMemo, useRef, useState, type MouseEvent } from "react";
import { api } from "../../api/client";
import { projectOf } from "../../model/sessions";
import { count } from "../../model/words";
import { onHelperEvent, useApp, wordsOf } from "../../state/app";
import { showSession } from "../../state/window";
import type { PlanStep } from "../../types/hypergravity";
import { ANY_MODEL, Choices, workerName, type Known, type Worker } from "../composer/choices";
import { ModelChooser } from "../composer/ModelChooser";
import { HGMark, type MarkKind } from "../Icons";
import { Chevron, ChoiceMark, MacLabel, Menu, Pill, Popover, ProblemLine, Quiet, Rule } from "../mac";
import { computeMemoryShare } from "../MemoryRing";
import type { PanelProps } from "./context";
import { gitOf } from "./git";
import { names } from "./parts";
import { act } from "./sure";
import { Night, Screen, Transcript, Workers } from "./words";

interface Part {
  id: string;
  session_id?: string | null;
  title: string;
  agent_id: string;
  model_id?: string;
  touches?: string[];
  after?: string[];
  stage: string;
}

interface Group {
  id: string;
  title: string;
  state: string;
  line: string;
  parts: Part[];
  target?: string;
  waiting_for_memory?: number;
}

/** Where it is in its plan: what to say, and "2 of 5" unless that is said already. */
function progressOf(steps: PlanStep[], isWorking: boolean): { title: string; count?: string } {
  const at = (status: PlanStep["status"]) => steps.findIndex((step) => step.status === status);
  const done = steps.filter((step) => step.status === "done").length;
  const failed = steps.filter((step) => step.status === "failed").length;
  const [current, next] = [at("in_progress"), at("pending")];
  if (current >= 0) {
    if (isWorking) return { title: steps[current].title, count: Screen.labelOf2(String(current + 1), String(steps.length)) };
    return { title: Transcript.planUnfinished(String(done), String(steps.length), steps[current].title) };
  }
  if (next >= 0) return { title: Transcript.planNext(String(done), String(steps.length), steps[next].title) };
  if (failed > 0) return { title: Transcript.labelOfFailed(String(failed), count(steps.length, "step")) };
  return { title: Transcript.labelPlanDone2, count: Screen.labelOf2(String(steps.length), String(steps.length)) };
}

export function Plan({ session, live, work, isQuiet }: PanelProps) {
  const steps = live.plan.length ? live.plan : session.plan_steps;
  const isWorking = !["idle", "waiting_approval", "waiting_answer"].includes(live.state);
  const isRepo = gitOf(session.id).use((state) => state.facts?.is_repo) ?? false;
  const [menu, setMenu] = useState<{ x: number; y: number; step: number } | null>(null);
  const [notice, setNotice] = useState<{ text: string; isNote: boolean } | null>(null);
  const progress = steps.length ? progressOf(steps, isWorking) : null;

  const queue = async (index: number) => {
    try {
      await api.addNightTask({ project: projectOf(session), prompt: steps[index].title, source: "open_point", source_ref: `${session.id}:${index}`, preferred_agent: session.agent_id, preferred_model: session.model_id });
      setNotice({ text: Night.addedToTonight, isNote: true });
    } catch (error) {
      setNotice({ text: wordsOf(error), isNote: false });
    }
  };
  const canQueue = (step: PlanStep) => !isWorking && isRepo && step.status === "pending";
  return (
    <div className="side-scroll side-pad">
      {notice && <ProblemLine text={notice.text} isNote={notice.isNote} onClose={() => setNotice(null)} />}
      {progress ? (
        <>
          <h2 className="mac-title side-plan-title">{progress.title}</h2>
          {progress.count && <p className="side-row-note side-plan-note">{Screen.labelStep2(progress.count)}</p>}
          <ol className="side-plan">
            {steps.map((step, index) => (
              <PlanRow
                key={index}
                step={step}
                isWorking={isWorking}
                onMenu={
                  canQueue(step)
                    ? (event) => {
                        event.preventDefault();
                        setMenu({ x: event.clientX, y: event.clientY, step: index });
                      }
                    : undefined
                }
              />
            ))}
          </ol>
        </>
      ) : (
        !work?.group && (
          <>
            <h2 className="mac-title side-plan-title">{Screen.labelNoPlanYet}</h2>
            <p className="side-row-note side-plan-note">{Screen.labelTheAgentWritesAPlanForLonger}</p>
          </>
        )
      )}
      <Groups session={session} steps={steps} group={work?.group ?? null} isRepo={isRepo} isQuiet={isQuiet} />
      <Menu at={menu} entries={menu ? [{ title: Night.queueForTonight, onChoose: () => void queue(menu.step) }] : []} onClose={() => setMenu(null)} />
    </div>
  );
}

/** One step of the plan, with the same marks as everywhere. */
function PlanRow({ step: { title, status }, isWorking, onMenu }: { step: PlanStep; isWorking: boolean; onMenu?: (event: MouseEvent) => void }) {
  const isUnderWay = status === "in_progress";
  const word = status === "failed" ? Screen.labelFailed : status === "skipped" ? Screen.labelSkipped : isUnderWay && !isWorking ? Transcript.labelNotFinished2 : null;
  const spoken = word ?? (status === "done" ? Screen.labelDone : isUnderWay ? Transcript.labelWorking : Screen.labelToDo);
  return (
    <li className={names(isUnderWay && "is-now")} aria-label={`${title}, ${spoken}`} onContextMenu={onMenu}>
      {status === "failed" ? <i className="side-plan-failed" /> : isUnderWay ? <HGMark kind={isWorking ? "working" : "unfinished"} size={14} /> : <ChoiceMark isOn={status === "done"} />}
      <span>{title}</span>
      {word && <small className={status === "failed" ? "is-bad" : undefined}>{word}</small>}
    </li>
  );
}

/** What news of a group adds to it. It leaves out what did not change. */
function withNews(group: Group | null, news: Group): Group {
  const parts = news.parts?.length ? news.parts : (group?.parts ?? []);
  return { ...group, ...Object.fromEntries(Object.entries(news).filter(([, value]) => value != null && value !== "")), parts } as Group;
}

const markOf = (stage: string): MarkKind =>
  ["needs_you", "failed", "blocked", "clash"].includes(stage)
    ? "waiting"
    : ["working", "starting", "landing"].includes(stage)
      ? "working"
      : ["done", "landed", "in_group", "merged"].includes(stage)
        ? "arrived"
        : "ready";

function canLand(group: Group): boolean {
  if (["landed", "done", "draft", "landing"].includes(group.state)) return false;
  if (!["needs_you", "failed", "blocked", "working", "starting"].includes(group.state)) return true;
  return group.parts.length > 0 && group.parts.every((part) => ["ready", "done", "in_group", "merged"].includes(part.stage));
}

function hasCycle(parts: Part[]): boolean {
  const after = new Map(parts.map((part) => [part.id, part.after ?? []]));
  const marks = new Map<string, "open" | "done">();
  const goesRound = (id: string): boolean => {
    marks.set(id, "open");
    const found = after.get(id)!.some((one) => after.has(one) && (marks.get(one) === "open" || (!marks.has(one) && goesRound(one))));
    marks.set(id, "done");
    return found;
  };
  return parts.some((part) => !marks.has(part.id) && goesRound(part.id));
}

/** The plan split between several agents, before they start and while they work. */
function Groups({ session, steps, group, isRepo, isQuiet }: { session: PanelProps["session"]; steps: PlanStep[]; group: NonNullable<PanelProps["work"]>["group"] | null; isRepo: boolean; isQuiet: boolean }) {
  const agents = useApp((state) => state.agents);
  const models = useApp((state) => state.models?.models);
  const [live, setLive] = useState<Group | null>(null);
  const [draft, setDraft] = useState<Group | null>(null);
  const isEdited = useRef(false);
  const [isBusy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const id = group?.id;

  const send = useCallback(async (run: () => Promise<void>) => {
    setBusy(true);
    setProblem(null);
    try {
      await run();
    } catch (error) {
      setProblem(wordsOf(error));
    }
    setBusy(false);
  }, []);
  useEffect(() => {
    setLive(null);
    if (!id) return;
    api.getGroup(id).then(
      (value) => setLive(value as unknown as Group),
      (error) => setProblem(wordsOf(error))
    );
    return onHelperEvent((type, raw) => {
      const news = type === "group_updated" ? (JSON.parse(raw) as { group: Group }).group : null;
      if (news?.id === id) setLive((now) => withNews(now, news));
    });
  }, [id]);

  const propose = () => {
    if (!isRepo) return setProblem(Workers.splitNeedsGit);
    void send(async () => {
      setDraft((await api.proposeGroup({ session_id: session.id, project: projectOf(session), plan_steps: steps })) as unknown as Group);
      isEdited.current = false;
    });
  };
  const start = (one: Group) =>
    void send(async () => {
      if (isEdited.current) await api.updateGroup(one.id, { title: one.title, parts: one.parts });
      const started = (await api.startGroup(one.id)) as unknown as Group;
      if (id) setLive(started);
      setDraft(null);
      isEdited.current = false;
    });
  const land = (one: Group) =>
    void send(async () => {
      const title = Workers.mergeInto(one.target || "main");
      const landed = await act({ title, confirmLabel: title }, (code) => api.landGroup(one.id, code));
      if (landed) setLive(landed as unknown as Group);
    });

  const problemOf = ({ parts }: Group): string | null => {
    if (!parts.length) return Screen.labelAddAtLeastOnePartBeforeStarting;
    if (hasCycle(parts)) return Screen.labelDependenciesLoopBackOnThemselves;
    for (const part of parts) {
      if (part.agent_id === "local") {
        if (!models?.some((one) => one.loaded || one.fits_in_memory)) return Screen.labelNoModelOnThisMacIsReady(part.title);
      } else if (agents.find((one) => one.id === part.agent_id)?.state !== "ready") return Screen.labelSelectedAgentIsnTReadyFor(part.title);
    }
    return null;
  };

  const shown = id ? live : draft;
  if (!id && !draft && steps.length < 2 && !problem) return <div className="side-group"><Rule /></div>;
  const titles = new Map(shown?.parts.map((part) => [part.id, part.title]));
  const after = (part: Part) => (part.after?.length ? Screen.labelAfter(part.after.map((one) => titles.get(one) ?? one).join(", ")) : null);
  const trouble = draft && !id ? problemOf(draft) : null;
  return (
    <section className="side-group">
      <Rule />
      {problem && <ProblemLine text={problem} onClose={() => setProblem(null)} />}
      {shown ? (
        <>
          <MacLabel>{shown.title || Workers.splitPlan}</MacLabel>
          {id && shown.line && <p className="side-note">{shown.line}</p>}
          {id && (shown.waiting_for_memory ?? 0) > 0 && (
            <Quiet className="side-start" disabled={isBusy} onClick={() => start(shown)}>
              {Workers.startAnyway}
            </Quiet>
          )}
          <ul>
            {shown.parts.map((part, index) => (
              <li key={part.id} className={id ? "is-live" : undefined}>
                {id && <HGMark kind={markOf(part.stage)} size={12} />}
                <div>
                  <strong>{part.title}</strong>
                  {id && after(part) && <small>{after(part)}</small>}
                  {part.touches?.length ? <code>{part.touches.join(", ")}</code> : null}
                  {!id && after(part) && <small>{after(part)}</small>}
                  {!id && (
                    <WhoDoesIt
                      worker={{ agent: part.agent_id, model: part.model_id ?? ANY_MODEL }}
                      onChoose={({ agent, model }) => {
                        if (agent === part.agent_id && model === part.model_id) return;
                        isEdited.current = true;
                        setDraft((now) => now && { ...now, parts: now.parts.map((one, at) => (at === index ? { ...one, agent_id: agent, model_id: model } : one)) });
                      }}
                    />
                  )}
                </div>
                {id && part.session_id && part.session_id !== session.id && (
                  <Quiet tone="accent" onClick={() => showSession(part.session_id!)}>
                    {Screen.labelOpen}
                  </Quiet>
                )}
              </li>
            ))}
          </ul>
          {trouble && <p className="side-note is-bad">{trouble}</p>}
          {id
            ? canLand(shown) && (
                <Pill filled={!isQuiet} className="side-start" disabled={isBusy} onClick={() => land(shown)}>
                  {isBusy ? Screen.labelMerging : Workers.mergeInto(shown.target || "main")}
                </Pill>
              )
            : (
                <div className="side-working">
                  <Pill filled={!isQuiet} disabled={isBusy || trouble !== null} onClick={() => start(shown)}>
                    {Workers.startParts(shown.parts.length)}
                  </Pill>
                  <Quiet disabled={isBusy} onClick={() => { setDraft(null); setProblem(null); }}>
                    {Screen.labelCancel}
                  </Quiet>
                </div>
              )}
        </>
      ) : id ? (
        <p className="side-row-note">{group.title || Screen.labelLoadingParts}</p>
      ) : (
        steps.length >= 2 && (
          <Quiet tone="accent" className="side-start" disabled={isBusy} onClick={propose}>
            {isBusy ? Screen.labelDraftingParts : Workers.splitPlan}
          </Quiet>
        )
      )}
    </section>
  );
}

function WhoDoesIt({ worker, onChoose }: { worker: Worker; onChoose: (worker: Worker) => void }) {
  const button = useRef<HTMLButtonElement>(null);
  const [isOpen, setOpen] = useState(false);
  const agents = useApp((state) => state.agents);
  const models = useApp((state) => state.models?.models);
  const status = useApp((state) => state.status);
  const choices = useMemo(() => {
    const known: Known = { agents, models: models ?? [], usage: [], memory: computeMemoryShare(status, models ?? []), recent: [], noModels: null };
    return new Choices(known, worker);
  }, [agents, models, status, worker.agent, worker.model]);
  const name = workerName(worker, models ?? [], agents);
  const close = () => setOpen(false);
  return (
    <>
      <button ref={button} type="button" className="mac-quiet is-accent side-who" aria-haspopup="dialog" aria-expanded={isOpen} onClick={() => setOpen(!isOpen)}>
        {name}
        <Chevron to="down" width={6} />
      </button>
      <Popover anchor={button.current} open={isOpen} onClose={close} width={540} bare label={name}>
        <ModelChooser
          choices={choices}
          dials={{ name, levels: [], effort: "medium", price: null, isFast: false, scale: null, length: 0, isWorking: false, onEffort: close, onFast: close }}
          extrasOf={() => []}
          onTake={(next) => {
            onChoose(next);
            close();
          }}
          onLength={close}
          onClose={close}
        />
      </Popover>
    </>
  );
}
