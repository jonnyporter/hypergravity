import { useEffect, useRef, useState } from "react";
import { shortDuration } from "../../model/words";
import { HGIconButton } from "../Icons";
import { Field, Labeled, MacLabel, Pill, ProblemLine, Rule, Sheet, SwitchRow } from "../mac";
import { shortPath } from "../pc/tools/model";
import { EMPTY_DRAFT, type ActionsState, type ActionsWork, type Draft } from "./actionsWork";
import type { Action } from "./model";
import { Note, Problem, SectionLabel, TextField, useAnswer } from "./parts";

const SEARCH_FROM = 12;

function detailOf({ previewUrl, running, runsOnCopy, isTrusted, trustHash }: Action): string {
  const ports = running?.ports ?? [];
  return [
    previewUrl,
    !previewUrl && ports.length > 0 && (ports.length === 1 ? `port ${ports[0]}` : `ports ${ports.join(", ")}`),
    running && running.seconds > 0 && `running ${shortDuration(running.seconds)}`,
    runsOnCopy && "runs on new copy",
    !running && !(isTrusted && trustHash) && "Needs approval",
  ]
    .filter(Boolean)
    .join(", ");
}

function ActionRow({ action, state, isReadOnly, onRun, onStop, onOpen }: { action: Action; state: ActionsState; isReadOnly: boolean; onRun: () => void; onStop: (force: boolean) => void; onOpen: (url: string) => void }) {
  const { running, previewUrl, name, command } = action;
  const isBusy = (running ? state.stopping : state.starting).has(action.id);
  const needsForce = running !== null && state.needsForce.has(running.id);
  const notice = state.notices[running?.id ?? action.id];
  const detail = detailOf(action);
  const title = running ? (isBusy ? "Stopping" : needsForce ? "Force stop" : "Stop") : isBusy ? "Starting" : "Run";
  return (
    <div className="project-action">
      <div>
        <div className="project-action-words">
          <strong>{name}</strong>
          {detail && <span>{detail}</span>}
          {command && <code title={command}>{command}</code>}
        </div>
        {running && previewUrl && <HGIconButton icon="outside" label={`Open ${name}`} size={16} onClick={() => onOpen(previewUrl)} />}
        <button
          type="button"
          className={`project-quiet ${needsForce ? "is-bad" : ""}`}
          aria-label={`${title} ${name}`}
          disabled={isBusy || isReadOnly}
          onClick={() => (running ? onStop(needsForce) : onRun())}
        >
          {title}
        </button>
      </div>
      {notice && (
        <p className="project-note" role="status">
          {notice}
        </p>
      )}
    </div>
  );
}

const FIELDS: Array<{ key: "name" | "command" | "previewUrl"; title: string; example: string }> = [
  { key: "name", title: "Name", example: "Dev" },
  { key: "command", title: "Command", example: "pnpm dev" },
  { key: "previewUrl", title: "Preview URL", example: "http://localhost:5173" },
];
const SWITCHES: Array<{ key: "runsOnCopy" | "isAsync" | "stopsOnMerge" | "runsOnMerge"; title: string }> = [
  { key: "runsOnCopy", title: "Run on new copy" },
  { key: "isAsync", title: "Run in background" },
  { key: "stopsOnMerge", title: "Stop when merged" },
  { key: "runsOnMerge", title: "Run when merged" },
];

function AddForm({ state, work, isReadOnly, onClose }: { state: ActionsState; work: ActionsWork; isReadOnly: boolean; onClose: () => void }) {
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT);
  const box = useRef<HTMLFormElement>(null);
  useEffect(() => {
    box.current?.scrollIntoView({ block: "nearest" });
  }, []);
  const isLocked = state.isSaving || isReadOnly;
  return (
    <form
      ref={box}
      className="project-add"
      onSubmit={(event) => {
        event.preventDefault();
        if (!isLocked) void work.add(draft).then((isAdded) => isAdded && onClose());
      }}
    >
      <div>
        <MacLabel>Add action</MacLabel>
        <Note>Saves to t3.json. Asks before first run.</Note>
      </div>
      {FIELDS.map(({ key, title, example }, index) => (
        <Labeled key={key} title={title}>
          {(id) => (
            <Field
              id={id}
              mono={key !== "name"}
              value={draft[key]}
              placeholder={example}
              disabled={isLocked}
              autoFocus={index === 0}
              onChange={(event) => setDraft({ ...draft, [key]: event.target.value })}
            />
          )}
        </Labeled>
      ))}
      <div>
        {SWITCHES.map(({ key, title }, index) => (
          <SwitchRow key={key} title={title} rule={index > 0} isOn={draft[key]} disabled={isLocked} onChange={(isOn) => setDraft({ ...draft, [key]: isOn })} />
        ))}
      </div>
      {state.draftProblem && <ProblemLine text={state.draftProblem} onClose={() => work.sayDraftProblem(null)} />}
      <div className="project-answers">
        <Pill small disabled={state.isSaving} onClick={onClose}>
          Cancel
        </Pill>
        <Pill small type="submit" disabled={isLocked}>
          {state.isSaving ? "Saving" : "Save action"}
        </Pill>
      </div>
      <Rule />
    </form>
  );
}

/** Shows a command before it runs for the first time. */
export function TrustSheet({ action, path, onClose, onConfirm }: { action: Action; path: string; onClose: () => void; onConfirm: () => void }) {
  const answers = useAnswer();
  const title = `Allow “${action.name}” to run on your computer?`;
  return (
    <Sheet open onClose={onClose} width={440} padding={26} label={title}>
      <div ref={answers} className="project-ask">
        <h2 className="mac-title">{title}</h2>
        <p>Runs this exact command in the project folder. Asks again if t3.json changes.</p>
        <pre tabIndex={0}>{action.command}</pre>
        <span title={path}>{shortPath(path)}</span>
        {action.previewUrl && <span title={action.previewUrl}>{action.previewUrl}</span>}
        <div className="project-answers">
          <Pill onClick={onClose}>Cancel</Pill>
          <Pill filled onClick={onConfirm}>
            Allow and run
          </Pill>
        </div>
      </div>
    </Sheet>
  );
}

/** Commands of the project that run with one click. */
export function ProjectActions({ work, isReadOnly, onOpen }: { work: ActionsWork; isReadOnly: boolean; onOpen: (url: string) => void }) {
  const state = work.use((now) => now);
  const [query, setQuery] = useState("");
  const [isAdding, setIsAdding] = useState(false);
  const [asked, setAsked] = useState<Action | null>(null);
  const { answer, problem } = state;
  if (!state.isKnown || (!answer && !problem)) return null;

  const again = (
    <div>
      <button type="button" className="project-quiet" disabled={isReadOnly} onClick={() => void work.load()}>
        Try again
      </button>
    </div>
  );
  if (!answer) {
    return (
      <section>
        <SectionLabel>Actions</SectionLabel>
        <Problem text={problem!} />
        {again}
        <Rule />
      </section>
    );
  }

  const { actions, source, warnings } = answer;
  const showsSearch = actions.length > SEARCH_FROM;
  const words = showsSearch ? query.trim().toLowerCase() : "";
  const shown = words ? actions.filter((one) => `${one.name}\n${one.command}`.toLowerCase().includes(words)) : actions;
  const openForm = () => {
    work.sayDraftProblem(null);
    setIsAdding(true);
  };
  const run = (action: Action) => {
    if (!action.trustHash) work.refuseRun();
    else if (action.isTrusted) void work.run(action);
    else setAsked(action);
  };
  return (
    <section>
      <SectionLabel
        trailing={
          <span className="project-label-end">
            {(actions.length > 0 || source === "t3.json") && <span>{source === "t3.json" ? "From t3.json" : "Suggested"}</span>}
            <button type="button" className="project-quiet" disabled={isReadOnly} onClick={openForm}>
              Add
            </button>
          </span>
        }
      >
        Actions
      </SectionLabel>
      {problem && (
        <div className="project-empty">
          <Problem text={problem} />
          {again}
        </div>
      )}
      {warnings.length > 0 && (
        <div className="project-warnings">
          {warnings.map((one, index) => (
            <Note key={index}>{one}</Note>
          ))}
        </div>
      )}
      {actions.length === 0 ? (
        <div className="project-empty">
          <Note>No actions yet. Add t3.json or use suggestions.</Note>
          <button type="button" className="project-quiet" disabled={isReadOnly} onClick={openForm}>
            Add action
          </button>
        </div>
      ) : (
        <>
          {showsSearch && (
            <div className="project-filter">
              <TextField value={query} placeholder="Search actions" aria-label="Search actions" onChange={(event) => setQuery(event.target.value)} />
            </div>
          )}
          {shown.length === 0 && (
            <div className="project-empty">
              <Note>No matching actions</Note>
            </div>
          )}
          <div className="project-rows">
            {shown.map((one) => (
              <ActionRow key={one.id} action={one} state={state} isReadOnly={isReadOnly} onRun={() => run(one)} onStop={(force) => void work.stop(one, force)} onOpen={onOpen} />
            ))}
          </div>
        </>
      )}
      <Rule />
      {isAdding && <AddForm state={state} work={work} isReadOnly={isReadOnly} onClose={() => setIsAdding(false)} />}
      {asked && (
        <TrustSheet
          action={asked}
          path={work.path}
          onClose={() => setAsked(null)}
          onConfirm={() => {
            setAsked(null);
            void work.run(asked, asked.trustHash);
          }}
        />
      )}
    </section>
  );
}
