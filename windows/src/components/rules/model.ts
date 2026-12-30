import { ApiError } from "../../api/client";
import { count, nameOf, number, parseTime } from "../../model/words";
import type { MarkKind } from "../Icons";

/** Rules as `RulesModels.swift` and `RulesWork.swift` read, sort and check them. */

type Raw = Record<string, unknown>;

export type TriggerKind = "schedule" | "local" | "github" | "webhook" | "unknown";
export type RuleMode = "ask" | "plan" | "agent" | "unknown";
export type RuleDay = "mon" | "tue" | "wed" | "thu" | "fri" | "sat" | "sun";
export type StepKind = "agent" | "command" | "ask" | "gate" | "notify" | "unknown";
export type StepEffect = "read_only" | "local_copy" | "external_once" | "unknown";
export type FilterOp = "eq" | "prefix" | "contains" | "unknown";
export type RuleDecision = "allow" | "deny" | "mark_done" | "cancel";

export interface RuleFilter {
  key: string;
  op: FilterOp;
  value: string;
}

export interface RuleWhen {
  kind: TriggerKind;
  days: RuleDay[];
  time: string | null;
  zone: string;
  missed_policy: "once" | "skip";
  /** Fields of a schedule that was written by hand. */
  cron: Partial<Record<"minute" | "hour" | "dom" | "month" | "dow", string>>;
  event: string | null;
  branch: string | null;
  agent: string | null;
  interval_seconds: number | null;
  labels: string[];
  author_filter: "any" | "collaborator" | "self" | null;
  scheme: "hmac_v1" | "github" | "unknown";
  filters: RuleFilter[];
  accept_queued: boolean;
}

export interface RuleStep {
  id: string;
  kind: StepKind;
  effect: StepEffect;
  prompt: string | null;
  command: string | null;
  question: string | null;
  options: string[];
  action: string | null;
  when: "always" | "on_change" | "on_failure" | "unknown";
  retries: number;
  timeout_seconds: number;
  retry_from_checkpoint: boolean;
}

export interface RuleSpec {
  schema: number;
  id: string;
  name: string;
  sentence: string;
  when: RuleWhen;
  where: { project_rel: string; session: "new" | "same"; copy: boolean };
  who: { agent: string; model: string; effort: string | null };
  may_do: { mode: RuleMode; commands: string[]; paths: string[] };
  stop: { max_minutes: number; max_tokens: number; max_runs_per_day: number; max_consecutive_failures: number };
  steps: RuleStep[];
}

export interface RuleSummary {
  id: string;
  name: string;
  sentence: string;
  summary: string;
  projectPath: string;
  filePath: string;
  enabled: boolean;
  enabledHash: string | null;
  currentHash: string | null;
  pausedReason: string | null;
  lastError: string | null;
  nextDueAt: string | null;
  lastRun: string | null;
  triggerKind: string | null;
  waitingCount: number;
}

export interface WaitingItem {
  id: string;
  ruleID: string;
  ruleName: string;
  stepRunID: string | null;
  kind: "uncertain" | "approval" | "question" | "stopped" | "file_changed" | "disk_low" | "unknown";
  summary: string;
  payloadHash: string | null;
  heldSince: string | null;
}

export interface Suggestion {
  id: string;
  /** It comes from what the person corrected, not from an agent. */
  isCorrection: boolean;
  projectPath: string;
  target: "rule" | "agents_md" | "claude_md" | "unknown";
  title: string;
  sentence: string;
  draft: string | null;
  sources: Array<{ title: string; at: string | null }>;
  currentHash: string | null;
  preview: string | null;
  offeredAt: string | null;
}

export interface Overview {
  rules: RuleSummary[];
  waiting: WaitingItem[];
  suggestions: Suggestion[];
  pausedAll: boolean;
  diskPaused: boolean;
}

export interface StepRun {
  id: string;
  stepID: string;
  kind: string;
  effect: StepEffect;
  state: string;
  title: string;
  preview: string | null;
  payloadHash: string | null;
  error: string | null;
  result: string | null;
}

export interface RuleRun {
  id: string;
  state: string;
  isQuiet: boolean;
  summary: string | null;
  startedAt: string;
  steps: StepRun[];
}

export interface RuleDetail {
  id: string;
  spec: RuleSpec | null;
  projectPath: string;
  filePath: string;
  enabled: boolean;
  enabledHash: string | null;
  currentHash: string | null;
  pausedReason: string | null;
  diff: string | null;
  activeRun: RuleRun | null;
  heldSteps: StepRun[];
  hookURL: string | null;
  relaySupportsHooks: boolean | null;
}

export interface RuleSecret {
  hookURL: string | null;
  secret: string;
}

export const LIMITS = {
  steps: 20,
  filters: 10,
  history: 50,
  searchAbove: 8,
  active: 20,
  paused: 5,
  interval: [60, 3600, 300],
  minutes: [1, 1440, 60],
  tokens: [1000, 10_000_000, 500_000],
  runs: [1, 48, 6],
  failures: [1, 3, 3],
} as const;

export const DAYS: RuleDay[] = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
export const dayName = (day: string) => day.charAt(0).toUpperCase() + day.slice(1);

export const WORDS = {
  fileChanged: "Rule file changed. Review it before turning the rule back on.",
  diskLow: "Paused until more disk space is free.",
  failedThree: "Failed 3 times, stopped.",
  uncertain: "Check whether this finished before running it again.",
  stopped: "All rules are stopped.",
  notReachable: "Your computer isn’t reachable. Showing last known rules.",
  filesSafe: "Rule files stayed safe.",
  validation: "Check the rule fields and try again.",
  nothing: "Nothing to do",
};

const EVENTS: Record<string, string> = {
  check_failed: "A check fails",
  branch_merged: "A branch is merged",
  limit_reset: "A usage limit resets",
  issue_opened: "An issue is opened",
  issue_labeled: "An issue gets a label",
  issue_updated: "An issue changes",
  pr_opened: "A pull request is opened",
  pr_updated: "A pull request changes",
  pr_check_failed: "A pull request check fails",
};
export const LOCAL_EVENTS = ["check_failed", "branch_merged", "limit_reset"];
export const GITHUB_EVENTS = ["issue_opened", "issue_labeled", "issue_updated", "pr_opened", "pr_updated", "pr_check_failed"];
export const eventName = (event: string) => EVENTS[event] ?? event;

// Reading

const object = (value: unknown): Raw => (value && typeof value === "object" && !Array.isArray(value) ? (value as Raw) : {});
const text = (value: unknown): string | null => (typeof value === "string" && value.trim() ? value : null);
const flag = (value: unknown, otherwise = false): boolean => (typeof value === "boolean" ? value : otherwise);
const amount = (value: unknown, otherwise: number): number => (typeof value === "number" && Number.isFinite(value) ? value : otherwise);
const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);
const texts = (value: unknown): string[] => list(value).filter((one): one is string => typeof one === "string");
const one = <T extends string>(value: unknown, known: readonly T[], otherwise: T): T => (known.includes(value as T) ? (value as T) : otherwise);

export const localZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

export function newSpec(sentence = ""): RuleSpec {
  return {
    schema: 1,
    id: "",
    name: "",
    sentence,
    when: {
      kind: "schedule", days: ["mon", "tue", "wed", "thu", "fri"], time: "08:00", zone: localZone(), missed_policy: "once", cron: {},
      event: null, branch: null, agent: null, interval_seconds: null, labels: [], author_filter: null, scheme: "hmac_v1", filters: [], accept_queued: false,
    },
    where: { project_rel: ".", session: "new", copy: true },
    who: { agent: "local", model: "default", effort: null },
    may_do: { mode: "ask", commands: [], paths: [] },
    stop: { max_minutes: LIMITS.minutes[2], max_tokens: LIMITS.tokens[2], max_runs_per_day: LIMITS.runs[2], max_consecutive_failures: LIMITS.failures[2] },
    steps: [],
  };
}

function readWhen(raw: Raw): RuleWhen {
  const cron: RuleWhen["cron"] = {};
  for (const key of ["minute", "hour", "dom", "month", "dow"] as const) if (raw[key] != null) cron[key] = String(raw[key]);
  const scheme = raw.scheme ?? raw.format;
  return {
    kind: raw.kind == null ? "schedule" : one(raw.kind, ["schedule", "local", "github", "webhook"] as const, "unknown" as TriggerKind),
    days: texts(raw.days).filter((day): day is RuleDay => DAYS.includes(day as RuleDay)),
    time: text(raw.time),
    zone: text(raw.zone) ?? localZone(),
    missed_policy: one(raw.missed_policy, ["once", "skip"] as const, "once"),
    cron,
    event: texts(raw.events)[0] ?? text(raw.event),
    branch: text(raw.branch),
    agent: text(raw.agent),
    interval_seconds: typeof raw.interval_seconds === "number" ? raw.interval_seconds : null,
    labels: texts(raw.labels),
    author_filter: raw.author_filter == null ? null : one(raw.author_filter, ["any", "collaborator", "self"] as const, "any"),
    scheme: scheme == null ? "hmac_v1" : one(scheme, ["hmac_v1", "github"] as const, "unknown" as RuleWhen["scheme"]),
    filters: list(raw.filters).map(object).map((filter) => ({
      key: text(filter.key) ?? "", op: one(filter.op, ["eq", "prefix", "contains"] as const, "unknown" as FilterOp), value: text(filter.value) ?? "",
    })),
    accept_queued: flag(raw.accept_queued),
  };
}

export function readSpec(value: unknown): RuleSpec | null {
  if (!value || typeof value !== "object") return null;
  const raw = object(value);
  const [where, who, may, stop] = [object(raw.where), object(raw.who), object(raw.may_do), object(raw.stop)];
  return {
    schema: amount(raw.schema, 1),
    id: text(raw.id) ?? "",
    name: text(raw.name) ?? "",
    sentence: text(raw.sentence) ?? "",
    when: readWhen(object(raw.when)),
    where: { project_rel: text(where.project_rel) ?? ".", session: one(where.session, ["new", "same"] as const, "new"), copy: flag(where.copy, true) },
    who: { agent: text(who.agent) ?? "local", model: text(who.model) ?? "default", effort: text(who.effort) },
    may_do: {
      mode: may.mode == null ? "ask" : one(may.mode, ["ask", "plan", "agent"] as const, "unknown" as RuleMode),
      commands: texts(may.commands),
      paths: texts(may.paths),
    },
    stop: {
      max_minutes: amount(stop.max_minutes, LIMITS.minutes[2]),
      max_tokens: amount(stop.max_tokens, LIMITS.tokens[2]),
      max_runs_per_day: amount(stop.max_runs_per_day, LIMITS.runs[2]),
      max_consecutive_failures: amount(stop.max_consecutive_failures, LIMITS.failures[2]),
    },
    steps: list(raw.steps).map(object).map((step) => ({
      id: text(step.id) ?? "",
      kind: one(step.kind, ["agent", "command", "ask", "gate", "notify"] as const, "unknown" as StepKind),
      effect: one(step.effect, ["read_only", "local_copy", "external_once"] as const, "unknown" as StepEffect),
      prompt: text(step.prompt),
      command: text(step.command),
      question: text(step.question),
      options: texts(step.options),
      action: text(step.action),
      when: step.when == null ? "always" : one(step.when, ["always", "on_change", "on_failure"] as const, "unknown" as RuleStep["when"]),
      retries: amount(step.retries, 0),
      timeout_seconds: amount(step.timeout_seconds, 1800),
      retry_from_checkpoint: flag(step.retry_from_checkpoint),
    })),
  };
}

/** Only what belongs to its kind of trigger goes to the helper. */
export function writeSpec(spec: RuleSpec): Raw {
  const some = (values: Raw) => Object.fromEntries(Object.entries(values).filter(([, value]) => value != null));
  const { when } = spec;
  const parts: Record<TriggerKind, () => Raw> = {
    schedule: () => ({
      zone: when.zone,
      missed_policy: when.missed_policy,
      ...(Object.keys(when.cron).length ? when.cron : { days: when.days, ...some({ time: when.time }) }),
    }),
    local: () => some({ event: when.event, branch: when.branch, agent: when.agent }),
    github: () => ({ ...some({ event: when.event, branch: when.branch, interval_seconds: when.interval_seconds, author_filter: when.author_filter }), labels: when.labels }),
    webhook: () => ({ scheme: when.scheme, filters: when.filters, accept_queued: when.accept_queued }),
    unknown: () => ({}),
  };
  return { ...spec, when: { kind: when.kind, ...parts[when.kind]() }, who: some(spec.who), steps: spec.steps.map((step) => some({ ...step })) };
}

function readLastRun(value: unknown): string | null {
  if (typeof value === "string") return text(value);
  const raw = object(value);
  if (raw.state === "succeeded" && !flag(raw.has_result)) return WORDS.nothing;
  return text(raw.summary);
}

export function readRule(value: unknown): RuleSummary {
  const raw = object(value);
  const id = text(raw.id) ?? "";
  return {
    id,
    name: text(raw.name) ?? id,
    sentence: text(raw.sentence) ?? "",
    summary: text(raw.summary) ?? "",
    projectPath: text(raw.project_path) ?? "",
    filePath: text(raw.file_path) ?? `.hypergravity/rules/${id}.toml`,
    enabled: flag(raw.enabled),
    enabledHash: text(raw.enabled_hash),
    currentHash: text(raw.current_hash),
    pausedReason: text(raw.paused_reason) ?? (flag(raw.file_changed) ? "file_changed" : null),
    lastError: text(raw.last_error) ?? text(object(raw.last_run).error),
    nextDueAt: text(raw.next_due_at),
    lastRun: readLastRun(raw.last_run),
    triggerKind: text(raw.trigger_kind) ?? text(object(object(raw.spec).when).kind),
    waitingCount: amount(raw.waiting_count, 0),
  };
}

const PAUSED_WORDS: Record<string, string> = { file_changed: WORDS.fileChanged, disk_low: WORDS.diskLow, failed_three_times: WORDS.failedThree };

function readWaiting(value: unknown): WaitingItem | null {
  const raw = object(value);
  const ruleID = text(raw.rule_id) ?? "";
  const stepRunID = text(raw.step_run_id);
  const reason = text(raw.reason) ?? "";
  const kinds = ["uncertain", "approval", "question", "stopped", "file_changed", "disk_low"] as const;
  const said = { rule_step: "approval", failed_three_times: "stopped" }[text(raw.why) ?? reason] ?? raw.why ?? reason;
  const kind = one(raw.kind, kinds, one(said, kinds, "unknown" as WaitingItem["kind"]));
  const summary = text(raw.summary) ?? text(raw.line) ?? PAUSED_WORDS[reason] ?? "";
  const heldSince = text(raw.held_since) ?? text(raw.created_at) ?? text(raw.started_at) ?? text(raw.updated_at);
  const id = text(raw.id) ?? stepRunID ?? text(raw.run_id) ?? (ruleID && `${ruleID}:${kind}:${summary}:${heldSince ?? ""}`);
  if (!id) return null;
  return { id, ruleID, ruleName: text(raw.rule_name) ?? text(raw.title) ?? ruleID, stepRunID, kind, summary, payloadHash: text(raw.payload_sha256), heldSince };
}

export function readSuggestion(value: unknown): Suggestion | null {
  const raw = object(value);
  const id = text(raw.id);
  if (!id) return null;
  let evidence = raw.evidence ?? raw.evidence_json;
  if (typeof evidence === "string") {
    try {
      evidence = JSON.parse(evidence);
    } catch {
      evidence = null;
    }
  }
  const sources = Array.isArray(evidence) ? evidence : list(object(evidence).sources);
  const sentence = text(raw.sentence) ?? "";
  return {
    id,
    isCorrection: raw.source === "correction",
    projectPath: text(raw.project_path) ?? "",
    target: one(raw.target, ["rule", "agents_md", "claude_md"] as const, "unknown" as Suggestion["target"]),
    title: text(raw.title) ?? sentence,
    sentence,
    draft: text(raw.draft_content),
    sources: sources.map(object).map((source) => ({ title: text(source.title) ?? "", at: text(source.at) })),
    currentHash: text(raw.current_hash),
    preview: text(raw.diff_preview),
    offeredAt: text(raw.last_offered_at) ?? text(raw.created_at),
  };
}

export function readOverview(value: unknown): Overview {
  const raw = object(value);
  return {
    rules: list(raw.rules).map(readRule),
    waiting: list(raw.waiting).map(readWaiting).filter((item) => item !== null),
    suggestions: list(raw.suggestions).map(readSuggestion).filter((item) => item !== null),
    pausedAll: flag(raw.paused_all),
    diskPaused: flag(raw.disk_paused),
  };
}

const HELD = ["waiting_approval", "waiting_question", "uncertain"];

function readStep(value: unknown): StepRun {
  const raw = object(value);
  const result = raw.result_json ?? raw.result;
  const stepID = text(raw.step_id) ?? "";
  return {
    id: text(raw.step_run_id) ?? text(raw.id) ?? stepID,
    stepID,
    kind: text(raw.kind) ?? "unknown",
    effect: one(raw.effect, ["read_only", "local_copy", "external_once"] as const, "unknown" as StepEffect),
    state: text(raw.state) ?? (flag(raw.is_uncertain) ? "uncertain" : "unknown"),
    title: text(raw.action) ?? text(raw.line) ?? stepID,
    preview: text(raw.payload_preview) ?? text(object(raw.proof).text),
    payloadHash: text(raw.payload_sha256),
    error: text(raw.error),
    result: result == null ? null : typeof result === "string" ? text(result) : JSON.stringify(result, null, 2),
  };
}

export function readRun(value: unknown): RuleRun {
  const raw = object(value);
  const steps = list(raw.steps).map(readStep);
  return {
    id: text(raw.run_id) ?? text(raw.id) ?? "",
    state: text(raw.state) ?? "unknown",
    isQuiet: raw.state === "succeeded" && !flag(raw.has_result) && !steps.some((step) => HELD.includes(step.state) || step.state === "failed"),
    summary: text(raw.summary),
    startedAt: text(raw.started_at) ?? "",
    steps,
  };
}

export function readDetail(value: unknown): RuleDetail {
  const raw = { ...object(object(value).state), ...object(value) };
  const spec = readSpec(raw.spec);
  const id = text(raw.id) ?? spec?.id ?? "";
  return {
    id,
    spec,
    projectPath: text(raw.project_path) ?? "",
    filePath: text(raw.file_path) ?? `.hypergravity/rules/${id}.toml`,
    enabled: flag(raw.enabled),
    enabledHash: text(raw.enabled_hash),
    currentHash: text(raw.current_hash),
    pausedReason: text(raw.paused_reason) ?? (flag(raw.file_changed) ? "file_changed" : null),
    diff: text(raw.file_changed_diff) ?? text(raw.diff),
    activeRun: raw.active_run ? readRun(raw.active_run) : null,
    heldSteps: list(raw.held_steps).map(readStep),
    hookURL: text(raw.hook_url),
    relaySupportsHooks: typeof raw.relay_supports_hooks === "boolean" ? raw.relay_supports_hooks : text(raw.relay_note) ? false : null,
  };
}

/** What waits for an answer, whether the helper names it as held or only inside the run. */
export function heldSteps(rule: RuleDetail): StepRun[] {
  const all = [...rule.heldSteps, ...(rule.activeRun?.steps.filter((step) => HELD.includes(step.state)) ?? [])];
  return all.filter((step, index) => all.findIndex((other) => other.id === step.id) === index);
}

export function canRunNow(rule: RuleDetail): boolean {
  return rule.enabled && !rule.pausedReason && !rule.activeRun;
}

/** What comes back from a change of a rule, with the secret that is shown only once. */
export function readMutation(value: unknown): { rule: RuleDetail; secret: RuleSecret | null } {
  const raw = object(value);
  const secret = text(raw.webhook_secret);
  const rule = readDetail(raw.rule ?? raw);
  return { rule, secret: secret ? { hookURL: text(raw.hook_url) ?? rule.hookURL, secret } : null };
}

export function readPreview(value: unknown): { spec: RuleSpec | null; runs: string[]; dst: string | null; note: string | null } {
  const raw = object(value);
  return { spec: readSpec(raw.parts), runs: texts(raw.last_three_runs), dst: text(raw.dst_note), note: text(raw.parse_note) };
}

// Sorting

export const isActive = (rule: Pick<RuleSummary, "enabled" | "pausedReason">) => rule.enabled && !rule.pausedReason;

export function markOfRule(rule: RuleSummary): MarkKind {
  if (rule.waitingCount > 0) return "waiting";
  switch (rule.pausedReason) {
    case null:
      return rule.enabled ? "ready" : "done";
    case "manual":
      return "done";
    case "failed_three_times":
    case "gh_signed_out":
    case "gh_missing":
      return "failed";
    default:
      return "unfinished";
  }
}

export function statusOf(rule: RuleSummary): string | null {
  switch (rule.pausedReason) {
    case "file_changed":
      return WORDS.fileChanged;
    case "disk_low":
      return WORDS.diskLow;
    case "failed_three_times":
      return rule.lastError ? `${WORDS.failedThree} Last error: ${rule.lastError}` : WORDS.failedThree;
    case "paused_all":
      return WORDS.stopped;
    case "gh_signed_out":
    case "gh_missing":
      return rule.lastError ?? rule.lastRun;
    default:
      return rule.lastRun ?? rule.lastError;
  }
}

const byName = (a: { name: string; id: string }, b: { name: string; id: string }) =>
  a.name.localeCompare(b.name, undefined, { sensitivity: "base" }) || a.id.localeCompare(b.id);
const byTime = (a: string | null, b: string | null, newestFirst = false) => {
  const [first, second] = [parseTime(a)?.getTime(), parseTime(b)?.getTime()];
  if (first === undefined || second === undefined) return first === second ? 0 : first === undefined ? 1 : -1;
  return newestFirst ? second - first : first - second;
};

const PAUSED_ORDER = ["file_changed", "failed_three_times", "disk_low", "gh_signed_out", "gh_missing"];
const pausedRank = (rule: RuleSummary) => {
  const at = PAUSED_ORDER.indexOf(rule.pausedReason ?? "");
  return at < 0 ? 5 : Math.min(at, 3);
};
const WAITING_ORDER: Array<WaitingItem["kind"]> = ["uncertain", "approval", "question", "stopped", "file_changed", "disk_low", "unknown"];

export function sortWaiting(items: WaitingItem[]): WaitingItem[] {
  return [...items].sort(
    (a, b) => WAITING_ORDER.indexOf(a.kind) - WAITING_ORDER.indexOf(b.kind) || byTime(a.heldSince, b.heldSince) || byName({ name: a.ruleName, id: a.id }, { name: b.ruleName, id: b.id })
  );
}

export function sortSuggestions(items: Suggestion[]): Suggestion[] {
  return [...items].sort((a, b) => byTime(a.offeredAt, b.offeredAt, true) || a.id.localeCompare(b.id));
}

export function ruleSections(rules: RuleSummary[], query: string): { on: RuleSummary[]; paused: RuleSummary[] } {
  const needle = query.trim().toLowerCase();
  const found = !needle
    ? rules
    : rules.filter((rule) =>
        [rule.name, rule.id, rule.sentence, rule.summary, rule.projectPath, rule.pausedReason, rule.lastError, rule.lastRun].some((part) => part?.toLowerCase().includes(needle))
      );
  return {
    on: found.filter(isActive).sort((a, b) => Number(b.waitingCount > 0) - Number(a.waitingCount > 0) || byTime(a.nextDueAt, b.nextDueAt) || byName(a, b)),
    paused: found.filter((rule) => !isActive(rule)).sort((a, b) => pausedRank(a) - pausedRank(b) || byName(a, b)),
  };
}

// Words

export function heldFor(since: string | null, now = Date.now()): string | null {
  const from = parseTime(since);
  if (!from) return null;
  const seconds = Math.max(1, Math.floor((now - from.getTime()) / 1000));
  if (seconds < 60) return `Held ${seconds}s`;
  if (seconds < 3600) return `Held ${Math.floor(seconds / 60)}m`;
  if (seconds < 86_400) return `Held ${Math.floor(seconds / 3600)}h`;
  return `Held ${Math.floor(seconds / 86_400)}d`;
}

export function runTime(raw: string, now = new Date()): string {
  const date = parseTime(raw);
  if (!date) return raw;
  const time = date.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
  if (date.toDateString() === now.toDateString()) return `Today ${time}`;
  const before = new Date(now);
  before.setDate(now.getDate() - 1);
  if (date.toDateString() === before.toDateString()) return `Yesterday ${time}`;
  return date.toLocaleDateString("en-US", { month: "short", day: "numeric", ...(date.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }) });
}

export function targetFile(target: Suggestion["target"]): string {
  return { agents_md: "AGENTS.md", claude_md: "CLAUDE.md", rule: "Rule file", unknown: "Rule file" }[target];
}

/** "Suggested rule for Harbor", or "Add to Harbor AGENTS.md:". */
export function suggestionNote(item: Suggestion): string {
  const project = nameOf(item.projectPath);
  if (item.target === "rule") return project ? `Suggested rule for ${project}` : item.sentence;
  return `Add to ${project ? `${project} ` : ""}${targetFile(item.target)}:`;
}

export function sourcesLine(item: Suggestion): string | null {
  const parts = item.sources
    .filter((source) => source.title.trim())
    .map((source) => {
      const at = parseTime(source.at);
      return at ? `${source.title.trim()} (${at.toLocaleDateString("en-US", { month: "short", day: "numeric" })})` : source.title.trim();
    });
  return parts.length ? `From: ${parts.join(", ")}` : null;
}

export const sessionsLine = (item: Suggestion): string | null => (item.sources.length ? count(item.sources.length, "session") : null);

export function lastThree(runs: string[], zone: string): string | null {
  const said = runs
    .map(parseTime)
    .filter((date) => date !== null)
    .slice(0, 3)
    .map((date) => {
      const parts = Object.fromEntries(
        new Intl.DateTimeFormat("en-US", {
          timeZone: isZone(zone) ? zone : undefined, weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
        }).formatToParts(date).map((part) => [part.type, part.value])
      );
      return `${parts.weekday} ${parts.month} ${parts.day} at ${parts.hour}:${parts.minute} ${parts.dayPeriod}`;
    });
  return said.length ? `Would have run: ${said.join(", ")}` : null;
}

const GAP = "Clocks skip this time in spring, so it runs at the next valid time.";
const FOLD = "Clocks repeat this time in fall, so it runs once on the first occurrence.";

function wallAt(date: Date, zone: string): { seconds: number; day: number; offset: number } {
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat("en-US", {
      timeZone: zone, hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric", second: "numeric",
    }).formatToParts(date).map((part) => [part.type, Number(part.value)])
  );
  const wall = Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute, parts.second);
  return { seconds: parts.hour * 3600 + parts.minute * 60 + parts.second, day: new Date(wall).getUTCDay(), offset: Math.round((wall - Math.floor(date.getTime() / 1000) * 1000) / 1000) };
}

/** Whether a time falls into the hour that is skipped or repeated when the clocks change. */
export function clockChangeNote(when: RuleWhen, said: string | null, now = new Date()): string | null {
  if (said) return { gap: GAP, spring_forward: GAP, spring_gap: GAP, fold: FOLD, fall_back: FOLD, fall_fold: FOLD }[said.trim().toLowerCase()] ?? said;
  const time = when.time ? wallTime(when.time) : null;
  if (when.kind !== "schedule" || !time || !when.days.length || !isZone(when.zone)) return null;
  const wanted = time.hour * 3600 + time.minute * 60;
  const hour = 3_600_000;
  let from = Math.floor(now.getTime() / hour) * hour;
  let before = wallAt(new Date(from), when.zone).offset;
  for (let day = 0; day < 400; day += 1, from += 24 * hour) {
    if (wallAt(new Date(from + 24 * hour), when.zone).offset === before) continue;
    let change = from;
    while (wallAt(new Date(change + hour), when.zone).offset === before) change += hour;
    change += hour;
    const at = wallAt(new Date(change), when.zone);
    const shift = at.offset - before;
    // The skipped hour starts at the old time, the repeated one at the new time.
    const start = shift > 0 ? (at.seconds - shift + 86_400) % 86_400 : at.seconds;
    const delta = (wanted - start + 86_400) % 86_400;
    const weekday = (at.day + Math.floor((start + delta) / 86_400) + 6) % 7;
    if (delta < Math.abs(shift) && when.days.includes(DAYS[weekday])) return shift > 0 ? GAP : FOLD;
    before = at.offset;
  }
  return null;
}

export function whenLine(when: RuleWhen): string {
  switch (when.kind) {
    case "schedule":
      return `${when.days.map(dayName).join(", ")} ${when.time ?? ""}, ${when.zone}`;
    case "local":
      return when.event ? eventName(when.event) : "Local";
    case "github":
      return `GitHub: ${eventName(when.event ?? "")}`;
    case "webhook":
      return `Web message (${when.scheme})`;
    default:
      return "Trigger";
  }
}

export function whereLine({ project_rel, session, copy }: RuleSpec["where"]): string {
  return [project_rel === "." ? "" : project_rel, session === "same" ? "Same session" : "New session", copy ? "Own copy" : ""].filter(Boolean).join(", ");
}

export function mayDoLine({ mode, commands, paths }: RuleSpec["may_do"]): string {
  const name = { ask: "Ask", plan: "Plan", agent: "Confirm", unknown: "unknown" }[mode];
  return [name, ...commands, ...paths].join(", ");
}

export const stopLine = (stop: RuleSpec["stop"]) =>
  `${stop.max_minutes} min, usage limit ${number(stop.max_tokens)}, ${stop.max_runs_per_day} per day, ${stop.max_consecutive_failures} failures`;

/** What went wrong, and that no rule file was harmed by it. */
export function ruleProblem(error: unknown): string {
  const said = error instanceof ApiError ? error.detail.trim() : error instanceof Error ? error.message : String(error);
  const status = error instanceof ApiError ? error.status : undefined;
  const words = said || (status === 409 ? "Rule state changed elsewhere. Reload and review before trying again." : WORDS.validation);
  if (/file/i.test(words)) return words;
  return `${/[.?]$/.test(words) ? words : `${words}.`} ${WORDS.filesSafe}`;
}

// Checking

export function slugOf(name: string): string {
  return name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+/, "").slice(0, 63).replace(/-+$/, "");
}

export function isZone(zone: string): boolean {
  try {
    return zone !== "" && Boolean(new Intl.DateTimeFormat("en-US", { timeZone: zone }));
  } catch {
    return false;
  }
}

function wallTime(raw: string): { hour: number; minute: number } | null {
  const [, hour, minute] = /^([01]\d|2[0-3]):([0-5]\d)$/.exec(raw) ?? [];
  return hour === undefined ? null : { hour: Number(hour), minute: Number(minute) };
}

function isCronField(raw: string, [least, most]: readonly [number, number], names: boolean): boolean {
  const valueOf = (part: string) => (/^\d+$/.test(part) ? Number(part) : names ? ["sun", "mon", "tue", "wed", "thu", "fri", "sat"].indexOf(part.toLowerCase()) : -1);
  const isIn = (value: number) => value >= least && value <= most;
  return raw.trim().split(",").every((part) => {
    const [base, step, ...more] = part.split("/");
    if (more.length || (step !== undefined && !/^0*[1-9]\d*$/.test(step))) return false;
    if (base === "*") return true;
    const [from, to, ...rest] = base.split("-");
    if (rest.length || !isIn(valueOf(from))) return false;
    return to === undefined || (isIn(valueOf(to)) && valueOf(from) <= valueOf(to));
  });
}

/** The first thing that keeps a rule from being saved. */
export function firstError(spec: RuleSpec): string | null {
  const { when, stop } = spec;
  const outside = (value: number, [least, most]: readonly number[]) => value < least || value > most;
  if (!spec.name.trim()) return "Enter a rule name.";
  if (spec.id && !/^[a-z0-9][a-z0-9-]{0,62}$/.test(spec.id)) return "Use lowercase letters, digits, and hyphens.";
  switch (when.kind) {
    case "schedule": {
      if (!isZone(when.zone)) return "Choose a valid time zone.";
      const ranges = { minute: [0, 59], hour: [0, 23], dom: [1, 31], month: [1, 12], dow: [0, 7] } as const;
      const fields = Object.entries(when.cron) as Array<[keyof typeof ranges, string]>;
      if (fields.length) {
        if (!fields.every(([key, value]) => isCronField(value, ranges[key], key === "dow"))) return "Enter valid schedule fields.";
        break;
      }
      if (!when.time) return "Choose a run time.";
      if (!wallTime(when.time)) return "Use a 24-hour time such as 08:00.";
      if (!when.days.length) return "Choose at least one day.";
      break;
    }
    case "local":
      if (!LOCAL_EVENTS.includes(when.event ?? "")) return "Choose a valid local event.";
      break;
    case "github":
      if (!GITHUB_EVENTS.includes(when.event ?? "")) return "Choose at least one GitHub event.";
      if (when.interval_seconds !== null && outside(when.interval_seconds, LIMITS.interval)) return "Check interval must be between 60 and 3,600 seconds.";
      break;
    case "webhook":
      if (when.scheme === "unknown") return "Choose a supported web message format.";
      if (when.filters.length > LIMITS.filters) return "Use at most 10 message filters.";
      if (when.filters.some((filter) => !filter.key.trim() || filter.op === "unknown" || !filter.value.trim())) return "Each message filter needs a key, match rule, and value.";
      break;
    default:
      return "Choose a supported trigger.";
  }
  if (spec.may_do.mode === "unknown") return "Choose Ask, Plan, or Confirm mode.";
  if (outside(stop.max_minutes, LIMITS.minutes)) return "Time limit must be between 1 and 1,440 minutes.";
  if (outside(stop.max_tokens, LIMITS.tokens)) return "Work budget must be between 1,000 and 10,000,000.";
  if (outside(stop.max_runs_per_day, LIMITS.runs)) return "Runs per day must be between 1 and 48.";
  if (outside(stop.max_consecutive_failures, LIMITS.failures)) return "Failure stop limit must be between 1 and 3.";
  if (spec.steps.length > LIMITS.steps) return "Use at most 20 steps per rule.";
  if (!spec.steps.length) return "Add at least one step.";
  const ids = spec.steps.map((step) => step.id.trim());
  if (ids.some((id, index) => !id || ids.indexOf(id) !== index)) return "Each step needs a unique ID.";
  if (spec.steps.some((step) => step.kind === "unknown" || step.effect === "unknown" || step.when === "unknown")) return "Each step needs a supported type, effect, and run rule.";
  const needs: Partial<Record<StepKind, keyof RuleStep>> = { command: "command", ask: "question", gate: "action" };
  if (spec.steps.some((step) => needs[step.kind] && !step[needs[step.kind]!])) return "Fill in the required command, question, or approval action for each step.";
  if (spec.steps.some((step) => step.retries < 0 || step.timeout_seconds <= 0)) return "Step retries and timeout must be valid.";
  if (spec.may_do.mode === "ask" && spec.steps.some((step) => step.kind === "command" || step.effect === "local_copy")) return "Ask mode allows only read-only steps.";
  return null;
}

/** What is sent for a draft: its sentence, an ID for a new rule, and one step if it names none. */
export function finished(draft: RuleSpec, sentence: string, id: string | null): RuleSpec {
  const said = sentence.trim();
  const steps = draft.steps.length ? draft.steps : [
    {
      id: "run", kind: "agent" as const, effect: draft.may_do.mode === "agent" ? ("local_copy" as const) : ("read_only" as const), prompt: said || draft.name.trim() || null,
      command: null, question: null, options: [], action: null, when: "always" as const, retries: 0, timeout_seconds: 180, retry_from_checkpoint: false,
    },
  ];
  return { ...draft, sentence: said, id: id ?? (draft.id || slugOf(draft.name)), steps };
}

/** A mode other than Ask always works in a copy, and Ask only reads. */
export function withMode(spec: RuleSpec, mode: RuleMode): RuleSpec {
  if (mode !== "ask") return { ...spec, may_do: { ...spec.may_do, mode }, where: { ...spec.where, copy: true } };
  const steps = spec.steps.map((step) => (step.kind === "agent" && step.effect === "local_copy" ? { ...step, effect: "read_only" as const } : step));
  return { ...spec, may_do: { ...spec.may_do, mode }, steps };
}

const MODE_RANK: Record<RuleMode, number> = { ask: 0, plan: 1, agent: 2, unknown: 3 };
const EFFECT_RANK: Record<StepEffect, number> = { read_only: 0, local_copy: 1, external_once: 2, unknown: 3 };

/** Whether a rule may do more than before. The helper pauses such a rule until it is reviewed. */
export function widens(old: RuleSpec, now: RuleSpec): boolean {
  const adds = (before: string[], after: string[]) => after.some((entry) => !before.includes(entry));
  if (now.where.project_rel !== old.where.project_rel || (old.where.copy && !now.where.copy)) return true;
  if (old.may_do.mode === "unknown" ? now.may_do.mode !== "ask" : MODE_RANK[now.may_do.mode] > MODE_RANK[old.may_do.mode]) return true;
  if (adds(old.may_do.commands, now.may_do.commands) || adds(old.may_do.paths, now.may_do.paths)) return true;
  if ((Object.keys(now.stop) as Array<keyof RuleSpec["stop"]>).some((key) => now.stop[key] > old.stop[key])) return true;
  const isGateKept = (gate: RuleStep) =>
    now.steps.some((step) => step.id === gate.id && step.kind === "gate" && step.action === gate.action && step.when === gate.when && step.effect === gate.effect);
  if (old.steps.some((step) => step.kind === "gate" && !isGateKept(step))) return true;
  return now.steps.some((step) => {
    const prior = old.steps.find((other) => other.id === step.id);
    if (!prior) return step.kind === "command" || step.kind === "unknown" || step.effect !== "read_only";
    if (prior.kind !== step.kind && (step.kind === "unknown" || step.kind === "command")) return true;
    if (prior.kind === "unknown" && !["unknown", "notify", "ask"].includes(step.kind)) return true;
    if (EFFECT_RANK[step.effect] > EFFECT_RANK[prior.effect]) return true;
    if (step.kind !== "command") return false;
    return step.command !== prior.command || step.when !== prior.when || step.retries > prior.retries || step.timeout_seconds > prior.timeout_seconds;
  });
}

/** Where a rule file is, if it is one of this project. */
export function ruleFile(path: string, project: string): string | null {
  const [folder, whole] = [project, path].map((one) => one.replace(/\\/g, "/").replace(/\/+$/, ""));
  if (!folder) return null;
  const relative = whole.toLowerCase().startsWith(`${folder.toLowerCase()}/`) ? whole.slice(folder.length + 1) : whole;
  return /^\.hypergravity\/rules\/[^/]+\.toml$/.test(relative) ? `${project.replace(/[\\/]+$/, "")}${project.includes("\\") ? "\\" : "/"}${relative.replace(/\//g, project.includes("\\") ? "\\" : "/")}` : null;
}
