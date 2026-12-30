import type { AgentInfo, ServerStatus, SessionSummary } from "../types/hypergravity";
import { isWaiting } from "./work";

/** How often a window reads what the helper knows, as `nextRead` and `lookAtModels` of `AppModel.swift` decide it. */
interface Known {
  sessions: SessionSummary[];
  agents: AgentInfo[];
  status: ServerStatus | null;
}

const isAsking = (known: Known) => known.agents.some((agent) => agent.state === "checking");

/** The time until sessions and decisions are read again. While nobody can see the window, events are enough. */
export function nextRead(known: Known, isVisible: boolean): number {
  if (isAsking(known)) return 1500;
  if (!isVisible) return 15_000;
  return known.sessions.some((session) => session.is_active || isWaiting(session)) ? 1500 : 3000;
}

/** Models, agents and devices change seldom, and each reading costs the helper more. */
export function isOverviewOld(known: Known, age: number): boolean {
  return age >= (isAsking(known) ? 0 : known.status?.model?.doing ? 2000 : 10_000);
}
