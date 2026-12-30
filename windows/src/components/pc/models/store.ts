import { useEffect, useMemo } from "react";
import { api, ApiError } from "../../../api/client";
import { stateOf } from "../../../model/work";
import { app, refresh, refreshSoon, useApp, wordsOf } from "../../../state/app";
import { Store } from "../../../state/store";
import { askSure } from "../../../state/window";
import type { ModelSettings } from "../../../types/hypergravity";
import { useEvery } from "../../settings/helper";
import { confirmed } from "../../SureModal";
import { downloadIdOf, rowsOf } from "./words";
import type { Catalog, Download, Loading, Model, ModelNow, Status } from "./wire";
import { isFinished } from "./wire";

/** What a row or a helper model offers to do. The first one is the main thing. */
export type Act =
  | { do: "load"; id: string; contextLength?: number }
  | { do: "unload" | "cancelLoad" | "getHelper"; id: string }
  | { do: "pause" | "resume" | "cancel"; id: string; download: string }
  | { do: "downloadRest"; id: string; repo: string };

/** Downloads, loading and problems, as `ModelsWork.swift` keeps them. The list itself is in `app`. */
interface ModelsState {
  downloads: Download[];
  cancelled: ReadonlySet<string>;
  loading: Loading | null;
  /** The model whose loading this window started. */
  starting: string | null;
  isCancelling: boolean;
  busy: ReadonlySet<string>;
  problems: Readonly<Record<string, string>>;
  problem: string | null;
  settings: ModelSettings | null;
  settingsProblem: string | null;
}

export const store = new Store<ModelsState>({
  downloads: [],
  cancelled: new Set(),
  loading: null,
  starting: null,
  isCancelling: false,
  busy: new Set(),
  problems: {},
  problem: null,
  settings: null,
  settingsProblem: null,
});

const catalogNow = () => app.get().models as Catalog | null;
const statusNow = () => app.get().status as Status | null;
const with_ = (all: ReadonlySet<string>, one: string) => new Set([...all, one]);
const without = (all: ReadonlySet<string>, one: string) => new Set([...all].filter((other) => other !== one));

/** The helper runs models on this PC itself. */
const runsHere = (catalog: Catalog | null): boolean => Object.keys(catalog?.engines ?? {}).length > 0;

function rowsNow(): Model[] {
  const { downloads, cancelled, loading } = store.get();
  return rowsOf(catalogNow(), downloads, cancelled, statusNow()?.model ?? null, loading);
}

const sessionsWithModel = () => app.get().sessions.filter((one) => stateOf(one) === "working" && one.agent_id === "local");

// Reading

async function readList(): Promise<boolean> {
  try {
    app.set({ models: await api.getModels() });
    store.set({ problem: null });
    return true;
  } catch (error) {
    store.set({ problem: wordsOf(error) });
    return false;
  }
}

function take(download: Download): void {
  store.set((now) => ({ downloads: now.downloads.some((one) => one.id === download.id) ? now.downloads.map((one) => (one.id === download.id ? download : one)) : [...now.downloads, download] }));
}

async function readDownloads(): Promise<void> {
  const before = store.get().downloads;
  let downloads: Download[];
  try {
    downloads = (await api.listModelDownloads()) as unknown as Download[];
  } catch {
    // An older helper has none, and a break is over in a moment.
    return;
  }
  // A finished one goes and its model comes in the same moment.
  if (downloads.some((one) => isFinished(one) && before.some((old) => old.id === one.id && !isFinished(old)))) await readList();
  store.set({ downloads });
}

export async function readModelSettings(): Promise<void> {
  try {
    store.set({ settings: await api.getModelSettings() });
  } catch {
    store.set({ settings: null });
  }
}

let followers = 0;
let timer = 0;
let isCountingDown = false;

const isLoading = () => {
  const { loading, starting } = store.get();
  return Boolean(loading || starting) || statusNow()?.model?.state === "loading" || (catalogNow()?.models ?? []).some((one) => one.state === "loading");
};

async function followLoading(): Promise<void> {
  if (isLoading()) {
    try {
      const { loading } = (await api.getModelsLoading()) as { loading?: Loading | null };
      if (loading) store.set({ loading });
      else if (!store.get().starting && isCountingDown) {
        store.set({ loading: null });
        refreshSoon();
      }
      isCountingDown = Boolean(loading);
    } catch {
      if (!store.get().starting) store.set({ loading: null });
    }
  }
  if (followers > 0) timer = window.setTimeout(() => void followLoading(), 1000);
}

/** How far a model is that goes into memory, wherever that was started. */
export function useLoading(): (Loading & { name: string }) | null {
  useEffect(() => {
    followers += 1;
    if (followers === 1) void followLoading();
    return () => {
      followers -= 1;
      if (followers === 0) window.clearTimeout(timer);
    };
  }, []);
  const live = store.use((state) => state.loading);
  const model = useApp((state) => (state.status as Status | null)?.model);
  const catalog = useApp((state) => state.models);
  const isConnected = useApp((state) => state.isConnected);
  return useMemo(() => {
    const loading = live ?? (model?.state === "loading" ? { model_id: model.model_id, progress: model.progress ?? 0 } : null);
    if (!loading || !isConnected) return null;
    const name = catalog?.models.find((one) => one.id === loading.model_id)?.display_name ?? (model?.model_id === loading.model_id ? model.display_name : loading.model_id);
    return { ...loading, name };
  }, [catalog, isConnected, live, model]);
}

/** Everything about models, for a page that shows them. */
export function useModels() {
  const catalog = useApp((state) => state.models) as Catalog | null;
  const status = useApp((state) => state.status) as Status | null;
  const state = store.use((now) => now);
  const now: ModelNow | null = status?.model ?? null;
  const rows = useMemo(() => rowsOf(catalog, state.downloads, state.cancelled, now, state.loading), [catalog, state.cancelled, state.downloads, state.loading, now]);
  const runs = runsHere(catalog);
  const runWith = state.settings?.run_with;
  return {
    ...state,
    rows,
    now,
    last: status?.last_model ?? null,
    places: catalog?.places ?? [],
    hasLoaded: catalog !== null,
    isLooking: catalog?.looking ?? false,
    runsHere: runs,
    usesLmStudio: runWith ? runWith === "lmstudio" : catalog !== null && !runs,
  };
}

/** Keeps models, downloads and what the loaded one does current while a page of This PC is open. */
export function useModelsLive(): void {
  const isConnected = useApp((state) => state.isConnected);
  const isLooking = useApp((state) => (state.models as Catalog | null)?.looking ?? false);
  const isDownloading = store.use((state) => state.downloads.some((one) => !isFinished(one)));
  const isDoing = useApp((state) => Boolean((state.status as Status | null)?.model?.doing));
  useEffect(() => {
    if (!isConnected) return;
    void readList();
    void readDownloads();
    void readModelSettings();
  }, [isConnected]);
  useEvery(isConnected && isLooking ? 500 : null, readList);
  useEvery(isConnected && isDownloading ? 1000 : null, readDownloads);
  useEvery(isConnected ? (isDoing ? 2000 : 10_000) : null, async () => {
    try {
      const status = await api.getStatus();
      const before = statusNow()?.model;
      app.set({ status });
      const model = (status as Status).model;
      if (before?.model_id !== model?.model_id || before?.state !== model?.state) await readList();
    } catch {
      // `app` says when this PC is out of reach.
    }
  });
}

// What can be done

export function actsOf(model: Model): Act[] {
  const { id } = model;
  switch (model.state) {
    case "loaded":
      return [{ do: "unload", id }];
    case "loading":
      return [{ do: "cancelLoad", id }];
    case "ready":
      return [{ do: "load", id }];
    case "downloading":
      return downloadActs(id, downloadIdOf(model), model.line);
    case "incomplete":
      return model.repo ? [{ do: "downloadRest", id, repo: model.repo }] : [];
    default:
      return [];
  }
}

export function helperActs(model: Model): Act[] {
  const helper = model.helper;
  if (helper?.state === "missing") return [{ do: "getHelper", id: model.id }];
  return helper?.state === "downloading" ? downloadActs(model.id, helper.download_id, helper.line) : [];
}

function downloadActs(id: string, download: string | null | undefined, line: string | null | undefined): Act[] {
  if (!download) return [];
  const live = store.get().downloads.find((one) => one.id === download);
  if (live && isFinished(live)) return [];
  const canResume = live ? live.state === "paused" || live.state === "failed" : /paused|failed/i.test(line ?? "");
  return [
    { do: canResume ? "resume" : "pause", id, download },
    { do: "cancel", id, download },
  ];
}

export function canRun(act: Act): boolean {
  const { busy, isCancelling } = store.get();
  if (act.do === "cancelLoad") return !isCancelling;
  return !busy.has(act.id) && !(act.do === "load" && isLoading());
}

export const forgetProblem = (id: string): void =>
  store.set((now) => {
    const { [id]: _, ...problems } = now.problems;
    return { problems };
  });

async function onRow(id: string, work: () => Promise<unknown>): Promise<void> {
  if (store.get().busy.has(id)) return;
  forgetProblem(id);
  store.set((now) => ({ busy: with_(now.busy, id) }));
  try {
    await work();
  } catch (error) {
    const words = wordsOf(error);
    if (words) store.set((now) => ({ problems: { ...now.problems, [id]: words } }));
  } finally {
    store.set((now) => ({ busy: without(now.busy, id) }));
  }
}

/** The one loading under way. Another one, or none, after it was cancelled. */
let load: symbol | null = null;

async function loadModel(id: string, contextLength: number): Promise<void> {
  if (load || isLoading()) return;
  const mine = Symbol(id);
  load = mine;
  await onRow(id, async () => {
    const model = rowsNow().find((one) => one.id === id);
    store.set({ starting: id, loading: { model_id: id, progress: 0 } });
    try {
      // The helper counts a model as loaded that already has as much room, or more.
      const loaded = model?.state === "loaded" ? (model.context_length ?? 0) : 0;
      if (loaded > 0 && (contextLength === 0 || loaded >= Math.min(contextLength, model?.context_max || contextLength))) await api.unloadModels();
      await api.loadModel(id, contextLength);
    } catch (error) {
      if (load === mine) throw error;
    } finally {
      if (load === mine) {
        load = null;
        store.set({ starting: null });
        await refresh();
        store.set({ loading: null });
      }
    }
  });
}

export async function cancelLoading(): Promise<void> {
  const { isCancelling, loading, starting } = store.get();
  if (isCancelling) return;
  const id = starting ?? loading?.model_id ?? statusNow()?.model?.model_id;
  store.set({ isCancelling: true });
  try {
    const { stopped } = (await api.cancelModelLoad()) as { stopped?: boolean };
    if (stopped === false) return;
    load = null;
    store.set({ starting: null, loading: null });
    await refresh();
  } catch (error) {
    if (id) store.set((now) => ({ problems: { ...now.problems, [id]: wordsOf(error) } }));
  } finally {
    store.set({ isCancelling: false });
  }
}

function unloadModel(id: string): void {
  const unload = () =>
    onRow(id, async () => {
      await api.unloadModels();
      await refresh();
    });
  const working = sessionsWithModel().length;
  if (!working) return void unload();
  askSure({
    title: working > 1 ? `Unload while ${working} sessions are working?` : "Unload while a session is working?",
    body: working > 1 ? "The sessions will stop until a model is loaded again." : "The session will stop until a model is loaded again.",
    undoNote: "You can load the model again.",
    confirmLabel: "Unload",
    onConfirm: unload,
  });
}

export async function run(act: Act): Promise<void> {
  switch (act.do) {
    case "load":
      return loadModel(act.id, act.contextLength ?? 0);
    case "unload":
      return unloadModel(act.id);
    case "cancelLoad":
      return cancelLoading();
    case "pause":
    case "resume":
    case "cancel":
      return onRow(act.id, async () => {
        const { do: action, download } = act;
        try {
          take((await api.controlModelDownload(download, action)) as unknown as Download);
        } catch (error) {
          void readDownloads();
          throw error;
        }
        if (action !== "cancel") return;
        store.set((now) => ({ cancelled: with_(now.cancelled, download) }));
        await readList();
      });
    case "downloadRest":
      return onRow(act.id, async () => take((await api.startModelDownload(act.repo)) as unknown as Download));
    case "getHelper":
      return onRow(act.id, async () => {
        take((await api.getHelperModel(act.id)) as unknown as Download);
        if (store.get().settings?.use_helper_models === false) await readModelSettings();
      });
  }
}

export async function startDownload(repo: string, variant: string | null): Promise<void> {
  take((await api.startModelDownload(repo, variant)) as unknown as Download);
}

/** They are for every model. The one whose page this is gets its own at once. */
export async function setHelperModels(isOn: boolean, model: Model): Promise<void> {
  const before = store.get().settings;
  store.set({ settings: { ...before, use_helper_models: isOn }, settingsProblem: null });
  try {
    store.set({ settings: await api.updateModelSettings({ use_helper_models: isOn }) });
    await readList();
  } catch (error) {
    return store.set({ settings: before, settingsProblem: wordsOf(error) || null });
  }
  if (isOn && model.helper?.state === "missing") await run({ do: "getHelper", id: model.id });
}

export const reveal = (id: string): Promise<void> => onRow(id, () => api.revealModel(id));

/** The helper says first which files go, and which other apps use them. */
export function moveToRecycleBin(id: string, onGone: () => void): Promise<void> {
  return onRow(id, async () => {
    try {
      await api.trashModel(id);
    } catch (error) {
      const question = error instanceof ApiError && error.status === 409 ? error.body?.question : null;
      if (typeof question !== "string") throw error;
      const [title] = /^[^?]*\?/.exec(question.trim()) ?? ["Move to Recycle Bin?"];
      const answer = await confirmed(
        { title, confirmLabel: "Move to Recycle Bin", destructive: true, check: { method: "POST", path: "/api/models/trash", body: { model_id: id, confirmed: true } } },
        (code) => api.trashModel(id, true, code)
      );
      if (!answer) return;
    }
    await readList();
    if (!rowsNow().some((one) => one.id === id)) onGone();
  });
}
