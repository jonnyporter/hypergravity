import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { useApp, wordsOf } from "../../state/app";
import type { SessionSetupStatus, SessionSummary } from "../../types/hypergravity";
import { HGIconButton } from "../Icons";
import { Pill, Quiet, Rule, Sheet } from "../mac";
import { isMissingRoute } from "../project/work";
import { openOutput, terminalNotices } from "./terminalWork";
import { Actions, Files, Setup } from "./words";
import "../../styles/side.css";

type Run = SessionSetupStatus;

const keyOf = ({ state, step, line, missing, updated_at }: Run): string => [state, step, line, missing.join(","), updated_at].join("|");

function messageOf({ state, step, line, missing }: Run): string {
  if (state === "running") return line || Setup.running(step ?? "setup");
  if (state === "failed") return line || Setup.failed(missing[0] ?? step ?? "setup");
  return state === "ready" ? line : "";
}

/** How the new copy of a session is made ready, and what waits for a yes before it may run there. */
export function SetupStrip({ session }: { session: SessionSummary }) {
  const isConnected = useApp((now) => now.isConnected);
  const [run, setRun] = useState<Run | null>(null);
  const [dismissed, setDismissed] = useState<string | null>(null);
  const [isRetrying, setIsRetrying] = useState(false);
  const [isAsking, setIsAsking] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const { id } = session;
  const notice = terminalNotices.use((all) => all[id]);
  const isInCopy = Boolean(session.copy_of);

  useEffect(() => {
    if (!isConnected || !isInCopy || isRetrying) return;
    let timer = 0;
    let isOver = false;
    const look = async () => {
      window.clearTimeout(timer);
      if (document.hidden) return;
      try {
        const next = await api.getSessionSetup(id);
        if (isOver) return;
        setRun(next);
        if (next.state === "running") timer = window.setTimeout(look, 2000);
      } catch (error) {
        // An older helper makes copies ready without a word.
        if (!isOver && !isMissingRoute(error)) setProblem(wordsOf(error));
      }
    };
    void look();
    document.addEventListener("visibilitychange", look);
    return () => {
      isOver = true;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", look);
    };
  }, [id, isConnected, isInCopy, isRetrying]);

  const retry = async (hashes?: string[]) => {
    setIsRetrying(true);
    try {
      await api.retrySessionSetup(id, hashes);
    } catch (error) {
      setProblem(wordsOf(error));
    } finally {
      setIsRetrying(false);
    }
  };

  const pending = run?.pending_commands ?? [];
  const words = run && messageOf(run);
  const isShown = run && dismissed !== keyOf(run) && (words || pending.length > 0);
  const canRun = pending.every((one) => one.command && one.trust_hash);
  return (
    <>
      {isShown && (
        <div className="side-setup" role="status">
          <span>{words || Actions.needsApproval}</span>
          {run.terminal_id && <Quiet tone="accent" row onClick={() => openOutput(id, run.terminal_id!)}>{Setup.openOutput}</Quiet>}
          {run.state !== "running" && pending.length > 0 && <Quiet tone="accent" row disabled={isRetrying || !isConnected} onClick={() => setIsAsking(true)}>{Setup.open}</Quiet>}
          {run.state === "failed" && !pending.length && <Quiet tone="accent" row disabled={isRetrying || !isConnected} onClick={() => void retry()}>{Setup.retry}</Quiet>}
          <HGIconButton icon="close" label={Setup.dismiss} onClick={() => setDismissed(keyOf(run))} />
        </div>
      )}
      {notice && (
        <div className="side-setup" role="status">
          <span>{notice}</span>
          <HGIconButton icon="close" label={Setup.dismiss} onClick={() => terminalNotices.set({ [id]: null })} />
        </div>
      )}
      {problem && (
        <div className="side-setup" role="alert">
          <span>{problem}</span>
          <HGIconButton icon="close" label={Setup.dismiss} onClick={() => setProblem(null)} />
        </div>
      )}
      <Sheet open={isAsking} onClose={() => setIsAsking(false)} width={520} label={Actions.runsOnNewCopy}>
        <h2 className="side-shell-title">{Actions.runsOnNewCopy}</h2>
        <p className="side-shell-address">{Actions.trustNote}</p>
        <div className="side-setup-commands">
          <span>{run?.copy_path || session.workspace_path}</span>
          {pending.map((one, index) => (
            <div key={index}>
              <Rule />
              <code>{one.command}</code>
              {one.preview_url && <span>{one.preview_url}</span>}
            </div>
          ))}
        </div>
        <div className="side-shell-sure">
          <Pill onClick={() => setIsAsking(false)}>{Files.cancel}</Pill>
          <Pill filled disabled={!pending.length || !canRun} onClick={() => (setIsAsking(false), void retry(pending.map((one) => one.trust_hash)))}>{Actions.trustRun}</Pill>
        </div>
      </Sheet>
    </>
  );
}
