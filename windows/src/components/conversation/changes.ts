import { api } from "../../api/client";
import { act } from "../side/sure";
import type { SessionSummary } from "../../types/hypergravity";
import { app, putSession, wordsOf } from "../../state/app";

type Patch = Parameters<typeof api.updateSession>[1];

const latest = (id: string): SessionSummary | undefined => app.get().sessions.find((one) => one.id === id) ?? app.get().details[id]?.session;

/** Changes how a session works. It shows at once and goes back if the helper does not take it. */
export async function changeSession(session: SessionSummary, patch: Patch): Promise<void> {
  putSession({ ...(latest(session.id) ?? session), ...patch } as SessionSummary);
  const back = () => {
    const now = latest(session.id);
    if (now) putSession({ ...now, ...(Object.fromEntries(Object.keys(patch).map((key) => [key, session[key as keyof SessionSummary]])) as Partial<SessionSummary>) });
  };
  try {
    const saved = await act({ title: "Turn on Bypass?", confirmLabel: "Turn on Bypass" }, (code) => api.updateSession(session.id, patch, code));
    if (saved) putSession(saved);
    else back();
  } catch (error) {
    back();
    app.set({ problem: wordsOf(error) });
  }
}

export async function makeProject(sessionId: string): Promise<void> {
  try {
    putSession(await api.makeSessionProject(sessionId));
  } catch (error) {
    app.set({ problem: wordsOf(error) });
  }
}
