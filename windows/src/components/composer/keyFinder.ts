/** A key in a text that is not sent yet, as `KeyFinder.swift` finds them. */
export interface FoundKey {
  /** The name it has in the text, or the one most people give it. */
  name: string;
  value: string;
  /** What the name takes the place of. */
  from: number;
  to: number;
}

/** Keys that say themselves what they are. */
const KINDS: Array<[string, RegExp]> = [
  ["PRIVATE_KEY", /-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z0-9 ]*PRIVATE KEY-----/g],
  ["STRIPE_SECRET_KEY", /\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}/g],
  ["STRIPE_WEBHOOK_SECRET", /\bwhsec_[A-Za-z0-9+/=]{16,}/g],
  ["GITHUB_TOKEN", /\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})/g],
  ["GITLAB_TOKEN", /\bglpat-[A-Za-z0-9_-]{18,}/g],
  ["AWS_ACCESS_KEY_ID", /\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/g],
  ["ANTHROPIC_API_KEY", /\bsk-ant-[A-Za-z0-9_-]{20,}/g],
  ["OPENAI_API_KEY", /\bsk-(?!ant-)(?=[A-Za-z0-9_-]*[0-9])(?=[A-Za-z0-9_-]*[A-Z])[A-Za-z0-9_-]{24,}/g],
  ["GOOGLE_API_KEY", /\bAIza[0-9A-Za-z_-]{35}/g],
  ["SLACK_TOKEN", /\bxox[abeoprs]-[A-Za-z0-9-]{12,}/g],
  ["NPM_TOKEN", /\bnpm_[A-Za-z0-9]{36}/g],
  ["SENDGRID_API_KEY", /\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}/g],
  // An address with a name and a password in it. One of this PC is no secret.
  ["DATABASE_URL", /\b[a-z][a-z0-9+]*:\/\/[^\s:/@]+:[^\s/@]+@(?!localhost|127\.0\.0\.1)[^\s"'`<>]+/g],
];
/** "STRIPE_KEY=...", also with quotes and with a colon. */
const NAMED = /\b([A-Za-z][A-Za-z0-9_]*)[ \t]*([=:])[ \t]*(["']?)([^\s"'`,;]{8,})\3/g;
/** "the api key is ...", "token ...": a word that says so, and at most a few letters between. */
const TOLD = /\b(api[ _-]?key|key|token|secret|password|passwort|kennwort)\b[^\n\w]{0,3}(?:(?:is|ist|for \w+|it)[^\n\w]{1,3})?["'`]?([A-Za-z0-9_+/=.-]{16,})/gi;
const SECRET_NAME = /KEY|TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|CREDENTIAL|_PASS$|_PWD$|^PASS$/i;

export function keysIn(text: string): FoundKey[] {
  if (text.length < 12) return [];
  const found: FoundKey[] = [];
  const add = (key: FoundKey) => {
    if (!found.some((one) => one.from < key.to && key.from < one.to)) found.push(key);
  };
  for (const match of text.matchAll(NAMED)) {
    const [whole, name, sign, , value] = match;
    const says = SECRET_NAME.test(name);
    // "it: sk_live_..." has a colon too, and "it" is no name.
    const isName = says || name.includes("_") || sign === "=";
    const isKind = KINDS.some(([, pattern]) => [...value.matchAll(pattern)][0]?.[0] === value);
    if ((says && isRandom(value)) || (isName && isKind)) add({ name: name.toUpperCase(), value, from: match.index, to: match.index + whole.length });
  }
  for (const [name, pattern] of KINDS) for (const match of text.matchAll(pattern)) add({ name, value: match[0], from: match.index, to: match.index + match[0].length });
  for (const match of text.matchAll(TOLD)) {
    // The point that ends the sentence is no part of it.
    const value = match[2].replace(/\.+$/, "");
    const word = match[1].toLowerCase();
    if (value.length < 20 || !isRandom(value)) continue;
    const from = match.index + match[0].lastIndexOf(match[2]);
    add({ name: word.includes("key") ? "API_KEY" : word === "token" ? "API_TOKEN" : word === "secret" ? "SECRET" : "PASSWORD", value, from, to: from + value.length });
  }
  return found.sort((a, b) => a.from - b.from);
}

/** The text with the name in the place of the value. */
export const hiding = (key: FoundKey, text: string): string => text.slice(0, key.from) + key.name + text.slice(key.to);

/** Letters and digits in no order that a person would type: no path, no word, no name in code. */
function isRandom(text: string): boolean {
  if (text.length < 12 || !/\d/.test(text) || !/\p{L}/u.test(text)) return false;
  if ((text.includes("/") && text.includes(".")) || /[$(]/.test(text) || text.startsWith("process.")) return false;
  // Words with dashes and dots, such as "claude-3-opus-latest" or "2026-12-25".
  const parts = text.split(/[-_./]/).filter(Boolean);
  if (parts.length > 1 && parts.every((part) => /^\d+$/.test(part) || /^\p{L}+$/u.test(part) || part.length < 5)) return false;
  const counts = new Map<string, number>();
  for (const letter of text) counts.set(letter, (counts.get(letter) ?? 0) + 1);
  const bits = -[...counts.values()].reduce((sum, one) => sum + (one / text.length) * Math.log2(one / text.length), 0);
  return bits > Math.min(3, Math.log2(text.length) - 0.9);
}
