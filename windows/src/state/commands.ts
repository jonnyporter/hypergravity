import { useEffect } from "react";
import { api } from "../api/client";
import { copyToClipboard } from "../components/settings/shared";
import { goTo, openTerminalAt, openWindow, revealPath } from "../api/native";
import type { SessionSummary } from "../types/hypergravity";
import { app, deleteSession, offerUndo, putSession, refresh, runStep, undoLast, wordsOf } from "./app";
import { listSessions } from "../model/sessions";
import { canArchive } from "../model/work";
import { onCommand, type AppCommand } from "./keymap";
import { preferences, setPreferences } from "./preferences";
import {
  isSingle,
  sessionOf,
  showSession,
  showDecisions,
  showProject,
  showRules,
  showThisPc,
  startNew,
  toggleSide,
  win,
  type Side,
} from "./window";

/**
 * What the keys do in every window with a session, as `Commands.swift`. A page that knows more
 * about a command registers its own with `onCommand` and hears it first.
 */
export function openSession() {
  const id = sessionOf(win.get());
  return id ? (app.get().sessions.find((one) => one.id === id) ?? app.get().details[id]?.session ?? null) : null;
}

export async function pickFolder(): Promise<string | null> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<string | null>("pick_folder");
}

export function setPinned(session: SessionSummary, pinned: boolean): Promise<void> {
  return organize(session, { pinned }, { pinned: !pinned }, pinned ? "Pinned" : "Unpinned");
}

export function setArchived(session: SessionSummary, archived: boolean): Promise<void> {
  return organize(session, { archived }, { archived: !archived }, archived ? "Archived" : "Unarchived");
}

/** `off` brings it back, `needs_you` or a time puts it aside until then. */
export function setLater(session: SessionSummary, later: string): Promise<void> {
  return organize(session, { later }, { later: session.later_until ?? "off" }, later === "off" ? "Brought back" : "Put aside");
}

type Order = Parameters<typeof api.updateSession>[1];

/** Shows it at once, and offers to undo it as soon as the helper agrees. */
async function organize(session: SessionSummary, patch: Order, back: Order, verb: string): Promise<void> {
  const at = new Date().toISOString();
  putSession({
    ...session,
    ...(patch.pinned === undefined ? {} : { pinned: patch.pinned }),
    ...(patch.later === undefined ? {} : { later_until: patch.later === "off" ? null : patch.later }),
    ...(patch.archived === undefined ? {} : { archived_at: patch.archived ? at : null }),
  });
  try {
    await api.updateSession(session.id, patch);
    offerUndo({ sessionId: session.id, title: session.title, verb, undo: async () => void (await api.updateSession(session.id, back)) });
  } catch (error) {
    app.set({ problem: wordsOf(error) });
  }
  await refresh();
}

export async function setListOrder(listOrder: "state" | "project"): Promise<void> {
  setPreferences({ listOrder });
}

const SIDE_KEYS: Partial<Record<AppCommand, Side>> = {
  changes: "changes",
  checks: "checks",
  preview: "preview",
  files: "files",
  env: "env",
  plan: "plan",
  request: "request",
  agents: "agents",
};

export function useCommands(): void {
  useEffect(() => {
    /** Only where a session is open. */
    const withSession = (act: (session: NonNullable<ReturnType<typeof openSession>>) => void) => () => {
      const session = openSession();
      if (!session) return false;
      act(session);
    };
    const inMain = (act: () => void) => () => {
      if (isSingle()) return false;
      act();
    };
    const all: Array<[AppCommand, () => boolean | void]> = [
      ["newSession", inMain(() => startNew())],
      ["openFolder", inMain(() => void pickFolder().then((folder) => folder && startNew(folder)))],
      ["ownWindow", withSession((session) => !isSingle() && void openWindow("session", { id: session.id }))],
      ["search", () => win.set((now) => ({ isSearching: !now.isSearching, finding: null }))],
      ["decisions", inMain(() => showDecisions())],
      ["rules", inMain(() => showRules())],
      ["thisMac", inMain(() => showThisPc())],
      ["pair", () => void openWindow("pair")],
      ["keyboard", () => void openWindow("settings", { path: "keyboard" })],
      ["sidebar", inMain(() => win.set((now) => ({ showsSidebar: !now.showsSidebar })))],
      ["listOrder", inMain(() => void setListOrder(preferences().listOrder === "state" ? "project" : "state"))],
      ["pin", withSession((session) => void setPinned(session, !session.pinned))],
      ["later", withSession((session) => { if (!session.archived_at) win.set({ puttingAside: session.id }); })],
      ["rename", withSession((session) => win.set({ renames: session.id }))],
      ["copyDiff", withSession((session) => {
        void api.getSessionChanges(session.id).then(({ files }) => {
          if (files.length) void copyToClipboard(files.map((file) => file.diff).join("\n"));
        }, say);
      })],
      ["archive", withSession((session) => { if (session.archived_at || canArchive(session)) void setArchived(session, !session.archived_at); })],
      ["delete", withSession((session) => { void deleteSession(session); startNew(); })],
      ["showInFinder", withSession((session) => void revealPath(session.workspace_path).catch(say))],
      ["openTerminal", withSession((session) => void openTerminalAt(session.workspace_path).catch(say))],
      ["terminal", withSession(() => win.set((now) => ({ showsTerminal: !now.showsTerminal })))],
      ["findFile", withSession(() => win.set({ finding: "files", isSearching: false }))],
      ["findWords", withSession(() => win.set({ finding: "words", isSearching: false }))],
      ["stop", withSession((session) => void runStep(session.id, "stop"))],
      ["copyLastAnswer", withSession((session) => {
        const answer = [...(app.get().details[session.id]?.messages ?? [])].reverse().find((one) => one.role === "assistant" && one.content.trim());
        if (answer) void copyToClipboard(answer.content);
      })],
      ["project", inMain(() => {
        const place = win.get().place;
        const path = openSession()?.project_path ?? (place.to === "project" ? place.path : app.get().projects[0]?.path);
        if (path) showProject(path);
      })],
      ...Object.entries(SIDE_KEYS).map(([command, side]): [AppCommand, () => boolean | void] => [command as AppCommand, withSession(() => toggleSide(side))]),
    ];
    const stops = all.map(([command, act]) => onCommand(command, act));

    // Keys that can't be changed, as in the menus of the Mac.
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || !event.ctrlKey || event.shiftKey || event.metaKey) return;
      if (event.key === "," && !event.altKey) void openWindow("settings");
      else if (event.code === "Digit0" && event.altKey) void openWindow("main");
      else if (/^Digit[1-9]$/.test(event.code) && !event.altKey) {
        // The first nine sessions, in the order of the list.
        const { sessions, projects } = app.get();
        const session = listSessions(sessions, preferences().listOrder, projects).all[Number(event.code.slice(5)) - 1];
        if (!session) return;
        if (isSingle()) void goTo({ to: "session", id: session.id });
        else showSession(session.id);
      } else if (event.key === "z" && !event.altKey && app.get().undo && !hasTyped(event.target)) void undoLast();
      else if (event.key === "w" && !event.altKey) window.setTimeout(() => void import("../api/native").then(({ closeThisWindow }) => closeThisWindow()));
      else return;
      event.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      stops.forEach((stop) => stop());
      window.removeEventListener("keydown", onKey);
    };
  }, []);
}

/** What was typed is taken back first, by the box itself. */
function hasTyped(target: EventTarget | null): boolean {
  if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) return target.value !== "";
  return target instanceof HTMLElement && target.isContentEditable && target.textContent !== "";
}

const say = (error: unknown) => app.set({ problem: wordsOf(error) });
