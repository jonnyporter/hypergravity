import { useState } from "react";
import { nameOf } from "../../model/words";
import { Field, Pill, Quiet, Sheet } from "../mac";
import { sourcesLine, targetFile, type Suggestion } from "./model";
import type { RulesList } from "./useRules";

/** A sentence for AGENTS.md or CLAUDE.md, with what would be added to the file. */
export function SuggestionReview({ item, list, onClose }: { item: Suggestion; list: RulesList; onClose: () => void }) {
  const draft = item.draft ?? "";
  const [sentence, setSentence] = useState(draft || item.sentence);
  const sources = sourcesLine(item);
  const closeAfter = async (work: Promise<boolean>) => {
    if (await work) onClose();
  };
  return (
    <Sheet open onClose={onClose} width={560} padding={0} label={item.title}>
      <div className="rl-review" inert={list.isBusy(item.id)}>
        <h2>{item.title}</h2>
        <p>
          Add to {nameOf(item.projectPath)} {targetFile(item.target)}:
        </p>
        {sources && <p className="is-note">{sources}</p>}
        <Field value={sentence} placeholder="Describe the rule in one sentence" aria-label="Describe the rule in one sentence" autoFocus onChange={(event) => setSentence(event.target.value)} />
        <pre tabIndex={0}>{sentence === draft ? (item.preview ?? sentence) : `+ ${sentence}`}</pre>
        {list.problem && (
          <p className="is-bad" role="alert">
            {list.problem}
          </p>
        )}
        <footer>
          <Quiet onClick={onClose}>Cancel</Quiet>
          <Quiet onClick={() => void closeAfter(list.snooze(item))}>Not now</Quiet>
          <Quiet onClick={() => void closeAfter(list.never(item))}>Never suggest this</Quiet>
          <Pill filled style={{ minHeight: 36 }} disabled={item.target === "unknown" || !sentence.trim()} onClick={() => void closeAfter(list.accept(item, sentence))}>
            Accept
          </Pill>
        </footer>
      </div>
    </Sheet>
  );
}
