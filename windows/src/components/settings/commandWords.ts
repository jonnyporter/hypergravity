import type { AppCommand, KeyBinding, KeyContext } from "../../state/keymap";

/** The name of each command, and what it does where the name alone does not say it. */
export const COMMAND_WORDS: Record<AppCommand, [title: string, explanation?: string]> = {
  newSession: ["New session"],
  openFolder: ["New session in folder…", "New session in a chosen folder"],
  ownWindow: ["Open in separate window", "Open session in a separate window"],
  search: ["Go to session…", "Search and open a session"],
  decisions: ["Decisions"],
  nextWaiting: ["Next waiting session", "Next session waiting for you"],
  previousSession: ["Previous session", "Previous session in list"],
  nextSession: ["Next session", "Next session in list"],
  pin: ["Pin", "Pin or unpin session"],
  later: ["Later…", "Set session aside"],
  archive: ["Archive", "Archive or unarchive session"],
  rename: ["Rename…", "Rename session"],
  delete: ["Delete…", "Delete session"],
  dictate: ["Dictate"],
  readAloud: ["Read aloud"],
  copyLastAnswer: ["Copy last answer"],
  send: ["Send", "Send message"],
  steerNow: ["Steer now", "Steer agent while working"],
  stop: ["Stop"],
  approve: ["Allow"],
  reject: ["Deny"],
  findFile: ["Go to file…", "Go to file"],
  findWords: ["Find in files…", "Find in files"],
  goToLine: ["Go to line…", "Go to line"],
  save: ["Save", "Save file now"],
  sidebar: ["Sessions list", "Show or hide sessions"],
  listOrder: ["Switch list order", "Switch between “By state” and “By project”"],
  changes: ["Changes", "Show or hide changes"],
  checks: ["Checks", "Show or hide checks"],
  preview: ["Preview"],
  files: ["Files", "Show or hide files"],
  env: ["Env", "Show or hide .env"],
  plan: ["Plan", "Show or hide plan"],
  agreed: ["Agreed", "Shows or hides agreed details"],
  request: ["PR"],
  agents: ["Agents"],
  terminal: ["Terminal"],
  copyDiff: ["Copy all changes"],
  showInFinder: ["Show folder in File Explorer"],
  openTerminal: ["Open Terminal in folder"],
  project: ["Open project"],
  rules: ["Rules"],
  thisMac: ["Models and memory"],
  pair: ["Pair a device…", "Pair a device"],
  keyboard: ["Keyboard shortcuts", "This page"],
  whyLine: ["Why is this line here?"],
};

export const CONTEXT_WORDS: Record<KeyContext, string> = {
  everywhere: "Everywhere",
  composer: "In the message box",
  changes: "In Changes",
  files: "In Files",
  checks: "In Checks",
  list: "In the session list",
};

const wordsIn = (text: string) => text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [];

/** Nothing where the explanation has every word of the name and only says which thing is meant. */
export function noteOf(command: AppCommand): string | undefined {
  const [title, explanation = title] = COMMAND_WORDS[command];
  const said = new Set(wordsIn(explanation));
  return wordsIn(title).every((word) => said.has(word)) ? undefined : explanation;
}

export function clashWords(clashes: KeyBinding[]): string {
  const names = clashes.map((one) => `${COMMAND_WORDS[one.command][0]} (${CONTEXT_WORDS[one.when]})`);
  const last = names.pop();
  if (!names.length) return `Already used by ${last}.`;
  return names.length === 1 ? `Already used by ${names[0]} and ${last}.` : `Already used by ${names.join(", ")}, and ${last}.`;
}
