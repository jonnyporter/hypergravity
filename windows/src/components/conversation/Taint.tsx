import { useState } from "react";
import { api } from "../../api/client";
import { wordsOf } from "../../state/app";
import { modeOf } from "../../state/start";
import type { ApprovalRequest, SessionSummary, Work } from "../../types/hypergravity";
import { cutMiddle } from "../composer/choices";
import { ProblemLine, Quiet } from "../mac";
import { act } from "../side/sure";
import type { Live } from "./live";
import { approvalLine, approvalText } from "./stepWords";
import { Marked } from "./WorkRow";

/** Where words from outside came from, short enough for a sentence. */
function hostOf(source: string): string {
  const plain = source.trim();
  if (plain.startsWith("file:")) return plain.slice(5).split(/[\\/]/).at(-1) ?? "";
  try {
    const url = new URL(plain);
    return /^https?:$/.test(url.protocol) && url.hostname ? url.hostname : plain;
  } catch {
    return plain;
  }
}

/** Lets commands follow the mode of the session again after it has read text from outside. */
export function useResetCare(live: Live): { isBusy: boolean; problem: string | null; reset: () => void; dismiss: () => void } {
  const [isBusy, setIsBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const reset = () => {
    setIsBusy(true);
    setProblem(null);
    act({ title: "Restore session mode?", confirmLabel: "Restore mode" }, (code) => api.resetSessionCare(live.id, code))
      .then((answer) => answer && live.take(answer), (error) => setProblem(wordsOf(error)))
      .finally(() => setIsBusy(false));
  };
  return { isBusy, problem, reset, dismiss: () => setProblem(null) };
}

/** Said only in Confirm: there, commands that were allowed for good ask again after outside text. */
export function TaintBanner({ session, work, isInReach, care }: { session: SessionSummary; work: Work | null; isInReach: boolean; care: ReturnType<typeof useResetCare> }) {
  const sources = [...new Set((work?.outside_read ?? []).map(hostOf).filter(Boolean))];
  if (!sources.length || modeOf(session) !== "confirm") return null;
  return (
    <div className="talk-band">
      <div className="talk-taint">
        <div>
          <p>Read outside text from {cutMiddle(sources[0], 40)}{sources.length > 1 ? ` and ${sources.length - 1} more` : ""}. Every command now asks for approval.</p>
          {session.agent_id !== "local" && <small>Commands already started by this agent may finish.</small>}
        </div>
        <Quiet tone="accent" row disabled={!isInReach || care.isBusy} onClick={care.reset}>Restore mode</Quiet>
      </div>
      {care.problem && <ProblemLine text={care.problem} onClose={care.dismiss} />}
    </div>
  );
}

const MOST = 60;

/** A short warning above an approval that comes after outside text. */
export function ApprovalTaintLine({ source, approval, isDisabled, onReset }: { source: string; approval: ApprovalRequest; isDisabled: boolean; onReset: () => void }) {
  const host = hostOf(source);
  if (!host) return null;
  const line = approvalLine(approvalText(approval));
  const action = line.charAt(0).toLowerCase() + line.slice(1);
  const room = MOST - "After reading : ".length;
  const place = cutMiddle(host, Math.max(1, room - Math.min(action.length, Math.floor(room / 2))));
  const left = MOST - "After reading : ".length - place.length;
  const words = action.length > left ? `${action.slice(0, left - 1).replace(/`([^`]*)$/, "$1").trimEnd()}…` : action;
  return (
    <div className="talk-taint-line">
      <p><Marked text={`After reading ${place}: ${words}`} /></p>
      <Quiet disabled={isDisabled} onClick={onReset}>Restore mode</Quiet>
    </div>
  );
}
