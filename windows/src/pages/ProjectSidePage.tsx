import { useCallback, useEffect, useMemo, useSyncExternalStore } from "react";
import { HGIconButton } from "../components/Icons";
import { PieceView } from "../components/project/PieceView";
import { RestoreView } from "../components/project/RestoreView";
import { mainButton, projectWork } from "../components/project/work";
import { TopBar } from "../components/TopBar";
import { nameOf } from "../model/words";
import { useApp } from "../state/app";
import { usePreferences } from "../state/preferences";
import { closeSide, divide, useWindow, type ProjectSide } from "../state/window";
import "../styles/project.css";

const onResize = (listener: () => void) => {
  window.addEventListener("resize", listener);
  return () => window.removeEventListener("resize", listener);
};

/** Whether the panel lies over the page, which then can't show a filled button of its own. */
function useCovers(): boolean {
  const width = useSyncExternalStore(onResize, () => window.innerWidth);
  const showsSidebar = useWindow((now) => now.showsSidebar);
  const wanted = usePreferences().sideWidth;
  return divide(width, showsSidebar, true, wanted).sideCovers;
}

/** One piece of work, or one checkpoint of a project. */
export function ProjectSidePage() {
  const place = useWindow((now) => now.place);
  const side = useWindow((now) => now.projectSide);
  return place.to === "project" && side ? <Panel path={place.path} side={side} /> : null;
}

function Panel({ path, side }: { path: string; side: ProjectSide }) {
  const work = useMemo(() => projectWork(path), [path]);
  const state = work.use((now) => now);
  const sessions = useApp((now) => now.sessions);
  const isConnected = useApp((now) => now.isConnected);
  const covers = useCovers();
  const piece = "piece" in side ? side.piece : null;
  const checkpoint = "checkpoint" in side ? side.checkpoint : null;
  const isRestoring = checkpoint !== null && state.opened?.id === checkpoint && state.phase.step === "restoring";
  const isQuiet = !isConnected || (!covers && (state.landing.size > 0 || mainButton(state, path, sessions) !== null));

  const close = useCallback(() => {
    const now = work.get();
    if (piece !== null && now.piece === piece) work.closePiece();
    if (checkpoint !== null && now.opened?.id === checkpoint) {
      if (now.phase.step === "restoring") return;
      work.closeCheckpoint();
    }
    closeSide();
  }, [checkpoint, piece, work]);

  useEffect(() => work.followSessions(sessions, isConnected), [isConnected, sessions, work]);
  // Before the window takes the key, which knows nothing of a restore that is under way.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented || document.querySelector("dialog[open], [data-popover]")) return;
      event.preventDefault();
      close();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [close]);

  const opened = checkpoint === null ? undefined : (state.checkpoints.find((one) => one.id === checkpoint) ?? (state.opened?.id === checkpoint ? state.opened : undefined));
  return (
    <div className="hg-column-page">
      <TopBar>
        <span className="project-side-title" data-tauri-drag-region>
          {piece === null ? "Checkpoints" : state.picture?.name || nameOf(path)}
        </span>
        <HGIconButton icon="close" label={covers ? "Back" : "Close panel"} shortcut="Esc" size={16} disabled={isRestoring} onClick={close} />
      </TopBar>
      {piece !== null && <PieceView key={piece} work={work} id={piece} isQuiet={isQuiet} isReadOnly={!isConnected} />}
      {opened && <RestoreView key={opened.id} work={work} checkpoint={opened} isQuiet={isQuiet} isReadOnly={!isConnected} onClose={close} />}
    </div>
  );
}
