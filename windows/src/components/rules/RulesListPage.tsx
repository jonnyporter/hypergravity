import { useState } from "react";
import { HGIconButton, StatusMark } from "../Icons";
import {
  heldFor, isActive, LIMITS, markOfRule, ruleSections, sessionsLine, sortSuggestions, sortWaiting, sourcesLine, statusOf, suggestionNote,
  WORDS, type RuleSummary, type Suggestion, type WaitingItem,
} from "./model";
import { BigPill, BigSwitch, Line, Link, NoteBox, SectionLabel, Waiting } from "./parts";
import type { RulesList } from "./useRules";
import { number } from "../../model/words";

export interface RulesListPageProps {
  list: RulesList;
  isBusy: boolean;
  onNew: () => void;
  onOpen: (id: string) => void;
  onCancel: (item: WaitingItem) => void;
  onReview: (item: Suggestion) => void;
  onOpenFile: (rule: RuleSummary) => void;
}

/** Every rule of this PC, with what waits and what is suggested above them. */
export function RulesListPage({ list, isBusy, onNew, onOpen, onCancel, onReview, onOpenFile }: RulesListPageProps) {
  const { overview, hasLoaded, isReachable, problem, problemFile } = list;
  const [query, setQuery] = useState("");
  const { rules, pausedAll, diskPaused } = overview;
  const [waiting, suggestions] = [sortWaiting(overview.waiting), sortSuggestions(overview.suggestions)];
  const { on, paused } = ruleSections(rules, query);
  const isEmpty = !rules.length && !waiting.length && !suggestions.length;
  const isSearching = query.trim() !== "";
  const isGone = !isReachable && isEmpty;
  const isLoading = !hasLoaded && isEmpty && !isGone && !problem;

  const primary = (height: number) =>
    isReachable ? (
      <BigPill look="filled" icon="new" height={height} onClick={onNew}>
        New rule
      </BigPill>
    ) : (
      <BigPill look="filled" height={height} onClick={() => void list.load()}>
        Try again
      </BigPill>
    );

  const notices = (
    <>
      {pausedAll && <Notice>{WORDS.stopped}</Notice>}
      {diskPaused && <Notice>{WORDS.diskLow}</Notice>}
      {!isReachable && !isGone && (
        <div className="rl-stack" style={{ gap: 8, paddingBottom: 12, alignItems: "flex-start" }}>
          <NoteBox>{problem ?? WORDS.notReachable}</NoteBox>
          <BigPill onClick={() => void list.load()}>Try again</BigPill>
        </div>
      )}
      {isReachable && problem && (
        <div className="rl-stack" style={{ gap: 6, paddingBottom: 12 }} role="alert">
          <p className="rl-small is-bad">{problem}</p>
          <div className="rl-buttons" style={{ gap: 12 }}>
            <Link tone="ink" strong onClick={() => void list.load()}>
              Try again
            </Link>
            {problemFile && <Link onClick={() => onOpenFile(problemFile)}>Open file</Link>}
          </div>
        </div>
      )}
    </>
  );

  const content = () => {
    if (isGone) {
      return (
        <div className="rl-stack" style={{ gap: 16, padding: "16px 0", alignItems: "flex-start" }}>
          <NoteBox>{problem ?? WORDS.notReachable}</NoteBox>
          {primary(44)}
        </div>
      );
    }
    if (isLoading) {
      return (
        <div style={{ padding: "32px 0" }}>
          <Waiting>Loading rules</Waiting>
        </div>
      );
    }
    if (isEmpty) {
      return hasLoaded ? (
        <div className="rl-stack" style={{ gap: 16, padding: "24px 0", alignItems: "flex-start" }}>
          <p className="rl-body is-muted">No rules yet. Describe a recurring task in one sentence.</p>
          {primary(44)}
        </div>
      ) : null;
    }
    return (
      <div className={`rl-list ${isReachable ? "" : "is-stale"}`} inert={!isReachable || isBusy}>
        {waiting.length > 0 && (
          <section className="rl-section">
            <SectionLabel>Needs you</SectionLabel>
            {waiting.map((item) => (
              <WaitingRow key={item.id} item={item} onReview={() => onOpen(item.ruleID)} onCancel={() => onCancel(item)} />
            ))}
          </section>
        )}
        {suggestions.length > 0 && (
          <section className="rl-section">
            <SectionLabel>Suggestions</SectionLabel>
            {suggestions.map((item) => (
              <SuggestionRow key={item.id} item={item} list={list} onReview={() => onReview(item)} />
            ))}
          </section>
        )}
        {rules.length > LIMITS.searchAbove && (
          <div className="rl-search">
            <input
              className="rl-input"
              type="text"
              value={query}
              placeholder="Search rules"
              aria-label="Search rules"
              autoComplete="off"
              spellCheck={false}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => {
                if (event.key !== "Escape" || !query) return;
                event.preventDefault();
                setQuery("");
              }}
            />
            {query && <HGIconButton icon="close" label="Clear search" size={14} onClick={() => setQuery("")} />}
          </div>
        )}
        {isSearching && !on.length && !paused.length ? (
          <div className="rl-stack" style={{ gap: 8, padding: "20px 0", alignItems: "flex-start" }}>
            <p className="rl-body is-muted">No matching rules</p>
            <Link tone="ink" strong onClick={() => setQuery("")}>
              Clear search
            </Link>
          </div>
        ) : (
          <>
            <Section title="On" rules={on} cap={isSearching ? Infinity : LIMITS.active} {...{ list, onOpen, onOpenFile }} />
            <Section title="Paused" rules={paused} cap={isSearching ? Infinity : LIMITS.paused} {...{ list, onOpen, onOpenFile }} />
          </>
        )}
      </div>
    );
  };

  return (
    <>
      {(!isEmpty || pausedAll) && (
        <>
          <div className="rl-head">
            <BigSwitch isOn={!pausedAll} disabled={!isReachable || !hasLoaded || list.isBusy("all")} onChange={(isOn) => void list.setPausedAll(!isOn)}>
              <span className="rl-small is-muted">All rules</span>
            </BigSwitch>
            {!isEmpty && primary(40)}
          </div>
          <div className="rl-head-line">
            <Line />
          </div>
        </>
      )}
      <div className="rl-scroll">
        <div className="rl-column">
          {notices}
          {content()}
        </div>
      </div>
    </>
  );
}

function Notice({ children }: { children: string }) {
  return (
    <div style={{ paddingBottom: 12 }}>
      <NoteBox>{children}</NoteBox>
    </div>
  );
}

function WaitingRow({ item, onReview, onCancel }: { item: WaitingItem; onReview: () => void; onCancel: () => void }) {
  const held = heldFor(item.heldSince);
  return (
    <>
      <div className="rl-item">
        <div className="rl-item-head">
          <StatusMark kind={item.kind === "uncertain" ? "unfinished" : "waiting"} size={12} />
          <p className="rl-row is-strong is-two">{item.ruleName}</p>
          {held && <span className="rl-mono is-dim">{held}</span>}
        </div>
        {item.summary && <p className="rl-small is-muted">{item.summary}</p>}
        <div className="rl-buttons" style={{ gap: 16 }}>
          <Link tone="accent" strong onClick={onReview}>
            {item.kind === "file_changed" ? "Review change" : "Review"}
          </Link>
          <Link onClick={onCancel}>Cancel</Link>
        </div>
      </div>
      <Line />
    </>
  );
}

function SuggestionRow({ item, list, onReview }: { item: Suggestion; list: RulesList; onReview: () => void }) {
  const [isDismissing, setIsDismissing] = useState(false);
  const isRule = item.target === "rule";
  const [sessions, sources] = [sessionsLine(item), sourcesLine(item)];
  return (
    <>
      <div className="rl-item" inert={list.isBusy(item.id)}>
        <div className="rl-item-head">
          <StatusMark kind="ready" size={12} />
          <p className="rl-row is-strong is-two">{isRule ? item.title : suggestionNote(item)}</p>
          {sessions && <span className="rl-label">{sessions}</span>}
        </div>
        <p className={`${isRule ? "rl-small" : "rl-mono"} is-muted`}>{isRule ? suggestionNote(item) : item.sentence}</p>
        {sources && <p className="rl-label">{sources}</p>}
        <div className="rl-buttons" style={{ gap: 16 }}>
          <Link tone="accent" strong onClick={onReview}>
            Review
          </Link>
          <Link aria-expanded={isDismissing} onClick={() => setIsDismissing(!isDismissing)}>
            Dismiss
          </Link>
        </div>
        {isDismissing && (
          <div className="rl-buttons" style={{ gap: 16 }}>
            <Link onClick={() => void list.snooze(item)}>Not now</Link>
            <Link tone="bad" onClick={() => void list.never(item)}>
              Never suggest this
            </Link>
          </div>
        )}
      </div>
      <Line />
    </>
  );
}

function Section({ title, rules, cap, list, onOpen, onOpenFile }: { title: string; rules: RuleSummary[]; cap: number } & Pick<RulesListPageProps, "list" | "onOpen" | "onOpenFile">) {
  const [isExpanded, setIsExpanded] = useState(false);
  if (!rules.length) return null;
  return (
    <section className="rl-section">
      <SectionLabel>{title}</SectionLabel>
      {(isExpanded ? rules : rules.slice(0, cap)).map((rule) => (
        <RuleRow key={rule.id} rule={rule} list={list} onOpen={() => onOpen(rule.id)} onOpenFile={() => onOpenFile(rule)} />
      ))}
      {rules.length > cap && (
        <div style={{ padding: "4px 0" }}>
          <Link onClick={() => setIsExpanded(!isExpanded)}>{isExpanded ? "Show fewer" : `Show all ${number(rules.length)}`}</Link>
        </div>
      )}
    </section>
  );
}

function RuleRow({ rule, list, onOpen, onOpenFile }: { rule: RuleSummary; list: RulesList; onOpen: () => void; onOpenFile: () => void }) {
  const status = statusOf(rule);
  const hasFailed = rule.pausedReason === "failed_three_times";
  return (
    <>
      <div className="rl-item is-rule">
        <div className="rl-rule">
          <button type="button" className="rl-open" onClick={onOpen}>
            <StatusMark kind={markOfRule(rule)} size={12} />
            <span>
              <span className="rl-row is-strong is-two">{rule.name}</span>
              {rule.summary && <span className="rl-label is-muted is-two">{rule.summary}</span>}
              {status && <span className={`rl-label is-four ${hasFailed ? "is-bad" : ""}`}>{status}</span>}
            </span>
          </button>
          <BigSwitch
            label={rule.name}
            isOn={isActive(rule)}
            disabled={list.isBusy(rule.id)}
            onChange={async (isOn) => {
              if (await list.setEnabled(rule, isOn)) onOpen();
            }}
          />
        </div>
        {hasFailed && (
          <div className="rl-buttons" style={{ gap: 16 }}>
            <Link onClick={onOpenFile}>Open file</Link>
            <Link onClick={onOpen}>History</Link>
          </div>
        )}
      </div>
      <Line />
    </>
  );
}
