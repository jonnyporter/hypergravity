import { useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import { planLimits } from "../model/limits";
import { refresh, useApp, wordsOf } from "../state/app";
import { showRules, showThisPc } from "../state/window";
import { putAwayAloud, toggleAloud, useAloud } from "./conversation/aloud";
import { HGIconButton } from "./Icons";
import { Chevron, MacLabel, Pill, ProblemLine, Quiet, RowText } from "./mac";
import { Hero } from "./pc/Hero";
import { ModelsSection } from "./pc/models/ModelsSection";
import { store, useModels, useModelsLive } from "./pc/models/store";
import { morningWords, type MorningReport } from "./pc/morning";
import { PcColumn } from "./pc/parts";
import { useToolsOverview } from "./pc/tools/store";
import { AgentsSection } from "./pc/workers/AgentsSection";
import { RunsSheet } from "./pc/workers/RunsSheet";
import { GuardsSection, Switches } from "./pc/workers/SettingsSections";
import { useWorkers, useWorkersLive } from "./pc/workers/store";
import { UsageSection } from "./pc/workers/UsageSection";
import { PlanLimitsTable } from "./PlanLimitsTable";
import { HelperNotice } from "./settings/parts";
import { PlacesTab } from "./settings/PlacesTab";
import { TopBar } from "./TopBar";
import "../styles/settings.css";

/** For the reader, which belongs to one thing at a time. */
const MORNING = "morning-report";

function useMorningWords(): string | null {
  const isConnected = useApp((state) => state.isConnected);
  const [words, setWords] = useState<string | null>(null);
  useEffect(() => {
    if (!isConnected) return setWords(null);
    let isOver = false;
    // An older helper has no nights.
    api.getNightReport().then((report) => !isOver && setWords(morningWords(report as MorningReport)), () => undefined);
    return () => {
      isOver = true;
    };
  }, [isConnected]);
  return words;
}

/** LM Studio runs the models of an older helper, or of somebody who chose it. */
function LmStudioNotice() {
  const [isStarting, setIsStarting] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const start = async () => {
    setIsStarting(true);
    setProblem(null);
    try {
      await api.startLmStudio();
      await refresh();
    } catch (error) {
      setProblem(wordsOf(error) || null);
    } finally {
      setIsStarting(false);
    }
  };
  return (
    <div className="pc-lmstudio">
      <p>LM Studio isn’t running. Hypergravity uses it to run models on this computer.</p>
      <Pill disabled={isStarting} onClick={() => void start()}>{isStarting ? "Starting" : "Start LM Studio"}</Pill>
      {problem && <ProblemLine text={problem} onClose={() => setProblem(null)} />}
    </div>
  );
}

/** This PC: its memory and models, the agents on it with their limits, and the computers beside it. */
export function ThisPcView() {
  const isConnected = useApp((state) => state.isConnected);
  const helperProblem = useApp((state) => (state.isConnected ? null : (state.connection?.lastError ?? null)));
  const isLmStudioOpen = useApp((state) => state.status?.lm_studio_online ?? true);
  const agents = useApp((state) => state.agents);
  const { workers, isSupported } = useWorkers();
  const { hasLoaded, problem, usesLmStudio } = useModels();
  const [runsOf, setRunsOf] = useState<{ agent: string; title: string } | null>(null);
  const limits = useMemo(() => planLimits(agents, workers?.agents as Parameters<typeof planLimits>[1]), [agents, workers]);
  const morning = useMorningWords();
  const aloud = useAloud();
  const tools = useToolsOverview();
  useModelsLive();
  useWorkersLive();
  useEffect(() => void refresh(), []);

  const isReading = aloud.session === MORNING;
  const showRuns = (agent: string, title: string) => setRunsOf({ agent, title });
  return (
    <div className="hg-column-page">
      <TopBar rule={false}>
        <span className="pc-bar">This computer</span>
        <Quiet onClick={() => showRules("week")}>Week</Quiet>
        {morning && <HGIconButton icon="speak" active={isReading} label={isReading ? "Stop reading" : "Read aloud"} onClick={() => toggleAloud(MORNING, morning)} />}
      </TopBar>
      <PcColumn className="pc-overview">
        <Hero />
        {limits.length > 0 && (
          <section className="pc-limits">
            <MacLabel>Plan limits</MacLabel>
            <PlanLimitsTable rows={limits} />
          </section>
        )}
        {helperProblem ? <HelperNotice text={helperProblem} /> : problem && isConnected && <ProblemLine text={problem} onClose={() => store.set({ problem: null })} />}
        <PlacesTab />
        {aloud.problem?.session === MORNING && <ProblemLine text={aloud.problem.text} onClose={putAwayAloud} />}
        <AgentsSection limits={limits} onRuns={showRuns} />
        {isSupported && (
          <>
            <Switches />
            <UsageSection onRuns={showRuns} />
            <GuardsSection />
          </>
        )}
        {isConnected && hasLoaded && usesLmStudio && !isLmStudioOpen && <LmStudioNotice />}
        <ModelsSection isLmStudioOpen={isLmStudioOpen} />
        {tools.shows && (
          <section className="pc-tools-row">
            <MacLabel>Tools</MacLabel>
            <button type="button" onClick={() => showThisPc("tools")}>
              <RowText title="Tools" note={tools.line} />
              <Chevron width={5} />
            </button>
          </section>
        )}
      </PcColumn>
      {runsOf && <RunsSheet {...runsOf} onClose={() => setRunsOf(null)} />}
    </div>
  );
}
