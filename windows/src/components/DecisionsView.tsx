import { Fragment, useEffect, useRef, type ReactNode } from "react";
import { number } from "../model/words";
import { refresh, useApp } from "../state/app";
import { onCommand } from "../state/keymap";
import { closeDecisions } from "../state/window";
import { MUST_READ_CHANGES, nextOf, REVIEW, summaryOf, type Decision } from "./decisions/queue";
import { useDecisions, type Decisions } from "./decisions/useDecisions";
import { HGDiscButton, HGIconButton, StatusMark } from "./Icons";
import { Pill, Quiet, Rule } from "./mac";
import { TopBar } from "./TopBar";
import "../styles/rules.css";

const FIELDS = "input, textarea, select, [contenteditable=true]";
const OVERLAYS = "[role=dialog], [role=menu], [popover]:popover-open";

/** Approvals, questions and held steps, one after another. */
export function DecisionsView({ sessions }: { sessions?: string[] }) {
  const isConnected = useApp((state) => state.isConnected);
  const model = useDecisions(sessions, isConnected);
  const page = useRef<HTMLDivElement>(null);
  const latest = useRef(model);
  latest.current = model;

  useEffect(() => {
    page.current?.focus({ preventScroll: true });
    return () => void refresh();
  }, []);
  useEffect(() => {
    const ends = [onCommand("dictate", () => latest.current.voice()), onCommand("readAloud", () => latest.current.read())];
    return () => ends.forEach((end) => end());
  }, []);
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      const isHere = target === document.body || page.current?.contains(target);
      if (event.defaultPrevented || event.repeat || event.isComposing || event.ctrlKey || event.altKey || event.metaKey || event.shiftKey) return;
      if (!isHere || target?.closest(FIELDS) || document.querySelector(OVERLAYS)) return;
      // Somebody who came to a button with Tab presses it.
      if (event.key === " " && target?.matches("button:focus-visible")) return;
      if (answerKey(event.key, latest.current)) event.preventDefault();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, []);

  const { queue, current, problem } = model;
  const next = nextOf(queue);
  return (
    <div className="hg-column-page">
      <TopBar>
        <h1 className="dc-title" data-tauri-drag-region>
          Decisions
        </h1>
        <HGIconButton icon="close" label="Close" style={{ marginLeft: "auto" }} onClick={closeDecisions} />
      </TopBar>
      <div className="rl-scroll">
        <div className="dc-cards" ref={page} tabIndex={-1}>
          {problem && (
            <>
              <p className="is-bad" role="alert">
                {problem}
              </p>
              <Quiet tone="accent" onClick={() => void model.refresh()}>
                Try again
              </Quiet>
            </>
          )}
          {model.isBusy && (
            <div className="dc-busy" role="status">
              <StatusMark kind="working" size={20} working />
              Checking for decisions
            </div>
          )}
          {current ? (
            <>
              <p className="is-muted">{summaryOf(queue)}</p>
              <Rule />
              <div className="dc-place is-muted">
                <p>{current.projectLabel}</p>
                {queue.items.length > 1 && (
                  <p>
                    {number(queue.at + 1)} of {number(queue.items.length)}
                  </p>
                )}
              </div>
              <h2 className="dc-headline">{current.title}</h2>
              <Card item={current} model={model} />
              {next.shown.length > 0 && (
                <>
                  <Rule />
                  <h3 className="is-muted">Up next</h3>
                  {next.shown.map((item) => (
                    <p key={item.id} className="dc-next" title={item.title}>
                      {item.title}
                    </p>
                  ))}
                  {next.more > 0 && <p>and {number(next.more)} more</p>}
                </>
              )}
            </>
          ) : (
            !model.isBusy && !problem && <p>Nothing waiting for you</p>
          )}
        </div>
      </div>
    </div>
  );
}

function answerKey(key: string, model: Decisions): boolean {
  const { current } = model;
  if (!current || !model.isReady || model.isBusy) return false;
  const pressed = key.toLowerCase();
  if (key === "Escape") closeDecisions();
  else if (key === "ArrowLeft") model.move(true);
  else if (key === "ArrowRight" || pressed === "s") model.move();
  else if (key === " " || pressed === "r") model.read();
  else if (pressed === "v") model.voice();
  else if (pressed === "l") model.choose("later");
  else if (pressed === "y") {
    if (!current.canDecide || !current.actions.some((action) => action.name === "allow")) return false;
    model.choose("allow");
  } else if (pressed === "n") {
    const refusal = current.actions.find((action) => action.name === "refuse" || action.name === "deny");
    if (!refusal) return false;
    model.choose(refusal.name);
  } else if (["1", "2", "3"].includes(key)) {
    const option = current.isQuestion ? current.options[Number(key) - 1] : undefined;
    if (!option) return false;
    model.reply(option);
  } else return false;
  return true;
}

function Card({ item, model }: { item: Decision; model: Decisions }) {
  const field = useRef<HTMLTextAreaElement>(null);
  const isLocked = !model.isReady || model.isBusy;
  const canRefuse = (name: string) => ["refuse", "deny", "stop"].includes(name);
  const isAnswered = item.canDecide && item.isQuestion;
  const send = () => {
    if (model.answer.trim()) model.reply(model.answer, true);
  };
  return (
    <>
      <p>{marked(item.line)}</p>
      {item.proof.text && !item.line.includes(item.proof.text) && <p className="dc-mono">{item.proof.text}</p>}
      {item.proof.note && <p className="is-muted">{item.proof.note}</p>}
      {item.mustRead && <p className={item.mustRead === MUST_READ_CHANGES ? "is-muted" : "is-bad"}>{item.mustRead}</p>}
      {model.confirmation && <p role="status">{model.confirmation}</p>}
      <fieldset className="dc-controls" disabled={isLocked}>
        {isAnswered ? (
          <>
            {item.options.map((option, index) => (
              <Pill key={option} filled={index === 0} onClick={() => model.reply(option)}>
                {option}
              </Pill>
            ))}
            {item.allowsOwnAnswer && (
              <div className="dc-answer">
                <textarea
                  ref={field}
                  rows={1}
                  aria-label="Answer"
                  placeholder="Answer"
                  value={model.answer}
                  onChange={(event) => model.setAnswer(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.nativeEvent.isComposing) return;
                    if (event.key === "Enter" && !event.shiftKey) {
                      event.preventDefault();
                      send();
                    } else if (event.key === "Escape") {
                      event.preventDefault();
                      event.currentTarget.closest<HTMLElement>(".dc-cards")?.focus({ preventScroll: true });
                    }
                  }}
                />
                <HGDiscButton icon="send" label="Send" filled={item.options.length === 0} disabled={isLocked || !model.answer.trim()} onClick={send} />
              </div>
            )}
          </>
        ) : (
          <div className="dc-row is-close">
            {(!item.canDecide || item.actions.length === 0) && (
              <Pill filled onClick={() => model.choose("review")}>
                {REVIEW}
              </Pill>
            )}
            {item.actions.map(
              (action, index) =>
                (item.canDecide || canRefuse(action.name)) && (
                  <Pill key={action.name} filled={item.canDecide && index === 0 && !action.isQuiet} onClick={() => model.choose(action.name)}>
                    {action.title}
                  </Pill>
                )
            )}
          </div>
        )}
        <div className="dc-row">
          {item.sessionID && (
            <Quiet tone="accent" onClick={() => model.choose("later")}>
              Later
            </Quiet>
          )}
          {model.queue.items.length > 1 && (
            <Quiet tone="accent" onClick={() => model.move()}>
              Put aside
            </Quiet>
          )}
          {item.canDecide && (item.actions.length > 0 || item.isQuestion) && (
            <Quiet tone="accent" onClick={() => model.choose("review")}>
              {item.isRuleStep ? REVIEW : "Open session"}
            </Quiet>
          )}
        </div>
        <div className="dc-row">
          <Quiet tone="accent" icon="speak" onClick={model.read}>
            {model.isReading ? "Stop reading" : "Read aloud"}
          </Quiet>
          <Quiet tone="accent" icon="dictate" onClick={model.voice}>
            {model.isListening ? "Listening for your answer" : "Answer by voice"}
          </Quiet>
        </div>
      </fieldset>
    </>
  );
}

/** Commands in the line are set as code, not between signs. A mark without a second one is only a character. */
function marked(line: string): ReactNode {
  const parts = line.split("`");
  if (parts.length < 3 || parts.length % 2 === 0) return line;
  return parts.map((part, index) => <Fragment key={index}>{index % 2 ? <code>{part}</code> : part}</Fragment>);
}
