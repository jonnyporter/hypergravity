/** How hard a model thinks, as `ReasoningEffort` and `EffortLine` on the Mac. */
export type Effort = "none" | "on" | "minimal" | "low" | "medium" | "high" | "xhigh" | "max" | "ultra" | "persistent" | (string & {});

const ORDER: Effort[] = ["none", "on", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent"];
export const USUAL_EFFORTS: Effort[] = ["low", "medium", "high", "xhigh"];
const WORDS: Record<string, string> = {
  none: "Off", on: "On", minimal: "Minimal", low: "Low", medium: "Medium", high: "High", xhigh: "Extra high", max: "Max", ultra: "Ultra", persistent: "Persistent",
};

const wordOf = (level: Effort) => WORDS[level] ?? level.charAt(0).toUpperCase() + level.slice(1);
/** It only can think or not, which is a switch and no line. */
export const isSwitch = (levels: Effort[]) => levels.length === 2 && levels.includes("none") && levels.includes("on");
export const effortWord = (level: Effort | null): string => (level === null ? "" : level === "none" ? "No thinking" : wordOf(level));

/** The model may not have the level somebody chose. Then the nearest one counts. */
export function nearestEffort(effort: Effort, levels: Effort[]): Effort | null {
  if (!levels.length) return null;
  if (levels.includes(effort)) return effort;
  if (isSwitch(levels)) return effort === "none" ? "none" : "on";
  const wished = ORDER.indexOf(effort);
  const higher = wished < 0 ? [] : levels.filter((one) => ORDER.indexOf(one) >= wished).sort((a, b) => ORDER.indexOf(a) - ORDER.indexOf(b));
  return higher[0] ?? levels[levels.length - 1];
}

/** Away from the line, where "On" and "Off" would say nothing. */
export function shortEffort(effort: Effort, levels: Effort[]): string | null {
  const chosen = nearestEffort(effort, levels);
  if (levels.length < 2 || !chosen || chosen === "none") return null;
  return isSwitch(levels) ? "Thinking" : wordOf(chosen);
}

/** The next one in a direction, or null at the end of the line. */
export function movedEffort(effort: Effort, levels: Effort[], step: number): Effort | null {
  const chosen = nearestEffort(effort, levels);
  return levels.length > 1 && chosen ? (levels[levels.indexOf(chosen) + step] ?? null) : null;
}
