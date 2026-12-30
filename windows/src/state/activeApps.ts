import { useSyncExternalStore } from "react";
import { api } from "../api/client";
import { APP_EVENTS, sendEvent } from "../api/native";
import { app, wordsOf } from "./app";
import { Store } from "./store";

/** A session that uses an app on this PC right now. */
export interface ActiveApp {
  session: string;
  name: string;
  now: string;
}

/** The session can be on a phone or in a closed window. What it uses stays here through a brief loss of the connection. */
const active = new Store<{ apps: ActiveApp[] }>({ apps: [] });
let users = 0;
let isReading = false;

function put(answer: Record<string, unknown>): void {
  const apps = Array.isArray(answer.active) ? (answer.active as ActiveApp[]) : [];
  if (JSON.stringify(apps) !== JSON.stringify(active.get().apps)) active.set({ apps });
}

/** How long to wait until the next look, in milliseconds. */
async function read(): Promise<number> {
  if (!app.get().isConnected) return 1000;
  try {
    // An idle helper answers when the first step begins, or after a while.
    put(await api.getComputerActive(active.get().apps.length === 0));
  } catch (error) {
    return (error as { status?: number }).status === 404 ? 30_000 : 1000;
  }
  return active.get().apps.length ? 400 : 50;
}

async function watch(): Promise<void> {
  if (isReading) return;
  isReading = true;
  while (users > 0) {
    const pause = await read();
    await new Promise((done) => window.setTimeout(done, pause));
  }
  isReading = false;
}

function subscribe(listener: () => void): () => void {
  users += 1;
  const stop = active.subscribe(listener);
  void watch();
  return () => {
    users -= 1;
    stop();
  };
}

export const useActiveApps = (): ActiveApp[] => useSyncExternalStore(subscribe, () => active.get().apps);

/** Stops every one of them, and Slingshot too. */
export async function stopApps(): Promise<void> {
  void sendEvent(APP_EVENTS.emergencyStop);
  try {
    put(await api.stopComputer());
  } catch (error) {
    app.set({ problem: wordsOf(error) });
  }
}
