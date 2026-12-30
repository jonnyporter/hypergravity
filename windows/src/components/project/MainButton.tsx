import { useState } from "react";
import { Pill } from "../mac";
import type { Picture } from "./model";
import { Note } from "./parts";
import type { MainButton as Kind, ProjectState, ProjectWork } from "./work";

/** What the project needs most now. At most one of these stands on the page. */
export function MainButton({ kind, picture, state, work, isReadOnly, onOpenPiece }: { kind: Kind | null; picture: Picture; state: ProjectState; work: ProjectWork; isReadOnly: boolean; onOpenPiece: (piece: string) => void }) {
  const [isAsking, setIsAsking] = useState(false);
  const isFilled = !isReadOnly;
  if (isAsking && !picture.hasGit && state.knowsStartGit) {
    return (
      <div className="project-start-git">
        <strong>Start Git in {picture.name}?</strong>
        <Note>Creates an empty Git repository here. No files are changed or committed.</Note>
        <div className="project-buttons">
          <Pill filled={isFilled} disabled={state.isStartingGit || isReadOnly} onClick={() => void work.startGit()}>
            {state.isStartingGit ? "Starting Git" : "Start Git"}
          </Pill>
          <button type="button" className="project-quiet" disabled={state.isStartingGit} onClick={() => setIsAsking(false)}>
            Cancel
          </button>
        </div>
      </div>
    );
  }
  let button = null;
  if (state.landing.size > 0) {
    button = (
      <Pill filled={isFilled} disabled>
        Merging
      </Pill>
    );
  } else if (kind?.does === "start-git") {
    button = (
      <Pill filled={isFilled} disabled={isReadOnly} onClick={() => setIsAsking(true)}>
        Start Git
      </Pill>
    );
  } else if (kind?.does === "show-lost") {
    button = (
      <Pill filled={isFilled} onClick={() => onOpenPiece(kind.piece)}>
        Show missing lines
      </Pill>
    );
  } else if (kind?.does === "merge") {
    button = (
      <Pill filled={isFilled} disabled={isReadOnly} onClick={() => void work.mergeReady()}>
        {kind.count === 1 ? `Merge into ${kind.branch}` : `Merge ${kind.count} ready`}
      </Pill>
    );
  }
  return button && <div className="project-main-button">{button}</div>;
}
