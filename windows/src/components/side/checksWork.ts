import { api } from "../../api/client";
import { shortDuration, shortTime } from "../../model/words";
import { wordsOf } from "../../state/app";
import { Store } from "../../state/store";
import type { ProofSummary, Work } from "../../types/hypergravity";
import type { MarkKind } from "../Icons";
import type { GuardFinding } from "./diff";
import { Changes, Checks as Words, Row } from "./words";

/** How a check went last. */
export interface CheckResult {
  state: "passed" | "failed" | "stopped" | "running" | "waiting" | "none" | "looking";
  isOld: boolean;
  passed: number;
  failed: number;
  seconds?: number;
  at?: string;
  firstFailure?: string;
  /** The names of the single tests that failed, where the output tells them. */
  failures: string[];
  place?: string;
  output: string;
  /** Why it could not come to a real end. */
  explanation?: string;
}

export interface Check {
  id: string;
  name: string;
  command: string;
  folder?: string;
  /** It runs for this project, because a person said so. */
  isChosen: boolean;
  result?: CheckResult;
}

export interface CheckList {
  checks: Check[];
  /** The chosen ones run after every run that changed something. */
  byItself: boolean;
  /** Any but 0 means that failures are sent back by themselves. */
  rounds: number;
  findings: GuardFinding[];
  proof: ProofSummary | null;
  /** Only where the project has several repositories. */
  repos: RepoChecks[];
}

export interface RepoChecks {
  id: string;
  name: string;
  rel_path?: string;
  hasChanges: boolean;
  checks: Check[];
}

function resultOf(raw: Record<string, any>): CheckResult {
  const failed = raw.failed ?? 0;
  const isUnsaid = raw.state === "old" || !raw.state;
  // One that is old says nothing about how it went. The numbers do.
  const state = isUnsaid ? (failed > 0 ? "failed" : "passed") : raw.state;
  const isUnexplained = state === "failed" && failed === 0 && !raw.first_failure;
  return {
    state,
    failed,
    isOld: raw.state === "old" || raw.is_old === true,
    passed: raw.passed ?? 0,
    seconds: raw.seconds ?? undefined,
    at: raw.at ?? undefined,
    firstFailure: raw.first_failure || undefined,
    failures: raw.failures ?? [],
    place: raw.where ?? undefined,
    output: raw.output ?? "",
    explanation: (raw.reason || isUnexplained) && raw.line ? raw.line : undefined,
  };
}

const checkOf = (one: Record<string, any>): Check => ({
  id: one.id,
  name: one.name,
  command: one.command ?? "",
  folder: one.folder || undefined,
  isChosen: one.is_chosen === true,
  result: one.result ? resultOf(one.result) : undefined,
});

function listOf(raw: Record<string, any>): CheckList {
  const repos = (raw.repos ?? []).map((one: Record<string, any>) => ({ id: one.id, name: one.name ?? one.id, rel_path: one.rel_path, hasChanges: one.has_changes === true, checks: (one.checks ?? []).map(checkOf) }));
  return {
    checks: (raw.checks ?? []).map(checkOf),
    repos: repos.length > 1 ? repos : [],
    byItself: raw.by_itself === true,
    rounds: Math.min(Math.max(raw.rounds ?? 3, 0), 3),
    findings: raw.guard_findings ?? [],
    proof: raw.proof ?? null,
  };
}

interface State {
  list: CheckList | null;
  isSending: boolean;
  problem: string | null;
  /** Ticked by the person who is choosing right now. */
  ticked: ReadonlySet<string> | null;
  /** A command of their own, as they type it. */
  own: string;
}

/** The checks of one session. */
class ChecksWork extends Store<State> {
  private rounds = 0;

  constructor(readonly id: string) {
    super({ list: null, isSending: false, problem: null, ticked: null, own: "" });
  }

  look = async () => {
    try {
      this.set({ list: listOf(await api.getSessionChecks(this.id)), problem: null });
    } catch (error) {
      this.set({ problem: wordsOf(error) });
    }
  };

  /** Runs one, or all that are chosen. */
  run = () => this.send(() => api.runSessionChecks(this.id));
  stop = () => this.send(() => api.stopSessionChecks(this.id));

  startChoosing = () => this.set(({ list }) => ({ ticked: new Set(list?.checks.filter((one) => one.isChosen).map((one) => one.id)) }));
  stopChoosing = () => this.set({ ticked: null, own: "" });
  tick(id: string, isOn: boolean) {
    this.set(({ ticked }) => {
      const next = new Set(ticked);
      if (isOn) next.add(id);
      else next.delete(id);
      return { ticked: next };
    });
  }

  /** These count for the whole project from now on, and run at once. */
  async choose() {
    const { list, ticked, own } = this.get();
    if (!list) return;
    // In the order they stand in, so that the quick ones stay first.
    const known = list.checks.filter((one) => ticked?.has(one.id)).map((one) => one.id);
    const typed = asCommand(own);
    if (await this.send(() => api.runSessionChecks(this.id, { trust: [...known, ...(typed ? [{ command: typed }] : [])] }))) this.stopChoosing();
  }

  async setByItself(isOn: boolean, project: string) {
    this.change({ byItself: isOn });
    try {
      await api.updateProject(project, { checks_by_itself: isOn });
    } catch (error) {
      this.change({ byItself: !isOn });
      this.set({ problem: wordsOf(error) });
    }
  }

  async setRounds(rounds: number, project: string) {
    const old = this.get().list?.rounds ?? 3;
    const mine = (this.rounds += 1);
    this.change({ rounds });
    try {
      await api.updateProject(project, { rounds });
      if (mine === this.rounds) this.set({ problem: null });
    } catch (error) {
      if (mine !== this.rounds) return;
      this.change({ rounds: old });
      this.set({ problem: wordsOf(error) });
    }
  }

  private change(patch: Partial<CheckList>) {
    this.set(({ list }) => ({ list: list && { ...list, ...patch } }));
  }

  private async send(work: () => Promise<unknown>): Promise<boolean> {
    if (this.get().isSending) return false;
    this.set({ isSending: true });
    try {
      await work();
      this.set({ problem: null });
    } catch (error) {
      this.set({ problem: wordsOf(error) });
      return false;
    } finally {
      this.set({ isSending: false });
    }
    await this.look();
    return true;
  }
}

const all = new Map<string, ChecksWork>();

export function checksOf(id: string): ChecksWork {
  let one = all.get(id);
  if (!one) all.set(id, (one = new ChecksWork(id)));
  return one;
}

const SIGNS: Record<string, string> = { "\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'", "\u2014": "--", "\u2013": "--", "\u2026": "..." };

/** A typed command without what a keyboard that corrects makes of quotes and dashes. */
export const asCommand = (text: string) => text.trim().replace(/[\u201c\u201d\u2018\u2019\u2014\u2013\u2026]/g, (sign) => SIGNS[sign]);

// What the page says

export type Stage = "looking" | "nothing" | "choose" | "notRun" | "old" | "waiting" | "running" | "stopped" | "failed" | "passed";

export interface CheckWords {
  stage: Stage;
  title: string;
  note?: string;
  isBlocked?: boolean;
  /** The first failure of all, with the name of its check. */
  firstFailure?: { check: string; text: string };
}

export function checkWords(list: CheckList | null, work: Work["checks"], project: string): CheckWords {
  if (!list) return { stage: "looking", title: Words.looking };
  const chosen = list.checks.filter((one) => one.isChosen);
  const results = chosen.flatMap((one) => (one.result ? [one.result] : []));
  const current = chosen.find((one) => one.result?.state === "running");
  const isWaiting = work?.state === "waiting" || (!work && !current && results.some((one) => one.state === "waiting"));
  const isRunning = work?.state === "running" || Boolean(current);
  const isOld = work?.state === "old" || results.some((one) => one.isOld);
  const clear = list.findings.filter((one) => one.clear);
  const blocked = Math.max(clear.length, work?.guard_blocked ?? 0);
  // Findings of an older state of the files must not hide that the results are old.
  if (!isWaiting && !isRunning && !(isOld && !work?.guard_blocked) && blocked > 0) {
    return { stage: "failed", isBlocked: true, title: Words.blocked(blocked), note: clear[0]?.fact };
  }
  if (!list.checks.length) return { stage: "nothing", title: Words.nothing, note: Words.nothingNote(project) };
  if (!chosen.length) return { stage: "choose", title: Words.choose, note: Words.chooseNote(project) };
  if (isWaiting) return { stage: "waiting", title: Words.waiting, note: Words.waitingNote };
  if (isRunning) {
    const name = current?.name ?? work?.name;
    return { stage: "running", title: name ? Words.running(name) : Words.runningSome, note: placeWords(current?.result?.place ?? work?.where, false) };
  }
  if (!results.length) return { stage: "notRun", title: Words.notRun, note: Words.notRunNote(chosen.map((one) => one.name), project) };
  const sum = sumOf(chosen);
  const last = results.flatMap((one) => one.at ?? []).sort().at(-1);
  const at = last ? shortTime(last) : undefined;
  if (isOld) return { stage: "old", title: Words.old, note: Words.oldNote(sum, at) };
  if (work?.state === "stopped" || results.some((one) => one.state === "stopped")) return { stage: "stopped", title: Words.stopped };
  const stage = results.some((one) => one.state === "failed") ? "failed" : "passed";
  const seconds = results.reduce((all, one) => all + (one.seconds ?? 0), 0);
  const time = at && (seconds > 0 ? Row.ended(at, shortDuration(seconds)) : at);
  const note = [placeWords(results[0].place, true), time && `${time}.`];
  if (stage === "passed" && (list.findings.length || work?.guard_warned)) return { stage, title: Changes.guardFindings, note: list.findings[0]?.fact };
  const broken = chosen.find((one) => one.result?.state === "failed" && one.result.firstFailure);
  return {
    stage,
    title: sum,
    note: [...note, stage === "passed" && Words.secretChanges].filter(Boolean).join(" "),
    firstFailure: broken && { check: broken.name, text: broken.result!.firstFailure! },
  };
}

/** "32 passed, 2 failed", or the names where the output has no numbers. */
function sumOf(checks: Check[]): string {
  const results = checks.flatMap((one) => one.result ?? []);
  const passed = results.reduce((sum, one) => sum + one.passed, 0);
  const failed = results.reduce((sum, one) => sum + one.failed, 0);
  const bad = checks.filter((one) => one.result?.state === "failed");
  // A build that fails has no numbers, so the ones of the tests before it would hide it.
  if (bad.some((one) => one.result!.failed === 0)) {
    return bad.length === 1 ? (bad[0].result!.explanation ?? Words.failed(bad[0].name)) : Words.someFailed(bad.length, checks.length);
  }
  if (passed + failed > 0) return Words.numbers(passed, failed);
  return checks.length === 1 ? Words.passed(checks[0].name) : Words.allPassed(checks.length);
}

function placeWords(place: string | null | undefined, isOver: boolean): string | undefined {
  if (place === "copy") return isOver ? Words.wasInCopy : Words.inCopy;
  if (place === "folder") return isOver ? Words.wasInFolder : Words.inFolder;
  return undefined;
}

/** How it went, for the end of its row. */
export function outcomeOf({ result }: Check): string | undefined {
  if (result?.state === "passed") return Words.rowPassed(result.passed);
  if (result?.state === "failed") return Words.rowFailed(result.failed);
  return result?.state === "stopped" ? Words.rowStopped : undefined;
}

export function markOf({ result }: Check): MarkKind {
  switch (result?.state) {
    case "running":
      return "working";
    case "passed":
      return result.isOld ? "done" : "arrived";
    case "failed":
      return result.isOld ? "done" : "failed";
    case "stopped":
      return "unfinished";
    default:
      return "done";
  }
}

/** The command, and where it runs if that is not the top of the project. */
export const commandOf = (check: Check) => (check.folder ? Words.command(check.command, check.folder) : check.command);
