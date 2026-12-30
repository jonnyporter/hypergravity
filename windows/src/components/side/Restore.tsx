import { useEffect, useState, type ReactNode } from "react";
import { api } from "../../api/client";
import { count, number, shortTime } from "../../model/words";
import { wordsOf } from "../../state/app";
import type { ChatMessage } from "../../types/hypergravity";
import { LinkRow, Pill, Sheet } from "../mac";
import { act } from "./sure";
import { Restore as Words, Screen, Sure } from "./words";

interface Restorable {
  files: Array<{ path: string; change: string }>;
  repos?: Array<{ name: string; error?: string | null }> | null;
}
type Attempt = "looking" | "goingBack" | "undoing";
type Phase =
  | { is: "looking" | "working" | "undone" }
  | { is: "ready" | "done"; answer: Restorable }
  | { is: "failed"; attempt: Attempt; problem: string };

const problemOf = ({ repos }: Restorable) => (repos ?? []).filter((one) => one.error).map((one) => `${one.name}\n${one.error}`).join("\n") || null;

/** "Restores 3 files and removes 1 that was created later." */
function wordsFor({ files }: Restorable): string {
  const removed = files.filter((file) => file.change === "removed").length;
  const back = files.length - removed;
  if (removed === 0) return Screen.labelRestores(count(back, "file"));
  if (back === 0) return Screen.labelRemovesThatCreatedLater(removed, count(removed, "file"));
  return Screen.labelRestoresAndRemovesThatCreatedLater(removed, count(back, "file"), number(removed));
}

/** Which message to go back to, what that changes, and then the way back from there. `RestoreView` on the Mac. */
export function RestoreSheet({ sessionId, messages, messageId, onChanged, onClose }: {
  sessionId: string;
  messages: ChatMessage[];
  /** Left out to choose from the last ones. */
  messageId?: string;
  onChanged: () => void;
  onClose: () => void;
}) {
  const [chosen, setChosen] = useState(messageId ?? null);
  const own = messages.filter((one) => one.role === "user" || one.role === "steer").slice(-12).reverse();
  return (
    <Sheet open onClose={onClose} label={Words.name}>
      {chosen ? (
        <Steps sessionId={sessionId} messageId={chosen} message={messages.find((one) => one.id === chosen)?.content ?? ""} onChanged={onChanged} onClose={onClose} />
      ) : (
        <>
          <Ask title={Words.name} text={own.length === 0 ? Screen.labelNoMessagesYetSoThereIsNothing : Screen.labelChooseAMessageToPreviewRestoringFiles} />
          <div className="side-restore-list">
            {own.map((one) => (
              <LinkRow key={one.id} title={<span className="side-one-line">{one.content || Words.image}</span>} note={shortTime(one.created_at)} onOpen={() => setChosen(one.id)} />
            ))}
          </div>
          <Answers>
            <Pill onClick={onClose}>{Screen.labelCancel}</Pill>
          </Answers>
        </>
      )}
    </Sheet>
  );
}

function Steps({ sessionId, messageId, message, onChanged, onClose }: { sessionId: string; messageId: string; message: string; onChanged: () => void; onClose: () => void }) {
  const [phase, setPhase] = useState<Phase>({ is: "looking" });
  const run = async (attempt: Attempt, work: () => Promise<Record<string, unknown> | undefined>) => {
    const before = phase;
    if (attempt !== "looking") setPhase({ is: "working" });
    try {
      const answer = (await work()) as Restorable | undefined;
      if (!answer) return setPhase(before);
      const problem = problemOf(answer);
      // One that worked in part still needs its way back.
      if (problem && (attempt !== "goingBack" || answer.files.length === 0)) setPhase({ is: "failed", attempt, problem });
      else setPhase(attempt === "undoing" ? { is: "undone" } : { is: attempt === "looking" ? "ready" : "done", answer });
    } catch (error) {
      setPhase({ is: "failed", attempt, problem: wordsOf(error) });
    }
    if (attempt !== "looking") onChanged();
  };
  const restore = (to: string, title: string) => act({ title, confirmLabel: Words.name }, (code) => api.restoreSession(sessionId, to, code));
  const undo = () => void run("undoing", () => restore("undo", Screen.labelUndo));
  useEffect(() => void run("looking", () => api.getSessionRestore(sessionId, messageId)), [sessionId, messageId]);

  const { title, note, close } = saysOf(phase);
  return (
    <>
      <Ask title={title} text={note} />
      {phase.is === "ready" && (
        <>
          <p className="side-restore-message">{message || Words.image}</p>
          {phase.answer.files.length > 0 && <Files answer={phase.answer} />}
        </>
      )}
      {close && (
        <Answers>
          <Pill onClick={onClose}>{close}</Pill>
          {phase.is === "ready" && phase.answer.files.length > 0 && <Pill filled onClick={() => void run("goingBack", () => restore(messageId, Words.question))}>{Sure.review}</Pill>}
          {phase.is === "done" && <Pill icon="undo" onClick={undo}>{Screen.labelUndo}</Pill>}
          {phase.is === "failed" && phase.attempt === "undoing" && <Pill onClick={undo}>{Screen.labelTryAgain}</Pill>}
        </Answers>
      )}
    </>
  );
}

function saysOf(phase: Phase): { title: string; note: string; close?: string } {
  switch (phase.is) {
    // Nothing is asked before it is known whether there is something to ask.
    case "looking": return { title: Words.name, note: Words.looking, close: Screen.labelCancel };
    case "working": return { title: Words.working, note: Words.workingNote };
    case "undone": return { title: Words.undone, note: Words.undoneNote, close: Screen.labelDone };
    case "ready":
      return phase.answer.files.length === 0
        ? { title: Words.nothing, note: Words.nothingNote, close: Screen.labelDone }
        : { title: Words.question, note: Words.before, close: Screen.labelCancel };
    case "done": {
      const problem = problemOf(phase.answer);
      return problem ? { title: Words.partial, note: problem, close: Screen.labelClose } : { title: Words.done, note: Words.doneNote, close: Screen.labelDone };
    }
    case "failed":
      return { title: { looking: Words.couldNotLook, goingBack: Words.couldNotRestore, undoing: Words.couldNotUndo }[phase.attempt], note: phase.problem, close: Screen.labelClose };
  }
}

function Files({ answer }: { answer: Restorable }) {
  return (
    <>
      <p className="side-restore-words">{wordsFor(answer)}</p>
      <ul className="side-restore-files">
        {answer.files.slice(0, 7).map((file) => (
          <li key={file.path}>
            <code className="side-path"><bdi>{file.path}</bdi></code>
            <span className={file.change === "removed" ? "is-bad" : undefined}>{file.change === "removed" ? Screen.labelWillBeRemoved : Screen.labelWillBeRestored}</span>
          </li>
        ))}
        {answer.files.length > 7 && <li>{`and ${number(answer.files.length - 7)} more`}</li>}
      </ul>
      <p className="side-note">{Screen.labelCommitsAndConversationStayUnchangedYouCan}</p>
    </>
  );
}

function Ask({ title, text }: { title: string; text: string }) {
  return (
    <div className="mac-ask">
      <h2>{title}</h2>
      <p>{text}</p>
    </div>
  );
}

const Answers = ({ children }: { children: ReactNode }) => <div className="mac-ask-answers">{children}</div>;
