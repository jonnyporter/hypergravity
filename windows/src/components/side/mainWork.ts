import { count, shortTime } from "../../model/words";
import type { Work, WorkChanges, WorkChecks } from "../../types/hypergravity";
import type { MarkKind } from "../Icons";
import { allChanges, byWeakest, isMulti, namesOf, participating, reposOf, weakestChecks } from "./multi";
import { Main as Words, Multi } from "./words";

export interface Commit {
  commit: string;
  title: string;
  author?: string | null;
  at?: string | null;
  added?: number;
  removed?: number;
}

/** Lines of one file that are not in the main branch any more, and the commit that dropped them. */
export interface Lost {
  path: string;
  lines: string[];
  line?: number | null;
  /** How many more there are at this place than `lines` has. */
  more_lines?: number;
  /** The other way round: the work took these lines out, and they are there again. */
  is_back?: boolean;
  lost_in?: Commit | null;
}

/** A piece of work on its way into the main branch, in full. */
export interface Piece {
  id: string;
  commits?: Commit[];
  lost?: Lost[];
  landed_by?: Commit | null;
}

type Step = "commit" | "compare" | "take_in" | "check" | "prepare_merges" | "merge" | "apply_local" | "prove";

export interface MainWords {
  title: string;
  notes: string[];
  /** Since when it has been on its way. */
  since?: string | null;
  steps: Array<{ title: string; mark?: MarkKind }>;
  facts: Array<{ title: string; value: string }>;
}

const STEPS: Record<Step, (branch: string) => string> = {
  commit: () => Words.commit,
  compare: Words.compare,
  take_in: () => Words.takeIn,
  check: () => Words.check,
  prepare_merges: () => Multi.prepareMerges,
  merge: Words.merge,
  apply_local: Words.merge,
  prove: Words.prove,
};

/** The steps as they stand while it is at one of them, or without marks before it begins. */
function stepsOf(work: Work, branch: string, changes: WorkChanges | null, checks: WorkChecks | null, current?: Step, isWaiting = true): MainWords["steps"] {
  const isUnderWay = Boolean(work.landing && work.state === "working");
  const several = isMulti(work);
  const all = (Object.keys(STEPS) as Step[]).filter((step) => {
    // Nothing is said about checks where none are chosen.
    if (step === "check") return checks !== null && checks.state !== "none";
    if (step === "commit") return isUnderWay || (changes?.open_files ?? 0) > 0;
    if (step === "prepare_merges" || step === "apply_local") return several || current === step;
    return step !== "merge" || !several || current === step;
  });
  const at = current ? all.indexOf(current) : -1;
  return all.map((step, index) => ({
    title: STEPS[step](branch),
    mark: !isUnderWay ? undefined : at < 0 || isWaiting || index > at ? "done" : index < at ? "arrived" : "working",
  }));
}

/**
 * The helper says "Not merged into main, commit router.ts first" in one line. Below a title that
 * says the first half already, only the second is worth reading.
 */
function reasonAfter(line: string, title: string): string {
  const cut = [", ", ": "].find((sign) => line.split(sign)[0].replace(/`/g, "").toLowerCase() === title.toLowerCase() && line.includes(sign));
  if (!cut) return line;
  const rest = line.slice(line.indexOf(cut) + cut.length);
  return rest.charAt(0).toUpperCase() + rest.slice(1) + (/[.…]$/.test(rest) ? "" : ".");
}

/** What the page about the main branch says. */
export function mainWords(work: Work, piece: Piece | null, isOwnCopy: boolean): MainWords {
  const several = isMulti(work);
  const repos = reposOf(work);
  const all = several ? participating(repos) : [];
  const weakest = several ? byWeakest(all)[0] : undefined;
  const weakestName = weakest && namesOf(repos).get(weakest.id)!;
  const changes = work.changes ?? (several ? allChanges(repos) : null);
  const checks = work.checks ?? (several ? weakestChecks(repos) : null);
  const main = work.main ?? weakest?.main;
  const branch = main?.branch || "main";
  const words = (title: string, more: Partial<MainWords> = {}): MainWords => ({ title, notes: [], steps: [], facts: [], ...more });

  if (work.landing && work.state === "working") {
    const { step, line, place = 1, at } = work.landing as { step: string; line?: string; place?: number; at?: string | null };
    // It looks at both sides first, but what is not committed yet does not take part.
    const isOpen = step === "compare" && (changes?.open_files ?? 0) > 0;
    const current = isOpen ? "commit" : step in STEPS ? (step as Step) : undefined;
    return words(Words.landing(branch), { notes: line ? [line] : [], since: at, steps: stepsOf(work, branch, changes, checks, current, step === "wait" || place > 1) });
  }
  switch (main?.state) {
    case "in_main": {
      const lines = work.main?.lines ?? (all.length >= 2 ? all.reduce((sum, one) => sum + (one.main?.lines ?? 0), 0) : (main.lines ?? 0));
      const title = several && work.why === "not_landed" && work.line ? work.line : all.length >= 2 ? Multi.allInMain(lines, branch, all.length) : Words.isIn(lines, branch);
      const at = main.at ?? piece?.landed_by?.at;
      const facts = [
        at && { title: Words.merged, value: shortTime(at) },
        checks?.state === "passed" && !checks.guard_warned && { title: Words.checked, value: Words.checkedValue(checks.passed) },
        (main.changed ?? 0) > 0 && { title: Words.changedLater, value: count(main.changed!, "line") },
        isOwnCopy && { title: Words.leftOver, value: [work.next, ...(work.also ?? [])].some((one) => one?.do === "clean_up") ? Words.copyLeft : Words.nothingLeft },
      ];
      return words(title, { facts: facts.filter((fact) => typeof fact === "object" && fact !== null) });
    }
    case "lost": {
      const missing = (all.length >= 2 ? weakest?.main?.missing : undefined) ?? main.missing ?? 0;
      return words(weakestName && all.length >= 2 ? Multi.lostIn(missing, branch, weakestName) : Words.lost(missing, branch), {
        notes: [piece?.lost?.length ? Words.lostNoteWithLines(missing) : Words.lostNote(missing)],
      });
    }
    case "unclear":
      return words(weakestName && all.length >= 2 ? Multi.unclearIn(weakestName) : Words.unclear(main.missing ?? 0, branch), { notes: [Words.unclearNote(main.missing ?? 0)] });
    case "looking":
      return words(Words.looking(branch));
    default: {
      if (several && work.why === "not_landed" && all.some((one) => ["in_main", "unclear", "lost"].includes(one.main!.state))) return words(work.line || Words.open(branch));
      const title = Words.open(branch);
      // Something stands in the way. With a clash or a failed check that comes first, and merging only after it.
      if (["not_landed", "clash", "checks_failed"].includes(work.why)) {
        const notes = [reasonAfter(work.line, title), Words.unchangedNote(branch)].filter(Boolean);
        return words(title, { notes, steps: work.why === "not_landed" ? stepsOf(work, branch, changes, checks) : [] });
      }
      const notes = [Words.openNote(changes?.commits ?? main?.ahead ?? 0, changes?.open_files ?? 0, branch), main?.behind ? Words.behindNote(main.behind, branch) : ""];
      return words(title, { notes: notes.filter(Boolean), steps: stepsOf(work, branch, changes, checks) });
    }
  }
}

/** The file as it would be with the missing lines back, or without those that came back. */
export function proposed(text: string, lost: Lost): string | null {
  if (lost.more_lines || !lost.lines.length || !lost.line || lost.line < 1 || text.includes("\r\n") || lost.lines.some((one) => one.includes("\n"))) return null;
  const rows = text.split("\n");
  const index = lost.line - 1;
  if (index >= rows.length) return null;
  const isThere = lost.lines.every((line, at) => rows[index + at] === line);
  if (isThere !== Boolean(lost.is_back)) return null;
  if (lost.is_back) rows.splice(index, lost.lines.length);
  else rows.splice(index, 0, ...lost.lines);
  return rows.join("\n");
}
