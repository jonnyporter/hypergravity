import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client";
import { APP_EVENTS, closeThisWindow, goTo, onEvent } from "../api/native";
import { useLive } from "../components/conversation/live";
import { StatusMark } from "../components/Icons";
import { MarkdownContent } from "../components/MarkdownContent";
import { ProblemLine, Quiet } from "../components/mac";
import { nameOf } from "../model/words";
import { app, startApp, useApp, wordsOf } from "../state/app";
import { draftOf, putDraftOf } from "../state/drafts";
import { startFolder, suggestedWorker, workerParts } from "../state/start";
import { GrowingField, PanelFrame, useEscape } from "./PanelFrame";

const DRAFT = "quick:question";
/** `ConversationDisplay.questionFolder`: a question that needs no folder. */
const QUESTION = "hypergravity://question";

/** One question from any app. It runs as an ordinary session in the mode Ask, which reads files and changes nothing. */
export default function QuickPanel() {
  useEffect(startApp, []);
  useEscape();
  const [text, setText] = useState(() => draftOf(DRAFT));
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [isStarting, setIsStarting] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [focus, setFocus] = useState(1);
  const folder = useApp((state) => state.sessions.find((one) => one.id === sessionId)?.workspace_path);

  const write = (words: string) => {
    setText(words);
    putDraftOf(DRAFT, words);
  };

  // An answer that is still being written stays. Otherwise it starts over.
  const open = useRef<() => void>(() => {});
  open.current = () => {
    if (sessionId && !app.get().sessions.find((one) => one.id === sessionId)?.is_active) setSessionId(null);
    setProblem(null);
    setFocus((now) => now + 1);
  };
  useEffect(() => onEvent(APP_EVENTS.panelShown, () => open.current()), []);

  const [send, setSend] = useState<{ words: string; number: number } | null>(null);
  const ask = async () => {
    const question = text.trim();
    if (!question || isStarting) return;
    setProblem(null);
    if (sessionId) {
      write("");
      setSend((last) => ({ words: question, number: (last?.number ?? 0) + 1 }));
      return;
    }
    setIsStarting(true);
    try {
      const { status, agents } = app.get();
      const session = await api.createSession({
        workspace_path: status?.work_without_project ? QUESTION : startFolder() || undefined,
        ...workerParts(suggestedWorker(), agents),
        agent_mode: "ask",
        sandbox_policy: "read_only",
        reasoning_effort: "low",
        first_words: question.slice(0, 200),
      });
      await api.sendSessionMessage(session.id, { content: question });
      setSessionId(session.id);
      write("");
    } catch (error) {
      setProblem(wordsOf(error));
    } finally {
      setIsStarting(false);
    }
  };

  const showsFolder = folder && !folder.startsWith("hypergravity://");
  return (
    <PanelFrame width={620} label="Quick question" className="hg-quick">
      <div className="hg-quick-field">
        <GrowingField text={text} label={sessionId ? "Follow up" : "Ask a question"} most={120} focus={focus} onChange={write} onSend={() => void ask()} />
        {isStarting && <StatusMark kind="working" size={14} />}
      </div>
      {problem && (
        <div className="hg-quick-problem">
          <ProblemLine text={problem} onClose={() => setProblem(null)} />
        </div>
      )}
      {sessionId && <Answer key={sessionId} id={sessionId} send={send} />}
      <footer className="hg-quick-foot">
        <span>{showsFolder ? `In ${nameOf(folder)}. Makes no changes.` : "Makes no changes."}</span>
        {sessionId && (
          <Quiet
            icon="outside"
            onClick={() => {
              void closeThisWindow();
              void goTo({ to: "session", id: sessionId });
            }}
          >
            Open in window
          </Quiet>
        )}
      </footer>
    </PanelFrame>
  );
}

/** The last answer, as it is written. */
function Answer({ id, send }: { id: string; send: { words: string; number: number } | null }) {
  const [live, state] = useLive(id);
  const box = useRef<HTMLDivElement>(null);
  const done = useRef(send?.number ?? 0);
  useEffect(() => {
    if (!send || send.number === done.current) return;
    done.current = send.number;
    void live.send({ content: send.words, images: [] });
  }, [live, send]);

  const answer = useMemo(() => state.messages.findLast((one) => one.role === "assistant" && one.content !== "")?.content ?? "", [state.messages]);
  const isActive = state.state !== "idle";
  const problem = state.problem ?? state.lastRun?.detail;
  useEffect(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [answer, isActive, problem]);
  return (
    <div ref={box} className="hg-quick-answer" tabIndex={0} aria-live="polite">
      {isActive && (!answer || state.state !== "streaming") && (
        <p className="hg-quick-working">
          <StatusMark kind="working" size={14} /> Working
        </p>
      )}
      {answer && <MarkdownContent content={answer} />}
      {problem && <p className="is-bad">{problem}</p>}
    </div>
  );
}
