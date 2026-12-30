import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { app, useApp, wordsOf } from "../../state/app";
import { Store } from "../../state/store";
import type { ServerSettings, UpdateSettingsPatch } from "../../types/hypergravity";
import type { Agent } from "./wire";

/** The settings that the helper keeps. Every section of the window shows the same ones. */
const kept = new Store<{ settings: ServerSettings | null; problem: string | null }>({ settings: null, problem: null });

async function loadSettings(): Promise<void> {
  try {
    kept.set({ settings: await api.getSettings() });
  } catch {
    kept.set({ settings: null });
  }
}

export async function changeSettings(patch: UpdateSettingsPatch): Promise<void> {
  const before = kept.get().settings;
  kept.set({ settings: before && { ...before, ...patch }, problem: null });
  try {
    kept.set({ settings: await api.updateSettings(patch) });
  } catch (error) {
    kept.set({ settings: before, problem: wordsOf(error) });
  }
}

export function forgetSettingsProblem(): void {
  kept.set({ problem: null });
}

/** `null` while this PC cannot be reached. */
export function useSettings() {
  const isConnected = useApp((state) => state.isConnected);
  useEffect(() => void loadSettings(), [isConnected]);
  return { ...kept.use((state) => state), reload: loadSettings };
}

/** Does something now and again after each pause, until the page closes. `null` rests. */
export function useEvery(pause: number | null, act: () => unknown): void {
  const latest = useRef(act);
  latest.current = act;
  useEffect(() => {
    if (pause === null) return;
    let timer = 0;
    let isOver = false;
    const go = async () => {
      await latest.current();
      if (!isOver) timer = window.setTimeout(go, pause);
    };
    void go();
    return () => {
      isOver = true;
      window.clearTimeout(timer);
    };
  }, [pause]);
}

/** Somebody may sign in or install it, or the helper still looks at it. */
const isAboutToChange = (agent: Agent) => Boolean(agent.sign_in_on) || agent.state === "checking" || Boolean(agent.sign_in) || agent.reads_usage;

/**
 * The agents, read again every 2 seconds while something about one is about to change. Otherwise every
 * half a minute, because plans are used elsewhere, too.
 */
export function useAgents(andLimits = false) {
  const isConnected = useApp((state) => state.isConnected);
  const agents = useApp((state) => state.agents) as unknown as Agent[];
  const [hasLoaded, setHasLoaded] = useState(agents.length > 0);
  const passed = useRef(0);
  const reload = useCallback(async () => {
    try {
      app.set({ agents: await api.getAgents({ in_view: true }) });
      setHasLoaded(true);
    } catch {
      // It is asked again in a moment.
    }
  }, []);
  useEvery(isConnected ? 2000 : null, async () => {
    const now = app.get().agents as unknown as Agent[];
    if (passed.current > 0 && !now.some(isAboutToChange) && (!andLimits || passed.current < 15)) passed.current += 1;
    else {
      passed.current = 1;
      await reload();
    }
  });
  return { agents, hasLoaded, reload };
}

interface Picked {
  createWritable(): Promise<{ write(text: string): Promise<void>; close(): Promise<void> }>;
}

/** Asks where to save it. `false` if the person changed their mind. */
export async function saveText(name: string, text: string): Promise<boolean> {
  const ask = (window as unknown as { showSaveFilePicker?: (options: object) => Promise<Picked> }).showSaveFilePicker;
  if (!ask) {
    const link = Object.assign(document.createElement("a"), { download: name, href: URL.createObjectURL(new Blob([text], { type: "application/json" })) });
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    return true;
  }
  try {
    const file = await ask({ suggestedName: name, types: [{ accept: { "application/json": [".json"] } }] });
    const out = await file.createWritable();
    await out.write(text);
    await out.close();
    return true;
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") return false;
    throw error;
  }
}

/** Only a route the helper does not know, never something of a person that it did not find. */
export const isRouteMissing = (error: unknown): boolean => /^(Not Found|Method Not Allowed)$/.test(wordsOf(error));
