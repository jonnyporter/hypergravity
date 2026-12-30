import { useEffect } from "react";
import { ApiError, api, openExternalUrl } from "../../../api/client";
import { revealPath } from "../../../api/native";
import { app, refresh, retryConnection, useApp, wordsOf } from "../../../state/app";
import { Store } from "../../../state/store";
import { confirmed, type SureCall } from "../../SureModal";
import { signInAddress } from "./forms";
import {
  isWaiting, readServer, readSignIn, readSkill, readSnapshot, readWeb, summaryLine,
  type Scope, type Server, type Skill, type Snapshot, type Trust, type Web,
} from "./model";

/** Web access, MCP servers and skills of this PC, as `MacToolsStore` keeps them. */
export type Item = `server:${string}` | `skill:${string}`;
type Marks = Readonly<Record<string, true>>;
type Words = Readonly<Record<string, string>>;

interface ToolsState {
  snapshot: Snapshot | null;
  hasLoaded: boolean;
  /** False for a helper from before there were tools. */
  isSupported: boolean;
  isReachable: boolean;
  problem: string | null;
  /** Servers and skills with everything about them, once their page was open. */
  servers: Readonly<Record<string, Server>>;
  skills: Readonly<Record<string, Skill>>;
  serverProblems: Words;
  skillProblems: Words;
  missing: Marks;
  /** Servers and skills with a change under way. */
  saving: Marks;
  isCreating: boolean;
  isSavingWeb: boolean;
  isAddingFolder: boolean;
  removingFolders: Marks;
}

const EMPTY: ToolsState = {
  snapshot: null, hasLoaded: false, isSupported: true, isReachable: true, problem: null,
  servers: {}, skills: {}, serverProblems: {}, skillProblems: {}, missing: {}, saving: {},
  isCreating: false, isSavingWeb: false, isAddingFolder: false, removingFolders: {},
};

export const tools = new Store<ToolsState>(EMPTY);
export const useTools = tools.use;

/** What the list shows. It stays while a page below it is open. */
export const list = new Store({ query: "", showsAllServers: false, showsAllSkills: false, selected: null as Item | null });

export const UPDATE = "Update Hypergravity on your computer to manage web access, MCP servers, and skills.";
export const AWAY = "Couldn’t reach Hypergravity on this computer.";
const POLL = 2000;
const TOGGLE_LIMIT = 5000;

// Answers of an earlier connection, or from before a newer change, are left out.
let epoch = 0;
let loads = 0;
const versions = new Map<string, number>();
const bump = (key: string): number => {
  const next = (versions.get(key) ?? 0) + 1;
  versions.set(key, next);
  return next;
};

const without = <T,>(all: Readonly<Record<string, T>>, key: string): Record<string, T> => {
  const { [key]: _, ...rest } = all;
  return rest;
};

export const serverOf = (state: ToolsState, id: string): Server | undefined => state.servers[id] ?? state.snapshot?.servers.find((one) => one.id === id);
export const skillOf = (state: ToolsState, id: string): Skill | undefined => state.skills[id] ?? state.snapshot?.skills.find((one) => one.id === id);

// Errors

class Refused extends Error {}

type Kind = "refused" | "old" | "gone" | "away" | "other";

/** The shell passes the words of the helper on, but its status only for a question. */
function kindOf(error: unknown): Kind {
  if (error instanceof Refused) return "refused";
  if (error instanceof ApiError && error.isUnreachable) return "away";
  const { status, message } = error instanceof ApiError ? error : { status: undefined, message: wordsOf(error) };
  if (status === 405 || message === "Method Not Allowed" || message === "Not Found") return "old";
  if (status === 404 || /^(MCP server|Skill) not found\.$/.test(message)) return "gone";
  return "other";
}

function wentAway(): string {
  tools.set({ isReachable: false });
  void refresh();
  return AWAY;
}

/** What to say about it, without a key that was sent. `null` if the person only changed their mind. */
function said(error: unknown, secret?: string): string | null {
  const kind = kindOf(error);
  if (kind === "refused") return null;
  if (kind === "away") return wentAway();
  if (kind === "old") return UPDATE;
  const words = wordsOf(error);
  return secret ? words.replaceAll(secret, "[redacted]") : words;
}

// Questions

interface Question {
  title: string;
  confirmLabel: string;
  destructive?: boolean;
  check: SureCall;
}
const ask = (action: string, check: SureCall, destructive = false): Question => ({ title: `${action}?`, confirmLabel: action, destructive, check });
const serverPath = (id: string, rest = ""): string => `/api/tools/servers/${id}${rest}`;
const touches = (body: object, fields: string[]): boolean => Object.keys(body).some((one) => fields.includes(one));
const ACCESS = ["enabled", "scope", "projects", "allowed_domains", "blocked_domains"];

/** Asks first where the helper wants an answer. The question closes before an error is shown on the page. */
async function write<T>(question: Question | null, run: (code?: string) => Promise<T>): Promise<T> {
  if (!question) return run();
  const answer = await confirmed(question, async (code): Promise<{ value: T } | { error: unknown }> => {
    try {
      return { value: await run(code) };
    } catch (error) {
      if (error instanceof ApiError && error.sure) throw error;
      return { error };
    }
  });
  if (!answer) throw new Refused();
  if ("error" in answer) throw answer.error;
  return answer.value;
}

// Reading

let attached: boolean | null = null;

function attach(isConnected: boolean): void {
  if (isConnected && attached === false) {
    epoch += 1;
    versions.clear();
    tools.set(EMPTY);
  }
  attached = isConnected;
  tools.set({ isReachable: isConnected });
}

/** Loads whenever the helper is there again. */
function useLoading(isWatching: boolean): void {
  const isConnected = useApp((state) => state.isConnected);
  useEffect(() => {
    if (!isWatching) return;
    watchers += 1;
    poll();
    return () => {
      watchers -= 1;
      poll();
    };
  }, [isWatching]);
  useEffect(() => {
    attach(isConnected);
    if (isConnected) void load();
  }, [isConnected]);
}

export const useToolsPage = (): void => useLoading(true);

/** For the row on This PC. Older helpers have none. */
export function useToolsOverview(): { shows: boolean; line: string } {
  useLoading(false);
  const snapshot = useTools((state) => state.snapshot);
  const isSupported = useTools((state) => state.isSupported);
  return { shows: isSupported && snapshot !== null, line: snapshot ? summaryLine(snapshot) : "" };
}

let watchers = 0;
let timer = 0;

/** Looks again while something is still starting, and only while somebody is here to see it. */
function poll(): void {
  window.clearTimeout(timer);
  const { snapshot, isSupported, isReachable } = tools.get();
  if (watchers === 0 || !isSupported || !isReachable || !(snapshot?.isLooking || snapshot?.servers.some(isWaiting))) return;
  timer = window.setTimeout(() => void load(), POLL);
}

export async function load(): Promise<void> {
  if (!tools.get().isReachable) return;
  const [mine, turn] = [epoch, ++loads];
  const isOld = () => mine !== epoch || turn !== loads;
  try {
    const snapshot = readSnapshot(await api.listTools());
    if (isOld()) return;
    const before = tools.get();
    const stale = snapshot.servers.filter((one) => before.servers[one.id] && needsReading(before.servers[one.id], one));
    tools.set({
      snapshot, hasLoaded: true, isSupported: true, isReachable: true, problem: null,
      servers: merged(before.servers, snapshot.servers, keepServer),
      skills: merged(before.skills, snapshot.skills, keepSkill),
    });
    poll();
    for (const one of stale) await loadServer(one.id);
  } catch (error) {
    if (isOld()) return;
    if (["old", "gone"].includes(kindOf(error))) tools.set({ isSupported: false, snapshot: null, hasLoaded: true, problem: null });
    else if (kindOf(error) === "away") wentAway();
    else {
      tools.set({ problem: said(error) });
      poll();
    }
  }
}

export async function tryAgain(): Promise<void> {
  await retryConnection();
  attach(app.get().isConnected);
  await load();
}

function needsReading(before: Server, now: Server): boolean {
  return (
    (isWaiting(before) && !isWaiting(now)) ||
    now.toolCount !== before.toolCount ||
    now.changedCount !== before.changedCount ||
    now.hasTooManyTools !== before.hasTooManyTools
  );
}

/** A line of the list says less than the page. What only the page has stays. */
const keepServer = ({ args, envKeys, headerName, tools }: Server, now: Server): Server => ({ ...now, args, envKeys, headerName, tools });
const keepSkill = ({ body, scripts, allowedTools, fileCount, sizeBytes }: Skill, now: Skill): Skill => ({ ...now, body, scripts, allowedTools, fileCount, sizeBytes });

function merged<T extends { id: string }>(details: Readonly<Record<string, T>>, now: T[], keep: (detail: T, now: T) => T): Record<string, T> {
  const next = { ...details };
  for (const one of now) if (next[one.id]) next[one.id] = keep(next[one.id], one);
  return next;
}

async function read(id: Item, get: () => Promise<void>, problem: (words: string | null) => void): Promise<void> {
  const { isReachable, isSupported } = tools.get();
  if (!isReachable || !isSupported) return;
  const [mine, turn] = [epoch, bump(id)];
  const isOld = () => mine !== epoch || versions.get(id) !== turn;
  tools.set((now) => ({ missing: without(now.missing, id) }));
  problem(null);
  try {
    await get();
  } catch (error) {
    if (error instanceof Late || isOld()) return;
    const kind = kindOf(error);
    if (kind === "old" && !tools.get().snapshot) tools.set({ isSupported: false, hasLoaded: true });
    else if (kind === "old" || kind === "gone") tools.set((now) => ({ missing: { ...now.missing, [id]: true } }));
    else problem(said(error));
  }
}

class Late extends Error {}
/** Passes an answer on unless something newer happened meanwhile. */
async function inTime<T>(id: Item, answer: Promise<T>): Promise<T> {
  const [mine, turn] = [epoch, versions.get(id)];
  const value = await answer;
  if (mine !== epoch || versions.get(id) !== turn) throw new Late();
  return value;
}

const serverSays = (id: string, words: string | null): void =>
  tools.set((now) => ({ serverProblems: words ? { ...now.serverProblems, [id]: words } : without(now.serverProblems, id) }));
const skillSays = (id: string, words: string | null): void =>
  tools.set((now) => ({ skillProblems: words ? { ...now.skillProblems, [id]: words } : without(now.skillProblems, id) }));
export const dismissServerProblem = (id: string): void => serverSays(id, null);
export const dismissSkillProblem = (id: string): void => skillSays(id, null);

export function loadServer(id: string): Promise<void> {
  return read(`server:${id}`, async () => void putServer(await inTime(`server:${id}`, api.getToolServer(id))), (words) => serverSays(id, words));
}

export function loadSkill(id: string): Promise<void> {
  return read(`skill:${id}`, async () => putSkill(await inTime(`skill:${id}`, api.getSkill(id))), (words) => skillSays(id, words));
}

// Web

function patchWeb(patch: Partial<Web>): void {
  tools.set(({ snapshot }) => (snapshot ? { snapshot: { ...snapshot, web: { ...snapshot.web, ...patch } } } : {}));
}

function limited<T>(answer: Promise<T>): Promise<T> {
  return Promise.race([
    answer,
    new Promise<T>((_, fail) => window.setTimeout(() => fail(new Error("Request timed out. Try again.")), TOGGLE_LIMIT)),
  ]);
}

const askWeb = (patch: object): Question | null =>
  touches(patch, ACCESS) ? ask("Change access", { method: "PATCH", path: "/api/tools/web", body: { ...patch } }) : null;

export async function toggleWeb(enabled: boolean): Promise<void> {
  const { snapshot, isReachable, isSupported, isSavingWeb } = tools.get();
  if (!snapshot || !isReachable || !isSupported || isSavingWeb) return;
  const mine = epoch;
  tools.set({ isSavingWeb: true, problem: null });
  patchWeb({ enabled });
  try {
    const answer = await write(askWeb({ enabled }), (code) => limited(api.updateWebTool({ enabled }, code)));
    if (mine === epoch) patchWeb(readWeb(answer));
  } catch (error) {
    if (mine !== epoch) return;
    patchWeb({ enabled: snapshot.web.enabled });
    tools.set({ problem: said(error) });
  } finally {
    if (mine === epoch) tools.set({ isSavingWeb: false });
  }
}

/** Whether it was done, and otherwise what to say. A question that was answered with no says nothing. */
export type Outcome = { isDone: boolean; problem: string | null };
const DONE: Outcome = { isDone: true, problem: null };
const failed = (problem: string | null): Outcome => ({ isDone: false, problem });

function canWrite(): boolean {
  const { isReachable, isSupported } = tools.get();
  return isReachable && isSupported;
}

export async function saveWeb(patch: Parameters<typeof api.updateWebTool>[0]): Promise<Outcome> {
  if (!canWrite()) return failed(UPDATE);
  if (tools.get().isSavingWeb) return failed("Web settings are still saving. Try again in a moment.");
  const mine = epoch;
  tools.set({ isSavingWeb: true });
  try {
    const answer = await write(askWeb(patch), (code) => api.updateWebTool(patch, code));
    if (mine === epoch) {
      patchWeb(readWeb(answer));
      tools.set({ problem: null });
    }
    return DONE;
  } catch (error) {
    return failed(said(error));
  } finally {
    if (mine === epoch) tools.set({ isSavingWeb: false });
  }
}

/** Without a key the saved one is deleted. */
export async function saveWebKey(key: string | null): Promise<Outcome> {
  if (!canWrite()) return failed(UPDATE);
  const mine = epoch;
  const body = key ? { key } : { clear: true };
  const question = key ? null : ask("Change keys", { method: "POST", path: "/api/tools/web/secret", body }, true);
  try {
    const answer = await write(question, (code) => api.setWebToolSecret(body, code));
    if (mine === epoch) patchWeb({ hasSecret: answer.has_secret === true });
    return DONE;
  } catch (error) {
    return failed(said(error, key ?? undefined));
  }
}

// MCP servers

function patchServer(id: string, change: (server: Server) => Server): void {
  tools.set(({ servers, snapshot }) => ({
    servers: servers[id] ? { ...servers, [id]: change(servers[id]) } : servers,
    snapshot: snapshot && { ...snapshot, servers: snapshot.servers.map((one) => (one.id === id ? change(one) : one)) },
  }));
}

function putServer(raw: unknown): Server {
  const server = readServer(raw);
  tools.set(({ servers, snapshot }) => ({
    servers: { ...servers, [server.id]: server },
    snapshot: snapshot && {
      ...snapshot,
      servers: snapshot.servers.some((one) => one.id === server.id)
        ? snapshot.servers.map((one) => (one.id === server.id ? server : one))
        : [...snapshot.servers, server],
    },
  }));
  return server;
}

export async function createServer(payload: Record<string, unknown>): Promise<Outcome & { id?: string }> {
  if (!canWrite()) return failed(UPDATE);
  if (tools.get().isCreating) return failed(null);
  const mine = epoch;
  tools.set({ isCreating: true });
  try {
    const question = ask("Add tool server", { method: "POST", path: "/api/tools/servers", body: payload });
    const answer = await write(question, (code) => api.createToolServer(payload, code));
    if (mine !== epoch) return failed(null);
    const { id } = putServer(answer);
    tools.set({ problem: null });
    return { ...DONE, id };
  } catch (error) {
    return failed(said(error));
  } finally {
    if (mine === epoch) tools.set({ isCreating: false });
    poll();
  }
}

/** One change of a server or a skill at a time. `undo` puts back what was shown before the answer. */
async function change(id: Item, says: (words: string | null) => void, run: () => Promise<void>, undo?: () => void): Promise<Outcome> {
  if (!canWrite()) return failed(UPDATE);
  if (tools.get().saving[id]) return failed(null);
  const mine = epoch;
  bump(id);
  tools.set((now) => ({ saving: { ...now.saving, [id]: true } }));
  try {
    await run();
    if (mine === epoch) says(null);
    return DONE;
  } catch (error) {
    if (mine !== epoch) return failed(null);
    undo?.();
    const problem = said(error);
    if (problem) says(problem);
    return failed(problem);
  } finally {
    if (mine === epoch) tools.set((now) => ({ saving: without(now.saving, id) }));
    poll();
  }
}

const changeServer = (id: string, run: () => Promise<void>, undo?: () => void): Promise<Outcome> =>
  change(`server:${id}`, (words) => serverSays(id, words), run, undo);

export function updateServer(id: string, patch: Record<string, unknown>): Promise<Outcome> {
  const { servers, snapshot } = tools.get();
  const summary = snapshot?.servers.find((one) => one.id === id);
  const policies = (patch.tool_policies ?? {}) as Record<string, { mode: Trust }>;
  const asks = Object.keys(patch).some((one) => one !== "name" && one !== "timeout_seconds");
  const question = asks ? ask("Change MCP server", { method: "PATCH", path: serverPath(id), body: patch }) : null;
  return changeServer(
    id,
    async () => {
      patchServer(id, (one) => ({
        ...one,
        name: (patch.name as string) ?? one.name,
        enabled: (patch.enabled as boolean) ?? one.enabled,
        scope: (patch.scope as Scope) ?? one.scope,
        projects: (patch.projects as string[]) ?? one.projects,
        timeoutSeconds: (patch.timeout_seconds as number) ?? one.timeoutSeconds,
        tools: one.tools.map((tool) => ({ ...tool, mode: policies[tool.name]?.mode ?? tool.mode })),
      }));
      putServer(await write(question, (code) => api.updateToolServer(id, patch, code)));
    },
    () =>
      tools.set((now) => ({
        servers: servers[id] ? { ...now.servers, [id]: servers[id] } : without(now.servers, id),
        snapshot: now.snapshot && { ...now.snapshot, servers: now.snapshot.servers.map((one) => (one.id === id && summary ? summary : one)) },
      }))
  );
}

export function stopServer(id: string): Promise<Outcome> {
  const question = ask("Stop MCP server", { method: "POST", path: serverPath(id, "/stop") });
  return changeServer(id, async () => void putServer(await write(question, (code) => api.stopToolServer(id, code))));
}

export function retryServer(id: string): Promise<Outcome> {
  return changeServer(id, async () => void putServer(await api.retryToolServer(id)));
}

export function removeServer(id: string): Promise<Outcome> {
  const question = ask("Remove MCP server", { method: "DELETE", path: serverPath(id) }, true);
  return changeServer(id, async () => {
    const { deleted } = await write(question, (code) => api.deleteToolServer(id, code));
    if (!deleted) throw new Error("Couldn’t remove this MCP server.");
    tools.set(({ servers, snapshot }) => ({
      servers: without(servers, id),
      snapshot: snapshot && { ...snapshot, servers: snapshot.servers.filter((one) => one.id !== id) },
    }));
    if (list.get().selected === `server:${id}`) list.set({ selected: null });
  });
}

export async function saveServerKey(id: string, isVariable: boolean, name: string, value: string): Promise<Outcome> {
  if (!canWrite()) return failed(UPDATE);
  const mine = epoch;
  bump(`server:${id}`);
  try {
    const answer = await api.setToolServerSecret(id, isVariable ? { env: { [name]: value } } : { header: name, value });
    if (mine !== epoch) return failed(null);
    patchServer(id, (one) => ({
      ...one,
      hasSecret: answer.has_secret === true,
      envKeys: isVariable ? [...new Set([...one.envKeys, name])] : one.envKeys,
    }));
    await loadServer(id);
    return DONE;
  } catch (error) {
    return failed(said(error, value));
  }
}

export function signIn(id: string): Promise<Outcome> {
  return changeServer(id, async () => {
    const state = readSignIn(await api.startToolServerSignIn(id));
    if (!state) return;
    patchServer(id, (one) => ({ ...one, signIn: state, state: state.state === "failed" ? "sign_in_needed" : "signing_in" }));
    // The helper only knows how to open a page on a Mac.
    const page = signInAddress(state.link);
    if (page) await openExternalUrl(page);
  });
}

export function cancelSignIn(id: string): Promise<Outcome> {
  const question = ask("Disconnect account", { method: "DELETE", path: serverPath(id, "/sign-in") }, true);
  return changeServer(id, async () => void putServer(await write(question, (code) => api.cancelToolServerSignIn(id, code))));
}

// Skills

function putSkill(raw: unknown): void {
  const skill = readSkill(raw);
  const isWhole = skill.body !== null || skill.scripts.length > 0 || skill.fileCount !== null || skill.sizeBytes !== null;
  tools.set(({ skills, snapshot }) => {
    const before = skills[skill.id];
    return {
      skills: isWhole ? { ...skills, [skill.id]: skill } : before ? { ...skills, [skill.id]: keepSkill(before, skill) } : skills,
      snapshot: snapshot && { ...snapshot, skills: snapshot.skills.map((one) => (one.id === skill.id ? skill : one)) },
    };
  });
}

interface SkillPatch {
  enabled?: boolean;
  is_hidden?: boolean;
  scope?: string;
  projects?: string[];
}

export function updateSkill(id: string, patch: SkillPatch): Promise<Outcome> {
  const { skills, snapshot } = tools.get();
  const summary = snapshot?.skills.find((one) => one.id === id);
  const shown = (one: Skill): Skill => ({
    ...one,
    enabled: patch.enabled ?? one.enabled,
    isHidden: patch.is_hidden ?? one.isHidden,
    scope: (patch.scope as Scope) ?? one.scope,
    projects: patch.projects ?? one.projects,
  });
  const question = touches(patch, ACCESS)
    ? ask("Change access", { method: "PATCH", path: `/api/tools/skills/${id}`, body: { ...patch } })
    : null;
  return change(
    `skill:${id}`,
    (words) => skillSays(id, words),
    async () => {
      tools.set((now) => ({
        skills: now.skills[id] ? { ...now.skills, [id]: shown(now.skills[id]) } : now.skills,
        snapshot: now.snapshot && { ...now.snapshot, skills: now.snapshot.skills.map((one) => (one.id === id ? shown(one) : one)) },
      }));
      putSkill(await write(question, (code) => api.updateSkill(id, patch, undefined, code)));
    },
    () =>
      tools.set((now) => ({
        skills: skills[id] ? { ...now.skills, [id]: skills[id] } : without(now.skills, id),
        snapshot: now.snapshot && { ...now.snapshot, skills: now.snapshot.skills.map((one) => (one.id === id && summary ? summary : one)) },
      }))
  );
}

export async function addFolder(path: string): Promise<void> {
  if (!canWrite() || tools.get().isAddingFolder || !path.trim()) return;
  const mine = epoch;
  tools.set({ isAddingFolder: true });
  try {
    await api.addSkillFolder(path.trim());
    if (mine === epoch) await load();
  } catch (error) {
    if (mine === epoch) tools.set({ problem: said(error) });
  } finally {
    if (mine === epoch) tools.set({ isAddingFolder: false });
  }
}

export async function removeFolder(path: string): Promise<void> {
  if (!canWrite() || tools.get().removingFolders[path]) return;
  const mine = epoch;
  tools.set((now) => ({ removingFolders: { ...now.removingFolders, [path]: true } }));
  try {
    const question = ask("Remove folder", { method: "DELETE", path: "/api/tools/skill-folders", body: { path } }, true);
    await write(question, (code) => api.removeSkillFolder(path, code));
    if (mine === epoch) await load();
  } catch (error) {
    const problem = said(error);
    if (mine === epoch && problem) tools.set({ problem });
  } finally {
    if (mine === epoch) tools.set((now) => ({ removingFolders: without(now.removingFolders, path) }));
  }
}

export async function revealSkill(skill: Skill): Promise<void> {
  try {
    await revealPath(skill.path);
  } catch (error) {
    skillSays(skill.id, wordsOf(error));
  }
}
