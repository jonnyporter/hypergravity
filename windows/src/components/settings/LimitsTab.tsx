import { useState } from "react";
import { api } from "../../api/client";
import { planLimits } from "../../model/limits";
import { useApp } from "../../state/app";
import type { AgentInfo, WorkerAgentUsage } from "../../types/hypergravity";
import { Quiet } from "../mac";
import { PlanLimitsTable } from "../PlanLimitsTable";
import { useAgents, useEvery } from "./helper";
import { Said } from "./parts";

export function LimitsTab({ onPage }: { onPage: (id: string) => void }) {
  const isConnected = useApp((state) => state.isConnected);
  const { agents, hasLoaded } = useAgents(true);
  const [workers, setWorkers] = useState<WorkerAgentUsage[]>([]);
  useEvery(isConnected ? 30_000 : null, async () => setWorkers((await api.getWorkers().catch(() => null))?.agents ?? workers));

  if (!isConnected)
    return (
      <>
        <Said>Not connected</Said>
        <Quiet row tone="accent" onClick={() => onPage("connection")}>Connection</Quiet>
      </>
    );
  const rows = planLimits(agents as AgentInfo[], workers);
  if (rows.length) return <PlanLimitsTable rows={rows} />;
  if (!hasLoaded) return null;
  return (
    <>
      <Said>Plan usage not reported</Said>
      <Quiet row tone="accent" onClick={() => onPage("agents")}>Agents</Quiet>
    </>
  );
}
