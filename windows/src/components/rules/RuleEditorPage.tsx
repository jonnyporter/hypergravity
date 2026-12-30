import { useState, type ReactNode } from "react";
import { api } from "../../api/client";
import { Chevron, ChoiceMark, MenuButton } from "../mac";
import { nameOf } from "../../model/words";
import { StatusMark } from "../Icons";
import {
  clockChangeNote, dayName, DAYS, eventName, finished, firstError, GITHUB_EVENTS, lastThree, LIMITS, LOCAL_EVENTS, localZone, newSpec,
  readMutation, readPreview, ruleProblem, widens, withMode, writeSpec, type FilterOp, type RuleDetail, type RuleSpec, type RuleWhen,
} from "./model";
import { BackButton, BigPill, BigSwitch, Line, Link, NoteBox, NumberLine, SectionLabel, SegmentRow, TextLine } from "./parts";
import { confirmed } from "../SureModal";
import type { FreshRule } from "./useRuleDetail";
import { WorkerField } from "./WorkerField";

/** A rule while it is written. It lives above the page, so that nothing typed is lost on a look at another tab. */
export interface RuleDraft {
  key: number;
  /** Null for a new rule. */
  editing: RuleDetail | null;
  projectPath: string;
  sentence: string;
  spec: RuleSpec;
  /** Entries as they are typed, with commas between them. */
  commands: string;
  paths: string;
  labels: string;
  showsParts: boolean;
  runs: string[];
  dst: string | null;
  note: string | null;
  problem: string | null;
  isReading: boolean;
  isSaving: boolean;
}

let lastKey = 0;

export function newDraft(projectPath: string, sentence = "", editing: RuleDetail | null = null): RuleDraft {
  const spec = editing?.spec ?? newSpec(sentence);
  return {
    key: (lastKey += 1), editing, projectPath: editing?.projectPath || projectPath, sentence: sentence || spec.sentence, ...withLists(spec),
    showsParts: editing !== null, runs: [], dst: null, note: null, problem: null, isReading: false, isSaving: false,
  };
}

const withLists = (spec: RuleSpec) => ({ spec, commands: spec.may_do.commands.join(", "), paths: spec.may_do.paths.join(", "), labels: spec.when.labels.join(", ") });
const split = (text: string) => text.split(",").map((one) => one.trim()).filter(Boolean);

export function RuleEditorHead({ draft, folders, onBack, onFolder, onPick }: { draft: RuleDraft; folders: string[]; onBack: () => void; onFolder: (path: string) => void; onPick: () => void }) {
  return (
    <>
      <BackButton onClick={onBack} />
      <h1 className="rl-title is-one" data-tauri-drag-region>
        {draft.editing ? "Edit rule" : "New rule"}
      </h1>
      {!draft.editing && (
        <span className="rl-project" title={draft.projectPath}>
          <MenuButton
            label="Project"
            entries={[
              ...folders.map((path) => ({ title: nameOf(path), icon: "folder" as const, onChoose: () => onFolder(path) })),
              ...(folders.length ? ["line" as const] : []),
              { title: "Choose a project", icon: "search" as const, onChoose: onPick },
            ]}
          >
            <span>{draft.projectPath ? nameOf(draft.projectPath) : "Choose a project"}</span>
            <Chevron to="down" width={7} />
          </MenuButton>
        </span>
      )}
    </>
  );
}

export interface RuleEditorPageProps {
  draft: RuleDraft;
  onChange: (change: (now: RuleDraft) => RuleDraft) => void;
  onSaved: (rule: FreshRule) => void;
}

export function RuleEditorPage({ draft, onChange, onSaved }: RuleEditorPageProps) {
  const { spec, editing } = draft;
  const isWhole = draft.showsParts || editing !== null;
  const put = (more: Partial<RuleDraft>) => onChange((now) => ({ ...now, ...more }));
  const change = (more: Partial<RuleSpec>) => onChange((now) => ({ ...now, spec: { ...now.spec, ...more } }));
  const changeWhen = (more: Partial<RuleWhen>) => onChange((now) => ({ ...now, spec: { ...now.spec, when: { ...now.spec.when, ...more } } }));
  const changeStop = (key: keyof RuleSpec["stop"]) => (value: number) => change({ stop: { ...spec.stop, [key]: value } });

  const preview = async () => {
    const sentence = draft.sentence.trim();
    if (!sentence || draft.isReading) return;
    put({ isReading: true, note: null, problem: null });
    try {
      const { spec: parts, runs, dst, note } = readPreview(await api.previewRule(sentence, draft.projectPath, spec.when.zone || localZone()));
      onChange((now) => {
        const next = parts && (now.editing ? { ...now.spec, sentence, when: parts.when, name: now.spec.name.trim() ? now.spec.name : parts.name } : { ...parts, sentence: parts.sentence || sentence });
        return { ...now, ...(next ? { ...withLists(next), showsParts: true } : {}), runs, dst, note, isReading: false };
      });
    } catch (error) {
      put({ isReading: false, note: error instanceof Error && error.message ? error.message : "Couldn’t read that sentence automatically. Set the parts below." });
    }
  };

  const save = async () => {
    if (draft.isSaving) return;
    const listed: RuleSpec = { ...spec, may_do: { ...spec.may_do, commands: split(draft.commands), paths: split(draft.paths) }, when: { ...spec.when, labels: split(draft.labels) } };
    const whole = finished(listed, draft.sentence, editing?.id ?? null);
    const problem = whole.name.trim() && !whole.id ? "Use lowercase letters, digits, and hyphens." : firstError(whole);
    if (problem) return put({ problem });
    put({ spec: whole, isSaving: true, problem: null });
    const body = writeSpec(whole);
    try {
      let answer: Record<string, unknown> | undefined;
      if (editing) {
        const payload = { spec: body, expected_hash: editing.currentHash ?? editing.enabledHash ?? "", confirm: true };
        answer = await confirmed({ title: "Change rule?", confirmLabel: "Change rule", check: { method: "PATCH", path: `/api/rules/${editing.id}`, body: payload } }, (code) =>
          api.updateRule(editing.id, payload, code)
        );
      } else {
        const payload = { project_path: draft.projectPath, spec: body, confirm: true };
        answer = await confirmed({ title: "Create rule?", confirmLabel: "Create rule", check: { method: "POST", path: "/api/rules", body: payload } }, (code) => api.createRule(payload, code));
      }
      put({ isSaving: false });
      if (answer) onSaved(readMutation(answer));
    } catch (error) {
      put({ isSaving: false, problem: ruleProblem(error) });
    }
  };

  const dst = clockChangeNote(spec.when, draft.dst);
  const runs = lastThree(draft.runs, spec.when.zone);
  const problem = draft.problem && (
    <p className="rl-small is-bad" role="alert">
      {draft.problem}
    </p>
  );

  return (
    <div className="rl-scroll">
      <div className="rl-column rl-stack" style={{ gap: 18 }} inert={!draft.projectPath}>
        <div className="rl-stack" style={{ gap: 10 }}>
          <textarea
            className="rl-sentence"
            aria-label="Describe the rule in one sentence"
            placeholder="Describe the rule in one sentence"
            value={draft.sentence}
            rows={2}
            autoFocus={!editing}
            onChange={(event) => put({ sentence: event.target.value })}
            onKeyDown={(event) => {
              if (event.key !== "Enter" || !event.ctrlKey) return;
              event.preventDefault();
              void preview();
            }}
          />
          <div className="rl-buttons" style={{ gap: 12 }}>
            <BigPill look={isWhole ? "outlined" : "filled"} disabled={draft.isReading || !draft.sentence.trim()} onClick={() => void preview()}>
              Preview rule
            </BigPill>
            {draft.isReading && (
              <span className="rl-waiting" role="status">
                <StatusMark kind="working" size={16} working />
                <span className="rl-small is-muted">Reading sentence</span>
              </span>
            )}
          </div>
          {draft.note && <p className="rl-small is-muted">{draft.note}</p>}
          {isWhole && <TextLine label="Name" value={spec.name} onChange={(name) => change({ name })} />}
        </div>
        {isWhole ? (
          <>
            <When draft={draft} change={changeWhen} put={put} />
            <Line />
            <Group title="Project" gap={10}>
              <TextLine label="Project subfolder" mono value={spec.where.project_rel} onChange={(project_rel) => change({ where: { ...spec.where, project_rel } })} />
              <SegmentRow
                label="Session"
                options={[["new", "New session"], ["same", "Same session"]]}
                value={spec.where.session}
                onChange={(session) => change({ where: { ...spec.where, session } })}
              />
              <BigSwitch isOn={spec.where.copy} disabled={spec.may_do.mode !== "ask"} onChange={(copy) => change({ where: { ...spec.where, copy } })}>
                <span className="rl-row">Own copy</span>
              </BigSwitch>
            </Group>
            <Line />
            <Group title="Agent" gap={10}>
              <WorkerField who={spec.who} onChange={(who) => change({ who })} />
              {spec.who.agent !== "local" && <p className="rl-label">This agent reports usage after each turn, not mid-turn.</p>}
            </Group>
            <Line />
            <Group title="Permissions" gap={10}>
              <SegmentRow
                label="Mode"
                options={[["ask", "Ask"], ["plan", "Plan"], ["agent", "Confirm"]]}
                value={spec.may_do.mode === "unknown" ? "ask" : spec.may_do.mode}
                onChange={(mode) => onChange((now) => ({ ...now, spec: withMode(now.spec, mode) }))}
              />
              <TextLine label="Commands" mono hint="Separate entries with commas" value={draft.commands} onChange={(commands) => put({ commands })} />
              <TextLine label="Allowed paths" mono hint="Separate entries with commas" value={draft.paths} onChange={(paths) => put({ paths })} />
              {spec.steps.length > 0 && <Steps spec={spec} change={change} />}
            </Group>
            <Line />
            <Group title="Stop when" gap={10}>
              <NumberLine label="Max minutes" value={spec.stop.max_minutes} onChange={changeStop("max_minutes")} />
              <NumberLine label="Max work budget" value={spec.stop.max_tokens} onChange={changeStop("max_tokens")} />
              <NumberLine label="Max runs per day" value={spec.stop.max_runs_per_day} onChange={changeStop("max_runs_per_day")} />
              <NumberLine label="Stop after failures" value={spec.stop.max_consecutive_failures} onChange={changeStop("max_consecutive_failures")} />
            </Group>
            <Line />
            {runs && <p className="rl-small is-muted">{runs}</p>}
            {dst && <NoteBox>{dst}</NoteBox>}
            <NoteBox>
              Works in its own copy. Asks before merging, publishing, or deleting outside it, and before every change after reading outside text. Auto mode also uses connected tools without asking, and some can send or post.
            </NoteBox>
            {editing?.enabled && editing.spec && widens(editing.spec, spec) && <NoteBox>Widening permissions pauses this rule until you review it.</NoteBox>}
            {problem}
            <BigPill look="filled" height={52} fills disabled={draft.isSaving || draft.isReading} onClick={() => void save()}>
              {editing ? "Save changes" : "Turn on rule"}
            </BigPill>
          </>
        ) : (
          <>
            {problem}
            <Link className="is-manual" onClick={() => put({ showsParts: true })}>
              Set up manually
            </Link>
          </>
        )}
      </div>
    </div>
  );
}

function Group({ title, gap, children }: { title: string; gap: number; children: ReactNode }) {
  return (
    <section className="rl-stack" style={{ gap }}>
      <SectionLabel>{title}</SectionLabel>
      {children}
    </section>
  );
}

function When({ draft, change, put }: { draft: RuleDraft; change: (more: Partial<RuleWhen>) => void; put: (more: Partial<RuleDraft>) => void }) {
  const { when } = draft.spec;
  const branch = <TextLine label="Branch" mono value={when.branch ?? ""} onChange={(text) => change({ branch: text || null })} />;
  const events = (all: string[]) => (
    <div className="rl-choices" role="radiogroup" aria-label="Event">
      {all.map((event) => (
        <button key={event} type="button" role="radio" aria-checked={when.event === event} className="rl-choice" onClick={() => change({ event })}>
          <ChoiceMark isOn={when.event === event} size={18} />
          <span className={`rl-row ${when.event === event ? "is-strong" : ""}`}>{eventName(event)}</span>
        </button>
      ))}
    </div>
  );
  return (
    <Group title="When" gap={12}>
      <SegmentRow
        label="Trigger"
        options={[["schedule", "Schedule"], ["local", "Local"], ["github", "GitHub"], ["webhook", "Web message"]]}
        value={when.kind === "unknown" ? "schedule" : when.kind}
        onChange={(kind) => change({ kind })}
      />
      <div className="rl-stack" style={{ gap: 10 }}>
        {when.kind === "schedule" && (
          <>
            <p className="rl-label">Days</p>
            <div className="rl-days" role="group" aria-label="Days">
              {DAYS.map((day) => {
                const isOn = when.days.includes(day);
                return (
                  <button key={day} type="button" aria-pressed={isOn} onClick={() => change({ days: DAYS.filter((one) => (one === day ? !isOn : when.days.includes(one))) })}>
                    {dayName(day)}
                  </button>
                );
              })}
            </div>
            <TextLine label="Time" mono value={when.time ?? ""} onChange={(time) => change({ time: time || null })} />
            <TextLine label="Time zone" mono value={when.zone} onChange={(zone) => change({ zone })} />
            <p className="rl-label">A run missed while the computer was asleep</p>
            <SegmentRow
              label="If computer slept"
              options={[["once", "Run once"], ["skip", "Skip"]]}
              value={when.missed_policy}
              onChange={(missed_policy) => change({ missed_policy })}
            />
          </>
        )}
        {when.kind === "local" && (
          <>
            {events(LOCAL_EVENTS)}
            {branch}
          </>
        )}
        {when.kind === "github" && (
          <>
            {events(GITHUB_EVENTS)}
            <NumberLine label="Check interval in seconds" value={when.interval_seconds ?? LIMITS.interval[2]} onChange={(interval_seconds) => change({ interval_seconds })} />
            <TextLine label="Labels" hint="Separate entries with commas" value={draft.labels} onChange={(labels) => put({ labels })} />
            <SegmentRow
              label="Author filter"
              options={[["any", "any"], ["collaborator", "collaborator"], ["self", "self"]]}
              value={when.author_filter ?? "any"}
              onChange={(author_filter) => change({ author_filter })}
            />
            {branch}
          </>
        )}
        {when.kind === "webhook" && <Webhook when={when} change={change} />}
      </div>
    </Group>
  );
}

function Webhook({ when, change }: { when: RuleWhen; change: (more: Partial<RuleWhen>) => void }) {
  const [key, setKey] = useState("");
  const [op, setOp] = useState<FilterOp>("eq");
  const [value, setValue] = useState("");
  const add = () => {
    if (!key.trim() || !value.trim()) return;
    change({ filters: [...when.filters, { key: key.trim(), op, value: value.trim() }] });
    setKey("");
    setValue("");
  };
  return (
    <>
      <SegmentRow label="Format" mono options={[["hmac_v1", "hmac_v1"], ["github", "github"]]} value={when.scheme === "unknown" ? "hmac_v1" : when.scheme} onChange={(scheme) => change({ scheme })} />
      <BigSwitch isOn={when.accept_queued} onChange={(accept_queued) => change({ accept_queued })}>
        <span className="rl-row">Accept queued messages</span>
      </BigSwitch>
      <p className="rl-label">Message filters</p>
      {when.filters.map((filter, index) => (
        <div key={index} className="rl-filter">
          <p className="rl-mono is-muted">
            {filter.key} {filter.op} {filter.value}
          </p>
          <Link tone="bad" onClick={() => change({ filters: when.filters.filter((_, at) => at !== index) })}>
            Remove
          </Link>
        </div>
      ))}
      {when.filters.length < LIMITS.filters && (
        <div className="rl-stack" style={{ gap: 8 }}>
          <TextLine label="payload.action" mono value={key} onChange={setKey} />
          <SegmentRow label="Message filters" mono options={[["eq", "eq"], ["prefix", "prefix"], ["contains", "contains"]]} value={op} onChange={setOp} />
          <TextLine label="Value" mono value={value} onChange={setValue} />
          <Link tone="accent" strong onClick={add}>
            Add filter
          </Link>
        </div>
      )}
    </>
  );
}

function Steps({ spec, change }: { spec: RuleSpec; change: (more: Partial<RuleSpec>) => void }) {
  return (
    <div className="rl-stack" style={{ gap: 8 }}>
      <p className="rl-label">Steps</p>
      {spec.steps.map((step, index) => (
        <div key={step.id || index} className="rl-stack" style={{ gap: 4 }}>
          <div className="rl-filter">
            <p className="rl-mono is-muted">
              {step.id}, {step.kind}, {step.effect}
            </p>
            {step.kind === "command" && (
              <Link tone="bad" onClick={() => change({ steps: spec.steps.filter((_, at) => at !== index) })}>
                Remove
              </Link>
            )}
          </div>
          {step.kind === "agent" ? (
            <TextLine label="Step prompt" value={step.prompt ?? ""} onChange={(text) => change({ steps: spec.steps.map((one, at) => (at === index ? { ...one, prompt: text || null } : one)) })} />
          ) : (
            step.command && <p className="rl-mono">{step.command}</p>
          )}
        </div>
      ))}
    </div>
  );
}
