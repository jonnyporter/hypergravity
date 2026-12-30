import { useEffect, useRef } from "react";
import type { UserQuestion } from "../../types/hypergravity";
import { ChoiceRow } from "../mac";
import { GrowingField } from "../side/parts";
import { optionsOf } from "./row";

/** An answer that is being put together: one of the options, or one's own words. */
export interface AnswerDraft {
  question: string;
  choice: number | null;
  words: string;
  didFail: boolean;
}

/** The one thing that can be said to it. The button says it by itself, with nothing to choose before. */
const onlyAnswer = (question: UserQuestion): string | undefined => {
  const options = optionsOf(question);
  return !question.allow_custom && options.length === 1 ? options[0] : undefined;
};

export const newAnswer = (question: UserQuestion): AnswerDraft => ({ question: question.id, choice: onlyAnswer(question) ? 0 : null, words: "", didFail: false });

/** What would be sent, or null while there is nothing yet. */
export function answerOf(draft: AnswerDraft, question: UserQuestion): string | null {
  if (draft.question !== question.id) return null;
  return draft.words.trim() || (draft.choice === null ? null : (optionsOf(question)[draft.choice] ?? null));
}

/** What there is to choose or to type. The question stands above it, and so does the button that sends the answer. */
export function QuestionForm({ question, draft, disabled, focus, onDraft, onSend }: { question: UserQuestion; draft: AnswerDraft; disabled: boolean; focus: number; onDraft: (draft: AnswerDraft) => void; onSend: () => void }) {
  const options = optionsOf(question);
  const takesWords = question.allow_custom || !options.length;
  const form = useRef<HTMLFieldSetElement>(null);
  useEffect(() => {
    if (focus > 0) form.current?.querySelector("textarea")?.focus();
  }, [focus]);
  const label = options.length ? "Or type an answer" : "Your answer";
  return (
    <fieldset ref={form} className={`talk-question${options.length > 5 ? " is-long" : ""}`} disabled={disabled}>
      {!onlyAnswer(question) && options.length > 0 && (
        <div role="radiogroup" aria-label={question.question}>
          {options.map((option, index) => (
            <ChoiceRow key={index} title={option} isOn={draft.choice === index && !draft.words} rule={index > 0} onChoose={() => onDraft({ ...draft, choice: index, words: "" })} />
          ))}
        </div>
      )}
      {takesWords && (
        <>
          <small aria-hidden="true">{label}</small>
          <GrowingField most={8} value={draft.words} aria-label={label} onChange={(event) => onDraft({ ...draft, words: event.target.value })} onEnter={onSend} />
        </>
      )}
      {draft.didFail && <p>Couldn’t send your answer. Try again.</p>}
    </fieldset>
  );
}
