import { useEffect } from "react";
import { api, ApiError } from "../../../api/client";
import { useApp, wordsOf } from "../../../state/app";
import { Store } from "../../../state/store";
import { useEvery } from "../../settings/helper";
import type { Workers, WorkerSettings } from "./wire";

/** Agents with their limits, record and usage, as `AppModel` keeps them for This Mac. */
interface WorkersState {
  workers: Workers | null;
  /** `null` until the helper was asked. An older one has none of this. */
  isSupported: boolean | null;
  isLoading: boolean;
  isSaving: boolean;
  /** Counts only this project. */
  path: string | null;
  problem: string | null;
  settingsProblem: string | null;
}

export const store = new Store<WorkersState>({
  workers: null,
  isSupported: null,
  isLoading: false,
  isSaving: false,
  path: null,
  problem: null,
  settingsProblem: null,
});

export const useWorkers = () => store.use((state) => state);

const DAYS = 7;
const PAUSE = 15_000;
const isUnknown = (error: unknown) => error instanceof ApiError && (error.status === 404 || error.status === 405);
let latest = 0;
let settingsChanges = 0;

export async function loadWorkers(path = store.get().path, isSilent = false): Promise<void> {
  if (isSilent && store.get().isLoading) return;
  const mine = (latest += 1);
  const changes = settingsChanges;
  if (!isSilent) store.set({ isLoading: true, problem: null });
  try {
    const workers = (await api.getWorkers({ path: path ?? undefined, days: DAYS })) as unknown as Workers;
    if (mine !== latest) return;
    const { settings } = store.get().workers ?? workers;
    // An answer from before a change would take that change back.
    store.set({ workers: changes === settingsChanges ? workers : { ...workers, settings }, isSupported: true, path });
  } catch (error) {
    if (mine !== latest) return;
    if (isUnknown(error)) store.set({ workers: null, isSupported: false });
    else if (!isSilent) store.set({ problem: wordsOf(error) });
  } finally {
    if (mine === latest) store.set({ isLoading: false });
  }
}

export function useWorkersLive(): void {
  const isConnected = useApp((state) => state.isConnected);
  const isSupported = store.use((state) => state.isSupported);
  useEffect(() => {
    if (isConnected) void loadWorkers();
  }, [isConnected]);
  useEvery(isConnected && isSupported ? PAUSE : null, () => loadWorkers(undefined, true));
}

export type SettingsPatch = Partial<WorkerSettings>;

const show = (settings: WorkerSettings) => store.set(({ workers }) => ({ workers: workers && { ...workers, settings } }));

/** Answers with what went wrong. */
export async function saveSettings(patch: SettingsPatch): Promise<string | null> {
  settingsChanges += 1;
  store.set({ isSaving: true, settingsProblem: null });
  try {
    show((await api.updateWorkerSettings(patch)) as unknown as WorkerSettings);
    return null;
  } catch (error) {
    return isUnknown(error) || (error instanceof ApiError && error.status === 403) ? "Change defaults on your computer." : wordsOf(error);
  } finally {
    store.set({ isSaving: false });
  }
}

/** A switch moves at once, and back if that was not saved. */
export async function flip(patch: SettingsPatch): Promise<void> {
  const before = store.get().workers?.settings;
  if (!before || store.get().isSaving) return;
  show({ ...before, ...patch });
  const problem = await saveSettings(patch);
  if (problem === null) return;
  show(before);
  store.set({ settingsProblem: problem || null });
}
