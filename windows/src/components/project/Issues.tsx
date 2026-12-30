import { useEffect, useRef, useState } from "react";
import { Field, ProblemLine, Quiet, RowText } from "../mac";
import type { MergeState, MergeWork } from "./mergeWork";
import { SectionLabel, Waiting } from "./parts";
import { SavedViews } from "./SavedViews";

export function Issues({ state, work, isReadOnly }: { state: MergeState; work: MergeWork; isReadOnly: boolean }) {
  const [query, setQuery] = useState(state.loadedQuery);
  const searched = useRef(query);
  const saved = state.picture?.savedViews;
  const isLocked = isReadOnly || state.isLoadingIssues;

  const search = (words: string) => {
    searched.current = words;
    void work.loadIssues(words);
  };
  useEffect(() => {
    if (query === searched.current) return;
    const timer = window.setTimeout(() => {
      searched.current = query;
      void work.loadIssues(query);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [query, work]);

  return (
    <section className="project-list">
      <div className="project-list-head">
        <SectionLabel>Issues</SectionLabel>
        <div className="project-search">
          {saved && <SavedViews saved={saved} scope={null} query={query} onChoose={setQuery} onEdit={(rules) => void work.updateRules(rules)} />}
          <Field
            value={query}
            placeholder="Search issues"
            aria-label="Search issues"
            disabled={isReadOnly}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => event.key === "Enter" && !event.nativeEvent.isComposing && search(query)}
          />
        </div>
      </div>
      {state.issuesProblem && (
        <div className="project-problem-line">
          <ProblemLine text={state.issuesProblem} onClose={work.dismissIssuesProblem} />
          <Quiet tone="accent" disabled={isLocked} onClick={() => search(state.failedQuery ?? query)}>
            Try again
          </Quiet>
        </div>
      )}
      {state.isLoadingIssues && state.issues.length === 0 ? (
        <div className="project-list-wait">
          <Waiting size={12} text="Checking issues" />
        </div>
      ) : state.issues.length === 0 ? (
        <p className="project-list-empty">No open issues</p>
      ) : (
        <div className="project-list-rows">
          {state.issues.map((one) => (
            <div key={one.number}>
              <RowText title={`#${one.number} ${one.title}`} note={one.labels.join(", ")} />
            </div>
          ))}
          {state.hasMoreIssues && (
            <Quiet disabled={isLocked} onClick={() => void work.loadIssues(state.loadedQuery, state.issuesPage + 1)}>
              Show more
            </Quiet>
          )}
        </div>
      )}
    </section>
  );
}
