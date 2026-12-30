import { useState } from "react";
import { count, shortTime } from "../../model/words";
import { Pill, Rule } from "../mac";
import { linesOf, type Checkpoint, type Picture } from "./model";
import { Note, Problem, Section, TextField, WorkLine } from "./parts";
import type { ProjectState, ProjectWork } from "./work";

/** Folders that a new copy of the project brings along although Git ignores them. */
function CopyFolders({ names, state, work, isReadOnly }: { names: string[]; state: ProjectState; work: ProjectWork; isReadOnly: boolean }) {
  const [text, setText] = useState<string | null>(null);
  const isLocked = isReadOnly || state.isSavingFolders;
  return (
    <div className="project-form is-tight">
      <div>
        <button type="button" className="project-quiet" aria-expanded={text !== null} disabled={isLocked} onClick={() => setText(text === null ? names.join("\n") : null)}>
          Extra folders for new copies
        </button>
      </div>
      {text === null ? (
        names.length > 0 && <Note>{names.join(", ")}</Note>
      ) : (
        <>
          <Note>One ignored folder per line. Include only dependencies or build results.</Note>
          <TextField most={5} value={text} aria-label="Ignored folders" placeholder="Ignored folders" disabled={isLocked} onChange={(event) => setText(event.target.value)} />
          <div className="project-buttons">
            <Pill disabled={isLocked} onClick={() => void work.chooseFolders(linesOf(text)).then((isKept) => isKept && setText(null))}>
              Save
            </Pill>
            <button type="button" className="project-quiet" disabled={isLocked} onClick={() => setText(null)}>
              Cancel
            </button>
          </div>
        </>
      )}
    </div>
  );
}

function SaveForm({ picture, state, work, isReadOnly, onClose }: { picture: Picture; state: ProjectState; work: ProjectWork; isReadOnly: boolean; onClose: () => void }) {
  const [label, setLabel] = useState("");
  const [ignored, setIgnored] = useState(() => picture.checkpointIgnored?.join("\n") ?? "");
  const isLocked = state.isSavingCheckpoint || isReadOnly;
  const save = async () => {
    if (!isLocked && (await work.saveCheckpoint(label, picture.checkpointIgnored ? linesOf(ignored) : undefined))) onClose();
  };
  return (
    <div className="project-form">
      <TextField value={label} aria-label="Optional name" placeholder="Optional name" autoFocus onEnter={() => void save()} onChange={(event) => setLabel(event.target.value)} />
      {picture.checkpointIgnored && (
        <>
          <Note>One path per line, inside this project. Saved for future checkpoints. Leave out private files.</Note>
          <TextField most={5} value={ignored} aria-label="Ignored files to keep" placeholder="Ignored files to keep" onChange={(event) => setIgnored(event.target.value)} />
        </>
      )}
      <div className="project-buttons">
        <Pill disabled={isLocked} onClick={() => void save()}>
          {state.isSavingCheckpoint ? "Saving" : "Save"}
        </Pill>
        <button type="button" className="project-quiet" disabled={state.isSavingCheckpoint} onClick={onClose}>
          Cancel
        </button>
      </div>
    </div>
  );
}

/** States of the files that can be brought back. */
export function Checkpoints({ picture, state, work, isReadOnly, onOpen }: { picture: Picture; state: ProjectState; work: ProjectWork; isReadOnly: boolean; onOpen: (checkpoint: Checkpoint) => void }) {
  const [isSaving, setIsSaving] = useState(false);
  return (
    <Section
      label="Checkpoints"
      trailing={
        <button type="button" className="project-quiet" aria-expanded={isSaving} disabled={state.isSavingCheckpoint || isReadOnly} onClick={() => setIsSaving(!isSaving)}>
          Save checkpoint
        </button>
      }
    >
      {picture.copyFolders && <CopyFolders names={picture.copyFolders} state={state} work={work} isReadOnly={isReadOnly} />}
      {isSaving && <SaveForm picture={picture} state={state} work={work} isReadOnly={isReadOnly} onClose={() => setIsSaving(false)} />}
      {state.checkpointProblem && state.opened === null && (
        <div className="project-empty">
          <Problem text={state.checkpointProblem} />
        </div>
      )}
      {state.checkpoints.length === 0 && (
        <div className="project-empty">
          <Note>No checkpoints saved yet. Save one before a risky change.</Note>
        </div>
      )}
      <div className="project-rows">
        {state.checkpoints.map((one) => (
          <WorkLine
            key={one.id}
            title={one.title}
            note={[one.branch, count(one.files, "file")].filter(Boolean).join(", ")}
            trailing={shortTime(one.at) || null}
            onOpen={() => onOpen(one)}
          />
        ))}
      </div>
      <Rule />
    </Section>
  );
}
