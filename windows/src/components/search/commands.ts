import { canArchive } from "../../model/work";
import type { SessionList } from "../../model/sessions";
import type { AppState } from "../../state/app";
import { hasDraft, projectDraft } from "../../state/drafts";
import { bindings, showKeys, type AppCommand } from "../../state/keymap";
import { preferences } from "../../state/preferences";
import { startPlace } from "../../state/start";
import { isSingle, type Side, type WindowState } from "../../state/window";
import type { SessionSummary } from "../../types/hypergravity";
import { shownNight } from "../rules/night";
import { COMMAND_WORDS, CONTEXT_WORDS } from "../settings/commandWords";
import { ranked, wordsIn } from "./hits";

/** The commands in the order in which the search offers them. */
const COMMANDS: AppCommand[] = [
  "newSession", "openFolder", "ownWindow", "send", "steerNow", "stop", "approve", "reject", "rename", "delete", "pin", "later", "archive", "copyDiff", "showInFinder", "openTerminal",
  "findFile", "findWords", "goToLine", "save", "dictate", "readAloud", "copyLastAnswer", "decisions", "rules", "search", "nextWaiting", "previousSession", "nextSession", "project", "thisMac",
  "sidebar", "listOrder", "changes", "checks", "preview", "files", "env", "plan", "agreed", "request", "agents", "terminal", "pair", "keyboard",
];
const MOST = 8;
const SIDES: Partial<Record<AppCommand, Side>> = { changes: "changes", preview: "preview", checks: "checks", plan: "plan", request: "request", agents: "agents", files: "files", env: "env" };

export interface CommandHit {
  command: AppCommand;
  title: string;
  keys: string;
  /** Where its keys work, unless they work everywhere. */
  where: string | null;
  /** Why it can’t be done right now. */
  reason: string | null;
}

export interface Around {
  state: AppState;
  now: WindowState;
  list: SessionList;
  session: SessionSummary | null;
}

export function commandHits(around: Around, query: string): CommandHit[] {
  const all = COMMANDS.map((command) => ({ command, binding: bindings().find((one) => one.command === command)! }));
  const found = wordsIn(query).length
    ? ranked(
        all,
        query,
        ({ command }) => COMMAND_WORDS[command][0],
        ({ command, binding }) => [...COMMAND_WORDS[command], command, showKeys(binding), CONTEXT_WORDS[binding.when]].join(" ")
      )
    : all;
  return found.slice(0, MOST).map(({ command, binding }) => ({
    command,
    title: titleOf(command, around),
    keys: showKeys(binding),
    where: binding.when === "everywhere" ? null : CONTEXT_WORDS[binding.when],
    reason: whyNot(command, around),
  }));
}

/** Some of them go both ways. */
function titleOf(command: AppCommand, { now, session }: Around): string {
  const [title] = COMMAND_WORDS[command];
  const toggle = (isOn: boolean) => `${isOn ? "Hide" : "Show"} ${title}`;
  const side = SIDES[command];
  if (side) return toggle(now.side === side && !now.approval);
  if (command === "newSession" && now.place.to === "rules" && now.place.tab === "rules") return "New rule";
  if (command === "sidebar") return toggle(now.showsSidebar);
  if (command === "listOrder") return preferences().listOrder === "state" ? "By project" : "By state";
  if (command === "pin") return session?.pinned ? "Unpin" : "Pin";
  if (command === "archive") return session?.archived_at ? "Unarchive" : "Archive";
  return title;
}

function whyNot(command: AppCommand, { state, now, list, session }: Around): string | null {
  const needs = (isThere: unknown, reason: string) => (isThere ? null : reason);
  const withSession = (isThere: unknown = true, reason = "") => (session ? needs(isThere, reason) : "Open a session first.");
  const inMain = (reason: string | null = null) => (isSingle() ? "Not available in a single-session window." : reason);
  const { place } = now;
  const answered = () => (state.details[session?.id ?? ""]?.messages ?? []).some((one) => one.role === "assistant" && one.content.trim());
  const work = session?.work;

  switch (command) {
    case "newSession":
    case "openFolder":
    case "listOrder":
    case "thisMac":
    case "sidebar":
      return inMain();
    case "decisions":
    case "rules":
      return inMain(needs(state.isConnected, "Not connected yet."));
    case "project":
      return inMain(needs(session || place.to === "project" || state.projects.length, "No project open."));
    case "search":
    case "pair":
    case "keyboard":
      return null;
    case "goToLine":
    case "save":
      return needs(session && now.side === "files" && now.file && !now.approval, "Open a file first.");
    case "ownWindow":
      return withSession(!isSingle(), "Already in a separate window.");
    case "later":
      return withSession(!session?.archived_at, "Restore this session first.");
    case "archive":
      return withSession(session?.archived_at || (session && canArchive(session)), "Wait until this session stops.");
    case "copyLastAnswer":
      return withSession(answered(), "Nothing to read aloud yet.");
    case "dictate":
      return place.to === "start" || place.to === "decisions" ? null : withSession();
    case "readAloud":
      return place.to === "decisions" ? null : withSession(answered(), "Nothing to read aloud yet.");
    case "nextWaiting":
      return needs(list.waiting.length, "No sessions waiting for you.");
    case "previousSession":
    case "nextSession":
      return needs(list.all.length > 1 || (list.all.length === 1 && list.all[0].id !== session?.id), "No other session to open.");
    case "checks":
      return needs(work?.checks || work?.proof?.has_proof || now.side === "checks", "No checks for this session.");
    case "copyDiff":
      return needs(work?.changes?.files, "No changes to copy.");
    case "stop":
      if (place.to === "rules" && place.tab === "night") return needs(["running", "paused"].includes(shownNight.get().state), "Night shift isn’t running.");
      return needs(session?.is_active || [work?.next, ...(work?.also ?? [])].some((step) => step?.do === "stop"), "Nothing is running.");
    case "approve":
    case "reject":
      return needs(state.pending.approvals.some((one) => one.session_id === session?.id), "Nothing is waiting for approval.");
    case "send":
    case "steerNow":
      return needs(session ? hasDraft(session.id) : place.to === "start" && hasDraft(projectDraft(startPlace())), "Write a message first.");
    default:
      return withSession();
  }
}
