import type { GuardFinding } from "./diff";
import { names } from "./parts";
import { Checks } from "./words";

/** The words of a line that the other one does not have, as runs. */
function partsOf(text: string, other: string): Array<{ text: string; isNew: boolean }> {
  const cut = (line: string) => line.match(/\w+|\W/g) ?? [];
  const [mine, theirs] = [cut(text), cut(other)];
  if (Math.max(mine.length, theirs.length) > 500) return [{ text, isNew: true }];
  const same = Array.from({ length: mine.length + 1 }, () => new Uint16Array(theirs.length + 1));
  for (let i = mine.length - 1; i >= 0; i -= 1)
    for (let j = theirs.length - 1; j >= 0; j -= 1) same[i][j] = mine[i] === theirs[j] ? same[i + 1][j + 1] + 1 : Math.max(same[i + 1][j], same[i][j + 1]);
  const runs: Array<{ text: string; isNew: boolean }> = [];
  for (let i = 0, j = 0; i < mine.length; i += 1) {
    while (j < theirs.length && mine[i] !== theirs[j] && same[i][j + 1] >= same[i + 1][j]) j += 1;
    const isNew = mine[i] !== theirs[j];
    if (!isNew) j += 1;
    const last = runs[runs.length - 1];
    if (last?.isNew === isNew) last.text += mine[i];
    else runs.push({ text: mine[i], isNew });
  }
  if (!runs.some((run) => run.isNew)) return runs;
  return runs.map((run) => (!run.isNew && run.text.length > 36 ? { ...run, text: `${run.text.slice(0, 15)}…${run.text.slice(-15)}` } : run));
}

/** A test before and after, with what is different in color. */
export function TestComparison({ finding }: { finding: GuardFinding }) {
  const [before, after] = [finding.before.trim(), finding.after.trim()];
  const line = (text: string, other: string, isAdded: boolean) =>
    text && (
      <span className={names("side-test-line", isAdded ? "is-added" : "is-removed")} aria-label={`${isAdded ? Checks.guardAfter : Checks.guardBefore} ${text}`}>
        <i>{isAdded ? "+" : "-"}</i>
        <span>{partsOf(text, other).map((run, index) => (run.isNew ? <mark key={index}>{run.text}</mark> : run.text))}</span>
      </span>
    );
  return (
    <>
      <code className="side-test-name">{[finding.path, finding.name].filter(Boolean).join("  ")}</code>
      {line(before, after, false)}
      {line(after, before, true)}
    </>
  );
}
