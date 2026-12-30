import type { Work, WorkChanges, WorkChecks, WorkMain, WorkRepo } from "../../types/hypergravity";
import { Multi } from "./words";

/** A repository of a project that has several, as the work of a session names it. */
export interface Repo extends WorkRepo {
  id: string;
  name: string;
  rel_path?: string;
  kind?: string;
  read_only?: boolean;
  remote?: string | null;
  push_state?: string | null;
  push_error?: string | null;
  parent_repo_id?: string | null;
  landing_state?: string | null;
  request?: Work["request"];
}

export const reposOf = (work: Work | null | undefined): Repo[] => (work?.repos ?? []) as Repo[];
export const isMulti = (work: Work | null | undefined): boolean => reposOf(work).length >= 2;
export const isWritable = (repo: Pick<Repo, "read_only" | "kind">): boolean => !repo.read_only && repo.kind !== "plain";
export const hasRemote = (repo: Pick<Repo, "remote">): boolean => Boolean(repo.remote?.trim());

/** The name of each, with as many folders before it as it takes to tell it from the others. */
export function namesOf(repos: Array<{ id: string; name: string; rel_path?: string }>): Map<string, string> {
  const parts = new Map(repos.map((one) => [one.id, (one.rel_path ?? one.name).split("/").filter((part) => part && part !== ".")]));
  const depth = new Map(repos.map((one) => [one.id, 1]));
  const names = new Map(repos.map((one) => [one.id, one.name || parts.get(one.id)!.at(-1) || one.id]));
  for (let isDone = false; !isDone; ) {
    const all = [...names.values()].map((name) => name.toLowerCase());
    const twice = repos.filter(({ id }) => all.filter((name) => name === names.get(id)!.toLowerCase()).length > 1 && depth.get(id)! < parts.get(id)!.length);
    isDone = twice.length === 0;
    for (const { id } of twice) {
      depth.set(id, depth.get(id)! + 1);
      names.set(id, parts.get(id)!.slice(-depth.get(id)!).join("/"));
    }
  }
  return names;
}

const MAIN = ["lost", "open", "looking", "unclear", "in_main"];
const CHECKS = ["failed", "stopped", "old", "running", "waiting", "looking", "passed", "none"];

const mainRank = (main?: WorkMain | null) => (main ? MAIN.indexOf(main.state) : MAIN.length);

function checkRank(checks?: WorkChecks | null): number {
  if (!checks) return CHECKS.length;
  return checks.guard_blocked && !["waiting", "running", "looking", "old"].includes(checks.state) ? 0 : CHECKS.indexOf(checks.state);
}

function clashRank(repo: Repo): number {
  const clash = repo.clash;
  switch (clash?.state) {
    case "lines":
      return clash.with?.find((one) => (one.kind ?? "lines") === "lines")?.is_main === false ? 1 : 0;
    case "looking":
      return 2;
    case "same_file":
      return 3;
    case "none":
      return 4;
    default:
      return 5;
  }
}

/** The one that is furthest behind stands first, and what nobody can merge last. */
export function byWeakest(repos: Repo[]): Repo[] {
  const names = namesOf(repos);
  const name = (repo: Repo) => names.get(repo.id)!.toLowerCase();
  const missing = (repo: Repo) => (["lost", "unclear"].includes(repo.main?.state ?? "") ? (repo.main?.missing ?? 0) : 0);
  const refused = (repo: Repo) => Number(repo.push_state === "refused");
  return [...repos].sort(
    (a, b) =>
      Number(!isWritable(a)) - Number(!isWritable(b)) ||
      mainRank(a.main) - mainRank(b.main) ||
      missing(b) - missing(a) ||
      refused(b) - refused(a) ||
      clashRank(a) - clashRank(b) ||
      checkRank(a.checks) - checkRank(b.checks) ||
      name(a).localeCompare(name(b)) ||
      a.id.localeCompare(b.id)
  );
}

/** Those that take part in a merge. */
export const participating = (repos: Repo[]): Repo[] => repos.filter((one) => isWritable(one) && one.main);

export function weakestChecks(repos: Repo[]): WorkChecks | null {
  const all = repos.filter((one) => isWritable(one) && one.checks).map((one) => one.checks!);
  if (!all.length) return null;
  const weakest = { ...all.reduce((worst, one) => (checkRank(one) < checkRank(worst) ? one : worst)) };
  const sum = (key: "passed" | "failed" | "guard_warned" | "guard_blocked", state?: string) =>
    all.filter((one) => !state || one.state === state).reduce((total, one) => total + (one[key] ?? 0), 0);
  weakest.guard_warned = sum("guard_warned");
  weakest.guard_blocked = sum("guard_blocked");
  if (weakest.state === "passed") weakest.passed = sum("passed", "passed");
  if (weakest.state === "failed") weakest.failed = sum("failed", "failed");
  return weakest;
}

export function allChanges(repos: Repo[]): WorkChanges | null {
  const all = repos.filter((one) => !one.read_only && one.changes).map((one) => one.changes!);
  const sum = (key: "files" | "added" | "removed" | "open_files" | "commits") => all.reduce((total, one) => total + (one[key] ?? 0), 0);
  const changes = { files: sum("files"), added: sum("added"), removed: sum("removed"), open_files: sum("open_files"), commits: sum("commits") };
  return changes.files || changes.commits || changes.open_files ? changes : null;
}

/** Whether a merge of several can be taken back, and otherwise why not. */
export function undoOf(work: Work): { onlySafe: boolean } | { reason: string } {
  const repos = reposOf(work);
  if (work.state === "working") return { reason: Multi.undoWhileWorking };
  const all = participating(repos);
  if (all.some((one) => one.main?.state === "looking")) return { reason: Multi.undoWhileVerifying };
  const merged = all.filter((one) => (one.landing_state ? one.landing_state === "merged" : ["in_main", "unclear", "lost"].includes(one.main!.state)));
  if (!merged.length) return { reason: Multi.undoNothingMerged };
  const isPartial = all.some((one) => (one.landing_state ? one.landing_state !== "merged" : one.main!.state === "open"));
  const pushed = merged.filter((one) => one.push_state === "pushed");
  if (pushed.length && (!isPartial || pushed.length === merged.length)) return { reason: Multi.undoBlockedPushed(namesOf(repos).get(pushed[0].id)!) };
  return { onlySafe: isPartial };
}
