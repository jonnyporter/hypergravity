import { useState } from "react";
import { count, shortDuration } from "../../model/words";
import type { StatusMarkKind } from "../Icons";
import { Pill, Rule, Switch } from "../mac";
import { asCommand, checkCommand, checkOutcome, type Check, type Picture } from "./model";
import { Note, Section, TextField, WorkLine } from "./parts";
import type { ProjectState, ProjectWork } from "./work";

function markOf({ result }: Check): StatusMarkKind {
  if (result?.state === "running") return "working";
  if (result?.state === "stopped") return "unfinished";
  if (result?.isOld) return "done";
  return result?.state === "passed" ? "arrived" : result?.state === "failed" ? "failed" : "done";
}

function trailingOf(check: Check): string | null {
  const outcome = checkOutcome(check);
  const seconds = check.result?.seconds;
  return outcome && (seconds == null ? outcome : `${outcome}, ${shortDuration(seconds)}`);
}

function OwnCommand({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <label className="project-own">
      <span>Custom command</span>
      <TextField isMono most={4} value={value} placeholder="make test" onChange={(event) => onChange(event.target.value)} />
    </label>
  );
}

/** The commands that test or build this project, how they went last, and which of them may run. */
export function Checks({ picture, state, work, isReadOnly }: { picture: Picture; state: ProjectState; work: ProjectWork; isReadOnly: boolean }) {
  const [ticked, setTicked] = useState<ReadonlySet<string> | null>(null);
  const [own, setOwn] = useState("");
  const { checks, checksByItself, name } = picture;
  const chosen = checks.filter((one) => one.isChosen);
  const typed = asCommand(own);
  const isBusy = state.isSavingChecks;

  const save = async () => {
    const known = checks.map((one) => one.id).filter((id) => ticked?.has(id));
    if (await work.chooseChecks([...known, ...(typed ? [{ command: typed }] : [])])) {
      setTicked(null);
      setOwn("");
    }
  };

  let content;
  if (checks.length === 0) {
    content = (
      <div className="project-form">
        <Note>Checks are commands that test or build {name}. None were found in its files. Enter a command below.</Note>
        <OwnCommand value={own} onChange={setOwn} />
        <div className="project-buttons">
          <Pill disabled={isBusy || isReadOnly || !typed} onClick={() => void save()}>
            {isBusy ? "Saving" : "Save checks"}
          </Pill>
        </div>
      </div>
    );
  } else if (ticked) {
    const hasSelection = ticked.size > 0 || typed !== "";
    content = (
      <>
        <div className="project-rows">
          {checks.map((check) => (
            <WorkLine key={check.id} title={check.name} note={checkCommand(check)} isCode isStrong>
              <Switch
                label={check.name}
                isOn={ticked.has(check.id)}
                disabled={isBusy || isReadOnly}
                onChange={(isOn) => setTicked(new Set(isOn ? [...ticked, check.id] : [...ticked].filter((id) => id !== check.id)))}
              />
            </WorkLine>
          ))}
        </div>
        <div className="project-form has-line">
          <OwnCommand value={own} onChange={setOwn} />
          <div className="project-buttons">
            <Pill disabled={isBusy || isReadOnly || (!hasSelection && chosen.length === 0)} onClick={() => void save()}>
              {isBusy ? "Saving" : hasSelection || chosen.length === 0 ? "Save checks" : "Turn off checks"}
            </Pill>
            <button
              type="button"
              className="project-quiet"
              disabled={isBusy}
              onClick={() => {
                setTicked(null);
                setOwn("");
              }}
            >
              Cancel
            </button>
          </div>
        </div>
      </>
    );
  } else {
    const more = checks.length - chosen.length;
    content = (
      <>
        {chosen.length === 0 && (
          <div className="project-empty">
            <Note>No checks chosen</Note>
          </div>
        )}
        <div className="project-rows">
          {chosen.map((check) => (
            <WorkLine key={check.id} mark={markOf(check)} title={check.name} note={checkCommand(check)} trailing={trailingOf(check)} isCode isStrong />
          ))}
        </div>
        <div className="project-switch has-line">
          <WorkLine title="Run checks after every change" note={checksByItself ? "Checks run after an agent changes files." : "Checks run only when you start them."}>
            <Switch label="Run checks after every change" isOn={checksByItself} disabled={state.isSavingByItself || isReadOnly} onChange={(isOn) => void work.setChecksByItself(isOn)} />
          </WorkLine>
        </div>
        <button type="button" className="project-quiet is-fold has-line" disabled={isReadOnly} onClick={() => setTicked(new Set(chosen.map((one) => one.id)))}>
          {more > 0 ? `Choose checks, ${count(more, "more available", "more available")}` : "Choose checks"}
        </button>
      </>
    );
  }
  return (
    <Section label="Checks">
      {content}
      <Rule />
    </Section>
  );
}
