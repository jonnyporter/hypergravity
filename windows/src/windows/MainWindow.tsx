import { useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { retryConnection, startApp, undoLast, useApp, app } from "../state/app";
import { goTo, onEvent, APP_EVENTS, openWindow, takeDropped, takeOpened, type GoTo } from "../api/native";
import { listenToKeys, loadKeymap } from "../state/keymap";
import { setPreferences, usePreferences } from "../state/preferences";
import { useCommands } from "../state/commands";
import { followFront } from "../state/front";
import { runServices } from "../state/services";
import { openGiven } from "../state/links";
import {
  LEAST_SIDE,
  closeSide,
  divide,
  hasSide,
  isSingle,
  openSide,
  showDecisions,
  showProject,
  showRules,
  showSession,
  showThisPc,
  startNew,
  useWindow,
  win,
  type PcPage,
  type Side,
} from "../state/window";
import { ColumnContext, PlainPage } from "../components/TopBar";
import { Sidebar } from "../components/Sidebar";
import { AskSheet } from "../components/AskSheet";
import { ComputerStopBar } from "../components/ComputerStopBar";
import { onDroppedElsewhere } from "../components/composer/dropped";
import { LaterMenu } from "../components/LaterMenu";
import { RenameSheet } from "../components/RenameSheet";
import { SureModal } from "../components/SureModal";
import { Quiet } from "../components/mac";
import { DecisionsPage } from "../pages/DecisionsPage";
import { FinderPanel } from "../pages/FinderPanel";
import { ImportSheet } from "../pages/ImportSheet";
import { ProjectPage } from "../pages/ProjectPage";
import { RulesPage } from "../pages/RulesPage";
import { SearchPanel } from "../pages/SearchPanel";
import { SessionPage } from "../pages/SessionPage";
import { SessionSide } from "../pages/SessionSide";
import { ProjectSidePage } from "../pages/ProjectSidePage";
import { StartPage } from "../pages/StartPage";
import { ThisPcPage } from "../pages/ThisPcPage";
import { WELCOMED_STORAGE_KEY } from "../components/WelcomeModal";
import { CaptionButtons } from "./WindowFrame";
import "../styles/window.css";

/**
 * The window: sessions at the left, the conversation in the middle, one panel at the right when it
 * is asked for. A window for one session is the same without the list.
 */
export function MainWindow() {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(() => window.innerWidth);
  const state = useWindow((now) => now);
  const prefs = usePreferences();
  const undo = useApp((now) => now.undo);
  const single = isSingle();

  useEffect(startApp, []);
  useEffect(() => {
    void loadKeymap();
    return listenToKeys();
  }, []);
  useEffect(followFront, []);
  useEffect(() => (single ? undefined : runServices()), [single]);
  useCommands();

  useLayoutEffect(() => {
    const read = () => setWidth(window.innerWidth);
    window.addEventListener("resize", read);
    return () => window.removeEventListener("resize", read);
  }, []);

  useEffect(() => {
    if (single) return onEvent<string>(APP_EVENTS.message, (message) => win.set({ message }));
    return onEvent<GoTo>(APP_EVENTS.goTo, follow);
  }, [single]);
  useEffect(() => {
    if (single) return;
    const open = () => void takeOpened().then((given) => given && openGiven(given));
    open();
    return onEvent(APP_EVENTS.opened, open);
  }, [single]);

  // A folder that is let go beside the message box is one to work in.
  useEffect(() => {
    if (single) return;
    return onDroppedElsewhere(async (paths) => {
      const folder = (await takeDropped(paths)).find((one) => one.isFolder);
      if (folder) startNew(folder.path);
    });
  }, [single]);

  // The first start tells what this app is, in a window of its own.
  useEffect(() => {
    if (!single && window.localStorage.getItem(WELCOMED_STORAGE_KEY) !== "1") void openWindow("welcome");
  }, [single]);

  // Esc closes the panel when nothing else took it.
  useEffect(() => {
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented || document.querySelector("dialog[open], [data-popover]")) return;
      if (closeSide()) event.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const panel = hasSide(state);
  const space = divide(width, state.showsSidebar && !single, panel, Math.max(prefs.sideWidth, state.wantedWidth ?? 0));
  const middle = useMemo(
    () => ({ isFirst: space.sidebar === 0, isLast: !panel, givesUpList: space.givesUpList, isSingle: single }),
    [panel, single, space.givesUpList, space.sidebar]
  );
  const side = useMemo(
    () => ({ isFirst: space.sidebar === 0 && space.sideCovers, isLast: true, givesUpList: space.givesUpList, isSingle: single }),
    [single, space.givesUpList, space.sideCovers, space.sidebar]
  );

  return (
    <div ref={box} className="hg-window" data-modal-behind={state.sure ? "true" : undefined}>
      <Connection />
      <div className="hg-columns">
        {space.sidebar > 0 && (
          <div className="hg-column-list" style={{ width: space.sidebar }}>
            <Sidebar />
          </div>
        )}
        {!space.sideCovers && (
          <ColumnContext.Provider value={middle}>
            <main className="hg-column-middle">
              <Middle />
            </main>
          </ColumnContext.Provider>
        )}
        {panel && (
          <ColumnContext.Provider value={side}>
            <aside className="hg-column-side" style={{ width: space.side }} aria-label="Side panel">
              {!space.sideCovers && <SideHandle width={space.side} widest={space.widestSide} />}
              {state.place.to === "project" ? <ProjectSidePage /> : <SessionSide covers={space.sideCovers} width={space.side} widest={space.widestSide} />}
            </aside>
          </ColumnContext.Provider>
        )}
      </div>
      <ComputerStopBar />
      <CaptionButtons />
      {space.sidebar === 0 && undo && !single && (
        <div className="hg-floating-undo" role="status">
          <span>{undo.title}</span>
          <Quiet tone="accent" onClick={() => void undoLast()}>
            Undo
          </Quiet>
        </div>
      )}
      {state.isSearching && <SearchPanel />}
      {state.finding && <FinderPanel key={state.finding} kind={state.finding} />}
      {state.isImporting && <ImportSheet />}
      <RenameSheet />
      <LaterMenu />
      <AskSheet />
      <SureModal request={state.sure} onClose={() => win.set({ sure: null })} />
    </div>
  );
}

function Middle() {
  const place = useWindow((now) => now.place);
  switch (place.to) {
    case "start":
      return <StartPage />;
    case "session":
      return <SessionPage key={place.id} id={place.id} />;
    case "project":
      return <ProjectPage key={place.path} path={place.path} />;
    case "decisions":
      return <DecisionsPage sessions={place.sessions} />;
    case "rules":
      return <RulesPage tab={place.tab} rule={place.rule} />;
    case "this-pc":
      return <ThisPcPage page={place.page} />;
    default:
      return <PlainPage title="Nothing here" text="Choose a session from the list." />;
  }
}

/** What another window or the tray asked for. */
function follow(place: GoTo): void {
  switch (place.to) {
    case "start":
      return startNew(place.folder);
    case "session":
      showSession(place.id);
      if (place.side) openSide(place.side as Side);
      if (place.approval) win.set({ approval: place.approval });
      return;
    case "project":
      return showProject(place.path);
    case "decisions":
      return showDecisions();
    case "rules":
      return showRules(place.tab);
    case "this-pc":
      return showThisPc(place.page as PcPage | undefined);
  }
}

/** Shows a session in this window, or in the main one when this window is about something else. */
export function leadTo(place: GoTo): void {
  if (isSingle()) void goTo(place);
  else follow(place);
}

/** Said while the helper on this PC does not answer. It usually starts within a second or two. */
function Connection() {
  const isConnected = useApp((now) => now.isConnected);
  const problem = useApp((now) => now.connection?.lastError ?? null);
  const said = useApp((now) => now.problem);
  const place = useWindow((now) => now.place.to);
  // The start page and a session say both beside the message box, and this computer that the helper did not start.
  const saysBoth = place === "start" || place === "session";
  const saysWhy = saysBoth || (place === "this-pc" && problem !== null);
  const [isLate, setIsLate] = useState(false);
  useEffect(() => {
    if (isConnected) return setIsLate(false);
    const timer = window.setTimeout(() => setIsLate(true), 4000);
    return () => window.clearTimeout(timer);
  }, [isConnected]);
  if (!isConnected && (isLate || problem) && !saysWhy) {
    return (
      <div className="hg-window-line" role="status">
        <span>{problem || "The Hypergravity helper is starting."}</span>
        <Quiet tone="accent" onClick={() => void retryConnection()}>
          Try again
        </Quiet>
      </div>
    );
  }
  if (!said || saysBoth) return null;
  return (
    <div className="hg-window-line is-problem" role="alert">
      <span>{said}</span>
      <Quiet onClick={() => app.set({ problem: null })}>Dismiss</Quiet>
    </div>
  );
}

/** The edge of the side panel, to make it wider or narrower. */
function SideHandle({ width, widest }: { width: number; widest: number }) {
  const start = useRef<{ x: number; width: number } | null>(null);
  const choose = (next: number) => {
    win.set({ hasChosenWidth: true, wantedWidth: null });
    setPreferences({ sideWidth: Math.round(Math.min(widest, Math.max(LEAST_SIDE, next))) });
  };
  const onPointerMove = (event: PointerEvent) => {
    if (start.current) choose(start.current.width + start.current.x - event.clientX);
  };
  const onKeyDown = (event: KeyboardEvent) => {
    const by = { ArrowLeft: 24, ArrowRight: -24 }[event.key];
    if (by) {
      event.preventDefault();
      choose(width + by);
    }
  };
  return (
    <div
      className="hg-side-handle"
      role="separator"
      tabIndex={0}
      aria-orientation="vertical"
      aria-label="Side panel"
      aria-valuenow={Math.round(width)}
      aria-valuemin={LEAST_SIDE}
      aria-valuemax={Math.round(widest)}
      onPointerDown={(event) => {
        event.currentTarget.setPointerCapture(event.pointerId);
        start.current = { x: event.clientX, width };
      }}
      onPointerMove={onPointerMove}
      onPointerUp={() => (start.current = null)}
      onPointerCancel={() => (start.current = null)}
      onKeyDown={onKeyDown}
    />
  );
}
