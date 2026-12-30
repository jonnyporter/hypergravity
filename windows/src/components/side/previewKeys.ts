import type { PreviewKey } from "../../api/native";
import type { KeyBinding } from "../../state/keymap";

/** The numbers that Windows has for the keys of `keybindings.json`. */
const CODES: Record<string, number> = {
  return: 0x0d, delete: 0x08, tab: 0x09, escape: 0x1b, space: 0x20, left: 0x25, up: 0x26, right: 0x27, down: 0x28,
  ";": 0xba, "=": 0xbb, ",": 0xbc, "-": 0xbd, ".": 0xbe, "/": 0xbf, "`": 0xc0, "[": 0xdb, "\\": 0xdc, "]": 0xdd, "'": 0xde,
};

function codeOf(key: string): number | null {
  if (/^[a-z0-9]$/.test(key)) return key.toUpperCase().charCodeAt(0);
  const number = key.match(/^f(\d{1,2})$/)?.[1];
  if (number && Number(number) >= 1 && Number(number) <= 24) return 0x6f + Number(number);
  return CODES[key] ?? null;
}

/** `find` is no command of the app. The preview hears it from its own page as well. */
export const FIND = "find";

/** Ctrl+Backspace deletes a word in a field of the page, and sending belongs to the message box. */
const NOT_THERE = new Set<string>(["delete", "send", "steerNow"]);

/** The keys that the app takes for itself while somebody types in the preview. */
export function previewKeys(bindings: KeyBinding[]): PreviewKey[] {
  const keys = bindings.flatMap(({ command, key, modifiers, when }) => {
    const code = key === null || when !== "everywhere" || NOT_THERE.has(command) ? null : codeOf(key);
    const has = (one: KeyBinding["modifiers"][number]) => modifiers.includes(one);
    // Without Ctrl, Alt or the Windows key it is a press for the page.
    if (code === null || !(has("command") || has("option") || has("control"))) return [];
    return [{ name: command as string, code, ctrl: has("command"), alt: has("option"), shift: has("shift"), win: has("control") }];
  });
  return [...keys, { name: FIND, code: codeOf("f")!, ctrl: true, alt: false, shift: false, win: false }];
}
