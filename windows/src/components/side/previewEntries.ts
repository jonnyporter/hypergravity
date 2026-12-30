/** What the page wrote to its console and what it loaded, as `PreviewController.swift` keeps it. */

const SECRET_NAMES = new Set(["cookie", "cookies", "set-cookie", "set_cookie", "authorization", "proxy-authorization"]);
const SECRET_LINE = /^\s*(cookie|set-cookie|authorization|proxy-authorization):/i;
const NAMED = ["name", "key", "header"] as const;

const LONGEST_LINE = 4000;
const LONGEST_URL = 2000;
const LONGEST_ERROR = 500;

/** How many are shown, counted and given to an agent. */
export const SHOWN = 200;
const KEPT = 1000;

export interface ConsoleEntry {
  id: number;
  level: string;
  text: string;
  timestamp: string;
}

export interface NetworkEntry {
  id: number;
  method: string;
  url: string;
  ok: boolean;
  status?: number;
  duration?: number;
  error?: string;
  timestamp: string;
}

/** Without what nobody can see: it could tell a model something that no person reads. */
export function visible(text: string, keepsLines = true): string {
  const clean = text.replace(/\p{Cf}/gu, "");
  // eslint-disable-next-line no-control-regex
  return clean.replace(keepsLines ? /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g : /[\u0000-\u001f\u007f]/g, "");
}

export function bounded(raw: unknown, limit: number): string | null {
  if (typeof raw !== "string") return null;
  const clean = [...visible(raw, false).trim()].slice(0, limit).join("");
  return clean || null;
}

const isSecret = (name: unknown): boolean => typeof name === "string" && SECRET_NAMES.has(visible(name, false).trim().toLowerCase());
const withoutSecretLines = (text: string): string => visible(text).split(/\r\n|\r|\n/).filter((line) => !SECRET_LINE.test(line)).join("\n");

/** An answer for an agent without cookies and sign-ins, wherever they stand in it. */
export function scrubbed(value: unknown): unknown {
  if (typeof value === "string") return withoutSecretLines(value);
  if (Array.isArray(value)) return value.map(scrubbed);
  if (value === null || typeof value !== "object") return value;
  return Object.fromEntries(
    Object.entries(value).flatMap(([raw, one]) => {
      const key = visible(raw, false);
      if (isSecret(key)) return [];
      return [[key, /^\s*(request_|response_)?headers\s*$/i.test(key) ? scrubbedHeaders(one) : scrubbed(one)]];
    }),
  );
}

function scrubbedHeaders(value: unknown): unknown {
  if (!Array.isArray(value)) return scrubbed(value);
  return value.flatMap((one) => {
    const name = Array.isArray(one) ? one[0] : one && typeof one === "object" ? NAMED.map((key) => (one as Record<string, unknown>)[key]).find((found) => typeof found === "string") : null;
    if (isSecret(name)) return [];
    const clean = scrubbed(one);
    return clean === "" ? [] : [clean];
  });
}

let nextId = 1;

export function consoleEntry(raw: Record<string, unknown>, now = new Date()): ConsoleEntry {
  const level = bounded(raw.level, 16)?.toLowerCase() ?? "log";
  return {
    id: nextId++,
    level: ["log", "info", "warn", "error", "debug"].includes(level) ? level : "log",
    text: visible(typeof raw.text === "string" ? raw.text.slice(0, LONGEST_LINE) : ""),
    timestamp: now.toISOString(),
  };
}

export function networkEntry(raw: Record<string, unknown>, now = new Date()): NetworkEntry | null {
  const url = bounded(raw.url, LONGEST_URL);
  if (!url) return null;
  const status = typeof raw.status === "number" && raw.status > 0 ? Math.floor(raw.status) : undefined;
  const error = bounded(raw.error, LONGEST_ERROR) ?? undefined;
  return {
    id: nextId++,
    method: (bounded(raw.method, 16) ?? "GET").toUpperCase(),
    url,
    ok: typeof raw.ok === "boolean" ? raw.ok : !error && (status === undefined || (status >= 200 && status < 400)),
    status,
    duration: typeof raw.durationMs === "number" && Number.isFinite(raw.durationMs) ? Math.max(0, raw.durationMs) : undefined,
    error,
    timestamp: now.toISOString(),
  };
}

export const isError = (entry: ConsoleEntry): boolean => entry.level === "error";
export const isFailure = (entry: NetworkEntry): boolean => !entry.ok || (entry.status ?? 0) >= 400 || entry.error !== undefined;

export const consoleAnswer = ({ level, text, timestamp }: ConsoleEntry) => ({ level, text, timestamp });
export const networkAnswer = ({ method, url, ok, timestamp, status, duration, error }: NetworkEntry) => ({
  method, url, ok, timestamp,
  ...(status !== undefined && { status }),
  ...(duration !== undefined && { duration_ms: duration }),
  ...(error !== undefined && { error }),
});

export interface Entries<Entry> {
  all: Entry[];
  showsOlder: boolean;
}

export const EMPTY: Entries<never> = { all: [], showsOlder: false };

export const added = <Entry>(entries: Entries<Entry>, more: Entry[]): Entries<Entry> => (more.length ? { ...entries, all: [...entries.all, ...more].slice(-KEPT) } : entries);
export const recent = <Entry>({ all }: Entries<Entry>): Entry[] => all.slice(-SHOWN);
export const seen = <Entry>(entries: Entries<Entry>): Entry[] => (entries.showsOlder ? entries.all : recent(entries));
export const hiddenOlder = <Entry>({ all }: Entries<Entry>): number => Math.max(0, all.length - SHOWN);
