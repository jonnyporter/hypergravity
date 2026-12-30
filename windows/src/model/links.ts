/** Reads `hypergravity://` links. Anybody can make one, so whatever isn't exactly as expected leads nowhere. `DeepLink.swift` */

export type AppLink =
  | { to: "pair" }
  | { to: "project"; path: string }
  | { to: "sessions" }
  | { to: "session"; id: string; message?: string; file?: string; line?: number }
  | { to: "new"; project: string | null; prompt: string; from: string | null }
  | { to: "decisions" }
  | { to: "guest"; url: string };

const MOST = { project: 4096, prompt: 8000, from: 40 };
/** Signs that nobody sees, and those that turn the direction of the text around. */
const UNSEEN = /[\p{C}\p{Zl}\p{Zp}]/u;
const ESCAPE = /%[0-9a-f]{2}/i;

export function readLink(raw: string): AppLink | null {
  const text = raw.trim();
  if (/%(?![0-9a-f]{2})/i.test(text)) return null;
  // The page reads such a link in another way in every browser, so it is taken apart by hand.
  const parts = /^hypergravity:\/\/([^/?#@:\s]+)(\/[^?#]*)?(?:\?([^#]*))?(?:#(.*))?$/i.exec(text);
  if (!parts) return null;
  const [, host, path = "", query, fragment] = parts;
  const isAlone = path === "" || path === "/";
  const asked = queryOf(query);
  if (!asked) return null;
  switch (host.toLowerCase()) {
    case "pair": {
      const values = [...asked.values()].map(decoded);
      return isAlone && fragment === undefined && values.length && values.every((one) => one !== null && !UNSEEN.test(one)) ? { to: "pair" } : null;
    }
    case "project": {
      const found = decoded(asked.get("path"));
      if (!isAlone || fragment !== undefined || found === null || !isWholePath(found) || !isReadable(asked)) return null;
      return { to: "project", path: found };
    }
    case "session":
      return fragment === undefined ? sessionLink(path, isAlone, query, asked) : null;
    case "new": {
      if (!isAlone || fragment !== undefined || !isReadable(asked)) return null;
      // What a link says about rights, agents and models doesn't count.
      return {
        to: "new",
        project: oneLine(decoded(asked.get("project")), MOST.project),
        prompt: cut((decoded(asked.get("prompt")) ?? "").replace(/\r\n?/g, "\n").replace(/[^\n\t]/gu, (sign) => (UNSEEN.test(sign) ? "" : sign)), MOST.prompt),
        from: oneLine(decoded(asked.get("from")), MOST.from),
      };
    }
    case "decisions":
      return isAlone && query === undefined && fragment === undefined ? { to: "decisions" } : null;
    case "guest":
      return isAlone && query === undefined && isGuest(fragment) ? { to: "guest", url: `https://oovra-relay.pages.dev/guest#${fragment}` } : null;
    default:
      return null;
  }
}

function sessionLink(path: string, isAlone: boolean, query: string | undefined, asked: Map<string, string>): AppLink | null {
  if (isAlone) return query === undefined ? { to: "sessions" } : null;
  const id = decoded(path.slice(1));
  if (path.slice(1).includes("/") || !isName(id)) return null;
  if (query === undefined) return { to: "session", id };
  if (!query || [...asked.keys()].some((key) => !["message", "file", "line"].includes(key))) return null;
  if (asked.has("message")) {
    const message = decoded(asked.get("message"));
    return asked.size === 1 && isName(message) ? { to: "session", id, message } : null;
  }
  const file = decoded(asked.get("file"));
  if (file === null || ESCAPE.test(file) || !isPathInside(file)) return null;
  if (!asked.has("line")) return { to: "session", id, file };
  const line = decoded(asked.get("line")) ?? "";
  return /^\d{1,9}$/.test(line) && Number(line) > 0 ? { to: "session", id, file, line: Number(line) } : null;
}

/** Null when a part of it is empty, or a name stands there twice. */
function queryOf(query: string | undefined): Map<string, string> | null {
  const found = new Map<string, string>();
  for (const pair of query ? query.split("&") : []) {
    const [, rawKey, value = ""] = /^([^=]*)(?:=([\s\S]*))?$/.exec(pair)!;
    const key = decoded(rawKey)?.toLowerCase();
    if (!key || UNSEEN.test(key) || found.has(key)) return null;
    found.set(key, value);
  }
  return found;
}

function decoded(raw: string | undefined): string | null {
  if (raw === undefined) return null;
  try {
    return decodeURIComponent(raw);
  } catch {
    return null;
  }
}

const isReadable = (asked: Map<string, string>) => [...asked.values()].every((value) => decoded(value) !== null);
const isGoodPart = (part: string) => part !== "" && part !== "." && part !== ".." && part.toLowerCase() !== ".git";
const isName = (value: string | null): value is string =>
  value !== null && isGoodPart(value) && !ESCAPE.test(value) && !/[/\\\s]/.test(value) && !UNSEEN.test(value);

/** A folder on this PC, or on a computer with Linux: from its drive or its root on. */
function isWholePath(path: string): boolean {
  if (UNSEEN.test(path)) return false;
  const rest = /^[a-z]:[\\/]/i.test(path) ? path.slice(3) : path.startsWith("/") && !path.includes("\\") ? path.slice(1) : null;
  return rest !== null && !rest.includes(":") && rest.split(/[\\/]/).filter(Boolean).every(isGoodPart);
}

function isPathInside(path: string): boolean {
  return !UNSEEN.test(path) && path.trim() !== "" && !/[\\:]/.test(path) && path.split("/").every(isGoodPart);
}

const cut = (text: string, most: number) => [...text].slice(0, most).join("");

function oneLine(text: string | null, most: number): string | null {
  return cut((text ?? "").replace(/[\p{C}\p{Zl}\p{Zp}]/gu, "").trim(), most).trim() || null;
}

/** A room, who invites, the key of that computer, the guest and a key of 32 bytes for the line. */
function isGuest(fragment: string | undefined): fragment is string {
  const parts = fragment?.split(".") ?? [];
  const isKey = (text: string) => /^[\w-]{42}[AEIMQUYcgkosw048]$/.test(text);
  return parts.length === 5 && /^[\w-]{16,64}$/.test(parts[0]) && isKey(parts[1]) && isKey(parts[2]) && /^[\w-]{1,64}$/.test(parts[3]) && isKey(parts[4]);
}

/** The one place that a link means, by its whole path or by the name of its folder. */
export function placeOf(project: string, paths: string[]): string | null {
  const plain = (path: string) => path.replace(/\\/g, "/").replace(/(?<=.)\/+$/, "");
  const found = new Set(paths.filter((path) => plain(path) === plain(project) || plain(path).split("/").pop() === project));
  return found.size === 1 ? [...found][0] : null;
}
