import { useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { wordsOf } from "../../state/app";
import type { ChatMessage } from "../../types/hypergravity";
import { keysIn } from "../composer/keyFinder";
import { HGDiscButton, HGIconButton } from "../Icons";
import { Pill } from "../mac";
import { GrowingField } from "../side/parts";
import type { Quote } from "./quotes";
import "../../styles/conversation.css";

/** The text of an answer, to pick the words that the next message is about. */
export function QuoteSheet({ message, onQuote, onClose }: { message: ChatMessage; onQuote: (quote: Quote) => void; onClose: () => void }) {
  const text = useRef<HTMLDivElement>(null);
  const [words, setWords] = useState("");
  useEffect(() => {
    const look = () => {
      const chosen = window.getSelection();
      setWords(chosen && text.current?.contains(chosen.anchorNode) && text.current.contains(chosen.focusNode) ? chosen.toString() : "");
    };
    document.addEventListener("selectionchange", look);
    return () => document.removeEventListener("selectionchange", look);
  }, []);
  return (
    <div className="talk-quote">
      <div ref={text} tabIndex={0} autoFocus>{message.content}</div>
      <footer>
        <Pill onClick={onClose}>Cancel</Pill>
        <Pill
          disabled={!words.trim()}
          onClick={() => {
            onQuote({ message: message.id, words });
            onClose();
          }}
        >
          Quote
        </Pill>
      </footer>
    </div>
  );
}

/** A question on the side, while the agent goes on. The answer stays here. */
export function SideQuestion({ sessionId, words, onClose }: { sessionId: string; words: string; onClose: () => void }) {
  const [question, setQuestion] = useState(words);
  const [isAsking, setIsAsking] = useState(false);
  const [answer, setAnswer] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const isGone = useRef(false);
  useEffect(() => () => void (isGone.current = true), []);
  const ask = async () => {
    if (!question.trim() || isAsking) return;
    setAnswer("");
    setProblem(null);
    const key = keysIn(question)[0];
    if (key) return setProblem(`Not sent yet. Key: ${key.name}`);
    setIsAsking(true);
    try {
      const reply = await api.askSideQuestion(sessionId, question);
      if (!isGone.current) setAnswer(reply.answer);
    } catch (error) {
      if (!isGone.current) setProblem(wordsOf(error));
    } finally {
      if (!isGone.current) setIsAsking(false);
    }
  };
  return (
    <div className="talk-side">
      <header>
        <h2>Side question</h2>
        <HGIconButton icon="close" label="Close" onClick={onClose} />
      </header>
      <p>Uses recent messages. The answer isn’t added to the conversation.</p>
      <div ref={(box) => box?.querySelector("textarea")?.setAttribute("autofocus", "")}>
        <GrowingField most={6} value={question} disabled={isAsking} aria-label="Side question" placeholder="Side question" onChange={(event) => setQuestion(event.target.value)} onEnter={() => void ask()} />
        <HGDiscButton icon="send" label={isAsking ? "Asking" : "Send"} filled disabled={isAsking || !question.trim()} onClick={() => void ask()} />
      </div>
      {problem && <p role="alert">{problem}</p>}
      <div className="talk-side-answer" aria-live="polite">{answer}</div>
    </div>
  );
}
