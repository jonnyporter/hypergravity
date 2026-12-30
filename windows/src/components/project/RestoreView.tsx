import { useEffect, useState, type ReactNode } from "react";
import { count, shortTime } from "../../model/words";
import { StatusMark } from "../Icons";
import { Pill, Rule } from "../mac";
import { shortPath } from "../pc/tools/model";
import type { Checkpoint, Restored } from "./model";
import { Note, PanelPage, PickRow, Problem, SectionLabel, Waiting, WorkHead } from "./parts";
import { undoPaths, type ProjectState, type ProjectWork, type RestorePhase } from "./work";

const KINDS: Record<Checkpoint["kind"], string> = { by_hand: "Saved by you", by_itself: "Automatic", before: "Before restore" };
const CHANGES = { changed: "Restores saved version", created: "Restores deleted file", removed: "Moves new file aside" };
const FAILED = { undo: "Couldn’t undo", restore: "Couldn’t restore files", preview: "Couldn’t check changes" };

function metaOf({ title, kind, branch, at }: Checkpoint): string {
  const kindWords = kind !== "by_hand" && title && KINDS[kind] !== title ? KINDS[kind] : null;
  return [title || KINDS[kind], branch, kindWords, shortTime(at)].filter(Boolean).join(", ");
}

function headOf(phase: RestorePhase, hasChanges: boolean): { title: string; note?: string } {
  switch (phase.step) {
    case "previewing":
      return { title: "Restore files" };
    case "ready":
      return hasChanges ? { title: "Restore files?" } : { title: "Nothing to restore", note: "Files already match this checkpoint." };
    case "restoring":
      return { title: "Restoring files", note: "This takes a moment." };
    case "restored":
      return { title: "Files restored", note: "Files restored. A safety checkpoint was saved first." };
    case "undone":
      return { title: "Undone", note: "Files are back to how they were before you restored them." };
    case "failed":
      return { title: FAILED[phase.again] };
  }
}

function Paths({ label, files }: { label: string; files: string[] }) {
  return (
    <>
      <SectionLabel>{label}</SectionLabel>
      <ul className="project-paths">
        {files.map((one) => (
          <li key={one}>{one}</li>
        ))}
      </ul>
      <Rule />
    </>
  );
}

function Outcome({ restored }: { restored: Restored }) {
  const { files, movedAside, movedTo } = restored;
  return (
    <>
      {movedAside.length > 0 && (
        <section className="project-restored">
          <p>
            Moved {count(movedAside.length, "new file")} to {movedTo?.trim() ? shortPath(movedTo.trim()) : "Quarantine"}.
          </p>
          <Paths label="Moved aside" files={movedAside} />
        </section>
      )}
      {files.length > 0 && (
        <section className="project-restored">
          <Paths label="Restored files" files={files} />
        </section>
      )}
    </>
  );
}

function FileChoices({ state, chosen, work }: { state: ProjectState; chosen: ReadonlySet<string>; work: ProjectWork }) {
  const changes = state.preview?.changes ?? [];
  const isAll = changes.every((one) => chosen.has(one.path));
  return (
    <section className={`project-choices ${changes.length > 1 ? "has-label" : ""}`}>
      {changes.length > 1 && (
        <SectionLabel
          trailing={
            <button type="button" className="project-quiet" onClick={() => work.chooseFiles(isAll ? [] : changes.map((one) => one.path))}>
              {isAll ? "Select none" : "Select all"}
            </button>
          }
        >
          Restore files
        </SectionLabel>
      )}
      <div className="project-rows">
        {changes.map(({ path, kind }) => {
          const isOn = chosen.has(path);
          return <PickRow key={path} title={path} note={CHANGES[kind]} isOn={isOn} onPick={() => work.chooseFiles(isOn ? [...chosen].filter((one) => one !== path) : [...chosen, path])} />;
        })}
      </div>
      <Rule />
    </section>
  );
}

/** What a checkpoint would bring back, the restore, and the way back from it. From `ProjectCheckpointsView.swift`. */
export function RestoreView({ work, checkpoint, isQuiet, isReadOnly, onClose }: { work: ProjectWork; checkpoint: Checkpoint; isQuiet: boolean; isReadOnly: boolean; onClose: () => void }) {
  const state = work.use((now) => now);
  const [wasBlocked, setWasBlocked] = useState(false);
  const isCurrent = state.opened?.id === checkpoint.id;

  const open = () => {
    const { opened, phase, knowsCheckpoints } = work.get();
    if (!knowsCheckpoints) return;
    const isHere = opened?.id === checkpoint.id;
    setWasBlocked(!isHere && phase.step === "restoring");
    const isUnderWay = isHere && ["previewing", "restoring", "restored"].includes(phase.step);
    if (!isUnderWay) void work.openCheckpoint(checkpoint);
  };
  useEffect(open, [checkpoint.id, work]);

  const cancel = (title: string, disabled = false) => (
    <button type="button" className="project-quiet" disabled={disabled} onClick={onClose}>
      {title}
    </button>
  );
  if (!state.knowsCheckpoints) {
    return (
      <PanelPage foot={<Pill onClick={onClose}>Done</Pill>}>
        <WorkHead title="Checkpoints unavailable" note="Update Hypergravity on your computer to use checkpoints." />
      </PanelPage>
    );
  }
  if (!isCurrent && (wasBlocked || state.phase.step === "restoring")) {
    return (
      <PanelPage
        foot={
          <div className="project-buttons">
            <Pill disabled={state.phase.step === "restoring"} onClick={open}>
              Try again
            </Pill>
            {cancel("Cancel")}
          </div>
        }
      >
        <WorkHead title="Restore in progress" note="Another restore is in progress. Wait for it to finish and try again." />
      </PanelPage>
    );
  }

  const phase: RestorePhase = isCurrent ? state.phase : { step: "previewing" };
  const preview = isCurrent ? state.preview : null;
  const restored = isCurrent ? state.restored : null;
  const hasChanges = preview !== null && preview.changes.length > 0;
  const { title, note } = headOf(phase, hasChanges);
  const meta = metaOf(checkpoint);
  const problems = [phase.step === "failed" ? phase.problem : null, isCurrent ? state.checkpointProblem : null];

  let buttons: ReactNode;
  switch (phase.step) {
    case "previewing":
      buttons = <Pill onClick={onClose}>Cancel</Pill>;
      break;
    case "ready":
      buttons = hasChanges ? (
        <>
          <Pill filled={!isQuiet} disabled={phase.chosen.size === 0 || isReadOnly} onClick={() => void work.restore()}>
            {phase.chosen.size === 0 ? "Restore files" : `Restore ${count(phase.chosen.size, "file")}`}
          </Pill>
          {cancel("Cancel")}
        </>
      ) : (
        <Pill onClick={onClose}>Done</Pill>
      );
      break;
    case "restoring":
      buttons = (
        <>
          <Pill filled={!isQuiet} disabled>
            Restoring files
          </Pill>
          {cancel("Cancel", true)}
        </>
      );
      break;
    case "restored":
      buttons =
        undoPaths(phase.result).length > 0 ? (
          <>
            <Pill icon="undo" disabled={isReadOnly} onClick={() => void work.undoRestore()}>
              Undo
            </Pill>
            {cancel("Done")}
          </>
        ) : (
          <Pill onClick={onClose}>Done</Pill>
        );
      break;
    case "undone":
      buttons = <Pill onClick={onClose}>Done</Pill>;
      break;
    case "failed":
      buttons = (
        <>
          <Pill disabled={isReadOnly} onClick={() => void work.retryRestore()}>
            Try again
          </Pill>
          {cancel(phase.again === "undo" ? "Done" : "Cancel")}
        </>
      );
  }

  return (
    <PanelPage
      foot={
        <>
          {[...new Set(problems)].map((one) => one && <Problem key={one} text={one} />)}
          <div className="project-buttons">{buttons}</div>
        </>
      }
    >
      <WorkHead title={title} note={note ?? meta} />
      {note && (
        <div style={{ paddingTop: 8 }}>
          <Note>{meta}</Note>
        </div>
      )}
      {phase.step === "previewing" && (
        <div style={{ paddingTop: 20 }}>
          <Waiting text="Checking files" />
        </div>
      )}
      {phase.step === "restoring" && (
        <div style={{ paddingTop: 16 }}>
          <StatusMark kind="working" size={16} spinner />
        </div>
      )}
      {preview && (
        <div className="project-limits">
          <Note>Private files and ignored files outside the checkpoint can’t be restored.</Note>
          {preview.cannotRestore.length > 0 && (
            <>
              <Note>Can’t restore these ignored files</Note>
              <Note>{preview.cannotRestore.join("\n")}</Note>
            </>
          )}
        </div>
      )}
      {phase.step === "ready" && preview?.branchMoved && hasChanges && (
        <div style={{ paddingTop: 10 }}>
          <Note>Commits stay unchanged. Only the selected files change.</Note>
        </div>
      )}
      {phase.step === "ready" && hasChanges && <FileChoices state={state} chosen={phase.chosen} work={work} />}
      {restored && (phase.step === "restored" || (phase.step === "failed" && phase.again === "undo")) && <Outcome restored={restored} />}
    </PanelPage>
  );
}
