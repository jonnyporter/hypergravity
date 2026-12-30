import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { number } from "../../model/words";
import { draftOf, putDraftOf } from "../../state/drafts";
import { openFile, win } from "../../state/window";
import { editDraft } from "../composer/draft";
import { Chevron, Pill, Quiet, Rule } from "../mac";
import { names } from "../side/parts";
import type { Live, LiveState } from "./live";
import "../../styles/conversation.css";

interface Point {
  id: string;
  /** The person's own words. */
  quote: string;
  answer?: string;
  note?: string;
  path?: string;
  line?: number | null;
  /** The name of a check, or "reply" for the answer itself. */
  place?: string;
  set_aside?: boolean;
}

export interface AskedAnswer {
  asked?: {
    state?: string;
    agent_name?: string;
    is_stale?: boolean;
    problem?: string;
    points?: Point[];
    extra?: Array<{ path: string; text: string }>;
    verdict?: { kind: string; total: number; missing: number } | null;
    /** The points that are still to be finished. */
    open?: string[];
  } | null;
  with?: { name: string } | null;
}

interface Shown {
  line: string;
  needsALook?: boolean;
  isRunning?: boolean;
  check?: string;
  reader?: string;
}

function shownOf({ asked, with: reader }: AskedAnswer): Shown | null {
  const by = reader ? `Checks with ${reader.name}` : undefined;
  if (!asked || asked.state === "cancelled") return reader ? { line: "Not checked against what you asked for", check: "Check it", reader: by } : null;
  if (asked.state === "running") return { line: `Checking with ${asked.agent_name ?? ""}`, isRunning: true };
  const again = reader ? { check: "Look again", reader: by } : {};
  if (asked.state === "failed") return { line: asked.problem || "Couldn’t check the work.", needsALook: true, ...again };
  const { kind, missing = 0, total = 0 } = asked.verdict ?? {};
  const lines: Record<string, string> = {
    all_there: "Everything you asked for is done",
    settled: "Nothing left to finish",
    missing: total === 1 ? "What you asked for is missing" : `${number(missing)} of ${number(total)} points missing`,
    unclear: "Couldn’t check everything",
  };
  return { line: lines[kind ?? ""] ?? "No clear points to check", needsALook: kind === "missing", ...(asked.is_stale ? again : {}) };
}

const MARKS: Record<string, string> = { done: "Done", partly: "Partly done", missing: "Missing" };

/** Under the facts of finished work: what was asked for, in the person's own words, and what became of it. */
export function AskedLine({ live, state }: { live: Live; state: LiveState }) {
  const answer = state.asked;
  const [isOpen, setIsOpen] = useState(false);
  const isWorking = state.state !== "idle";
  const run = (call: Promise<unknown>) => void call.then((next) => live.set({ asked: next as AskedAnswer }), () => {});
  useEffect(() => {
    if (isWorking || state.connection !== "connected") return;
    run(api.getSessionAsked(live.id));
  }, [live.id, isWorking, state.connection]);
  const shown = answer && !isWorking ? shownOf(answer) : null;
  if (!answer || !shown) return null;
  const { points = [], extra = [], open = [], is_stale: isStale = false } = answer.asked?.state === "running" || answer.asked?.state === "failed" ? {} : (answer.asked ?? {});
  const hasList = points.length > 0 || extra.length > 0;
  const finish = () => {
    const lines = points.filter((one) => open.includes(one.id)).map((one) => `- “${one.quote}”${one.note ? ` (${one.note})` : ""}`);
    const words = ["Finish what’s missing from what I asked for:", ...lines].join("\n");
    putDraftOf(live.id, editDraft(draftOf(live.id), ({ prompt }) => ({ prompt: prompt ? `${prompt}\n\n${words}` : words })));
    setIsOpen(false);
    win.set((now) => ({ focus: now.focus + 1 }));
  };
  return (
    <section className="talk-held">
      <div className="talk-held-head">
        {hasList ? (
          <button type="button" className={names(shown.needsALook && "is-open-point")} aria-expanded={isOpen} onClick={() => setIsOpen(!isOpen)}>{shown.line}<Chevron to={isOpen ? "up" : "down"} width={7} /></button>
        ) : (
          <span className={names(shown.needsALook && "is-open-point")} role="status">{shown.line}</span>
        )}
        {shown.isRunning ? <Quiet row icon="stop" onClick={() => run(api.stopSessionAsked(live.id))}>Stop</Quiet> : shown.check && <Quiet row tone="ink" onClick={() => run(api.checkSessionAsked(live.id))}>{shown.check}</Quiet>}
      </div>
      {isStale && <small>Checked before the latest changes</small>}
      {shown.reader && <small>{shown.reader}</small>}
      {isOpen && hasList && (
        <>
          <div className="talk-held-list">
            {points.map((point) => (
              <div key={point.id}>
                <Rule />
                <small className={names(!point.set_aside && ["missing", "partly"].includes(point.answer ?? "") && "is-bad")}>{point.set_aside ? "Skipped" : (MARKS[point.answer ?? ""] ?? "Can’t tell")}</small>
                <p className={names(point.set_aside && "is-aside")}>“{point.quote}”</p>
                {point.note && <small>{point.note}</small>}
                <div>
                  {point.path ? (
                    <Quiet row onClick={() => openFile({ path: point.path!, line: point.line ?? undefined })}>{point.line ? `${point.path}:${point.line}` : point.path}</Quiet>
                  ) : (
                    point.place && <small>{point.place === "reply" ? "In the reply" : point.place}</small>
                  )}
                  {point.set_aside ? (
                    <Quiet row onClick={() => run(api.setSessionAskedFine(live.id, point.id, false))}>Include again</Quiet>
                  ) : (
                    point.answer !== "done" && !isStale && <Quiet row onClick={() => run(api.setSessionAskedFine(live.id, point.id, true))}>Skip</Quiet>
                  )}
                </div>
              </div>
            ))}
            {extra.length > 0 && (
              <div>
                <Rule />
                <small>Changed, though you didn’t ask</small>
                {extra.map((one) => <p key={one.path} className="is-file"><code title={one.path}><bdi>{one.path}</bdi></code>{one.text && <small>{one.text}</small>}</p>)}
              </div>
            )}
          </div>
          {!isStale && open.length > 0 && <Pill filled onClick={finish}>Finish what’s missing</Pill>}
        </>
      )}
    </section>
  );
}
