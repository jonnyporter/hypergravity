import { useState } from "react";
import { count, number } from "../../model/words";
import { Pill, ProblemLine, Rule, Sheet } from "../mac";
import { diskSize, type Space, type SpaceFolder } from "./model";
import { Note, Problem, SectionLabel, useAnswer, Waiting } from "./parts";
import type { SpaceWork } from "./spaceWork";

const LIMIT = 10;
const safeOnes = (space: Space) => space.folders.filter((one) => one.isSafe);

function Folders({ folders }: { folders: SpaceFolder[] }) {
  const more = folders.length - LIMIT;
  return (
    <>
      {folders.slice(0, LIMIT).map((one) => (
        <div key={one.id} className="project-folder" title={one.id}>
          <span>{one.id}</span>
          <span>{diskSize(one.bytes)}</span>
        </div>
      ))}
      {more > 0 && <p className="project-note">and {number(more)} more</p>}
    </>
  );
}

function ClearSheet({ space, onClose, onConfirm }: { space: Space; onClose: () => void; onConfirm: () => void }) {
  const answers = useAnswer();
  const title = `Clear ${diskSize(space.clearable)} from ${count(space.copies, "copy", "copies")}?`;
  return (
    <Sheet open onClose={onClose} width={460} padding={26} label={title}>
      <div ref={answers} className="project-ask">
        <h2 className="mac-title">{title}</h2>
        <p>Removes only reinstallable package and build folders. Uncommitted changes stay untouched. Packages must be reinstalled when a copy is reopened.</p>
        <div className="project-ask-list" tabIndex={0}>
          <Folders folders={safeOnes(space)} />
          <Rule />
        </div>
        <div className="project-answers">
          <Pill onClick={onClose}>Cancel</Pill>
          <Pill removes onClick={onConfirm}>
            Clear caches
          </Pill>
        </div>
      </div>
    </Sheet>
  );
}

/** What the copies of this project take up, and what of it can be cleared. */
export function DiskSpace({ work, isReadOnly }: { work: SpaceWork; isReadOnly: boolean }) {
  const { isKnown, isMeasuring, isClearing, space, problem, notice } = work.use((now) => now);
  const [asked, setAsked] = useState<Space | null>(null);
  if (!isKnown || (!isMeasuring && !space && !problem)) return null;
  const hasSafe = space !== null && space.clearable > 0 && safeOnes(space).length > 0;
  return (
    <section>
      <SectionLabel>Disk space</SectionLabel>
      {problem && (
        <div className="project-empty">
          <Problem text={problem} />
          <button type="button" className="project-quiet" onClick={() => void work.load()}>
            Try again
          </button>
        </div>
      )}
      {isMeasuring && !space && (
        <div className="project-empty">
          <Waiting text="Measuring copies" />
        </div>
      )}
      {space && space.copies === 0 && !isMeasuring && (
        <div className="project-empty">
          <Note>No extra copies on disk</Note>
        </div>
      )}
      {space && space.copies > 0 && (
        <>
          <div className="project-space">
            <div className="project-action-words">
              <strong>
                {space.copies === 1 ? "1 copy uses" : `${number(space.copies)} copies use`} {diskSize(space.bytes)}
              </strong>
              {hasSafe && <span>{diskSize(space.clearable)} in package and build folders, work stays safe</span>}
            </div>
            {hasSafe && !isMeasuring && (
              <button type="button" className="project-quiet" disabled={isClearing || isReadOnly} onClick={() => setAsked(space)}>
                {isClearing ? "Clearing caches" : "Clear caches"}
              </button>
            )}
          </div>
          <div className="project-folders">
            <Folders folders={space.folders} />
          </div>
        </>
      )}
      <Rule />
      {notice && (
        <div className="project-space-notice">
          <ProblemLine isNote text={notice} onClose={work.dismissNotice} />
        </div>
      )}
      {asked && (
        <ClearSheet
          space={asked}
          onClose={() => setAsked(null)}
          onConfirm={() => {
            setAsked(null);
            void work.clear(safeOnes(asked).map((one) => one.id));
          }}
        />
      )}
    </section>
  );
}
