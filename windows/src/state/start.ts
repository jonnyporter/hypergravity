import { api } from "../api/client";
import { readDraft, saidIn } from "../components/composer/draft";
import type { Effort } from "../components/composer/efforts";
import { liveOf, type Live, type MessageExtra } from "../components/conversation/live";
import type { LeavingWay } from "../graphics/HoleBehind";
import type { AgentInfo, AgentMode, ComposerMode, ReasoningEffort, SandboxPolicy, SessionSummary } from "../types/hypergravity";
import { app, putSession, refreshSoon, wordsOf } from "./app";
import { draftOf, projectDraft, putClipOf, putDraftOf, putPicturesOf, putWindowsOf, type CapturedWindow, type VoiceClip } from "./drafts";
import { letGiven, takeGiven } from "./given";
import { onPreferences, preferences, setPreferences, usedFolder } from "./preferences";
import { Store } from "./store";
import { showRules, showSession, win } from "./window";

/** What goes along with the words. */
export interface Carried {
  pictures: string[];
  windows: CapturedWindow[];
  clip: VoiceClip | null;
}

/** A message that begins once somebody can work: anybody at all, or the model that is still downloading. */
export interface QueuedStart extends Carried {
  text: string;
  /** The download it waits for, and null when any agent or model will do. */
  download: string | null;
  name: string | null;
  /** The download goes no further by itself. */
  isPaused: boolean;
  /** Everything that was chosen for it. */
  choices: string;
}

/** What the next session will be. It stays while someone looks at other pages. */
export interface StartState {
  mode: ComposerMode;
  /** Changes to files need no answer. */
  approvesAll: boolean;
  sandbox: SandboxPolicy;
  /** An agent, `agent::model`, or a model on this PC. Empty until someone chooses. */
  worker: string;
  effort: Effort;
  /** How much a model on this PC keeps in mind. 0 is what it takes by itself. */
  context: number;
  isFast: boolean;
  ownCopy: boolean;
  /** The repositories of a folder in which the session works. All of them until somebody leaves one out. */
  repos: { folder: string; ids: string[] } | null;
  pictures: string[];
  windows: CapturedWindow[];
  clip: VoiceClip | null;
  isStarting: boolean;
  queued: QueuedStart | null;
  /** An agent that got ready while the words were typed waits under this name. */
  readyId: string;
  /** Where the words in the box came from, when a link has put them there. */
  prepared: string | null;
}

export const start = new Store<StartState>({
  mode: preferences().defaultMode, approvesAll: false, sandbox: "workspace", worker: "", effort: "medium", context: 0, isFast: false, ownCopy: false, repos: null,
  pictures: [], windows: [], clip: null, isStarting: false, queued: null, readyId: crypto.randomUUID(), prepared: null,
});

// Settings can change it as long as nobody has chosen another one here.
let lastDefault = start.get().mode;
onPreferences(() => {
  const { defaultMode } = preferences();
  if (start.get().mode === lastDefault) start.set({ mode: defaultMode });
  lastDefault = defaultMode;
});

/** Stands for the folder of a session without a project until it has begun. */
export const WITHOUT_PROJECT = "hypergravity://work";
export const isWithoutProject = (folder: string): boolean => folder === WITHOUT_PROJECT;

/** Where the next session works until somebody chooses: where the newest one was begun. Without any it gets a folder of its own. */
export function startPlace(): string {
  const { sessions, status } = app.get();
  const chosen = win.get().folder;
  if (chosen) return chosen;
  const newest = sessions.filter((one) => !one.helper_of).reduce<SessionSummary | null>((best, one) => (!best || one.created_at > best.created_at ? one : best), null);
  if (newest && !newest.without_project && !isWithoutProject(newest.workspace_path)) return newest.copy_of ?? newest.workspace_path;
  return status?.work_without_project ? WITHOUT_PROJECT : (preferences().lastFolder ?? status?.default_workspace ?? "");
}

/** The same as a folder that is there, for everything that needs a project. */
export function startFolder(): string {
  const place = startPlace();
  return isWithoutProject(place) ? (preferences().lastFolder ?? app.get().status?.default_workspace ?? "") : place;
}

/** Another folder. What stands in the box goes along. */
export function workIn(folder: string): void {
  const before = projectDraft(startPlace());
  const next = projectDraft(folder);
  const text = draftOf(before);
  if (text && before !== next) {
    putDraftOf(before, "");
    putDraftOf(next, text);
  }
  if (isWithoutProject(folder)) start.set({ ownCopy: false });
  win.set((state) => ({ folder, focus: state.focus + 1 }));
}

/** What was chosen among the repositories of a folder. Nothing stands for all of them. */
export const reposIn = (folder: string): string[] | undefined => {
  const { repos } = start.get();
  return repos?.folder === folder ? repos.ids : undefined;
};

export function chooseMode(mode: ComposerMode): void {
  start.set({ mode });
  setPreferences({ defaultMode: mode });
}

/** What the helper calls a mode. Confirm is `agent` there, and Bypass is Auto without a review. */
export function modeFields(mode: ComposerMode): { agent_mode: AgentMode; bypass: boolean } {
  return { agent_mode: mode === "confirm" ? "agent" : mode === "bypass" ? "auto" : mode, bypass: mode === "bypass" };
}

export function modeOf(session: { agent_mode?: AgentMode | null; bypass?: boolean | null }): ComposerMode {
  if (session.agent_mode === "auto") return session.bypass ? "bypass" : "auto";
  return session.agent_mode === "ask" || session.agent_mode === "plan" ? session.agent_mode : "confirm";
}

/** Who works until someone chooses: the one from last time, then an agent that is ready, then a model. */
export function suggestedWorker(): string {
  const { agents, models, sessions, status } = app.get();
  const isReady = (id: string | undefined) => agents.some((one) => one.id === id && one.id !== "local" && one.state === "ready");
  const last = [...sessions].sort((a, b) => b.created_at.localeCompare(a.created_at)).find((one) => !one.helper_of);
  if (last?.agent_id && isReady(last.agent_id)) return last.model_id && last.model_id !== "default" ? `${last.agent_id}::${last.model_id}` : last.agent_id;
  const all = models?.models ?? [];
  if (last && last.agent_id === "local" && all.some((one) => one.id === last.model_id)) return last.model_id;
  return (
    agents.find((one) => isReady(one.id))?.id ??
    status?.loaded_models[0] ??
    all.find((one) => (one.loaded || one.state === "ready") && one.fits_in_memory)?.id ??
    ""
  );
}

export function workerParts(chosen: string, agents: AgentInfo[]): { agent_id: string; model_id?: string } {
  if (chosen.includes("::")) {
    const [agent, model] = chosen.split("::", 2);
    return { agent_id: agent || "local", model_id: model || undefined };
  }
  const agent = agents.find((one) => one.id === chosen);
  return agent ? { agent_id: agent.id, model_id: agent.default_model || undefined } : { agent_id: "local", model_id: chosen || undefined };
}

const DOWNLOAD = "download:";
/** The download that the chosen model still waits for. */
export const downloadOf = (worker: string): string | null => (worker.startsWith(DOWNLOAD) ? worker.slice(DOWNLOAD.length) : null);

/** Puts what is written into tonight's plan. True when it stands there. */
export async function queueTonight(folder: string, text: string): Promise<boolean> {
  if (!folder || isWithoutProject(folder) || !text.trim()) return false;
  try {
    await api.addNightTask({ project: folder, prompt: text.trim(), source: "composer" });
    showRules("night");
    return true;
  } catch (error) {
    app.set({ problem: wordsOf(error) });
    return false;
  }
}

export const isTonight = (text: string): boolean => /^\/tonight\s+\S/i.test(text.trim());

/** Sends what stands in the box of the start page, or keeps it until somebody can work. */
export async function sendFromStart(leaving: () => LeavingWay): Promise<void> {
  const { worker, pictures, windows, clip, isStarting } = start.get();
  const carried = { pictures, windows, clip };
  const folder = startPlace();
  const key = projectDraft(folder);
  const text = draftOf(key);
  if (isStarting || (!text.trim() && !pictures.length && !windows.length && !clip)) return;
  if (isTonight(text)) {
    if (await queueTonight(folder, text.trim().replace(/^\/tonight\s+/i, ""))) putDraftOf(key, "");
    return;
  }
  const chosen = worker || suggestedWorker();
  const download = downloadOf(chosen);
  if (!chosen || download) {
    const name = (download && app.get().models?.models.find((one) => one.download_id === download)?.display_name) || null;
    start.set({ queued: { text, ...carried, download, name, isPaused: false, choices: choicesNow() } });
    void advance();
    return;
  }
  await begin(text, carried, chosen, leaving);
}

const choicesNow = (): string => {
  const { mode, approvesAll, sandbox, effort, context, isFast, ownCopy, repos } = start.get();
  return JSON.stringify([startPlace(), mode, approvesAll, sandbox, effort, context, isFast, ownCopy, repos]);
};

export const cancelQueued = (): void => start.set({ queued: null });

/** Whoever changes the words or a choice sends it again. */
export function dropChangedQueue(): void {
  const { queued, worker, pictures, windows, clip, isStarting } = start.get();
  if (!queued || isStarting) return;
  const isSame = draftOf(projectDraft(startPlace())) === queued.text && pictures === queued.pictures && windows === queued.windows && clip === queued.clip;
  const isSameWorker = !queued.download || !worker || downloadOf(worker) === queued.download;
  if (!isSame || !isSameWorker || choicesNow() !== queued.choices) cancelQueued();
}

export async function resumeQueued(): Promise<void> {
  const { queued } = start.get();
  if (!queued?.download) return;
  try {
    await api.controlModelDownload(queued.download, "resume");
    await advance();
  } catch (error) {
    app.set({ problem: wordsOf(error) });
  }
}

let watch = 0;
/** Looks whether what waits can begin now. */
async function advance(): Promise<void> {
  window.clearTimeout(watch);
  const { queued, isStarting } = start.get();
  if (!queued || isStarting) return;
  let worker = suggestedWorker();
  if (queued.download) {
    const all = await api.listModelDownloads().catch(() => null);
    const own = all?.find((one) => one.id === queued.download);
    // Somebody may have changed it while this was asked.
    if (start.get().queued !== queued) return;
    worker = own?.state === "done" ? String(own.model_id ?? "") : "";
    if (all && (!own || ["cancelled", "failed"].includes(own.state) || (own.state === "done" && !worker))) {
      start.set({ queued: null, worker: "" });
      app.set({ problem: `Session not started because ${queued.name ?? "the model"} didn’t finish downloading.` });
      return;
    }
    const isPaused = own?.state === "paused" || own?.state === "offline";
    if (own && isPaused !== queued.isPaused) start.set({ queued: { ...queued, isPaused } });
  }
  if (!worker) {
    watch = window.setTimeout(() => void advance(), 3000);
    return;
  }
  start.set({ queued: null, worker });
  await begin(queued.text, queued, worker);
}

/** Starts a session and shows it once the box has moved to where it stands there. */
async function begin(text: string, { pictures, windows, clip }: Carried, worker: string, leaving?: () => LeavingWay): Promise<void> {
  const { mode, approvesAll, sandbox, effort, context, isFast, ownCopy, readyId } = start.get();
  const folder = startPlace();
  const repos = reposIn(folder);
  const isWatching = win.get().place.to === "start";
  const way = isWatching ? leaving?.() : undefined;
  start.set({ isStarting: true });
  const moved = window.matchMedia("(prefers-reduced-motion: reduce)").matches ? Promise.resolve() : new Promise((done) => window.setTimeout(done, 340));
  try {
    const { given } = readDraft(text);
    const content = saidIn(text);
    const extras: MessageExtra[] = [...windows.map(({ id: _, ...window }) => window), ...(given.length ? await takeGiven(given) : [])];
    const session = await api.createSession({
      workspace_path: folder || undefined,
      ...workerParts(worker, app.get().agents),
      reasoning_effort: effort as ReasoningEffort,
      context_length: context,
      fast: isFast,
      ...modeFields(mode),
      sandbox_policy: sandbox,
      auto_approve: approvesAll,
      own_copy: ownCopy || undefined,
      repos,
      ready_id: app.get().status?.starts_agents_early && !ownCopy && !repos ? readyId : undefined,
      first_words: (content || given[0]?.name || "").slice(0, 2000),
    });
    if (folder && !isWithoutProject(folder)) usedFolder(folder);
    putSession(session);
    const live = liveOf(session.id);
    live.says(content, pictures, extras, clip);
    await moved;
    const isStill = win.get().place.to === "start";
    if (draftOf(projectDraft(folder)) === text) putDraftOf(projectDraft(folder), "");
    // The session has them now. What was put into the box since then stays.
    start.set((now) => ({
      pictures: now.pictures === pictures ? [] : now.pictures, windows: now.windows === windows ? [] : now.windows, clip: now.clip === clip ? null : now.clip,
      ownCopy: false, repos: null, worker: "", readyId: crypto.randomUUID(),
    }));
    // Whoever looks at something else by now is left there.
    if (isStill) showSession(session.id, { leaving: way });
    try {
      if (extras.length || clip) await sayWithExtras(live, content, pictures, extras, clip);
      else await api.sendSessionMessage(session.id, { content, images: pictures.length ? pictures : undefined });
      live.hasSaid(true);
      given.forEach((file) => letGiven(file, true));
    } catch (error) {
      live.hasSaid(false);
      putDraftOf(session.id, text);
      putPicturesOf(session.id, pictures);
      putWindowsOf(session.id, windows);
      putClipOf(session.id, clip);
      throw error;
    }
    refreshSoon();
  } catch (error) {
    app.set({ problem: wordsOf(error) });
  } finally {
    start.set({ isStarting: false });
  }
}

/** Only the connection of the session takes more than words and pictures, so the message waits until that is open. */
async function sayWithExtras(live: Live, content: string, images: string[], attachments: MessageExtra[], audio: VoiceClip | null): Promise<void> {
  const close = live.open();
  try {
    const isOpen = await new Promise<boolean>((resolve) => {
      const look = () => live.get().connection === "connected" && end(true);
      const timer = window.setTimeout(() => end(false), 15_000);
      const stop = live.subscribe(look);
      function end(found: boolean) {
        window.clearTimeout(timer);
        stop();
        resolve(found);
      }
      look();
    });
    if (!isOpen || !(await live.send({ content, images, attachments, audio }))) throw new Error("Couldn’t send your message. Try sending again.");
  } finally {
    // The page of the session has opened it by now.
    window.setTimeout(close, 1000);
  }
}
