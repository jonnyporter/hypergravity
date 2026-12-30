import { Rule } from "../mac";
import type { Picture } from "./model";
import { PickRow, Section } from "./parts";
import type { ProjectState, ProjectWork } from "./work";

const sinceWords = (seconds: number) =>
  new Date(seconds * 1000).toLocaleString("en-US", { year: "numeric", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

/** How finished work leaves this project, and what its agents may do without asking. */
export function Preferences({ picture, state, work, isReadOnly }: { picture: Picture; state: ProjectState; work: ProjectWork; isReadOnly: boolean }) {
  const showsLanding = picture.hasGit && picture.takesRequests;
  const { alwaysAllowed, allowedSince, landsBy } = picture;
  if (!showsLanding && alwaysAllowed.length === 0) return null;
  const choose = (way: Picture["landsBy"]) => way !== landsBy && void work.setLandsBy(way);
  const isLocked = state.isSavingLandsBy || isReadOnly;
  return (
    <Section label="Settings">
      {showsLanding && (
        <div className="project-rows" role="radiogroup" aria-label="Settings">
          <PickRow isOne title={`Merge into ${picture.target ?? "main"}`} isOn={landsBy === "merge"} disabled={isLocked} onPick={() => choose("merge")} />
          <PickRow isOne title="Open pull request" isOn={landsBy === "pull_request"} disabled={isLocked} onPick={() => choose("pull_request")} />
        </div>
      )}
      {alwaysAllowed.length > 0 && (
        <>
          <p className={`project-allowed-label ${showsLanding ? "has-line" : ""}`}>Always allowed</p>
          <div className="project-rows">
            {alwaysAllowed.map((command) => {
              const isRemoving = state.removingAllowed.has(command);
              const since = allowedSince[command];
              return (
                <div key={command} className="project-allowed">
                  <span>
                    <code>{command}</code>
                    <span>
                      {picture.name}
                      {since !== undefined && <time>{sinceWords(since)}</time>}
                    </span>
                  </span>
                  <button type="button" className="project-quiet" disabled={isRemoving || isReadOnly} onClick={() => void work.removeAllowed(command)}>
                    {isRemoving ? "Removing" : "Remove"}
                  </button>
                </div>
              );
            })}
          </div>
        </>
      )}
      <Rule />
    </Section>
  );
}
