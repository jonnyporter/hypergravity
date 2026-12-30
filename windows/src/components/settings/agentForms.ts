import { wordsOf } from "../../state/app";
import { isRouteMissing } from "./helper";

/** What is checked before a sheet sends anything, in the words of the Mac app. */

const OLDER = "Update Hypergravity on your computer to manage accounts, endpoints, and external agents.";

export const saidBy = (error: unknown): string => (isRouteMissing(error) ? OLDER : wordsOf(error));

/** Splits arguments as a terminal does, with quotes and backslashes. */
export function readArguments(raw: string): string[] {
  const all: string[] = [];
  let current: string | null = null;
  let quote = "";
  for (let at = 0; at < raw.length; at += 1) {
    const letter = raw[at];
    // A path keeps its backslashes: only quotes, spaces, and another backslash are escaped.
    if (letter === "\\" && quote !== "'" && /["'\\\s]/.test(raw[at + 1] ?? "")) current = (current ?? "") + raw[(at += 1)];
    else if (quote) {
      if (letter === quote) quote = "";
      else current = (current ?? "") + letter;
    } else if (letter === '"' || letter === "'") {
      quote = letter;
      current ??= "";
    } else if (/\s/.test(letter)) {
      if (current !== null) all.push(current);
      current = null;
    } else current = (current ?? "") + letter;
  }
  return current === null ? all : [...all, current];
}

/** One name per line, or between commas. */
function readModels(raw: string, except: string): string[] {
  const names = raw.split(/[\n\r,]/).map((name) => name.trim());
  return [...new Set(names)].filter((name) => name && name !== except);
}

const isHere = (host: string) => host === "localhost" || /^127\.\d+\.\d+\.\d+$/.test(host) || host === "[::1]" || host.startsWith("[::ffff:7f");

/** The address with its scheme, or null where keys would travel in the clear or nowhere at all. */
export function readAddress(raw: string): string | null {
  const plain = raw.trim();
  if (!plain || plain.length > 2048 || plain.startsWith("//") || /[\\?#\s\x00-\x1f\x7f]/.test(plain)) return null;
  const whole = plain.includes("://") ? plain : `https://${plain}`;
  try {
    const url = new URL(whole);
    const [authority, ...path] = whole.slice(whole.indexOf("://") + 3).split("/");
    if (!url.hostname || authority.includes("@") || /[\s\\/?#@]/.test(decodeURIComponent(authority))) return null;
    if (/[\\?#\x00-\x1f\x7f]/.test(decodeURIComponent(path.join("/"))) || path.some((part) => [".", ".."].includes(decodeURIComponent(part)))) return null;
    if (url.protocol !== "https:" && !(url.protocol === "http:" && isHere(url.hostname))) return null;
    return whole.replace(/\/+$/, "");
  } catch {
    return null;
  }
}

export interface EndpointDraft {
  name: string;
  protocol: "openai" | "anthropic";
  address: string;
  model: string;
  moreModels: string;
  key: string;
  removesKey: boolean;
}

interface EndpointFields {
  name: string;
  protocol: string;
  base_url: string;
  default_model: string;
  extra_models: string[];
  api_key?: string;
  clear_key?: boolean;
}

/** What is sent, or the sentence that says what is missing. An empty key keeps the saved one. */
export function readEndpoint(draft: EndpointDraft, isNew: boolean): EndpointFields | string {
  const [name, model, key] = [draft.name.trim(), draft.model.trim(), draft.key.trim()];
  if (!name) return "Enter a name.";
  const address = readAddress(draft.address);
  if (!address) return "Endpoint address must use https:// unless it’s on this computer.";
  if (!model) return "Enter a default model.";
  if (isNew && !key) return "Enter an API key.";
  return {
    name,
    protocol: draft.protocol,
    base_url: address,
    default_model: model,
    extra_models: readModels(draft.moreModels, model),
    ...(draft.removesKey ? { clear_key: true } : key ? { api_key: key } : {}),
  };
}
