import type { ImportItem } from "../types/hypergravity";
import type { SureRequest } from "../components/SureModal";
import type { LeavingWay } from "../graphics/HoleBehind";
import { usedFolder } from "./preferences";
import { Store } from "./store";

/** What this window shows, as `WindowModel.swift` keeps it. Each window has its own. */
export type Place =
  | { to: "start" }
  | { to: "session"; id: string }
  | { to: "project"; path: string }
  | { to: "decisions"; sessions?: string[] }
  | { to: "rules"; tab: RulesTab; rule?: string }
  | { to: "this-pc"; page: PcPage };

export type RulesTab = "rules" | "night" | "week";
/** `overview`, `get-model`, `tools`, or one model, tool server or skill. */
export type PcPage = "overview" | "get-model" | "tools" | `model:${string}` | `server:${string}` | `skill:${string}`;

/** The tabs of the panel at the right of a session, in the order in which they stand. */
export const SIDES = [
  "request", "changes", "checks", "preview", "files", "env", "plan", "clash", "main", "race", "workList", "agents",
] as const;
export type Side = (typeof SIDES)[number];
export type ProjectSide = { piece: string } | { checkpoint: string };

export interface FileSpot {
  path: string;
  line?: number;
  word?: string;
  /** A file with keys as it is, and not only its names. */
  asText?: boolean;
}

export interface ChangesSpot {
  path: string;
  line?: number;
  /** `old` for a line that was removed. */
  side?: "old" | "new" | "context";
  /** The same place asked for again is another wish. */
  nonce: number;
}

export interface WindowState {
  place: Place;
  side: Side | null;
  projectSide: ProjectSide | null;
  showsSidebar: boolean;
  showsTerminal: boolean;
  isSearching: boolean;
  /** Looks for a file by its name, or for words in all files. */
  finding: "files" | "words" | null;
  isImporting: boolean;
  sure: SureRequest | null;
  /** What the app itself says or asks, about a link for example. */
  asked: { title: string; yes?: string; no: string; answer: (isYes: boolean) => void } | null;
  /** The session that gets a new name. */
  renames: string | null;
  /** The session that someone puts aside with the keys. */
  puttingAside: string | null;
  /** The file that is open in Files, and where in it. */
  file: FileSpot | null;
  /** As wide as the lines of the open file need, until somebody chooses a width. */
  wantedWidth: number | null;
  hasChosenWidth: boolean;
  /** A place that Changes goes to once. */
  changesAt: ChangesSpot | null;
  /** The approval that is open in the panel instead of a tab. */
  approval: string | null;
  /** The agent that is open in Agents. */
  agent: string | null;
  /** The variables that are open in Env. */
  env: string | null;
  /** A message to scroll to once the session is there. */
  message: string | null;
  /** Words to put into the message box. */
  draft: string | null;
  /** Where the next new session works. */
  folder: string | null;
  /** How the black hole goes from the start page into the conversation that was just begun. */
  leaving: LeavingWay | null;
  /** Goes up whenever the cursor belongs into the message box. */
  focus: number;
}

export const win = new Store<WindowState>({
  place: { to: "start" },
  side: null,
  projectSide: null,
  showsSidebar: true,
  showsTerminal: false,
  isSearching: false,
  finding: null,
  isImporting: false,
  sure: null,
  asked: null,
  renames: null,
  puttingAside: null,
  file: null,
  wantedWidth: null,
  hasChosenWidth: false,
  changesAt: null,
  approval: null,
  agent: null,
  env: null,
  message: null,
  draft: null,
  folder: null,
  leaving: null,
  focus: 0,
});

export const useWindow = win.use;

/** A window for one session has no list and leads nowhere else. */
let single: string | null = null;
export function isSingle(): boolean {
  return single !== null;
}

export function showOnly(sessionId: string, message?: string): void {
  single = sessionId;
  win.set({ place: { to: "session", id: sessionId }, showsSidebar: false, message: message ?? null });
}

const closed = { isSearching: false, isImporting: false, finding: null, approval: null, projectSide: null, message: null, showsTerminal: false } as const;
let beforeDecisions: Place = { to: "start" };

function go(place: Place, more: Partial<WindowState> = {}): void {
  if (single !== null) return;
  const now = win.get().place;
  if (place.to === "decisions" && now.to !== "decisions") beforeDecisions = now;
  win.set((state) => ({ ...closed, place, focus: state.focus + 1, ...more }));
}

export function sessionOf(state: WindowState): string | null {
  return state.place.to === "session" ? state.place.id : null;
}

export function showSession(id: string, more: { message?: string; side?: Side; leaving?: LeavingWay } = {}): void {
  const { place, side } = win.get();
  if (place.to === "session" && place.id === id) {
    win.set({ isSearching: false, isImporting: false, message: more.message ?? null, ...(more.side ? { side: more.side } : {}) });
    return;
  }
  // These are about something that the other session may not have.
  const stays = side && !["clash", "main", "request", "race", "workList", "agents"].includes(side) ? side : null;
  go({ to: "session", id }, { leaving: more.leaving ?? null, message: more.message ?? null, side: more.side ?? stays, file: null, changesAt: null, agent: null, env: null });
}

export function startNew(folder?: string): void {
  if (folder) usedFolder(folder);
  go({ to: "start" }, folder ? { folder } : {});
}

export function showProject(path: string): void {
  go({ to: "project", path: path.replace(/(?<=.)[\\/]+$/, "") });
}

export function showDecisions(sessions?: string[]): void {
  go({ to: "decisions", sessions });
}

export function closeDecisions(): void {
  if (win.get().place.to === "decisions") go(beforeDecisions);
}

export function showRules(tab: RulesTab = "rules", rule?: string): void {
  go({ to: "rules", tab, rule });
}

export function showThisPc(page: PcPage = "overview"): void {
  go({ to: "this-pc", page });
}

export function openSide(side: Side): void {
  win.set({ side, approval: null, ...(side === "env" ? {} : { env: null }) });
}

export function toggleSide(side: Side): void {
  const now = win.get();
  if (now.side === side && !now.approval) win.set({ side: null });
  else openSide(side);
}

/** Closes the panel at the right, whatever is in it. Returns whether one was open. */
export function closeSide(): boolean {
  const now = win.get();
  if (now.place.to === "project" && now.projectSide) win.set({ projectSide: null });
  else if (now.place.to === "session" && now.approval) win.set({ approval: null });
  else if (now.place.to === "session" && now.side) win.set({ side: null });
  else return false;
  return true;
}

export function hasSide(state: WindowState): boolean {
  if (state.place.to === "session") return state.side !== null || state.approval !== null;
  return state.place.to === "project" && state.projectSide !== null;
}

/** Shows a file of the session in Files. */
export function openFile(file: FileSpot): void {
  win.set({ file, side: "files", approval: null, finding: null });
}

let wishes = 0;

/** Opens Changes at a file, or at one line of it. */
export function openChanges(path: string, line?: number, side?: ChangesSpot["side"]): void {
  wishes += 1;
  win.set({ changesAt: { path, line, side, nonce: wishes } });
  openSide("changes");
}

export function clearChangesTarget(): void {
  win.set({ changesAt: null });
}

export function openAgent(agent: string): void {
  win.set({ agent, side: "agents", approval: null });
}

export function askSure(sure: SureRequest): void {
  win.set({ sure });
}

export function putDraft(draft: string): void {
  win.set((state) => ({ draft, focus: state.focus + 1 }));
}

/** A conversation whose files are gone goes on as a new session with its summary. */
export function startFromSummary(item: Pick<ImportItem, "project">, text: string): void {
  startNew(typeof item.project === "string" && item.project ? item.project : undefined);
  putDraft(text);
}

/** How the window is divided, as `WindowSpace` does it on the Mac. */
export interface WindowSpace {
  sidebar: number;
  side: number;
  widestSide: number;
  /** The panel takes the whole middle. */
  sideCovers: boolean;
  /** The panel leaves no room for the list. */
  givesUpList: boolean;
}

const LEAST_MIDDLE = 420;
export const LEAST_SIDE = 360;

export function divide(width: number, showsSidebar: boolean, hasPanel: boolean, wanted: number): WindowSpace {
  const least = LEAST_MIDDLE + LEAST_SIDE;
  const list = Math.min(300, Math.max(260, Math.round(width * 0.245)));
  // The wish to see the list stays, so that it comes back when the panel closes.
  const givesUpList = hasPanel && width >= least && width < list + least;
  const sidebar = showsSidebar && !givesUpList ? list : 0;
  const rest = width - sidebar;
  if (!hasPanel) return { sidebar, side: 0, widestSide: 0, sideCovers: false, givesUpList };
  const room = rest - LEAST_MIDDLE;
  const sideCovers = room < LEAST_SIDE;
  return { sidebar, side: sideCovers ? rest : Math.min(Math.max(wanted, LEAST_SIDE), room), widestSide: sideCovers ? rest : room, sideCovers, givesUpList };
}
