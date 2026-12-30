/** What a page of a tool may ask of the app, and what the app answers. The frame around the page is in `sandbox.rs`. */

export const LARGEST_PAGE = 256 * 1024;
const LARGEST_MESSAGE = 64 * 1024;
const LONGEST_LINK = 2048;
const LONGEST_DRAFT = 16 * 1024;
const DEEPEST = 32;

const HIDDEN = /[\u061C\u200B-\u200F\u202A-\u202E\u2060\u2066-\u2069\uFEFF]/g;
const CONTROL = /[\u0000-\u001F\u007F-\u009F]/;

type Values = Record<string, unknown>;
const isValues = (value: unknown): value is Values => typeof value === "object" && value !== null && !Array.isArray(value);
export const bytesOf = (text: string): number => new TextEncoder().encode(text).length;

/** Cut to a number of bytes, never inside a character. */
export function clamped(text: string, most: number): string {
  if (bytesOf(text) <= most) return text;
  let size = 0;
  let end = 0;
  for (const { segment, index } of new Intl.Segmenter().segment(text)) {
    size += bytesOf(segment);
    if (size > most) break;
    end = index + segment.length;
  }
  return text.slice(0, end);
}

// Which page

export interface AppReference {
  server: string;
  uri: string;
  title: string | null;
}

/** Two names of one thing must agree, so that nobody can check one and use the other. */
function agreed(values: Values, keys: string[], trims = false): string | null | undefined {
  let found: string | undefined;
  for (const key of keys) {
    const raw = values[key];
    if (raw === undefined) continue;
    const value = typeof raw === "string" ? (trims ? raw.trim() : raw) : "";
    if (!value || (found !== undefined && found !== value)) return null;
    found = value;
  }
  return found;
}

/** What an answer writes in a block `mcp-app` to show the page of a tool. */
export function readReference(text: string): AppReference | null {
  if (bytesOf(text) > 4096) return null;
  const values = parsed(text);
  if (!isValues(values)) return null;
  const server = agreed(values, ["server_id", "server"], true);
  const uri = agreed(values, ["uri", "resourceUri", "resource_uri"], true);
  if (!server || !uri || !/^ui:\/\/[^\s\\]+$/i.test(uri)) return null;
  return { server, uri, title: (typeof values.title === "string" && values.title.trim()) || null };
}

function parsed(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return undefined;
  }
}

export const drawingPage = (svg: string): string =>
  `<!doctype html><html><head><meta charset="utf-8"><style>html,body{margin:0;padding:0;background:transparent;}svg{display:block;max-width:100%;height:auto;}</style></head><body>\n${svg}\n</body></html>`;

// What the page asks

export interface AppRights {
  server: string;
  tools: string[];
  /** In `ask` and `plan` nothing is run. */
  mode: string;
}

export type MessageId = string | number;

export type Asked =
  | { do: "answer"; reply: Values | null }
  | { do: "open"; url: string; host: string }
  | { do: "draft"; text: string }
  | { do: "call"; id: MessageId | null; server: string; tool: string; arguments: string };

const problem = (id: MessageId | null, code: number, message: string): Asked => ({ do: "answer", reply: id === null ? null : errorReply(id, code, message) });

export const errorReply = (id: MessageId, code: number, message: string): Values => ({ jsonrpc: "2.0", id, error: { code, message } });
export const resultReply = (id: MessageId, result: Values): Values => ({ jsonrpc: "2.0", id, result });

const quiet: Asked = { do: "answer", reply: null };

/** Remembers when the person last clicked in the page, and how often it asked. */
export class Gate {
  private touched = -Infinity;
  private acted = -Infinity;
  private calls: number[] = [];

  touch(now: number): void {
    this.touched = now;
  }

  /** A link or a draft needs a click of its own, and one a second is enough. */
  mayAct(now: number): boolean {
    if (now - this.touched > 1000 || now - this.acted < 1000) return false;
    this.touched = -Infinity;
    this.acted = now;
    return true;
  }

  mayCall(now: number): boolean {
    this.calls = this.calls.filter((at) => now - at < 10_000);
    if (this.calls.length >= 5) return false;
    this.calls.push(now);
    return true;
  }
}

export function readAsked(message: unknown, rights: AppRights, gate: Gate, now: number): Asked {
  if (typeof message !== "string" || bytesOf(message) > LARGEST_MESSAGE) return quiet;
  const root = parsed(message);
  if (!isValues(root) || !isShallow(root)) return quiet;
  const id = (typeof root.id === "string" && root.id) || Number.isInteger(root.id) ? (root.id as MessageId) : null;
  const params = root.params ?? {};
  if (typeof root.method !== "string" || !root.method) return problem(id, -32602, "Invalid request.");
  if (!["ui/initialize", "ui/open-link", "ui/message", "tools/call"].includes(root.method)) return problem(id, -32601, "Unsupported method.");
  if (!isValues(params)) return problem(id, -32602, "Invalid request.");

  if (root.method === "ui/initialize") {
    const tools = rights.tools.length > 0 && !isReadOnly(rights.mode);
    return id === null ? quiet : { do: "answer", reply: resultReply(id, { host: "Hypergravity", bridge: "mcp-app", capabilities: { openLink: true, message: true, tools } }) };
  }
  if (root.method === "tools/call") return readCall(id, params, rights, gate, now);
  if (!gate.mayAct(now)) return quiet;
  if (root.method === "ui/open-link") {
    const link = typeof params.url === "string" ? readLink(params.url) : null;
    return link ? { do: "open", ...link } : quiet;
  }
  const text = cleaned(draftIn(params) ?? "");
  return text.trim() ? { do: "draft", text } : quiet;
}

const isReadOnly = (mode: string): boolean => mode === "ask" || mode === "plan";

function readCall(id: MessageId | null, params: Values, rights: AppRights, gate: Gate, now: number): Asked {
  const server = agreed(params, ["server_id", "serverId"]);
  if (server === null || (server ?? rights.server) !== rights.server) return problem(id, -32001, "The MCP server doesn’t match this app.");
  const tool = agreed(params, ["name", "tool_name", "toolName"]);
  if (!tool || !rights.tools.includes(tool)) return problem(id, -32001, "The tool isn’t allowed for this app.");
  const given = params.arguments ?? {};
  if (!isValues(given)) return problem(id, -32602, "Invalid request.");
  if (isReadOnly(rights.mode)) return problem(id, -32001, `Tool calls aren’t allowed in ${rights.mode === "ask" ? "Ask" : "Plan"} mode.`);
  if (!gate.mayCall(now)) return problem(id, -32001, "Too many tool requests. Wait a moment before trying again.");
  return { do: "call", id, server: rights.server, tool, arguments: JSON.stringify(sorted(given)) };
}

const isShallow = (value: unknown, depth = 0): boolean =>
  typeof value !== "object" || value === null || (depth < DEEPEST && Object.values(value).every((one) => isShallow(one, depth + 1)));

const sorted = (value: unknown): unknown =>
  Array.isArray(value) ? value.map(sorted) : isValues(value) ? Object.fromEntries(Object.keys(value).sort().map((key) => [key, sorted(value[key])])) : value;

// Links and drafts

/** Only plain https addresses, with the host that the person is asked about. */
export function readLink(raw: string): { url: string; host: string } | null {
  if (!raw || bytesOf(raw) > LONGEST_LINK || /[\s\\]/.test(raw) || CONTROL.test(raw)) return null;
  const authority = /^https:\/\/([^/?#]+)/i.exec(raw)?.[1];
  if (!authority || /[%@]/.test(authority) || authority.search(HIDDEN) >= 0) return null;
  try {
    const url = new URL(raw);
    if (url.protocol !== "https:" || !url.hostname || url.port === "0") return null;
    return { url: url.href, host: url.host };
  } catch {
    return null;
  }
}

function draftIn({ text, content }: Values): string | null {
  if (typeof text === "string") return text;
  if (typeof content === "string") return content;
  if (!Array.isArray(content) || !content.every(isValues)) return null;
  const parts = content.flatMap((block) => (block.type === "text" && typeof block.text === "string" ? [block.text] : []));
  return parts.length ? parts.join("\n") : null;
}

/** Without signs that nobody can see, and no longer than a message should be. */
export const cleaned = (text: string): string => clamped(text.replace(HIDDEN, ""), LONGEST_DRAFT);

export const appended = (draft: string, more: string): string => (draft.trim() ? `${draft}${draft.endsWith("\n") ? "\n" : "\n\n"}${more}` : more);
