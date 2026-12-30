import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { number, shortDuration } from "../../model/words";
import { onHelperEvent, useApp, wordsOf } from "../../state/app";
import { showSession } from "../../state/window";
import type { AgentInfo } from "../../types/hypergravity";
import { Pill, ProblemLine, Quiet, Rule } from "../mac";
import type { PanelProps } from "./context";
import { names } from "./parts";
import { act } from "./sure";
import { Checks, Fact, Screen, Workers } from "./words";

interface Entry {
  session_id: string;
  agent_id: string;
  checks_passed?: number;
  checks_failed?: number;
  added?: number;
  removed?: number;
  seconds?: number | null;
  estimated_usd?: number | null;
  copy_removed?: boolean;
}

interface RaceState {
  id: string;
  kept_session_id?: string | null;
  recommended_session_id?: string | null;
  why_recommended?: string | null;
  /** All other copies are gone. */
  loser_removed?: boolean;
  entries: Entry[];
}

/** What news of a race adds to it. It leaves out what did not change. */
function withNews(race: RaceState, news: Partial<RaceState>): RaceState {
  const next = { ...race, ...Object.fromEntries(Object.entries(news).filter(([, value]) => value != null && value !== "")) } as RaceState;
  if (!news.entries?.length) next.entries = race.entries;
  if (news.loser_removed && next.kept_session_id) next.entries = next.entries.map((one) => (one.session_id === next.kept_session_id ? one : { ...one, copy_removed: true }));
  return next;
}

export const nameOfAgent = (id: string, agents: AgentInfo[]) => (id === "local" ? Screen.labelThisMac : (agents.find((one) => one.id === id)?.name ?? id));
export const dollars = (value: number) => (value > 0 ? `$${value.toFixed(2)}` : "$0");

/** Two agents did the same, each in a copy of its own. One of them is kept. */
export function Race({ session, work, isQuiet }: PanelProps) {
  const id = work?.race?.id;
  const agents = useApp((state) => state.agents);
  const [race, setRace] = useState<RaceState | null>(null);
  const [isLoading, setLoading] = useState(true);
  const [isActing, setActing] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!id) return setLoading(false);
    setLoading(true);
    setProblem(null);
    try {
      setRace((await api.getRace(id)) as unknown as RaceState);
    } catch (error) {
      setProblem(wordsOf(error));
    }
    setLoading(false);
  }, [id]);
  useEffect(() => {
    setRace(null);
    void load();
    return onHelperEvent((type, raw) => {
      const news = type === "race_updated" ? (JSON.parse(raw) as { race: Partial<RaceState> }).race : null;
      if (news && news.id === id) setRace((now) => now && withNews(now, news));
    });
  }, [id, load]);

  const send = async (run: () => Promise<unknown>) => {
    setActing(true);
    setProblem(null);
    try {
      const answer = await run();
      if (answer) setRace(answer as RaceState);
    } catch (error) {
      setProblem(wordsOf(error));
    }
    setActing(false);
  };
  const keep = (winner: string) => void send(() => api.pickRaceWinner(id!, winner));
  const removeOther = () =>
    void send(() => act({ title: Workers.removeOtherCopy, confirmLabel: Workers.removeOtherCopy, destructive: true }, (sureCode) => api.removeRaceLoser(id!, { confirm: Boolean(sureCode), sureCode })));

  const entries = race?.entries.slice(0, 2) ?? [];
  const isDecided = Boolean(race?.kept_session_id);
  const preferred = entries.find((one) => one.session_id === race?.recommended_session_id) ?? entries[0];
  return (
    <div className="side-scroll side-pad side-race">
      {problem && <ProblemLine text={problem} onClose={() => setProblem(null)} />}
      {race ? (
        <>
          {race.why_recommended && <p className="side-note">{race.why_recommended}</p>}
          <Rule />
          <div className="side-race-entries">
            {entries.map((entry) => {
              const isKept = entry.session_id === race.kept_session_id;
              return (
                <div key={entry.session_id}>
                  <h3>{nameOfAgent(entry.agent_id, agents)}</h3>
                  {(isKept || entry.session_id === race.recommended_session_id) && (
                    <span className={isKept ? "is-kept" : undefined}>{isKept ? Screen.labelKept : Screen.labelRecommended}</span>
                  )}
                  <p className={names(Boolean(entry.checks_failed) && "is-bad")}>
                    {entry.checks_passed || entry.checks_failed ? Checks.numbers(entry.checks_passed ?? 0, entry.checks_failed ?? 0) : Fact.notChecked}
                  </p>
                  <code>{`+${number(entry.added ?? 0)} -${number(entry.removed ?? 0)}`}</code>
                  {entry.seconds != null && <span>{shortDuration(entry.seconds)}</span>}
                  {entry.estimated_usd != null && <span>{`${dollars(entry.estimated_usd)} est.`}</span>}
                  {entry.copy_removed ? (
                    <span className="is-dim">{Workers.copyRemoved}</span>
                  ) : (
                    entry.session_id !== session.id && (
                      <Quiet tone="accent" onClick={() => showSession(entry.session_id)}>
                        {Screen.labelOpen}
                      </Quiet>
                    )
                  )}
                </div>
              );
            })}
          </div>
          <Rule />
          {!isDecided && preferred && (
            <div className="side-stack is-close">
              <Pill filled={!isQuiet} disabled={isActing} onClick={() => keep(preferred.session_id)}>
                {Workers.keepRace(nameOfAgent(preferred.agent_id, agents))}
              </Pill>
              {entries
                .filter((one) => one !== preferred)
                .map((one) => (
                  <Quiet key={one.session_id} tone="accent" disabled={isActing} onClick={() => keep(one.session_id)}>
                    {Workers.keepRace(nameOfAgent(one.agent_id, agents))}
                  </Quiet>
                ))}
            </div>
          )}
          {isDecided && race.entries.some((one) => one.session_id !== race.kept_session_id && !one.copy_removed) && (
            <Quiet tone="bad" className="side-start" disabled={isActing} onClick={removeOther}>
              {isActing ? Screen.labelRemovingCopy : Workers.removeOtherCopy}
            </Quiet>
          )}
        </>
      ) : isLoading ? (
        <p className="side-row-note">{Screen.labelCheckingRace}</p>
      ) : id ? (
        <Pill className="side-start" onClick={() => void load()}>
          {Screen.labelTryAgain}
        </Pill>
      ) : (
        <p className="side-row-note">{Screen.labelNoActiveRaceForThisSession}</p>
      )}
    </div>
  );
}
