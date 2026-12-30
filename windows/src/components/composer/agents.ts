import { api } from "../../api/client";
import { app } from "../../state/app";
import type { AgentInfo } from "../../types/hypergravity";
import type { Agent } from "../settings/wire";

/** What the helper answered about one of them, such as how far its sign-in is. */
export function putAgent(changed: Agent): void {
  app.set(({ agents }) => ({ agents: agents.map((one) => (one.id === changed.id ? ({ ...one, ...changed } as unknown as AgentInfo) : one)) }));
}

/** The agents as they are right now. */
export async function readAgents(): Promise<void> {
  const agents = await api.getAgents({ in_view: true }).catch(() => null);
  if (agents) app.set({ agents });
}
