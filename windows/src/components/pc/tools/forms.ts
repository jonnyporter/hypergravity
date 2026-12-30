import type { AuthKind, Scope, Server, Skill, Transport, Web } from "./model";

/** What stands in the fields, what is wrong with it, and what goes to the helper. */

export const PROJECT_EXAMPLE = /Windows/i.test(navigator.userAgent) ? "C:\\path\\to\\project" : "/path/to/project";

const BAD_ADDRESS = "Enter an HTTPS address, or an HTTP address on localhost.";
const LOOPBACK = ["127.0.0.1", "localhost", "[::1]"];

function parse(raw: string | null | undefined): URL | null {
  const address = raw?.trim() ?? "";
  if (!/^https?:\/\/[^\s/]/i.test(address) || /\s/.test(address)) return null;
  try {
    return new URL(address);
  } catch {
    return null;
  }
}

function isPrivateIPv4(a: number, b: number): boolean {
  return a === 0 || a === 10 || a === 127 || a >= 224 || (a === 169 && b === 254) || (a === 172 && b >> 4 === 1) || (a === 192 && b === 168);
}

/** `URL` has already written every form of an IP address in its shortest one. */
function isPrivateHost(host: string): boolean {
  if (/(^|\.)local(host)?$/.test(host)) return true;
  const four = host.match(/^(\d+)\.(\d+)\.\d+\.\d+$/);
  if (four) return isPrivateIPv4(Number(four[1]), Number(four[2]));
  if (!host.startsWith("[")) return false;
  const [head, tail] = host.slice(1, -1).split("::");
  const groups = (part: string | undefined) => (part ? part.split(":").map((one) => parseInt(one, 16)) : []);
  const [before, after] = [groups(head), groups(tail)];
  const all = [...before, ...Array<number>(8 - before.length - after.length).fill(0), ...after];
  if (all.slice(0, 7).every((one) => one === 0) && all[7] <= 1) return true;
  if (all.slice(0, 5).every((one) => one === 0) && all[5] === 0xffff) return isPrivateIPv4(all[6] >> 8, all[6] & 0xff);
  return (all[0] & 0xfe00) === 0xfc00 || (all[0] & 0xffc0) === 0xfe80 || all[0] >> 8 === 0xff;
}

/** A server elsewhere needs HTTPS. Only one on this PC may do without. */
function isAllowedAddress(raw: string): boolean {
  const url = parse(raw);
  if (!url) return false;
  const host = url.hostname.replace(/\.+$/, "");
  return url.protocol === "https:" ? !isPrivateHost(host) : LOOPBACK.includes(host);
}

/** A page to sign in on, as an address that may be opened. */
export function signInAddress(raw: string | null | undefined): string | null {
  const url = parse(raw);
  return url && (url.protocol === "https:" || LOOPBACK.includes(url.hostname)) ? url.href : null;
}

/** The helper drops a saved key when it would go to another place. */
export function leavesOrigin(before: string | null, after: string | null): boolean {
  const [from, to] = [before?.trim() ?? "", after?.trim() ?? ""];
  if (!from) return false;
  if (!to) return true;
  const [old, next] = [parse(from), parse(to)];
  return old && next ? old.origin !== next.origin : from !== to;
}

function splitList(raw: string, sameAs: (one: string) => string = (one) => one): string[] {
  const seen = new Set<string>();
  return raw.split(/[\n\r,]/).map((one) => one.trim()).filter((one) => {
    const key = sameAs(one);
    return one !== "" && !seen.has(key) && Boolean(seen.add(key));
  });
}

const sameList = (a: string[], b: string[]): boolean => a.length === b.length && a.every((one, index) => one === b[index]);

// Web

interface WebForm {
  provider: "duckduckgo" | "custom";
  customUrl: string;
  allowed: string;
  blocked: string;
}

export function webForm(web: Web): WebForm {
  return {
    provider: web.provider === "custom" ? "custom" : "duckduckgo",
    customUrl: web.customUrl ?? "",
    allowed: web.allowedDomains.join("\n"),
    blocked: web.blockedDomains.join("\n"),
  };
}

export const customAddress = (form: WebForm): string | null => (form.provider === "custom" && form.customUrl.trim()) || null;

export function webProblem(form: WebForm): string | null {
  return form.provider === "custom" && !isAllowedAddress(form.customUrl) ? BAD_ADDRESS : null;
}

export function webChanges(form: WebForm, before: Web) {
  const address = customAddress(form);
  return {
    provider: form.provider,
    ...(address || before.customUrl ? { custom_url: address } : {}),
    allowed_domains: splitList(form.allowed, (one) => one.toLowerCase()),
    blocked_domains: splitList(form.blocked, (one) => one.toLowerCase()),
  };
}

// Arguments of a command

/** Splits as Windows does: a backslash only counts before a quote. */
function splitArgs(raw: string): string[] {
  const all: string[] = [];
  let current: string | null = null;
  let quote: string | null = null;
  for (let at = 0; at < raw.length; at++) {
    const slashes = raw.slice(at).match(/^\\+(?=")/)?.[0].length ?? 0;
    if (slashes && quote !== "'") {
      current = (current ?? "") + "\\".repeat(slashes >> 1);
      at += slashes;
      if (slashes % 2) {
        current += '"';
        continue;
      }
    }
    const letter = raw[at];
    if (quote ? letter === quote : letter === '"' || letter === "'") {
      quote = quote ? null : letter;
      current ??= "";
    } else if (!quote && /\s/.test(letter)) {
      if (current !== null) all.push(current);
      current = null;
    } else {
      current = (current ?? "") + letter;
    }
  }
  if (current !== null) all.push(current);
  return all;
}

function joinArgs(args: string[]): string {
  return args
    .map((one) => (one && !/[\s"']/.test(one) ? one : `"${one.replace(/(\\*)"/g, '$1$1\\"').replace(/\\+$/, "$&$&")}"`))
    .join(" ");
}

// MCP servers

export interface ScopeForm {
  scope: Exclude<Scope, "unknown">;
  project: string;
  /** Further folders, which stay when the first one changes. */
  others: string[];
}

export interface ServerForm extends ScopeForm {
  name: string;
  transport: Exclude<Transport, "unknown">;
  url: string;
  command: string;
  args: string;
  envKeys: string;
  authKind: Exclude<AuthKind, "unknown">;
  headerName: string;
  timeout: string;
}

export const NEW_SERVER: ServerForm = {
  name: "", transport: "http", url: "", command: "", args: "", envKeys: "", authKind: "none", headerName: "",
  scope: "global", project: "", others: [], timeout: "30",
};

export function scopeForm({ scope, projects }: Pick<Skill, "scope" | "projects">): ScopeForm {
  return { scope: scope === "project" ? "project" : "global", project: projects[0] ?? "", others: projects.slice(1) };
}

export function serverForm(server: Server): ServerForm {
  return {
    ...scopeForm(server),
    name: server.name,
    transport: server.transport === "stdio" ? "stdio" : "http",
    url: server.url ?? "",
    command: server.command ?? "",
    args: joinArgs(server.args),
    envKeys: server.envKeys.join(", "),
    authKind: server.authKind === "unknown" ? "none" : server.authKind,
    headerName: server.headerName ?? "",
    timeout: String(server.timeoutSeconds),
  };
}

export const sameForm = <T extends ScopeForm>(a: T, b: T): boolean => JSON.stringify(a) === JSON.stringify(b);

export function foldersOf(form: ScopeForm): string[] {
  if (form.scope !== "project") return [];
  return [...new Set([form.project, ...form.others].map((one) => one.trim()).filter(Boolean))];
}

function secondsOf(form: ServerForm): number | null {
  const seconds = /^\d+$/.test(form.timeout.trim()) ? Number(form.timeout) : 0;
  return seconds >= 5 && seconds <= 3600 ? seconds : null;
}

export function serverProblem(form: ServerForm): string | null {
  if (!form.name.trim()) return "Enter a name.";
  if (form.transport === "http") {
    if (!isAllowedAddress(form.url)) return BAD_ADDRESS;
    if (form.authKind === "header" && !form.headerName.trim()) return "Enter a header name.";
  } else if (!form.command.trim()) {
    return "Enter a command.";
  }
  if (form.scope === "project" && !foldersOf(form).length) return "Choose a project folder.";
  return secondsOf(form) === null ? "Enter a timeout from 5 to 3,600 seconds." : null;
}

export function newServer(form: ServerForm): Record<string, unknown> {
  const shared = { name: form.name.trim(), transport: form.transport, scope: form.scope, projects: foldersOf(form), timeout_seconds: secondsOf(form) };
  if (form.transport === "http") {
    const header = form.authKind === "header" ? { header_name: form.headerName.trim() } : {};
    return { ...shared, url: form.url.trim(), auth_kind: form.authKind, ...header };
  }
  const envKeys = splitList(form.envKeys);
  return { ...shared, command: form.command.trim(), args: splitArgs(form.args), env_keys: envKeys, auth_kind: envKeys.length ? "env" : "none" };
}

/** Only what is different, so that nothing else is set anew. `null` when nothing is. */
export function scopeChanges(form: ScopeForm, before: Pick<Skill, "scope" | "projects">): { scope?: string; projects?: string[] } | null {
  const projects = foldersOf(form);
  const changes = {
    ...(form.scope !== scopeForm(before).scope ? { scope: form.scope } : {}),
    ...(!sameList(projects, before.projects) ? { projects } : {}),
  };
  return Object.keys(changes).length ? changes : null;
}

export function serverChanges(form: ServerForm, before: Server): Record<string, unknown> | null {
  const old = serverForm(before);
  const next = newServer(form);
  const changes: Record<string, unknown> = { ...scopeChanges(form, before) };
  if (next.name !== before.name) changes.name = next.name;
  if (next.timeout_seconds !== before.timeoutSeconds) changes.timeout_seconds = next.timeout_seconds;
  if (form.transport === "http") {
    if (next.url !== (before.url ?? "")) changes.url = next.url;
    if ((next.header_name ?? null) !== before.headerName) changes.header_name = next.header_name ?? null;
    if (form.authKind !== old.authKind) changes.auth_kind = form.authKind;
  } else {
    if (next.command !== (before.command ?? "")) changes.command = next.command;
    if (!sameList(next.args as string[], before.args)) changes.args = next.args;
    if (!sameList(next.env_keys as string[], before.envKeys)) {
      changes.env_keys = next.env_keys;
      if (next.auth_kind !== old.authKind) changes.auth_kind = next.auth_kind;
    }
  }
  return Object.keys(changes).length ? changes : null;
}

/** A variable that came with a saved value belongs to both, so that saving something else keeps it. */
export function withEnvKeys(form: ServerForm, synced: ServerForm, keys: string[]): [form: ServerForm, synced: ServerForm] {
  const known = splitList(synced.envKeys);
  const added = keys.filter((one) => one && !known.includes(one));
  if (!added.length) return [form, synced];
  const add = (one: ServerForm): ServerForm => ({ ...one, envKeys: [...new Set([...splitList(one.envKeys), ...added])].join(", ") });
  return [add(form), add(synced)];
}
