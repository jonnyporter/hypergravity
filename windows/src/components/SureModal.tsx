import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError, api, askBeforeChanges } from "../api/client";
import { count, number, parseTime } from "../model/words";
import { askSure } from "../state/window";
import type { ChangedFile, SessionChangesResponse, SureFacts } from "../types/hypergravity";
import { DiffCounts, DiffText } from "./decisions/DiffText";
import { HGIconButton } from "./Icons";
import { Pill, Quiet, Sheet } from "./mac";
import "../styles/sure.css";

/** A change as the helper receives it. It says what the change does without making it. */
export interface SureCall {
  method: "POST" | "PUT" | "PATCH" | "DELETE";
  path: string;
  body?: Record<string, unknown> | null;
}

export interface SureRequest {
  title: string;
  /** What happens, in one line. */
  body: string;
  details?: Array<{ label: string; value: string }>;
  undoNote?: string;
  confirmLabel: string;
  destructive?: boolean;
  /** Enter answers yes. Only for what can be taken back. */
  reversible?: boolean;
  sureCode?: string;
  warning?: string;
  /** The facts of the helper, which take the place of the words above. */
  facts?: SureFacts;
  /** Asks the helper for the facts before the answer is possible. */
  check?: SureCall;
  /** Choices below the title. Whoever changes one says what is asked now, and the helper is asked again. */
  editor?: (change: (check: SureCall) => void) => ReactNode;
  dismissLabel?: string;
  onConfirm: (code?: string) => Promise<void> | void;
  onCancel?: () => void;
}

interface Task {
  id: string;
  title: string;
  project: string;
  branch?: string | null;
  files?: number | null;
  added?: number | null;
  removed?: number | null;
  summary?: string | null;
  tests?: string[] | null;
}

interface Finding {
  id: string;
  path: string;
  name: string;
  before: string;
  after: string;
}

/** What the sheet shows, whether it came from a view or from the helper. */
interface Shown {
  title: string;
  action: string;
  warning: string | null;
  consequence: string | null;
  context: string[];
  rows: Array<{ label: string; value: string }>;
  tasks: Task[];
  checks: { state: string; text: string; at?: string | null } | null;
  afterwards: string | null;
  undo: string;
  destructive: boolean;
  reversible: boolean;
  comparison: Finding[];
  code?: string;
}

export const NO_UNDO = "This can’t be undone.";
const UNAVAILABLE = "Couldn’t check the details. Nothing was changed.";

/** An answer counts only after the question has been there for half a second. */
export function useApprovalGuard(guardKey: string | number | null, delayMs = 500): boolean {
  const [armed, setArmed] = useState<string | number | null>(null);
  useEffect(() => {
    if (guardKey === null) return;
    const timer = window.setTimeout(() => setArmed(guardKey), delayMs);
    return () => {
      window.clearTimeout(timer);
      setArmed(null);
    };
  }, [guardKey, delayMs]);
  return guardKey !== null && armed === guardKey;
}

/** The question for a change that the helper wants confirmed first, or null for any other error. */
export function sureFromApiError(
  err: unknown,
  fallback: { title: string; confirmLabel: string; destructive?: boolean; undoNote?: string },
  onConfirmWithCode: (code?: string) => Promise<void> | void
): SureRequest | null {
  if (!(err instanceof ApiError) || err.status !== 409 || !err.sure) return null;
  return { ...fallback, body: "", facts: err.sure, sureCode: err.sure.code, onConfirm: onConfirmWithCode };
}

/**
 * Shows what a change does, then makes it with the code that belongs to those facts.
 * The answer is undefined if the person said no. An error stays in the sheet.
 */
export function confirmed<T>(
  question: { title: string; confirmLabel: string; destructive?: boolean; check: SureCall },
  run: (code?: string) => Promise<T>
): Promise<T | undefined> {
  return new Promise((resolve) => {
    askSure({
      ...question,
      body: "",
      onConfirm: async (code) => resolve(await run(code)),
      onCancel: () => resolve(undefined),
    });
  });
}

const words = (value: unknown): string | null => (typeof value === "string" && value.trim() ? value : null);
const list = <T,>(value: unknown): T[] => (Array.isArray(value) ? (value as T[]) : []);

function read(request: SureRequest, facts: SureFacts | null): Shown {
  if (!facts) {
    return {
      title: request.title,
      action: request.confirmLabel,
      warning: words(request.warning),
      consequence: words(request.body),
      context: [],
      rows: request.details ?? [],
      tasks: [],
      checks: null,
      afterwards: null,
      undo: request.undoNote ?? NO_UNDO,
      destructive: request.destructive ?? false,
      reversible: request.reversible ?? false,
      comparison: [],
      code: request.sureCode,
    };
  }
  const title = facts.title || request.title;
  const tasks = list<Task>(facts.tasks);
  const afterwards = words(facts.afterwards);
  const known = [...tasks.flatMap((task) => [task.title, task.project, task.branch, task.summary]), afterwards];
  const details = list<string>(facts.facts ?? facts.lines).filter((fact) => !known.includes(fact) && !title.includes(`“${fact}”`));
  const speaks = !tasks.some((task) => task.files != null) && details.length > 0;
  return {
    title,
    action: words(facts.action) ?? request.confirmLabel,
    warning: words(facts.warning),
    consequence: speaks ? details[details.length - 1] : null,
    context: speaks ? details.slice(0, -1) : details,
    rows: [],
    tasks,
    checks: (facts.checks as Shown["checks"]) ?? null,
    afterwards,
    undo: words(facts.undo) ?? request.undoNote ?? NO_UNDO,
    destructive: typeof facts.destructive === "boolean" ? facts.destructive : (request.destructive ?? false),
    reversible: facts.reversible === true,
    comparison: list<Finding>(facts.comparison),
    code: facts.code,
  };
}

export function SureModal({ request, onClose }: { request: SureRequest | null; onClose: () => void }) {
  const last = useRef({ request, id: 0 });
  if (last.current.request !== request) last.current = { request, id: last.current.id + 1 };
  useEffect(
    () =>
      askBeforeChanges(
        (facts, run) =>
          new Promise((resolve, reject) =>
            askSure({
              title: "Continue?",
              body: "",
              confirmLabel: "Continue",
              facts,
              sureCode: facts.code,
              onConfirm: async (code) => resolve(await run(code ?? "")),
              onCancel: () => reject(new ApiError("", { cancelled: true })),
            })
          )
      ),
    []
  );
  if (!request) return null;
  return <SureSheet key={last.current.id} request={request} onClose={onClose} />;
}

function SureSheet({ request, onClose }: { request: SureRequest; onClose: () => void }) {
  const [facts, setFacts] = useState<SureFacts | null>(request.facts ?? null);
  const [ready, setReady] = useState(!request.check || Boolean(request.facts));
  const [error, setError] = useState<string | null>(null);
  const [working, setWorking] = useState(false);
  const [changes, setChanges] = useState<Task | null>(null);
  const [reviewing, setReviewing] = useState(false);
  const [check, setCheck] = useState(request.check);
  const cancelButton = useRef<HTMLButtonElement>(null);
  const isOpen = useRef(true);
  const looks = useRef(0);
  const shown = read(request, facts);

  const confirm = useCallback(
    async (code?: string) => {
      setWorking(true);
      setError(null);
      try {
        await request.onConfirm(code);
        if (isOpen.current) onClose();
      } catch (err) {
        if (!isOpen.current) return;
        if (err instanceof ApiError && err.status === 409 && err.sure) {
          setFacts(err.sure);
          setReady(true);
        } else {
          setError(err instanceof ApiError ? err.detail : UNAVAILABLE);
        }
      }
      if (isOpen.current) setWorking(false);
    },
    [onClose, request]
  );

  const load = useCallback(async () => {
    if (!check) return;
    const mine = ++looks.current;
    const isCurrent = () => isOpen.current && mine === looks.current;
    setError(null);
    try {
      const answer = await api.checkSure(check.method, check.path, check.body);
      if (!isCurrent()) return;
      if (answer.required === false && !request.editor) return await confirm();
      setFacts(answer);
      setReady(true);
    } catch {
      if (isCurrent()) setError(UNAVAILABLE);
    }
  }, [check, confirm, request]);
  const change = (next: SureCall) => {
    setReady(false);
    setCheck(next);
  };

  useEffect(() => {
    isOpen.current = true;
    if (!request.facts) void load();
    return () => {
      isOpen.current = false;
    };
  }, [load, request]);

  const armed = useApprovalGuard(ready ? `${shown.title} ${shown.code ?? ""}` : null);
  useEffect(() => cancelButton.current?.focus({ preventScroll: true }), [facts]);

  // Whoever reads the warning has seen the tests that it names.
  useEffect(() => {
    if (!facts?.warning) return;
    for (const task of list<Task>(facts.tasks)) {
      if (task.tests?.length) void api.markSessionSeen(task.id, task.tests).catch(() => undefined);
    }
  }, [facts]);

  const cancel = () => {
    if (working) return;
    onClose();
    request.onCancel?.();
  };
  const act = () => {
    if (!armed || working) return;
    void confirm(shown.code);
  };
  const again = () => void (ready ? confirm(shown.code) : load());
  const takesEnter = shown.reversible && !shown.warning && !shown.destructive;
  const sameProject = new Set(shown.tasks.map((task) => task.project)).size === 1;
  const [first] = shown.comparison;
  const others = shown.comparison.length - 1;
  const inSameTest = shown.comparison.every((one) => one.path === first.path && one.name === first.name);

  return (
    <Sheet open onClose={cancel} width={456} padding={26} label={shown.title}>
      <div
        className="sure"
        onKeyDown={(event) => {
          if (event.key !== "Enter" || !takesEnter || error) return;
          if (event.target instanceof HTMLButtonElement && event.target !== cancelButton.current) return;
          event.preventDefault();
          act();
        }}
      >
        <div className="sure-details">
          <div className="sure-head">
            <h2 className="mac-title">{shown.title}</h2>
            {shown.warning && <p className="is-bad">{shown.warning}</p>}
            {shown.consequence && <p>{shown.consequence}</p>}
          </div>
          {first && (
            <div>
              <Comparison finding={first} />
              {others > 0 && (
                <Quiet row className="sure-more" onClick={() => setReviewing(true)}>
                  {inSameTest ? `${count(others, "more change")} in this test` : `Show ${number(others)} more`}
                </Quiet>
              )}
            </div>
          )}
          <dl className="sure-facts">
            {shown.tasks.map((task, index) => (
              <TaskRows
                key={task.id}
                task={task}
                hasName={shown.tasks.length > 1 || !shown.title.includes(task.title)}
                hasProject={(!sameProject || index === 0) && Boolean(task.project)}
                hasBranch={Boolean(task.branch) && !shown.title.includes(task.branch!)}
                onOpen={() => setChanges(task)}
              />
            ))}
            {shown.rows.map((row) => (
              <Line key={row.label} label={row.label}>
                {row.value.split("\n").map((text, index) => (
                  <Name key={index} text={text} />
                ))}
              </Line>
            ))}
            {shown.context.length > 0 && (
              <Line label="Details">
                {shown.context.map((fact, index) => (
                  <Name key={index} text={fact} />
                ))}
              </Line>
            )}
            {shown.checks && (
              <Line label="Checks">
                <CheckResult checks={shown.checks} />
              </Line>
            )}
            {shown.afterwards && <Line label="Afterwards">{shown.afterwards}</Line>}
            {ready && <Line label="Undo">{shown.undo}</Line>}
          </dl>
          {request.editor && <fieldset className="sure-editor" disabled={working}>{request.editor(change)}</fieldset>}
          {error ? (
            <p className="is-bad" role="alert">{error}</p>
          ) : (
            !ready && (
              <p className="sure-wait" role="status">
                <span className="sure-spinner" aria-hidden="true" />
                Checking details
              </p>
            )
          )}
        </div>
        <div className="sure-answers">
          <button ref={cancelButton} type="button" className="mac-pill" disabled={working} onClick={cancel}>
            {request.dismissLabel ?? "Cancel"}
          </button>
          {error ? (
            <Pill onClick={again}>Try again</Pill>
          ) : (
            <Pill filled removes={shown.destructive} disabled={!armed || working} onClick={act}>
              {shown.warning ? `${shown.action} anyway` : shown.action}
            </Pill>
          )}
        </div>
      </div>
      {changes && <ChangesSheet task={changes} onClose={() => setChanges(null)} />}
      {reviewing && (
        <Sheet open onClose={() => setReviewing(false)} width={560} padding={20} label="Changes">
          <div className="sure-page">
            <HGIconButton icon="back" label="Back" onClick={() => setReviewing(false)} />
            <div className="sure-page-list">
              {shown.comparison.map((finding, index) => (
                <Comparison key={`${finding.id} ${index}`} finding={finding} full />
              ))}
            </div>
          </div>
        </Sheet>
      )}
    </Sheet>
  );
}

function Line({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </>
  );
}

function TaskRows({ task, hasName, hasProject, hasBranch, onOpen }: { task: Task; hasName: boolean; hasProject: boolean; hasBranch: boolean; onOpen: () => void }) {
  return (
    <>
      {task.files != null && (
        <Line label="Changes">
          <button type="button" className="sure-changes" onClick={onOpen}>
            <span>{count(task.files, "file")}</span>
            <DiffCounts added={task.added ?? 0} removed={task.removed ?? 0} />
          </button>
        </Line>
      )}
      {hasName && (
        <Line label="Task">
          <Name text={task.title} />
        </Line>
      )}
      {hasProject && (
        <Line label="Project">
          <Name text={task.project} />
        </Line>
      )}
      {hasBranch && (
        <Line label="Branch">
          <Name text={task.branch!} />
        </Line>
      )}
    </>
  );
}

const LONGEST = 104;

/** A long name keeps its beginning and its end. A click shows all of it. */
function Name({ text }: { text: string }) {
  const [expanded, setExpanded] = useState(false);
  const isLong = text.length > LONGEST;
  const half = LONGEST / 2 - 1;
  return (
    <span className="sure-name" title={isLong ? text : undefined} aria-label={isLong ? text : undefined} onClick={() => setExpanded(!expanded)}>
      {isLong && !expanded ? `${text.slice(0, half).trimEnd()}…${text.slice(-half).trimStart()}` : text}
    </span>
  );
}

function CheckResult({ checks }: { checks: { state: string; text: string; at?: string | null } }) {
  const [, tick] = useState(0);
  useEffect(() => {
    const timer = window.setInterval(() => tick((now) => now + 1), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  const at = parseTime(checks.at);
  const text = checks.state === "passed" ? "Passed" : checks.state === "failed" ? "Failed" : checks.text;
  return (
    <span className={`sure-check is-${checks.state}`}>
      <i aria-hidden="true" />
      {at ? `${text} ${ago(at)}` : text}
    </span>
  );
}

function ago(date: Date): string {
  const seconds = Math.round((date.getTime() - Date.now()) / 1000);
  const units: Array<[Intl.RelativeTimeFormatUnit, number]> = [["day", 86_400], ["hour", 3_600], ["minute", 60], ["second", 1]];
  const [unit, size] = units.find(([, length]) => Math.abs(seconds) >= length) ?? units[3];
  return new Intl.RelativeTimeFormat("en-US").format(Math.trunc(seconds / size), unit);
}

/** Splits a line into runs that also stand in the other line and runs that do not. */
function compare(text: string, other: string, full: boolean): Array<{ text: string; isNew: boolean }> {
  const tokens = text.match(/\w+|\W/g) ?? [];
  const reference = other.match(/\w+|\W/g) ?? [];
  if (Math.max(tokens.length, reference.length) > 500) return [{ text, isNew: true }];
  const width = reference.length + 1;
  const common = new Uint16Array((tokens.length + 1) * width);
  for (let i = tokens.length - 1; i >= 0; i--) {
    for (let j = reference.length - 1; j >= 0; j--) {
      common[i * width + j] = tokens[i] === reference[j]
        ? common[(i + 1) * width + j + 1] + 1
        : Math.max(common[(i + 1) * width + j], common[i * width + j + 1]);
    }
  }
  const runs: Array<{ text: string; isNew: boolean }> = [];
  for (let i = 0, j = 0; i < tokens.length; i++) {
    while (j < reference.length && tokens[i] !== reference[j] && common[i * width + j + 1] >= common[(i + 1) * width + j]) j++;
    const isNew = j >= reference.length || tokens[i] !== reference[j];
    if (!isNew) j++;
    const last = runs[runs.length - 1];
    if (last?.isNew === isNew) last.text += tokens[i];
    else runs.push({ text: tokens[i], isNew });
  }
  if (full || !runs.some((run) => run.isNew)) return runs;
  return runs.map((run) => (!run.isNew && run.text.length > 36 ? { ...run, text: `${run.text.slice(0, 15)}…${run.text.slice(-15)}` } : run));
}

function Comparison({ finding, full = false }: { finding: Finding; full?: boolean }) {
  const before = finding.before.trim();
  const after = finding.after.trim();
  const line = (text: string, other: string, isAdded: boolean) =>
    text && (
      <div className={`sure-line ${isAdded ? "is-added" : "is-removed"}`} aria-label={`${isAdded ? "After" : "Before"} ${text}`}>
        <span aria-hidden="true">{isAdded ? "+" : "-"}</span>
        <code>{compare(text, other, full).map((run, index) => (run.isNew ? <mark key={index}>{run.text}</mark> : run.text))}</code>
      </div>
    );
  return (
    <div>
      <p className="sure-test">{[finding.path, finding.name].filter(Boolean).join("  ")}</p>
      {line(before, after, false)}
      {line(after, before, true)}
    </div>
  );
}

function ChangesSheet({ task, onClose }: { task: Task; onClose: () => void }) {
  const [value, setValue] = useState<SessionChangesResponse | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let isOpen = true;
    api.getSessionChanges(task.id).then(
      (answer) => isOpen && setValue(answer),
      () => isOpen && setFailed(true)
    );
    return () => {
      isOpen = false;
    };
  }, [task.id]);
  const repos = value && (value as { repos?: Array<{ name: string; files: ChangedFile[] }> | null }).repos;
  return (
    <Sheet open onClose={onClose} width={560} padding={20} label={task.title}>
      <div className="sure-page">
        <HGIconButton icon="back" label="Back" onClick={onClose} />
        <h2 className="sure-page-title">{task.title}</h2>
        {value ? (
          <div className="sure-page-list">
            {repos && repos.length > 1
              ? repos.map((repo) => (
                  <section key={repo.name}>
                    <h3>{repo.name}</h3>
                    <Files files={repo.files} />
                  </section>
                ))
              : <Files files={value.files} />}
          </div>
        ) : failed ? (
          <p>{UNAVAILABLE}</p>
        ) : (
          <span className="sure-spinner" role="status" aria-label="Loading" />
        )}
      </div>
    </Sheet>
  );
}

function Files({ files }: { files: ChangedFile[] }) {
  if (files.length === 0) return <p>No changes to show</p>;
  return files.map((file) => <DiffText key={file.path} file={file} />);
}
