import { useEffect, useMemo, useState } from "react";
import { HGIcon } from "../components/Icons";
import { Pill, Quiet, Rule } from "../components/mac";
import { shortPath } from "../components/pc/tools/model";
import { ProjectActions } from "../components/project/Actions";
import { ActionsWork } from "../components/project/actionsWork";
import { Checkpoints } from "../components/project/Checkpoints";
import { Checks } from "../components/project/Checks";
import { FOLDED, graphOf, type Group } from "../components/project/graph";
import { MainButton } from "../components/project/MainButton";
import { Merging } from "../components/project/Merging";
import type { Picture } from "../components/project/model";
import { openUrl } from "../components/project/outside";
import { Problem, Section, Waiting, WorkHead, WorkLine } from "../components/project/parts";
import { Preferences } from "../components/project/Preferences";
import { ProjectGraph } from "../components/project/ProjectGraph";
import { EditableIcon } from "../components/project/ProjectIcon";
import { Repositories } from "../components/project/Repositories";
import { Running } from "../components/project/Running";
import { DiskSpace } from "../components/project/Space";
import { SpaceWork } from "../components/project/spaceWork";
import { mainButton, projectWork, type ProjectState, type ProjectWork } from "../components/project/work";
import { TopBar } from "../components/TopBar";
import { again } from "../model/again";
import { nameOf, shortTime } from "../model/words";
import { useApp } from "../state/app";
import { startNew, win } from "../state/window";
import "../styles/project.css";

const LOOKS_EVERY = 1500;
const SCANNING = "Scanning project";

const openPiece = (piece: string) => win.set({ projectSide: { piece } });

/** What can be cleared away, with a button that does it. */
function CleanUp({ graph, state, work, isReadOnly, onToggle }: { graph: ReturnType<typeof graphOf>; state: ProjectState; work: ProjectWork; isReadOnly: boolean; onToggle: (group: Group) => void }) {
  return (
    <Section label="To clean up">
      <div className="project-rows">
        {graph.cleanUp.map(({ id, title, note, stage, session }) => {
          const isRemoving = session !== null && state.removingCopies.has(session);
          return (
            <WorkLine key={id} title={title} note={note} onOpen={() => openPiece(id)}>
              {stage === "landed" && session && (
                <button type="button" className="project-quiet" disabled={isRemoving || isReadOnly} onClick={() => void work.removeCopy(session)}>
                  {isRemoving ? "Removing" : "Remove copy"}
                </button>
              )}
            </WorkLine>
          );
        })}
      </div>
      {graph.cleanUpFold && (
        <button type="button" className="project-quiet is-fold has-line" onClick={() => onToggle("cleanUp")}>
          {graph.cleanUpFold}
        </button>
      )}
      <Rule />
    </Section>
  );
}

function Loaded({ path, picture, state, work, isReadOnly }: { path: string; picture: Picture; state: ProjectState; work: ProjectWork; isReadOnly: boolean }) {
  const sessions = useApp((now) => now.sessions);
  const [filter, setFilter] = useState("");
  const [unfolded, setUnfolded] = useState(FOLDED);
  const graph = graphOf(picture, filter, unfolded);
  const toggle = (group: Group) => setUnfolded((now) => ({ ...now, [group]: !now[group] }));
  const { hasGit } = picture;
  const isFirstScan = picture.isLooking && !picture.target && picture.pieces.length === 0 && picture.moreLanded === 0;
  const button = mainButton(state, path, sessions);
  const isQuiet = isReadOnly || state.landing.size > 0 || button !== null;
  const updated = state.readAt && `Last updated ${shortTime(state.readAt)}`;

  const [actions] = useState(() => new ActionsWork(path, () => void work.refresh()));
  const [space] = useState(() => new SpaceWork(path));
  useEffect(() => {
    if (isReadOnly) return;
    if (!actions.get().hasLoaded || actions.get().problem) void actions.load();
    if (!space.get().hasLoaded || space.get().problem) void space.load();
  }, [actions, isReadOnly, space]);

  return (
    <>
      {isReadOnly && (
        <div className="project-offline" role="status">
          <span>Can’t reach your computer. Showing last known state.{updated && ` ${updated}`}</span>
          <button type="button" className="project-quiet" onClick={() => void work.load()}>
            Try again
          </button>
        </div>
      )}
      <WorkHead title={picture.headline} note={picture.detail} isLooking={isFirstScan && picture.headline === SCANNING} />
      {picture.isLooking && !(isFirstScan && picture.headline === SCANNING) && (
        <div className="project-looking">
          <Waiting size={14} text={SCANNING} />
        </div>
      )}
      {state.landingFailures.length > 0 && (
        <div style={{ paddingTop: 12 }}>
          <Problem text={state.landingFailures.map((one) => `${one.title}: ${one.line}`).join("\n")} />
        </div>
      )}
      {state.problem && !isReadOnly && (
        <div className="project-trouble">
          <Problem text={state.problem} />
          <button type="button" className="project-quiet" onClick={() => void work.load()}>
            Try again
          </button>
        </div>
      )}
      {!isFirstScan && <MainButton kind={button} picture={picture} state={state} work={work} isReadOnly={isReadOnly} onOpenPiece={openPiece} />}
      {hasGit && (graph.count > 0 || graph.more) && (
        <ProjectGraph graph={graph} project={picture.name} filter={filter} onFilter={setFilter} onToggle={toggle} onOpen={openPiece} />
      )}
      {hasGit && graph.cleanUp.length > 0 && <CleanUp graph={graph} state={state} work={work} isReadOnly={isReadOnly} onToggle={toggle} />}
      <Running picture={picture} state={state} work={work} isReadOnly={isReadOnly} />
      {hasGit && <Checks picture={picture} state={state} work={work} isReadOnly={isReadOnly} />}
      {hasGit && state.knowsCheckpoints && (
        <Checkpoints picture={picture} state={state} work={work} isReadOnly={isReadOnly} onOpen={({ id }) => win.set({ projectSide: { checkpoint: id } })} />
      )}
      {hasGit && !isFirstScan && <Merging path={path} picture={picture} isQuiet={isQuiet} isReadOnly={isReadOnly} onRemoveCopy={(session) => void work.removeCopy(session)} />}
      <div className="project-extras">
        <ProjectActions work={actions} isReadOnly={isReadOnly} onOpen={openUrl} />
        <DiskSpace work={space} isReadOnly={isReadOnly} />
      </div>
      <Repositories path={path} isReadOnly={isReadOnly} onSaved={() => void work.load()} />
      <Preferences picture={picture} state={state} work={work} isReadOnly={isReadOnly} />
    </>
  );
}

/** Nothing of the project can be shown. */
function Trouble({ title, problem, button, onClick }: { title: string; problem: string | null; button: string; onClick: () => void }) {
  return (
    <div className="project-stopped">
      <WorkHead title={title} />
      {problem && <Problem text={problem} />}
      <div>
        <Pill onClick={onClick}>{button}</Pill>
      </div>
    </div>
  );
}

/** Everything that is on its way to the main branch of a project, from `ProjectView.swift`. */
export function ProjectPage({ path }: { path: string }) {
  const work = useMemo(() => projectWork(path), [path]);
  const state = work.use((now) => now);
  const sessions = useApp((now) => now.sessions);
  const isConnected = useApp((now) => now.isConnected);
  const { picture } = state;
  const isReadOnly = !isConnected || state.isOffline;
  const isLooking = picture?.isLooking === true;

  useEffect(() => {
    if (isConnected || !work.get().picture) void work.load();
  }, [isConnected, work]);
  useEffect(() => work.followSessions(sessions, isConnected), [isConnected, sessions, work]);
  useEffect(() => {
    if (!isLooking) return;
    return again(LOOKS_EVERY, work.poll);
  }, [isLooking, work]);

  const name = picture?.name || nameOf(path);
  const folder = picture?.path || path;
  let content;
  if (!state.knowsProjects) content = <WorkHead title="Update Hypergravity on your computer to view projects." />;
  else if (state.isFolderMissing) content = <Trouble title={name} problem={state.problem} button="Back" onClick={() => startNew()} />;
  else if (picture) content = <Loaded path={path} picture={picture} state={state} work={work} isReadOnly={isReadOnly} />;
  else if (state.problem && !state.isLoading) content = <Trouble title={name} problem={state.problem} button="Try again" onClick={() => void work.load()} />;
  else {
    content = (
      <div className="project-first">
        <Waiting size={18} text={SCANNING} />
      </div>
    );
  }
  return (
    <div className="hg-column-page">
      <TopBar>
        <EditableIcon path={path} name={name} />
        <div className="project-bar" data-tauri-drag-region>
          <span data-tauri-drag-region title={name}>
            {name}
          </span>
          <span data-tauri-drag-region title={folder}>
            {shortPath(folder)}
          </span>
        </div>
        <Quiet onClick={() => startNew(folder)}>
          <HGIcon name="new" size={16} />
          New session
        </Quiet>
      </TopBar>
      <div className="project-page">
        <div className="project-column">{content}</div>
      </div>
    </div>
  );
}
