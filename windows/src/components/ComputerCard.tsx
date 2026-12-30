import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api } from "../api/client";
import { reviewLines, standingOf, type ComputerQuestion } from "../model/computer";
import type { ApprovalDecision, ApprovalRequest } from "../types/hypergravity";
import { Pill, Rule, Sheet } from "./mac";
import "../styles/computer.css";

const READY_AFTER = 600;

export interface ComputerCardProps {
  approval: ApprovalRequest;
  question: ComputerQuestion;
  /** Everything the session asks now, so that an old yes can't be pressed. */
  pending: ApprovalRequest[];
  isSending?: boolean;
  /** In the Slingshot panel: little room, and the buttons always in sight. */
  compact?: boolean;
  issue?: string | null;
  disabled?: boolean;
  onDecide: (decision: ApprovalDecision) => void;
}

/** A question about work in another app, with everything that a yes would do. */
export function ComputerCard({ approval, question, pending, isSending = false, compact = false, issue, disabled = false, onDecide }: ComputerCardProps) {
  const [isReady, setIsReady] = useState(false);
  const [hidesSome, setHidesSome] = useState(false);
  const scroll = useRef<HTMLDivElement>(null);
  const standing = standingOf(approval, pending);
  const key = approval.id + approval.arguments_json;

  // A button that has just appeared is not pressed by a click meant for something else.
  useEffect(() => {
    setIsReady(false);
    const timer = window.setTimeout(() => setIsReady(true), READY_AFTER);
    return () => window.clearTimeout(timer);
  }, [key]);

  useLayoutEffect(() => {
    const box = scroll.current;
    if (!compact || !box) return;
    const look = () => setHidesSome(box.scrollHeight > box.clientHeight + 1);
    const watch = new ResizeObserver(look);
    watch.observe(box);
    if (box.firstElementChild) watch.observe(box.firstElementChild);
    look();
    return () => watch.disconnect();
  }, [compact, key]);

  const context = (
    <>
      {question.window && <p className="hg-computer-window">{question.window}</p>}
      {question.picture && <ComputerPicture sessionId={approval.session_id} name={question.picture} frame={question.frame} />}
    </>
  );
  const details = (
    <div className="hg-computer-details">
      {issue && <p className="is-bad">{issue}</p>}
      {question.text && <p>{question.text}</p>}
      {!compact && context}
      {(compact ? reviewLines(question) : question.lines).map((line, index) => (
        <div key={index} className="hg-computer-line">
          {line.name && <span>{line.name}</span>}
          <p>{line.value}</p>
        </div>
      ))}
      {compact && context}
      {question.read && (
        // What others wrote is shown as plain text, without links or pictures.
        <div className="hg-computer-read">
          <span>What the agent read</span>
          <p>{question.read}</p>
          {question.readTexts.map((one, index) => (
            <p key={index} className="is-cut">
              {one.source}: {one.text}
            </p>
          ))}
        </div>
      )}
    </div>
  );

  return (
    <section className={`hg-computer-card${compact ? " is-compact" : ""}`} aria-label={question.title}>
      <h3 title={question.title}>{question.title}</h3>
      {compact ? (
        <>
          {question.kind !== "app" && <Rule />}
          <div ref={scroll} className="hg-computer-scroll" tabIndex={hidesSome ? 0 : undefined}>
            {details}
          </div>
          {hidesSome && <p className="hg-computer-note">Scroll to review details</p>}
        </>
      ) : (
        details
      )}
      {standing === "changed" && <p className="hg-computer-note is-bad">This changed. Review it again.</p>}
      <div className="hg-computer-choices">
        {question.choices.map((choice) => (
          <Pill
            key={choice.decision}
            filled={choice.isFilled}
            disabled={disabled || !isReady || isSending || standing !== "open"}
            onClick={() => onDecide(choice.decision)}
          >
            {choice.words}
          </Pill>
        ))}
      </div>
    </section>
  );
}

/** A picture of a window. It is only held in memory and loaded when it is looked at. */
export function ComputerPicture({ sessionId, name, frame, arrived = false }: { sessionId: string; name: string; frame?: ComputerQuestion["frame"]; arrived?: boolean }) {
  const [source, setSource] = useState<string | null>(null);
  const [hasLooked, setHasLooked] = useState(false);
  const [isLarge, setIsLarge] = useState(false);

  useEffect(() => {
    let isOver = false;
    setHasLooked(false);
    api
      .getSessionComputerPicture(sessionId, name)
      .then((picture) => !isOver && setSource(`data:${picture.mime_type};base64,${picture.data_base64}`))
      .catch(() => !isOver && setSource(null))
      .finally(() => !isOver && setHasLooked(true));
    return () => {
      isOver = true;
    };
  }, [sessionId, name, arrived]);

  if (!source) return hasLooked ? <p className="hg-computer-window">The image is no longer available.</p> : null;
  const label = frame ? "Image of the window. The target is marked." : "Image of the window";
  const picture = (
    <span className="hg-computer-marked">
      <img src={source} alt="" />
      {frame && (
        <span style={{ left: `${frame.x * 100}%`, top: `${frame.y * 100}%`, width: `${frame.width * 100}%`, height: `${frame.height * 100}%` }} />
      )}
    </span>
  );
  return (
    <>
      <button type="button" className="hg-computer-picture" aria-label={label} title="Shows a larger image" onClick={() => setIsLarge(true)}>
        {picture}
      </button>
      <Sheet open={isLarge} label={label} width={1000} padding={16} onClose={() => setIsLarge(false)}>
        <div className="hg-computer-large">{picture}</div>
      </Sheet>
    </>
  );
}
