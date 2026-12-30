import { useState } from "react";
import { nameOf } from "../../model/words";
import { Quiet, Rule } from "../mac";
import { sourcesLine, targetFile, type Suggestion } from "./model";
import { SuggestionReview } from "./SuggestionReview";
import type { RulesList } from "./useRules";

/** A sentence that somebody corrected an agent with, offered as a rule for the project. */
export function OfferBanner({ list }: { list: RulesList }) {
  const [review, setReview] = useState<Suggestion | null>(null);
  const item = list.overview.suggestions.find((one) => one.isCorrection);
  const sources = item && sourcesLine(item);
  return (
    <>
      {item && (
        <>
          <Rule />
          <h3 className="nw-strong">
            Add to {nameOf(item.projectPath)} {targetFile(item.target)}:
          </h3>
          <p>{item.sentence}</p>
          {sources && <p className="nw-note">{sources}</p>}
          {list.problem && (
            <p className="nw-bad" role="alert">
              {list.problem}
            </p>
          )}
          <div className="nw-buttons" style={{ gap: 8 }} inert={list.isBusy(item.id)}>
            <Quiet onClick={() => setReview(item)}>Add rule</Quiet>
            <Quiet onClick={() => void list.snooze(item)}>Not now</Quiet>
            <Quiet onClick={() => void list.never(item)}>Never suggest this</Quiet>
          </div>
        </>
      )}
      {review && <SuggestionReview item={review} list={list} onClose={() => setReview(null)} />}
    </>
  );
}
