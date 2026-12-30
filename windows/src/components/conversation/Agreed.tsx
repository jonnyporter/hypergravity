import { useEffect, useState } from "react";
import { ApiError, api } from "../../api/client";
import { count } from "../../model/words";
import { app, wordsOf } from "../../state/app";
import { Store } from "../../state/store";
import { HGIconButton } from "../Icons";
import { ChoiceMark, ProblemLine, Quiet } from "../mac";
import { checksOf, type Check } from "../side/checksWork";
import { GrowingField } from "../side/parts";

interface FailedTry {
  id: string;
  agent_id?: string | null;
  summary?: string | null;
  reason?: string | null;
  files?: string[] | null;
}

/** The goal, decisions, boundaries, checks and failed tries of a session. */
interface Agreed {
  goal: string;
  decisions: string[];
  boundaries: string[];
  checks: string[];
  failed_tries: FailedTry[];
  revision: number;
}

const wholeAnswer = (raw: Partial<Agreed>): Agreed => ({ goal: raw.goal ?? "", decisions: raw.decisions ?? [], boundaries: raw.boundaries ?? [], checks: raw.checks ?? [], failed_tries: raw.failed_tries ?? [], revision: raw.revision ?? 1 });

/** What was agreed in one session. A slower answer never takes back a newer one. */
class AgreedWork extends Store<{ agreed: Agreed | null; isSaving: boolean; problem: string | null }> {
  private turn = 0;

  constructor(readonly id: string) {
    super({ agreed: null, isSaving: false, problem: null });
  }

  async look(clearsProblem = true): Promise<void> {
    const mine = (this.turn += 1);
    try {
      const agreed = wholeAnswer(await api.getSessionAgreed(this.id));
      if (mine === this.turn && !this.get().isSaving) this.set({ agreed, ...(clearsProblem ? { problem: null } : {}) });
    } catch (error) {
      if (mine !== this.turn || this.get().isSaving) return;
      const isUnknown = error instanceof ApiError && (error.status === 404 || error.status === 405);
      this.set(isUnknown ? { agreed: null } : clearsProblem ? { problem: wordsOf(error) } : {});
    }
  }

  /** What was typed stays where it was if this fails. */
  async save(patch: Record<string, unknown>): Promise<Agreed | null> {
    if (this.get().isSaving) return null;
    this.turn += 1;
    this.set({ isSaving: true });
    try {
      const agreed = wholeAnswer(await api.patchSessionAgreed(this.id, patch));
      this.set({ agreed, problem: null, isSaving: false });
      return agreed;
    } catch (error) {
      this.set({ problem: wordsOf(error), isSaving: false });
      if (error instanceof ApiError && error.status === 409) await this.look(false);
      return null;
    }
  }
}

const works = new Map<string, AgreedWork>();
const agreedOf = (id: string): AgreedWork => works.get(id) ?? works.set(id, new AgreedWork(id)).get(id)!;

/** What was typed into the strip. `ticked` is null until the checks of the project are known. */
interface Draft {
  revision: number;
  goal: string;
  decisions: string;
  boundaries: string;
  checks: string;
  ticked: string[] | null;
}

const chosenOf = (list: Check[]) => (list.length ? list.filter((one) => one.isChosen).map((one) => one.id) : null);
const draftOf = (agreed: Agreed, list: Check[]): Draft => ({
  revision: agreed.revision, goal: agreed.goal, decisions: agreed.decisions.join("\n"), boundaries: agreed.boundaries.join("\n"), checks: agreed.checks.join("\n"), ticked: chosenOf(list),
});
const linesOf = (text: string) => [...new Set(text.split("\n").map((line) => line.trim()).filter(Boolean))];

/** The agreed goal and what goes with it, on one line above the conversation. Nothing agreed, nothing shown: a key opens it to write one down. */
export function AgreedStrip({ sessionId, isInReach, isIdle, toggles }: { sessionId: string; isInReach: boolean; isIdle: boolean; toggles: number }) {
  const work = agreedOf(sessionId);
  const { agreed, isSaving, problem } = work.use((state) => state);
  const checks = checksOf(sessionId);
  const list = checks.use((state) => state.list)?.checks ?? NONE;
  const [draft, setDraft] = useState<Draft | null>(null);
  const [first, setFirst] = useState<Draft | null>(null);
  useEffect(() => void work.look(), [work, isIdle]);
  useEffect(() => {
    if (draft && !list.length) void checks.look();
  }, [draft !== null]);
  useEffect(() => {
    // Checks that arrive later are ticked as they are, unless something was typed there already.
    if (!draft || draft.ticked || !list.length || draft.checks !== first?.checks) return;
    setDraft({ ...draft, ticked: chosenOf(list) });
    setFirst({ ...first, ticked: chosenOf(list) });
  }, [list]);

  const begin = (from: Agreed) => {
    const next = draftOf(from, list);
    setDraft(next);
    setFirst(next);
  };
  const close = () => {
    work.set({ problem: null });
    setDraft(null);
  };
  const toggle = () => (draft ? close() : agreed && isInReach && begin(agreed));
  useEffect(() => {
    if (toggles > 0) toggle();
  }, [toggles]);

  if (!agreed || (!draft && !agreed.goal.trim() && !agreed.decisions.length && !agreed.boundaries.length && !agreed.checks.length && !agreed.failed_tries.length)) return null;
  const summary = [
    agreed.goal.trim() || "No agreed goal yet",
    agreed.decisions.length && count(agreed.decisions.length, "decision"),
    agreed.boundaries.length && (agreed.boundaries.length === 1 ? "1 boundary" : `${agreed.boundaries.length} boundaries`),
    ...agreed.checks.map((one) => one.trim()),
  ].filter(Boolean).join(", ");
  const isLocked = !isInReach || isSaving;

  const patch: Record<string, unknown> = {};
  if (draft && first) {
    if (draft.goal.trim() !== first.goal.trim()) patch.goal = draft.goal.trim();
    if (linesOf(draft.decisions).join("\n") !== linesOf(first.decisions).join("\n")) patch.decisions = linesOf(draft.decisions);
    if (linesOf(draft.boundaries).join("\n") !== linesOf(first.boundaries).join("\n")) patch.boundaries = linesOf(draft.boundaries);
    if (draft.ticked ? [...draft.ticked].sort().join() !== [...(first.ticked ?? [])].sort().join() : draft.checks !== first.checks) patch.checks = draft.ticked ?? linesOf(draft.checks);
  }
  const hasChanges = Object.keys(patch).length > 0;
  const isBehind = draft !== null && agreed.revision !== draft.revision;
  const field = (key: "goal" | "decisions" | "boundaries" | "checks", label: string, hint: string, least: number, most: number) => (
    <label>
      <span>{label}</span>
      <GrowingField least={least} most={most} disabled={isLocked} placeholder={hint} value={draft![key]} onChange={(event) => setDraft({ ...draft!, [key]: event.target.value })} />
    </label>
  );
  return (
    <div className="talk-band">
      <div className="talk-agreed">
        <button type="button" disabled={!draft && !isInReach} aria-expanded={draft !== null} title="Shows or hides agreed details" onClick={toggle}>Agreed <small>{summary}</small></button>
        <HGIconButton icon={draft ? "close" : "edit"} label={draft ? "Done" : "Edit"} size={16} disabled={!draft && !isInReach} onClick={toggle} />
      </div>
      {draft && (
        <div className="talk-agreed-form">
          {field("goal", "Goal", "No agreed goal yet", 1, 6)}
          {field("decisions", "Decisions", "One decision per line", 2, 6)}
          {field("boundaries", "Boundaries", "One boundary per line", 2, 6)}
          {draft.ticked ? (
            <div role="group" aria-label="Checks">
              <span>Checks</span>
              {list.map((check) => {
                const isOn = draft.ticked!.includes(check.id);
                return (
                  <button key={check.id} type="button" role="checkbox" aria-checked={isOn} disabled={isLocked} onClick={() => setDraft({ ...draft, ticked: isOn ? draft.ticked!.filter((id) => id !== check.id) : [...draft.ticked!, check.id] })}>
                    <ChoiceMark isOn={isOn} size={13} />
                    <span>{check.name}<code>{check.command}</code></span>
                  </button>
                );
              })}
            </div>
          ) : field("checks", "Checks", "One check per line", 1, 3)}
          {agreed.failed_tries.length > 0 && (
            <div>
              <span>Tried and failed</span>
              {agreed.failed_tries.map((one) => {
                const agent = one.agent_id ? (app.get().agents.find((known) => known.id === one.agent_id)?.name ?? one.agent_id) : null;
                const meta = [agent, one.summary && one.reason, one.files?.join(", ")].filter(Boolean).join(", ");
                return (
                  <div key={one.id} className="talk-agreed-try">
                    <p>{one.summary || one.reason}{meta && <small>{meta}</small>}</p>
                    <HGIconButton icon="close" label="Dismiss" size={16} disabled={isLocked} onClick={() => void work.save({ revision: agreed.revision, clear_failed_try_id: one.id }).then((next) => next && (hasChanges ? next.revision === draft.revision + 1 && setDraft({ ...draft, revision: next.revision }) : begin(next)))} />
                  </div>
                );
              })}
            </div>
          )}
          {(problem || isBehind) && <ProblemLine text={problem ?? "Updated elsewhere. Reload to review the latest version before saving."} />}
          <footer>
            <Quiet tone="accent" row disabled={isLocked || !hasChanges || isBehind} onClick={() => void work.save({ ...patch, revision: draft.revision }).then((next) => next && setDraft(null))}>{isSaving ? "Saving" : "Save"}</Quiet>
            {(problem || isBehind) && <Quiet row icon="refresh" disabled={isLocked} onClick={() => void work.look().then(() => work.get().agreed && !work.get().problem && begin(work.get().agreed!))}>Reload</Quiet>}
            <Quiet row disabled={isSaving} onClick={close}>Cancel</Quiet>
          </footer>
        </div>
      )}
    </div>
  );
}

const NONE: Check[] = [];
