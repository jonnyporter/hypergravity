import { goTo } from "../../api/native";
import { app } from "../../state/app";
import { isSingle, openSide, showThisPc, win } from "../../state/window";
import type { ComposerMode } from "../../types/hypergravity";
import type { Action } from "../project/model";

const MODES: Record<string, ComposerMode> = { ask: "ask", plan: "plan", confirm: "confirm", agent: "confirm", auto: "auto", bypass: "bypass" };

export interface SlashActions {
  onSide: (question: string) => void;
  onStop: () => void;
  onRead: () => void;
  onMode: (mode: ComposerMode) => void;
}

/** What can be typed instead of a message. */
export const commandsOf = (hasBypass: boolean): string[] =>
  ["/model", "/diff", "/read", "/stop", "/term", "/side", "/mode ask", "/mode plan", "/mode confirm", "/mode auto", ...(hasBypass ? ["/mode bypass"] : [])];

export interface ActionWord {
  word: string;
  action: Action;
}

const slug = (raw: string): string => raw.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean).join("-");

/** A word for each command of the project. None hides one that the app has already. */
export function actionWords(actions: Action[]): ActionWord[] {
  const used = new Set(["/side", "/term", "/diff", "/stop", "/mode", "/model", "/read"]);
  return actions.map((action) => {
    const base = `/${slug(action.name) || slug(action.id) || "action"}`;
    let word = base;
    for (let count = 2; used.has(word); count++) word = `${base}-${count}`;
    used.add(word);
    return { word, action };
  });
}

/** Carries out a command. False when the text is a message and has to be sent. */
export function runSlash(text: string, hasBypass: boolean, actions: SlashActions): boolean {
  const side = /^\s*\/side(?:\s+([\s\S]*))?$/i.exec(text);
  if (side) {
    actions.onSide((side[1] ?? "").trim());
    return true;
  }
  const [word, value, ...rest] = text.trim().toLowerCase().split(/\s+/);
  if (!word?.startsWith("/") || rest.length) return false;
  if (word === "/mode" && value) {
    const mode = MODES[value];
    if (!mode || (mode === "bypass" && !hasBypass)) {
      app.set({ problem: hasBypass ? `Unknown mode “${value}”. Use Ask, Plan, Confirm, Auto, or Bypass.` : `Unknown mode “${value}”. Use Ask, Plan, Confirm, or Auto.` });
    } else actions.onMode(mode);
    return true;
  }
  const alone: Record<string, () => void> = {
    "/term": () => win.set((now) => ({ showsTerminal: !now.showsTerminal })),
    "/diff": () => openSide("changes"),
    "/model": () => (isSingle() ? void goTo({ to: "this-pc", page: "overview" }) : showThisPc()),
    "/stop": actions.onStop,
    "/read": actions.onRead,
  };
  if (value || !alone[word]) return false;
  alone[word]();
  return true;
}
