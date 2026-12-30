import { api } from "../../api/client";
import { wordsOf } from "../../state/app";
import { Store } from "../../state/store";
import { win } from "../../state/window";
import type { TerminalRecord } from "../../types/hypergravity";
import { Terminal } from "./words";

const MOST_SHELLS = 12;
const FOLDS_FROM = 8;
const TITLE = 18;

const LOWEST = 140;
/** What the head of the page and the message box take. */
const ABOVE = 340;
export const heightIn = (wanted: number, windowHeight: number): number =>
  Math.min(Math.max(wanted, LOWEST), Math.max(LOWEST, Math.min(Math.floor(windowHeight * 0.6), windowHeight - ABOVE)));

export const isLive = (tab: TerminalRecord): boolean => !tab.is_history && tab.status === "running";
export const isEnded = (tab: TerminalRecord): boolean => Boolean(tab.is_history) || ["exited", "ended", "closed", "history"].includes(tab.status ?? "");

export function titleOf(tab: TerminalRecord): string {
  const said = tab.title?.trim() ?? "";
  // An id as a title tells nobody anything. The folder does.
  const title = !said || (said.length >= 8 && tab.id.startsWith(said)) ? (tab.cwd?.split(/[\\/]/).findLast(Boolean) ?? "shell") : said;
  return title.length > TITLE ? `${title.slice(0, TITLE - 1)}…` : title;
}

export function labelOf(tab: TerminalRecord, all: TerminalRecord[]): string {
  return `${all.indexOf(tab) + 1} ${titleOf(tab)}${isLive(tab) && tab.port ? ` (${tab.port})` : ""}`;
}

/** Every shell that runs and the open tab. Older output is folded away when there is much of it. */
export function shownTabs(tabs: TerminalRecord[], selected: string | null): TerminalRecord[] {
  if (tabs.length <= FOLDS_FROM) return tabs;
  const always = (tab: TerminalRecord) => isLive(tab) || tab.id === selected;
  const room = Math.max(0, FOLDS_FROM - tabs.filter(always).length);
  const recent = room ? tabs.filter((tab) => !always(tab)).slice(-room) : [];
  return tabs.filter((tab) => always(tab) || recent.includes(tab));
}

export const canFold = (tabs: TerminalRecord[]): boolean => tabs.length > FOLDS_FROM;
export const canOpenMore = (tabs: TerminalRecord[]): boolean => tabs.filter(isLive).length < MOST_SHELLS;

const firstChoice = (tabs: TerminalRecord[]): string | null => (tabs.findLast(isLive) ?? tabs.at(-1))?.id ?? null;

interface TerminalState {
  height: number;
  tabs: TerminalRecord[];
  selected: string | null;
  isOpening: boolean;
  closing: string | null;
  isAsking: boolean;
  problem: string | null;
  /** Counts up when the cursor belongs in the shell. */
  focus: number;
}

/** The shells of one session, for as long as the window shows it. */
export class TerminalWork {
  readonly store = new Store<TerminalState>({ height: 240, tabs: [], selected: null, isOpening: false, closing: null, isAsking: false, problem: null, focus: 0 });
  /** The room there is, so that a new shell starts at the size it is shown in. */
  room = { width: 0, height: 0 };
  selection = "";
  /** Shells that were started here. What they ask the terminal is new to it. */
  readonly started = new Set<string>();

  constructor(readonly sessionId: string) {}

  async load(): Promise<void> {
    const wanted = asked;
    asked = null;
    this.store.set({ problem: null, isOpening: true });
    try {
      const tabs = await api.listTerminals(this.sessionId);
      const { selected } = this.store.get();
      this.store.set({ tabs, selected: tabs.some((tab) => tab.id === selected) ? selected : firstChoice(tabs) });
      if (wanted) {
        if (tabs.some((tab) => tab.id === wanted)) this.select(wanted);
        else this.store.set({ problem: Terminal.empty });
      } else if (!tabs.some(isLive)) await this.start();
    } catch (error) {
      this.store.set({ problem: wordsOf(error) });
    } finally {
      this.store.set({ isOpening: false });
    }
  }

  async create(): Promise<void> {
    if (this.store.get().isOpening) return;
    this.store.set({ isOpening: true });
    try {
      await this.start();
    } catch (error) {
      this.store.set({ problem: wordsOf(error) });
    } finally {
      this.store.set({ isOpening: false });
    }
  }

  private async start(): Promise<void> {
    const { width, height } = this.room;
    const tab = await api.createTerminal(this.sessionId, colsIn(width - 24, 7.8), rowsIn(height - 46, 19));
    this.started.add(tab.id);
    this.store.set((now) => ({ tabs: [...now.tabs.filter((one) => one.id !== tab.id), tab], selected: tab.id }));
  }

  async close(id: string): Promise<void> {
    if (this.store.get().closing) return;
    this.store.set({ closing: id });
    try {
      await api.closeTerminal(id);
      this.store.set(({ tabs, selected }) => {
        const place = tabs.findIndex((tab) => tab.id === id);
        const left = tabs.filter((tab) => tab.id !== id);
        const next = left.findLast(isLive) ?? left[Math.min(place, left.length - 1)];
        return { tabs: left, selected: selected === id ? (next?.id ?? null) : selected };
      });
    } catch (error) {
      const problem = wordsOf(error);
      if (problem) this.store.set({ problem });
    } finally {
      this.store.set({ closing: null });
    }
  }

  select(id: string): void {
    this.store.set((now) => ({ selected: id, focus: now.focus + 1 }));
  }

  ended(id: string, code: number | null): void {
    this.store.set(({ tabs }) => ({ tabs: tabs.map((tab) => (tab.id === id ? { ...tab, status: "exited", exit_code: code } : tab)) }));
  }

  /** What is selected, or the last lines. The helper takes the secrets out of it. */
  async excerpt(): Promise<string | null> {
    const { selected, isAsking } = this.store.get();
    if (!selected || isAsking) return null;
    this.store.set({ isAsking: true });
    try {
      return (await api.getTerminalExcerpt(selected, { text: this.selection.trim() ? this.selection : undefined, lines: 40 })).text;
    } catch (error) {
      this.store.set({ problem: wordsOf(error) });
      return null;
    } finally {
      this.store.set({ isAsking: false });
    }
  }
}

export const colsIn = (width: number, cell: number): number => (width > 0 ? Math.min(512, Math.max(20, Math.floor(width / cell))) : 80);
export const rowsIn = (height: number, cell: number): number => (height > 0 ? Math.min(256, Math.max(4, Math.floor(height / cell))) : 24);

let latest: TerminalWork | null = null;

export function terminalOf(sessionId: string): TerminalWork {
  if (latest?.sessionId !== sessionId) latest = new TerminalWork(sessionId);
  return latest;
}

/** What a command of a project said when it did not open a terminal, by session. */
export const terminalNotices = new Store<Record<string, string | null>>({});

let asked: string | null = null;

/** Opens the terminal at the output of something that was started elsewhere. */
export function openOutput(sessionId: string, terminalId: string): void {
  asked = terminalId;
  if (win.get().showsTerminal) void terminalOf(sessionId).load();
  else win.set({ showsTerminal: true });
}
