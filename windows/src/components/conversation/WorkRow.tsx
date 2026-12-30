import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { clock } from "../../model/words";
import { HGDiscButton, StatusMark } from "../Icons";
import { Pill, Quiet } from "../mac";
import { names } from "../side/parts";
import { filledOf, type RowChoice, type WorkRow } from "./row";
import "../../styles/conversation.css";

/** Words with code between backticks. */
export function Marked({ text }: { text: string }) {
  return text.split(/(`[^`]*`)/).map((part, index) => (index % 2 ? <code key={index}>{part.slice(1, -1)}</code> : part));
}

/** How long something has been under way. */
export function RunningClock({ since }: { since: number }) {
  const [, tick] = useState(0);
  useEffect(() => {
    const timer = window.setInterval(() => tick((count) => count + 1), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return <time className="talk-clock">{clock(Math.max(0, (Date.now() - since) / 1000))}</time>;
}

/** A press right after a button appeared was meant for what stood there before. */
const DELAY = 600;

/**
 * The row above the message box: how the session stands and the one thing to do about it. While something is under way
 * it keeps to one line, so that nothing moves when the words change.
 */
export function WorkRowView({ row, subject = "", isInReach = true, isRunning = false, isReady = () => true, stopsBelow = false, isWhole = false, onOpen, onChoose }: {
  row: WorkRow;
  /** What the buttons are about, where the same ones can mean something else. */
  subject?: string;
  isInReach?: boolean;
  isRunning?: boolean;
  isReady?: (choice: RowChoice) => boolean;
  /** The round button of the message box stops it, so it isn't offered twice. */
  stopsBelow?: boolean;
  /** A question is read in full where it is answered. */
  isWhole?: boolean;
  /** Shows more than the sentence says. */
  onOpen?: () => void;
  onChoose: (choice: RowChoice) => void;
}) {
  const filled = filledOf(row);
  const key = [subject, row.next?.do, ...row.also.map((one) => one.do)].join(" ");
  const armed = useRef<string | null>(null);
  useEffect(() => {
    armed.current = null;
    const timer = window.setTimeout(() => (armed.current = key), DELAY);
    return () => window.clearTimeout(timer);
  }, [key]);

  // The buttons go below where the words would get too narrow beside them.
  const line = useRef<HTMLDivElement>(null);
  const acts = useRef<HTMLDivElement>(null);
  const [isTall, setIsTall] = useState(false);
  useLayoutEffect(() => {
    const look = () => setIsTall((line.current?.clientWidth ?? 0) - (acts.current?.scrollWidth ?? 0) - 12 < 200 && Boolean(acts.current?.childElementCount));
    look();
    const watch = new ResizeObserver(look);
    if (line.current) watch.observe(line.current);
    return () => watch.disconnect();
  }, [key]);

  const button = (choice: RowChoice, look: (props: { disabled: boolean; onClick: () => void; children: ReactNode }) => ReactNode) =>
    look({ disabled: !isInReach || isRunning || !isReady(choice), onClick: () => armed.current === key && onChoose(choice), children: choice.title });
  // Stopping can do no harm, so it needs no moment to arm.
  const stop = (choice: RowChoice) => (
    <HGDiscButton key="stop" icon="stop" size={24} filled={false} label="Stop current action" disabled={!isInReach || isRunning || !isReady(choice)} onClick={() => onChoose(choice)} />
  );
  const words = (
    <>
      <StatusMark kind={row.mark} size={14} />
      <span>
        <span className={names("talk-row-title", isWhole && "is-whole")}>
          <Marked text={row.line} />
          {row.since !== undefined && <RunningClock since={row.since} />}
        </span>
        {(row.note ?? row.when) && <small><Marked text={(row.note ?? row.when)!} /></small>}
      </span>
    </>
  );
  return (
    <div className="talk-row" role="status">
      <div ref={line} className={names("talk-row-line", isTall && "is-tall")}>
        {onOpen ? <button type="button" className={names("talk-row-words", `is-${row.mark}`)} title="Shows full details" onClick={onOpen}>{words}</button> : <div className={names("talk-row-words", `is-${row.mark}`)}>{words}</div>}
        <div ref={acts} className="talk-row-acts">
          {[...row.also].reverse().map((choice) =>
            choice.do === "stop" ? stop(choice) : (
              <span key={choice.do} title={choice.do === "always_allow" ? "“Always here” allows only this exact command in this project." : undefined}>
                {button(choice, (props) => <Quiet tone="ink" {...props} />)}
              </span>
            )
          )}
          {row.next && !filled && !(stopsBelow && row.next.do === "stop") && (row.next.do === "stop" ? <span className="is-over-round">{stop(row.next)}</span> : button(row.next, (props) => <Quiet tone="accent" {...props} />))}
          {filled && button(filled, (props) => <Pill filled {...props} />)}
        </div>
      </div>
    </div>
  );
}
