import { useSyncExternalStore } from "react";
import { api } from "../api/client";
import { onEvent, sendEvent } from "../api/native";
import { isTauriRuntime } from "../api/connection";
import defaults from "../../../shared/Resources/default-keybindings-windows.json";

/** All commands that have a key, in the groups and the order of the Keyboard page. */
export const COMMAND_GROUPS = [
  {
    title: "Sessions",
    commands: ["newSession", "openFolder", "ownWindow", "search", "decisions", "nextWaiting", "previousSession", "nextSession", "pin", "later", "archive", "rename", "delete"],
  },
  { title: "Message", commands: ["dictate", "readAloud", "copyLastAnswer", "send", "steerNow", "stop", "approve", "reject"] },
  { title: "Files", commands: ["findFile", "findWords", "goToLine", "save"] },
  {
    title: "Window",
    commands: ["sidebar", "listOrder", "changes", "checks", "preview", "files", "env", "plan", "agreed", "request", "agents", "terminal", "copyDiff"],
  },
  { title: "This computer", commands: ["showInFinder", "openTerminal", "project", "rules", "thisMac", "pair", "keyboard", "whyLine"] },
] as const;

export type AppCommand = (typeof COMMAND_GROUPS)[number]["commands"][number];
export type KeyContext = "everywhere" | "composer" | "changes" | "files" | "checks" | "list";


export interface KeyBinding {
  command: AppCommand;
  /** As the helper stores it: `n`, `return`, `delete`, `up`, `.` */
  key: string | null;
  modifiers: Array<"command" | "option" | "control" | "shift">;
  when: KeyContext;
}

const SHOWN: Record<string, string> = {
  return: "Enter", delete: "Backspace", up: "Up", down: "Down", left: "Left", right: "Right", escape: "Esc", tab: "Tab", space: "Space",
};
const STORED = Object.fromEntries(Object.entries(SHOWN).map(([stored, shown]) => [shown.toLowerCase(), stored]));

/** `command` stands for Ctrl and `option` for Alt, so that one file serves every computer. `control` is the Windows key. */
export function parseKeys(text: string): Pick<KeyBinding, "key" | "modifiers"> {
  const parts = text.split("+").filter(Boolean);
  const key = parts.pop() ?? "";
  const modifiers: KeyBinding["modifiers"] = [];
  if (parts.includes("Ctrl")) modifiers.push("command");
  if (parts.includes("Alt")) modifiers.push("option");
  if (parts.includes("Win")) modifiers.push("control");
  if (parts.includes("Shift")) modifiers.push("shift");
  return { key: STORED[key.toLowerCase()] ?? key.toLowerCase(), modifiers };
}

export function showKeys(binding: Pick<KeyBinding, "key" | "modifiers"> | undefined): string {
  if (!binding?.key) return "";
  const parts = [];
  if (binding.modifiers.includes("command")) parts.push("Ctrl");
  if (binding.modifiers.includes("option")) parts.push("Alt");
  if (binding.modifiers.includes("control")) parts.push("Win");
  if (binding.modifiers.includes("shift")) parts.push("Shift");
  parts.push(SHOWN[binding.key] ?? binding.key.toUpperCase());
  return parts.join("+");
}

/** The keys of a press in the same form as a binding. `null` while only modifiers are held. */
export function pressedKeys(event: KeyboardEvent): Pick<KeyBinding, "key" | "modifiers"> | null {
  if (["Control", "Alt", "Shift", "Meta"].includes(event.key)) return null;
  const modifiers: KeyBinding["modifiers"] = [];
  if (event.ctrlKey) modifiers.push("command");
  if (event.altKey) modifiers.push("option");
  if (event.metaKey) modifiers.push("control");
  if (event.shiftKey) modifiers.push("shift");
  let key: string;
  // With Alt or Shift a key prints something else, so letters and digits go by their place.
  if (/^Key[A-Z]$/.test(event.code) && (event.ctrlKey || event.altKey)) key = /^[a-z]$/i.test(event.key) ? event.key.toLowerCase() : event.code.slice(3).toLowerCase();
  else if (/^Digit\d$/.test(event.code) && (event.ctrlKey || event.altKey)) key = event.code.slice(5);
  else if (event.code === "Backquote") key = "`";
  else
    key =
      { Enter: "return", Backspace: "delete", ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right", Escape: "escape", Tab: "tab", " ": "space" }[event.key] ??
      event.key.toLowerCase();
  return { key, modifiers };
}

/** The keys on Windows and Linux (docs/FEATURES.md, section 2.7). The helper checks changes against the same file. */
const DEFAULTS = defaults.bindings as KeyBinding[];
const KNOWN = new Set<string>(DEFAULTS.map((one) => one.command));

let overrides: KeyBinding[] = [];
let effective = DEFAULTS;
const listeners = new Set<() => void>();

function take(next: KeyBinding[]): void {
  overrides = next;
  const changed = new Map(next.map((one) => [one.command, one]));
  effective = DEFAULTS.map((one) => changed.get(one.command) ?? one);
  listeners.forEach((listener) => listener());
}

/** Reads what the person changed. The helper keeps it in `keybindings.json`, where `hyg keys` finds it too. */
export async function loadKeymap(): Promise<void> {
  if (!isTauriRuntime()) return;
  try {
    const kept = (await api.getKeys()) as { overrides?: KeyBinding[] };
    take((kept.overrides ?? []).filter((one) => KNOWN.has(one.command)));
  } catch {
    // The defaults hold until the helper answers.
  }
}

onEvent("hg-keymap-changed", () => void loadKeymap());

export function bindings(): KeyBinding[] {
  return effective;
}

export function defaultBinding(command: AppCommand): KeyBinding {
  return DEFAULTS.find((one) => one.command === command)!;
}

export function isChanged(command: AppCommand): boolean {
  return overrides.some((one) => one.command === command);
}

/** The command that already has these keys where this one would hear them. */
export function clashOf(binding: KeyBinding): AppCommand | null {
  const same = (one: KeyBinding) =>
    one.key === binding.key && one.modifiers.length === binding.modifiers.length && one.modifiers.every((each) => binding.modifiers.includes(each));
  return (
    effective.find(
      (one) => one.command !== binding.command && one.key && same(one) && (one.when === binding.when || one.when === "everywhere" || binding.when === "everywhere")
    )?.command ?? null
  );
}

/** `null` gives the command its default back. Throws with the words of the helper when it refuses. */
export async function changeBinding(command: AppCommand, binding: KeyBinding | null): Promise<void> {
  const next = overrides.filter((one) => one.command !== command);
  if (binding) next.push(binding);
  await saveOverrides(next);
}

export async function resetKeymap(): Promise<void> {
  await saveOverrides([]);
}

async function saveOverrides(next: KeyBinding[]): Promise<void> {
  if (isTauriRuntime()) await api.updateKeys({ version: 1, bindings: next });
  take(next);
  void sendEvent("hg-keymap-changed");
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useKeymap(): KeyBinding[] {
  return useSyncExternalStore(subscribe, bindings);
}

/** The keys of a command as they are shown beside it, such as `Ctrl+Alt+1`. */
export function useKeys(command: AppCommand): string {
  const all = useKeymap();
  return showKeys(all.find((one) => one.command === command));
}

/** The command for a press in this part of the window, or `null`. */
export function commandFor(event: KeyboardEvent, context: KeyContext): AppCommand | null {
  const pressed = pressedKeys(event);
  if (!pressed) return null;
  const matches = effective.filter(
    (one) => one.key === pressed.key && one.modifiers.length === pressed.modifiers.length && one.modifiers.every((each) => pressed.modifiers.includes(each))
  );
  return (matches.find((one) => one.when === context) ?? matches.find((one) => one.when === "everywhere"))?.command ?? null;
}

/**
 * Commands go through the window as an event, so that whoever shows the thing acts on it:
 * `onCommand("copyDiff", …)` in Changes, `onCommand("newSession", …)` in the window.
 */
const handlers = new Map<AppCommand, Array<() => boolean | void>>();

/** The one registered last hears it first and passes it on by returning `false`. */
export function onCommand(command: AppCommand, handler: () => boolean | void): () => void {
  const all = handlers.get(command) ?? [];
  handlers.set(command, all);
  all.push(handler);
  return () => {
    const place = all.indexOf(handler);
    if (place >= 0) all.splice(place, 1);
  };
}

export function runCommand(command: AppCommand): boolean {
  const all = handlers.get(command) ?? [];
  for (const handler of [...all].reverse()) if (handler() !== false) return true;
  return false;
}

/** Where the cursor is. An element says it with `data-keys="composer"`. */
export function contextOf(target: EventTarget | null): KeyContext {
  const place = target instanceof Element ? target.closest<HTMLElement>("[data-keys]") : null;
  return (place?.dataset.keys as KeyContext | undefined) ?? "everywhere";
}

/** Listens to the keys of the whole window. The composer handles Enter itself. */
export function listenToKeys(): () => void {
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.defaultPrevented || event.isComposing) return;
    const command = commandFor(event, contextOf(event.target));
    if (!command || command === "send" || command === "steerNow") return;
    // Deleting a word belongs to the field with the cursor.
    const field = event.target instanceof HTMLElement && event.target.closest("input, textarea, [contenteditable=true]");
    if (command === "delete" && field && (field as HTMLInputElement).value !== "") return;
    if (runCommand(command)) event.preventDefault();
  };
  window.addEventListener("keydown", onKeyDown);
  return () => window.removeEventListener("keydown", onKeyDown);
}
