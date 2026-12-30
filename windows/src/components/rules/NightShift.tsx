import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { number } from "../../model/words";
import { onHelperEvent, useApp } from "../../state/app";
import { draftOf, projectDraft } from "../../state/drafts";
import { onCommand } from "../../state/keymap";
import { startFolder } from "../../state/start";
import { putDraft, showDecisions, showSession, startNew } from "../../state/window";
import { StatusMark } from "../Icons";
import { Chevron, MenuButton, Pill, Quiet, Rule, SwitchRow } from "../mac";
import { confirmed } from "../SureModal";
import { hourWords, moved, nightWords, planLines, readNight, readPlan, readReport, reportCounts, shownNight, type Night, type NightPlan, type NightReport, type NightSettings, type ReportItem } from "./night";
import { OfferBanner } from "./OfferBanner";
import type { RulesList } from "./useRules";

const MOST_ROWS = 20;
const TONIGHT = "/tonight";

interface Issue {
  number: number;
  title: string;
  excerpt: string;
}

function readIssues(value: Record<string, unknown>): Issue[] {
  return (Array.isArray(value.issues) ? (value.issues as Array<Record<string, unknown>>) : []).map((issue) => ({
    number: Number(issue.number),
    title: String(issue.title ?? ""),
    excerpt: String(issue.body_excerpt ?? ""),
  }));
}

const wordsOf = (error: unknown) => (error instanceof Error && error.message ? error.message : "Couldn’t update Night shift. Your queue stayed unchanged. Try again.");

/** What agents work on while nobody is here, and what came of it last night. */
export function NightShift({ list }: { list: RulesList }) {
  const projects = useApp((state) => state.projects);
  const isConnected = useApp((state) => state.isConnected);
  const [night, setNight] = useState<Night | null>(null);
  const [plan, setPlan] = useState<NightPlan | null>(null);
  const [report, setReport] = useState<NightReport | null>(null);
  const [isBusy, setIsBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [settings, setSettings] = useState<NightSettings | null>(null);
  const [showsPower, setShowsPower] = useState(false);
  const [showsAll, setShowsAll] = useState(false);
  const [issues, setIssues] = useState<{ project: string; all: Issue[] } | null>(null);
  const busy = useRef(false);

  const run = useCallback(async (change?: () => Promise<unknown>) => {
    if (busy.current) return;
    busy.current = true;
    setIsBusy(true);
    setProblem(null);
    try {
      await change?.();
    } catch (error) {
      setProblem(wordsOf(error));
    }
    try {
      const now = readNight(await api.getNightStatus());
      setNight(now);
      const [next, last] = await Promise.all([
        api.getNightPlan().then(readPlan),
        now.lastReport ? api.getNightReport(now.lastReport).then(readReport) : Promise.resolve(null),
      ]);
      setPlan(next);
      setReport(last);
    } catch (error) {
      setPlan(null);
      setProblem(wordsOf(error));
    }
    busy.current = false;
    setIsBusy(false);
  }, []);

  useEffect(() => {
    if (!isConnected) return;
    void run();
    return onHelperEvent((type) => {
      if (type.startsWith("night_")) void run();
    });
  }, [isConnected, run]);

  const unread = report?.isUnread ? report.id : null;
  useEffect(() => {
    if (unread) void api.markNightReportSeen(unread).catch(() => undefined);
  }, [unread]);

  const words = nightWords(night?.settings.morningHour ?? 7);
  const items = plan?.items ?? [];
  const queued = items.length || (night?.queued ?? 0);
  const state = night?.state ?? "draft";
  const isStanding = state === "running" || state === "paused" || state === "stopping";
  const isEmpty = !isStanding && queued === 0;
  const canStart = items.length > 0 && Boolean(plan?.hash) && night?.power?.canStart === true && state === "draft";
  const shown = <T,>(all: T[]) => (showsAll ? all : all.slice(0, MOST_ROWS));
  const longest = Math.max(items.length, report?.ready.length ?? 0, report?.needsYou.length ?? 0, report?.notDone.length ?? 0);

  const start = () => {
    if (!plan) return;
    const body = { plan_hash: plan.hash };
    void run(() => confirmed({ title: "Start night?", confirmLabel: "Start night", check: { method: "POST", path: "/api/night/start", body } }, (code) => api.startNight(plan.hash, code)));
  };
  const stop = () => run(() => confirmed({ title: "Stop Night shift?", confirmLabel: "Stop Night shift", check: { method: "POST", path: "/api/night/stop" } }, (code) => api.stopNight(code)));
  const skip = (id: string) => run(() => confirmed({ title: "Remove task?", confirmLabel: "Remove task", check: { method: "DELETE", path: `/api/night/tasks/${id}` } }, (code) => api.deleteNightTask(id, code)));
  const writeForTonight = () => {
    const before = draftOf(projectDraft(startFolder()));
    startNew();
    putDraft(before.trim().split(/\s/)[0] === TONIGHT ? before : `${TONIGHT} ${before}`);
  };
  useEffect(() => {
    shownNight.set({ state });
    return () => shownNight.set({ state: "unknown" });
  }, [state]);
  const commands = useRef({ write: writeForTonight, stop: (): boolean => false });
  commands.current = {
    write: writeForTonight,
    stop: () => {
      const isOn = state === "running" || state === "paused";
      if (isOn) void stop();
      return isOn;
    },
  };
  useEffect(() => {
    if (!isConnected) return;
    const ends = [onCommand("newSession", () => commands.current.write()), onCommand("stop", () => commands.current.stop())];
    return () => ends.forEach((end) => end());
  }, [isConnected]);
  const findIssues = (project: string) =>
    run(async () => {
      const all = readIssues(await api.listProjectIssues(project));
      setIssues({ project, all });
      if (!all.length) throw new Error("No open issues.");
    });
  const addIssue = (project: string, issue: Issue) =>
    run(async () => {
      await api.addNightTask({ project, prompt: `${issue.title}\n${issue.excerpt}`, source: "issue", source_ref: `${project}#${issue.number}` });
      setIssues(null);
    });

  return (
    <div className="rl-scroll">
      <div className="nw-column" inert={isBusy && night !== null}>
        <h2 className="nw-title">{!night || (!plan && !problem && queued === 0) ? words.building : queued === 0 ? words.empty : words.status(queued, plan?.morningTarget ?? null)}</h2>
        {night?.power && (
          <>
            <p className={night.power.canStart ? "nw-note is-muted" : "nw-note is-bad"}>{night.power.canStart ? "Night shift can run." : (night.power.reason ?? night.power.summary)}</p>
            {night.power.summary && (
              <Quiet aria-expanded={showsPower} onClick={() => setShowsPower(!showsPower)}>
                {showsPower ? "Hide details" : "Show details"}
              </Quiet>
            )}
            {showsPower && night.power.summary && <p className="nw-note is-muted">{night.power.summary}</p>}
          </>
        )}
        {problem && (
          <>
            <p className="nw-bad" role="alert">
              {problem}
            </p>
            <Quiet onClick={() => void run()}>Try again</Quiet>
          </>
        )}
        {isBusy && night === null && <StatusMark kind="working" size={18} working />}
        {night && (
          <div className="nw-buttons" style={{ gap: 16 }}>
            {state === "running" && (
              <Pill filled icon="pause" onClick={() => void run(() => api.pauseNight())}>
                Pause
              </Pill>
            )}
            {(state === "paused" || (!isStanding && !isEmpty)) && (
              <Pill filled disabled={!plan?.hash || (state !== "paused" && !canStart)} onClick={start}>
                {state === "paused" ? "Resume" : "Start night"}
              </Pill>
            )}
            {(state === "running" || state === "paused") && (
              <Quiet icon="stop" onClick={() => void stop()}>
                Stop
              </Quiet>
            )}
            {state === "stopping" && <span>Stopping</span>}
            {!isStanding && (
              <>
                <Pill filled={isEmpty} icon="moon" onClick={writeForTonight}>
                  {words.queue}
                </Pill>
                {projects.length > 0 && (
                  <MenuButton label="Add from issues" entries={projects.map((project) => ({ title: project.name, onChoose: () => void findIssues(project.path) }))}>
                    Add from issues
                  </MenuButton>
                )}
                <Quiet aria-expanded={settings !== null} onClick={() => setSettings(settings ? null : night.settings)}>
                  {words.editTime}
                </Quiet>
              </>
            )}
          </div>
        )}
        {settings && !isStanding && (
          <SettingsForm
            settings={settings}
            onChange={setSettings}
            onSave={() =>
              void run(async () => {
                await api.updateNightSettings({ morning_hour: settings.morningHour, disk_floor_gb: settings.diskFloor, only_when_idle: settings.onlyWhenIdle });
                setSettings(null);
              })
            }
          />
        )}
        {issues?.all.map((issue) => (
          <Quiet key={issue.number} className="nw-link" onClick={() => void addIssue(issues.project, issue)}>
            #{issue.number} {issue.title}
          </Quiet>
        ))}
        <Rule />
        {!isEmpty && <h3 className="nw-strong">Plan before starting</h3>}
        {!plan && !problem && <p>{words.building}</p>}
        {shown(items).map((item, index) => (
          <div key={item.id} className="nw-plan">
            <div>
              <p className="nw-two" title={item.title}>
                {item.title}
              </p>
              {planLines(item).map((line) => (
                <p key={line} className="nw-note">
                  {line}
                </p>
              ))}
              {state === "draft" && (
                <div className="nw-buttons" style={{ gap: 8 }}>
                  <Quiet disabled={index === 0} onClick={() => void run(() => api.reorderNightPlan(moved(items, item.id, -1)))}>
                    Move up
                  </Quiet>
                  <Quiet disabled={index === items.length - 1} onClick={() => void run(() => api.reorderNightPlan(moved(items, item.id, 1)))}>
                    Move down
                  </Quiet>
                  <Quiet onClick={() => void skip(item.id)}>Skip</Quiet>
                </div>
              )}
            </div>
            <Rule />
          </div>
        ))}
        <p className="nw-note is-dim">Won’t merge into main, push, comment on PRs, or touch .env or non-Git folders.</p>
        {report && <Morning report={report} shown={shown} isOnly={isEmpty} />}
        {longest > MOST_ROWS && <Quiet onClick={() => setShowsAll(!showsAll)}>{showsAll ? "Show fewer" : `Show all ${number(longest)}`}</Quiet>}
        <OfferBanner list={list} />
      </div>
    </div>
  );
}

function SettingsForm({ settings, onChange, onSave }: { settings: NightSettings; onChange: (settings: NightSettings) => void; onSave: () => void }) {
  return (
    <div className="nw-form">
      <Stepper label={hourWords(settings.morningHour)} name="Morning time" value={settings.morningHour} least={0} most={23} onChange={(morningHour) => onChange({ ...settings, morningHour })} />
      <Stepper
        label={`Keep ${number(settings.diskFloor)} GB of disk space free`}
        name="Free disk space"
        value={settings.diskFloor}
        least={1}
        most={100}
        onChange={(diskFloor) => onChange({ ...settings, diskFloor })}
      />
      <SwitchRow title="Only when idle" isOn={settings.onlyWhenIdle} rule={false} onChange={(onlyWhenIdle) => onChange({ ...settings, onlyWhenIdle })} />
      <Quiet onClick={onSave}>Save</Quiet>
    </div>
  );
}

/** Two arrows beside what they change, as a stepper of the Mac. */
function Stepper({ label, name, value, least, most, onChange }: { label: string; name: string; value: number; least: number; most: number; onChange: (value: number) => void }) {
  const go = (to: number) => onChange(Math.min(most, Math.max(least, to)));
  return (
    <div
      className="nw-stepper"
      role="spinbutton"
      tabIndex={0}
      aria-label={name}
      aria-valuenow={value}
      aria-valuemin={least}
      aria-valuemax={most}
      aria-valuetext={label}
      onKeyDown={(event) => {
        const by = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1 }[event.key];
        if (!by) return;
        event.preventDefault();
        go(value + by);
      }}
    >
      <span>{label}</span>
      <span>
        <button type="button" tabIndex={-1} aria-hidden="true" disabled={value >= most} onClick={() => go(value + 1)}>
          <Chevron to="up" width={7} />
        </button>
        <button type="button" tabIndex={-1} aria-hidden="true" disabled={value <= least} onClick={() => go(value - 1)}>
          <Chevron to="down" width={7} />
        </button>
      </span>
    </div>
  );
}

function Morning({ report, shown, isOnly }: { report: NightReport; shown: (all: ReportItem[]) => ReportItem[]; isOnly: boolean }) {
  const waiting = [...new Set(report.needsYou.map((item) => item.sessionID).filter((id) => id !== null))];
  const part = (title: string, items: ReportItem[]) => (
    <>
      <h3 className="nw-strong">{title}</h3>
      {shown(items).map((item) => (
        <button key={item.id} type="button" className="nw-row" disabled={!item.sessionID} onClick={() => item.sessionID && showSession(item.sessionID)}>
          <span className="nw-two" title={item.title}>
            {item.title}
          </span>
          {item.note && <span>{item.note}</span>}
        </button>
      ))}
    </>
  );
  return (
    <section className="nw-morning">
      <Rule />
      <h2 className="nw-title">Last night</h2>
      <p>{reportCounts(report)}</p>
      {report.stopReason && <p>{report.stopReason}</p>}
      {waiting.length > 0 && (
        <Pill filled={isOnly} style={{ alignSelf: "flex-start" }} onClick={() => showDecisions(waiting)}>
          Review {number(waiting.length)} {waiting.length === 1 ? "decision" : "decisions"}
        </Pill>
      )}
      {part("Ready", report.ready)}
      {part("Needs you", report.needsYou)}
      {part("Not done", report.notDone)}
      <h3 className="nw-strong">What it cost</h3>
      {report.cost.lines.map((line) => (
        <p key={line}>{line}</p>
      ))}
      <p>{report.cost.dollars}</p>
      <p>{report.cost.time}</p>
    </section>
  );
}
