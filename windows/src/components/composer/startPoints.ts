import { isWithoutProject } from "../../state/start";
import type { AgentInfo, SessionSummary, WorkspaceStartersResponse } from "../../types/hypergravity";
import type { IconName } from "../Icons";

/** What the page before the first word shows, as `StartPage.swift` decides it. */
export interface StartPoint {
  id: string;
  label: string;
  /** Where something stands already, and why it is worth a look. */
  note?: string;
  does: { write: string } | { writeInFolder: string } | { open: string };
}

const FOR_EVERYBODY: StartPoint[] = [
  { id: "document", label: "Write a document", does: { write: "Write a document about " } },
  { id: "table", label: "Make a table", does: { write: "Make a table of " } },
  { id: "app", label: "Work in an app", does: { write: "Open Notepad and " } },
  { id: "tidy", label: "Tidy up a folder", does: { writeInFolder: "Tidy up this folder. Show me your plan first, and move files only after I agree." } },
  { id: "plan", label: "Turn an idea into a plan", does: { write: "Turn this idea into a plan: " } },
];

const ICONS: Record<string, IconName> = {
  open: "talk", document: "document", summarize: "document", table: "table", app: "pc", tidy: "folder", organize: "folder", empty_project: "folder", plan: "plan",
  uncommitted: "changes", checks: "checks", tests: "checks", overview: "ask", web_colors: "browser", web_overview: "browser", empty_web: "browser", web_mobile: "phone",
  empty_python: "terminal",
};
export const iconOf = (point: StartPoint): IconName => ICONS[point.id] ?? "edit";
const goesOn = (point: StartPoint) => point.id === "open" || point.id === "uncommitted";

/** What is highest in the list of this project and waits for the person. */
function waitingIn(folder: string, sessions: SessionSummary[]): SessionSummary | undefined {
  return sessions
    .filter((one) => (one.copy_of ?? one.workspace_path) === folder && !one.archived_at && !one.helper_of)
    .filter((one) => ["needs_you", "ready"].includes(one.work?.state ?? "") && one.work?.why !== "new")
    .sort((a, b) => (a.work?.order ?? 0) - (b.work?.order ?? 0) || b.updated_at.localeCompare(a.updated_at))[0];
}

type Starter = { id?: string; label?: string; title?: string; prompt: string };

export function startPoints(folder: string, found: WorkspaceStartersResponse | null, sessions: SessionSummary[]): StartPoint[] {
  if (!folder || isWithoutProject(folder)) return FOR_EVERYBODY;
  const open = waitingIn(folder, sessions);
  const own = ((found?.path === folder ? found.starters : []) as Starter[]).map((one, index): StartPoint => ({ id: one.id ?? `idea-${index}`, label: one.label ?? one.title ?? one.prompt, does: { write: one.prompt } }));
  // An empty folder is about nothing yet, so it offers what anybody can make before a website.
  const starters = found?.kind === "empty" ? [...FOR_EVERYBODY.filter((one) => one.id !== "app" && "write" in one.does), ...own.slice(0, 1)] : own;
  return [...(open ? [{ id: "open", label: open.title, note: open.work?.line?.replace(/[`*]/g, ""), does: { open: open.id } }] : []), ...starters];
}

/** Under one heading: what goes on already, otherwise a few ideas. */
export function offerOf(points: StartPoint[]): { title: string; points: StartPoint[] } | null {
  const open = points.filter(goesOn);
  const shown = open.length ? open.slice(0, 2) : points.slice(0, 3);
  return shown.length ? { title: open.length ? "Pick up where you left off" : "Ideas to start with", points: shown } : null;
}

/** Fills an empty box, or one that was filled from here. Nobody's own words are taken away for it. */
export const mayFill = (text: string, points: StartPoint[]): boolean =>
  !text || points.some(({ does }) => ("write" in does && does.write === text) || ("writeInFolder" in does && does.writeInFolder === text));

// The plans that people have already

export interface PlanToUse {
  agent: AgentInfo;
  /** "ChatGPT", for whom "Codex" says nothing. */
  name: string;
}

const KNOWN: Record<string, string> = { claude: "Claude", codex: "ChatGPT", antigravity: "Google" };

/** The three that nearly everybody has one of, and whatever else is here already. The ones that only need a sign-in come first. */
export function plansToUse(agents: AgentInfo[]): PlanToUse[] {
  const own = agents.filter((one) => one.id !== "local" && one.kind === "builtin" && !one.parent_id);
  const known = Object.keys(KNOWN).flatMap((id) => own.filter((one) => one.id === id));
  const shown = [...known, ...own.filter((one) => !KNOWN[one.id] && one.state !== "missing")];
  return [...shown.filter((one) => one.state !== "missing"), ...shown.filter((one) => one.state === "missing")].map((agent) => ({ agent, name: KNOWN[agent.id] ?? agent.name }));
}

export function planNote({ agent, name }: PlanToUse): string {
  const program = name === agent.name ? null : agent.name;
  if (agent.state === "missing") return program ? `With ${program}` : "Not installed yet";
  if (agent.state === "signed_out") return program ? `With ${program}` : "Not signed in yet";
  return agent.state === "checking" ? "Checking status" : program ? `With ${program}` : "";
}
