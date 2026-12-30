import type { StatusMarkKind } from "../../Icons";
import { count, nameOf, number } from "../../../model/words";

/** What the helper says about web access, MCP servers and skills, as `ToolsWork.swift` reads it. */
export type Scope = "global" | "project" | "unknown";
export type Trust = "ask" | "allow" | "blocked";
export type Provider = "duckduckgo" | "custom" | "unknown";
export type Transport = "http" | "stdio" | "unknown";
export type AuthKind = "none" | "oauth" | "header" | "env" | "unknown";
export type ServerState =
  | "ready" | "connecting" | "signing_in" | "sign_in_needed" | "off" | "stopped" | "failed" | "too_many_tools" | "unknown";
export type SkillSource = "project" | "claude" | "codex" | "antigravity" | "hypergravity" | "agents" | "added" | "unknown";
type Cue = "commands" | "network" | "outside_files";

export interface Web {
  enabled: boolean;
  provider: Provider;
  customUrl: string | null;
  hasSecret: boolean;
  allowedDomains: string[];
  blockedDomains: string[];
}

export interface SignIn {
  state: string;
  link: string | null;
  line: string | null;
}

export interface Tool {
  name: string;
  description: string;
  mode: Trust;
  schemaChanged: boolean;
  claimsReadOnly: boolean;
}

export interface Server {
  id: string;
  name: string;
  transport: Transport;
  enabled: boolean;
  state: ServerState;
  line: string;
  lastError: string | null;
  url: string | null;
  command: string | null;
  args: string[];
  envKeys: string[];
  headerName: string | null;
  authKind: AuthKind;
  hasSecret: boolean;
  /** The computers on which a person can sign in. The helper calls this one `mac` too. */
  signInOn: string[];
  signIn: SignIn | null;
  scope: Scope;
  projects: string[];
  timeoutSeconds: number;
  tools: Tool[];
  toolCount: number;
  hasTooManyTools: boolean;
  changedCount: number;
  process: { pid: number | null; rss: number | null; startedAt: string | null } | null;
  /** How many of the four kinds of agents can use it. */
  agentCount: number | null;
}

export interface Skill {
  id: string;
  name: string;
  description: string;
  source: SkillSource;
  path: string;
  enabled: boolean;
  isHidden: boolean;
  isShadowed: boolean;
  scope: Scope;
  projects: string[];
  scriptCount: number;
  cues: Cue[];
  hasUnseen: boolean;
  allowedTools: string[];
  scripts: string[];
  body: string | null;
  fileCount: number | null;
  sizeBytes: number | null;
}

export interface SkillFolder {
  path: string;
  name: string;
  isAdded: boolean;
}

export interface Snapshot {
  isLooking: boolean;
  web: Web;
  servers: Server[];
  skills: Skill[];
  folders: SkillFolder[];
}

// Reading. A field that is missing or new never takes the whole answer with it.

type Raw = Record<string, unknown>;
const record = (raw: unknown): Raw => (raw !== null && typeof raw === "object" && !Array.isArray(raw) ? (raw as Raw) : {});
const text = (raw: unknown): string | null => (typeof raw === "string" ? raw : null);
const flag = (raw: unknown, otherwise = false): boolean => (typeof raw === "boolean" ? raw : otherwise);
const amount = (raw: unknown): number | null => (typeof raw === "number" && Number.isFinite(raw) ? raw : null);
const records = (raw: unknown): Raw[] => (Array.isArray(raw) ? raw.map(record) : []);
const texts = (raw: unknown): string[] => (Array.isArray(raw) ? raw.filter((one): one is string => typeof one === "string" && one !== "") : []);
function oneOf<T extends string>(raw: unknown, all: readonly T[], otherwise: T): T {
  return all.find((one) => one === raw) ?? otherwise;
}

const STATES = ["ready", "connecting", "signing_in", "sign_in_needed", "off", "stopped", "failed", "too_many_tools"] as const;
const SOURCES = ["project", "claude", "codex", "antigravity", "hypergravity", "agents", "added"] as const;
const CUES = ["commands", "network", "outside_files"] as const;

export function readWeb(raw: unknown): Web {
  const from = record(raw);
  const domains = (list: unknown) => texts(list).map((one) => one.trim()).filter(Boolean);
  return {
    enabled: flag(from.enabled),
    provider: from.provider == null ? "duckduckgo" : oneOf<Provider>(from.provider, ["duckduckgo", "custom"], "unknown"),
    customUrl: text(from.custom_url),
    hasSecret: flag(from.has_secret),
    allowedDomains: domains(from.allowed_domains),
    blockedDomains: domains(from.blocked_domains),
  };
}

export function readSignIn(raw: unknown): SignIn | null {
  const from = record(raw);
  return typeof from.state === "string" ? { state: from.state, link: text(from.link), line: text(from.line)?.trim() || null } : null;
}

export function readServer(raw: unknown): Server {
  const from = record(raw);
  const id = text(from.id) ?? "";
  const enabled = flag(from.enabled, true);
  const tools = records(from.tools).filter((one) => text(one.name)).map((one): Tool => ({
    name: one.name as string,
    description: text(one.description) ?? "",
    mode: oneOf<Trust>(one.mode, ["ask", "allow", "blocked"], "ask"),
    schemaChanged: flag(one.schema_changed),
    claimsReadOnly: flag(record(one.annotations).read_only_hint),
  }));
  const running = record(from.process);
  const support = record(from.agent_support);
  return {
    id,
    name: text(from.name)?.trim() || id,
    transport: oneOf<Transport>(from.transport, ["http", "stdio"], "unknown"),
    enabled,
    state: from.state == null && !enabled ? "off" : oneOf<ServerState>(from.state, STATES, "unknown"),
    line: text(from.line)?.trim() ?? "",
    lastError: text(from.last_error)?.trim() || null,
    url: text(from.url),
    command: text(from.command),
    args: Array.isArray(from.args) ? from.args.filter((one): one is string => typeof one === "string") : [],
    envKeys: texts(from.env_keys),
    headerName: text(from.header_name),
    authKind: from.auth_kind == null ? "none" : oneOf<AuthKind>(from.auth_kind, ["none", "oauth", "header", "env"], "unknown"),
    hasSecret: flag(from.has_secret),
    signInOn: texts(from.sign_in_on),
    signIn: readSignIn(from.sign_in),
    scope: from.scope == null ? "global" : oneOf<Scope>(from.scope, ["global", "project"], "unknown"),
    projects: texts(from.projects),
    timeoutSeconds: Math.max(0, amount(from.timeout_seconds) ?? 0) || 30,
    tools,
    toolCount: amount(from.tool_count) ?? tools.length,
    hasTooManyTools: flag(from.too_many_tools),
    changedCount: amount(from.schema_changed_count) ?? tools.filter((one) => one.schemaChanged).length,
    process: from.process == null ? null : { pid: amount(running.pid), rss: amount(running.rss), startedAt: text(running.started_at) },
    agentCount: from.agent_support == null ? null : ["local", "claude", "codex", "antigravity"].filter((one) => support[one] === true).length,
  };
}

export function readSkill(raw: unknown): Skill {
  const from = record(raw);
  const id = text(from.id) ?? "";
  const source = oneOf<SkillSource>(from.source, SOURCES, "unknown");
  const scripts = texts(from.scripts);
  return {
    id,
    name: text(from.name)?.trim() || id,
    description: text(from.description) ?? "",
    source,
    path: text(from.path) ?? "",
    enabled: flag(from.enabled, true),
    isHidden: flag(from.is_hidden),
    isShadowed: Boolean(text(from.shadowed_by)?.trim()),
    scope: from.scope == null ? (source === "project" ? "project" : "global") : oneOf<Scope>(from.scope, ["global", "project"], "unknown"),
    projects: texts(from.projects),
    scriptCount: amount(from.script_count) ?? scripts.length,
    cues: CUES.filter((one) => texts(from.cues).includes(one)),
    hasUnseen: flag(from.has_unseen),
    allowedTools: texts(from.allowed_tools),
    scripts,
    body: text(from.body),
    fileCount: amount(from.file_count),
    sizeBytes: amount(from.size_bytes),
  };
}

export function readSnapshot(raw: unknown): Snapshot {
  const from = record(raw);
  return {
    isLooking: flag(from.is_looking),
    web: readWeb(from.web),
    servers: records(from.servers).map(readServer).filter((one) => one.id),
    skills: records(from.skills).map(readSkill).filter((one) => one.id),
    folders: records(from.skill_folders).filter((one) => text(one.path)).map((one) => ({
      path: one.path as string,
      name: text(one.name)?.trim() || shortPath(one.path as string),
      isAdded: one.kind == null || one.kind === "added",
    })),
  };
}

// Words

/** `~` for the home folder. */
export function shortPath(path: string): string {
  const home = path.match(/^(?:[a-z]:\\Users\\(?!Public(?:\\|$))[^\\]+|\/home\/[^/]+|\/Users\/(?!Shared(?:\/|$))[^/]+)(?=[\\/]|$)/i);
  return home ? `~${path.slice(home[0].length)}` : path;
}

/** As File Explorer writes sizes: whole kilobytes, then one more digit for each step. */
export function bytes(value: number, step: 1000 | 1024): string {
  const units = ["KB", "MB", "GB", "TB"];
  if (value < step) return value === 1 ? "1 byte" : `${number(value)} bytes`;
  let size = value / step;
  let unit = 0;
  while (size >= step && unit < units.length - 1) {
    size /= step;
    unit += 1;
  }
  return `${size.toLocaleString("en-US", { maximumFractionDigits: Math.min(unit, 2) })} ${units[unit]}`;
}

const STATE_WORDS: Record<ServerState, string> = {
  ready: "Ready",
  connecting: "Connecting",
  signing_in: "Waiting for sign-in",
  sign_in_needed: "Sign-in needed",
  off: "Off",
  stopped: "Stopped",
  failed: "Failed",
  too_many_tools: "Too many tools",
  unknown: "Unknown",
};

const SOURCE_WORDS: Record<SkillSource, string> = {
  project: "Project",
  claude: "Claude Code",
  codex: "Codex",
  antigravity: "Antigravity",
  hypergravity: "Hypergravity",
  agents: "Agents",
  added: "Added folder",
  unknown: "Other",
};

export const CUE_WORDS: Record<Cue, string> = {
  commands: "Mentions commands",
  network: "Mentions network access",
  outside_files: "Mentions outside files",
};

export const sourceWords = (skill: Skill): string => SOURCE_WORDS[skill.source];

export function providerWords(web: Web): string {
  return web.provider === "duckduckgo" ? "DuckDuckGo" : web.provider === "custom" ? "Custom" : "Other";
}

export function domainsLine(web: Web): string {
  const [first, ...others] = web.allowedDomains;
  if (!first) return "None yet";
  return others.length ? `${first} and ${number(others.length)} more` : first;
}

export function serverLine(server: Server): string {
  if (server.line) return server.line;
  const parts = [STATE_WORDS[server.state]];
  if ((server.state === "off" || server.state === "stopped") && server.transport === "stdio") parts.push("local command");
  else if (server.toolCount > 0 || server.state === "ready") parts.push(count(server.toolCount, "tool"));
  if (server.scope === "global") parts.push("global");
  else if (server.projects[0]) parts.push(nameOf(server.projects[0]));
  return parts.join(", ");
}

export function markOf(server: Server): StatusMarkKind | null {
  if (server.state === "ready") return "ready";
  if (isWaiting(server)) return "working";
  return ["failed", "sign_in_needed", "too_many_tools"].includes(server.state) ? "failed" : null;
}

export const isWaiting = (server: Server): boolean => server.state === "connecting" || server.state === "signing_in";
export const offersRetry = (server: Server): boolean => server.state === "failed" || server.state === "stopped";
export const canSignIn = (server: Server): boolean => server.authKind === "oauth" && server.signInOn.includes("mac");
export const isMuted = (skill: Skill): boolean => !skill.enabled || skill.isHidden || skill.isShadowed;

export function skillLine(skill: Skill): string {
  const parts = [count(skill.scriptCount, "script")];
  if (skill.isHidden) parts.push("hidden");
  else if (skill.isShadowed) parts.push("shadowed");
  else if (!skill.enabled) parts.push("off");
  else parts.push(...skill.cues.map((one) => CUE_WORDS[one].replace("M", "m")), sourceWords(skill));
  return parts.join(", ");
}

export function summaryLine({ web, servers, skills }: Snapshot): string {
  const parts = [web.enabled ? "Web access on" : "Web access off"];
  if (servers.length) parts.push(count(servers.length, "server"));
  if (skills.length) parts.push(count(skills.length, "skill"));
  return parts.join(", ");
}

// Lists

export const MOST_ROWS = 8;

const needsReview = (server: Server): boolean => server.hasTooManyTools || server.changedCount > 0;
const byName = (a: { name: string; id: string }, b: { name: string; id: string }): number =>
  a.name.localeCompare(b.name, undefined, { sensitivity: "accent" }) || (a.id < b.id ? -1 : 1);

function rank(server: Server): number {
  if (["failed", "sign_in_needed", "too_many_tools"].includes(server.state)) return 0;
  if (isWaiting(server)) return 1;
  if (server.state === "ready") return needsReview(server) ? 0 : 2;
  return 3;
}

const plain = (words: string): string => words.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
const matches = (query: string, words: Array<string | null>): boolean => {
  const needle = plain(query.trim());
  return !needle || words.some((one) => one && plain(one).includes(needle));
};

export function findServers(servers: Server[], query: string): Server[] {
  return servers
    .filter((one) => matches(query, [one.name, one.id, one.url, one.command, ...one.projects.map(nameOf)]))
    .sort((a, b) => rank(a) - rank(b) || byName(a, b));
}

export function findSkills(skills: Skill[], query: string): Skill[] {
  const isLater = (one: Skill) => Number(one.scope !== "project");
  return skills
    .filter((one) => matches(query, [one.name, one.description, sourceWords(one), one.path]))
    .sort((a, b) => Number(isMuted(a)) - Number(isMuted(b)) || isLater(a) - isLater(b) || byName(a, b));
}

export function serversSummary(servers: Server[]): string | null {
  const amountOf = (test: (server: Server) => boolean) => servers.filter(test).length;
  const isIn = (state: ServerState) => amountOf((one) => one.state === state);
  const attention = amountOf((one) => one.state === "too_many_tools" || (one.state === "ready" && needsReview(one)));
  const signIn = isIn("sign_in_needed");
  const parts: Array<[number, string]> = [
    [amountOf((one) => one.state === "ready" && !needsReview(one)), "ready"],
    [attention, attention === 1 ? "needs attention" : "need attention"],
    [signIn, signIn === 1 ? "needs sign-in" : "need sign-in"],
    [isIn("failed"), "failed"],
    [isIn("connecting"), "connecting"],
    [isIn("signing_in"), "waiting for sign-in"],
    [isIn("unknown"), "unknown"],
  ];
  const said = parts.filter(([amount]) => amount > 0);
  if (!said.length && servers.length) said.push([servers.length, "off"]);
  return said.map(([amount, words]) => `${number(amount)} ${words}`).join(", ") || null;
}

export function skillsSummary(skills: Skill[]): string | null {
  if (!skills.length) return null;
  const hidden = skills.filter((one) => one.isHidden).length;
  const on = `${number(skills.filter((one) => !isMuted(one)).length)} on`;
  return hidden ? `${on}, ${number(hidden)} hidden` : on;
}

export function foldersLine(folders: SkillFolder[]): string | null {
  const [first, second, ...others] = folders.map((one) => one.name);
  if (!first) return null;
  if (!second) return `Checked ${first}.`;
  return others.length ? `Checked ${first}, ${second}, and ${number(others.length)} more.` : `Checked ${first} and ${second}.`;
}
