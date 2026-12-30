import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { api } from "../api/client";
import { APP_EVENTS, closeThisWindow, getOpenAtLogin, goTo, onEvent, openSystemSettings, openWindow, quitApp, sendEvent, setOpenAtLogin, type LoginState } from "../api/native";
import { ComputerStopBar } from "../components/ComputerStopBar";
import { PlanLimitsTable } from "../components/PlanLimitsTable";
import { SessionRow, actionsOf, isActionable } from "../components/SessionRow";
import { HoleOfThisPc, pcSentence } from "../components/ThisPcSummary";
import { Menu, Pill, Quiet, RowText, Rule, SwitchRow } from "../components/mac";
import { planLimits } from "../model/limits";
import { listSessions, updates, type SessionList } from "../model/sessions";
import { refresh, startApp, useApp, wordsOf } from "../state/app";
import { useFrozenList } from "../state/listFreeze";
import { setPreferences, usePreferences } from "../state/preferences";
import { SLINGSHOT_KEY } from "../state/slingshotKey";
import { startNew, win } from "../state/window";
import type { WorkerAgentUsage } from "../types/hypergravity";
import { PanelFrame, useEscape } from "./PanelFrame";

const MOST = 5;

/** What the tray icon opens, as `MenuBarPanel.swift`: this PC, up to five sessions, and the phone. */
export default function TrayPanel() {
  useEffect(startApp, []);
  useEscape();
  useEffect(followPlaces, []);
  const [isIntroduction, setIsIntroduction] = useState(false);
  const [shown, setShown] = useState(0);
  const prefs = usePreferences();

  // Opened by itself, the first time the last window was closed.
  useEffect(
    () =>
      onEvent<string | null>(APP_EVENTS.panelShown, (path) => {
        setIsIntroduction(path === "introduction");
        setShown((now) => now + 1);
        void refresh();
      }),
    []
  );

  return (
    <PanelFrame width={360} label="Hypergravity" className="hg-tray">
      {isIntroduction && (
        <div className="hg-tray-intro">
          <strong>Hypergravity stays in the system tray</strong>
          <span>Your phone can still connect. Use Quit to stop.</span>
        </div>
      )}
      <ThisPc />
      <ComputerStopBar />
      <Limits turn={shown} />
      <Sessions />
      {prefs.slingshotEnabled && <SlingshotRow shortcut={prefs.slingshotShortcut} />}
      <Phone />
      <OpenAtLogin turn={shown} />
      <SwitchRow title="Keep computer awake while working" isOn={prefs.keepAwake} onChange={(keepAwake) => setPreferences({ keepAwake })} />
      <Rule />
      <footer className="hg-tray-foot">
        <Quiet icon="new" onClick={() => startNew()}>
          New session
        </Quiet>
        <Quiet onClick={() => leave(() => openWindow("main"))}>Open window</Quiet>
        <Quiet onClick={() => void quitApp()}>Quit</Quiet>
      </footer>
    </PanelFrame>
  );
}

function leave(then: () => Promise<unknown>): void {
  void closeThisWindow();
  void then();
}

/** Rows and their buttons ask for a place in their window. Here that is the main one. */
function followPlaces(): () => void {
  return win.subscribe(() => {
    const { place, side, approval } = win.get();
    if (place.to === "start" && win.get().focus === 0) return;
    // An approval is named right after the session is shown.
    queueMicrotask(() => {
      const now = win.get();
      if (now.focus === 0) return;
      const wanted = now.approval ?? approval;
      win.set({ place: { to: "start" }, side: null, approval: null, focus: 0 });
      if (place.to === "start") leave(() => goTo({ to: "start" }));
      else if (place.to === "session") leave(() => goTo({ to: "session", id: place.id, ...(side ? { side } : {}), ...(wanted ? { approval: wanted } : {}) }));
    });
  });
}

function ThisPc() {
  const state = useApp((now) => now);
  const { title, note } = pcSentence(state);
  const button = useRef<HTMLSpanElement>(null);
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const all = state.models?.models ?? [];
  const loaded = all.find((one) => one.loaded);
  const usable = all.filter((one) => one.loaded || one.state === "ready");
  const isLoading = all.some((one) => one.state === "loading");
  const load = (id: string) => {
    setProblem(null);
    void api.loadModel(id).catch((error) => setProblem(wordsOf(error))).finally(() => void refresh());
  };
  return (
    <section className="hg-tray-pc" aria-label="This computer">
      <HoleOfThisPc size={104} />
      <div className="hg-tray-words">
        <strong>{title}</strong>
        {(problem ?? note) && <span className={problem ? "is-bad" : undefined}>{problem ?? note}</span>}
        {state.isConnected && (
          <span ref={button}>
            <Quiet
              row
              tone="accent"
              disabled={isLoading}
              aria-haspopup="menu"
              onClick={() => {
                const at = button.current?.getBoundingClientRect();
                if (at) setMenu({ x: at.left, y: at.bottom + 4 });
              }}
            >
              {loaded ? "Change model" : "Choose model"}
            </Quiet>
          </span>
        )}
      </div>
      <Menu
        at={menu}
        entries={[
          ...usable.slice(0, 12).map((one) => ({ title: one.display_name || one.id, isOn: one.loaded, onChoose: () => load(one.id) })),
          ...(usable.length ? (["line"] as const) : []),
          { title: "Models and memory", onChoose: () => leave(() => goTo({ to: "this-pc" })) },
        ]}
        onClose={() => setMenu(null)}
      />
    </section>
  );
}

function Limits({ turn }: { turn: number }) {
  const agents = useApp((state) => state.agents);
  const isConnected = useApp((state) => state.isConnected);
  const [workers, setWorkers] = useState<WorkerAgentUsage[]>([]);
  useEffect(() => {
    if (!isConnected) return;
    let isOver = false;
    void api
      .getWorkers({ days: 7 })
      .then((reply) => !isOver && setWorkers(reply.agents))
      .catch(() => {});
    return () => {
      isOver = true;
    };
  }, [isConnected, turn]);
  const rows = useMemo(() => planLimits(agents, workers), [agents, workers]);
  if (!rows.length) return null;
  return (
    <button type="button" className="hg-tray-limits" title="This computer" onClick={() => leave(() => goTo({ to: "this-pc" }))}>
      <PlanLimitsTable rows={rows} isShort />
    </button>
  );
}

/** What waits, is ready or works. Pinned ones stand where the others do, so that none is pushed out. */
function poolOf(list: SessionList): SessionList {
  const groups = list.groups.filter((group) => ["needs_you", "ready", "working"].includes(group.state));
  return { ...list, groups, all: groups.flatMap((group) => group.sessions) };
}

function Sessions() {
  const sessions = useApp((state) => state.sessions);
  const isConnected = useApp((state) => state.isConnected);
  const lastError = useApp((state) => state.connection?.lastError);
  const pendingWork = useApp((state) => state.pending);
  const live = useMemo(() => poolOf(listSessions(sessions.map((one) => (one.pinned ? { ...one, pinned: false } : one)), "state")), [sessions]);
  const { groups, pending, control } = useFrozenList(live, "state", null);
  const all = groups.flatMap((group) => group.sessions);
  const shown = all.slice(0, MOST);
  const hidden = live.all.length - shown.length;
  const first = shown.find((session) =>
    isActionable(
      actionsOf(
        session,
        pendingWork.approvals.find((one) => one.session_id === session.id),
        pendingWork.questions.find((one) => one.session_id === session.id)
      )
    )
  );
  return (
    <div onPointerEnter={() => control.hold("hover")} onPointerLeave={() => control.release("hover")}>
      {/* Its place is always there, so that rows never move when it comes. */}
      <div className="hg-tray-pending">
        {pending > 0 && (
          <>
            <span>{updates(pending)}</span>
            <Quiet tone="accent" onClick={() => control.reorder()}>
              Reorder
            </Quiet>
          </>
        )}
      </div>
      {shown.map((session) => (
        <SessionRow
          key={session.id}
          session={session}
          isOpen={false}
          lines={3}
          showsActions
          panel={{ isFirst: session.id === first?.id }}
          onOpen={() => leave(() => goTo({ to: "session", id: session.id }))}
          onEditing={(isEditing) => (isEditing ? control.hold(session.id) : control.release(session.id))}
        />
      ))}
      {hidden > 0 && (
        <button type="button" className="hg-tray-more" onClick={() => leave(() => openWindow("main"))}>
          {hidden} more
        </button>
      )}
      {!shown.length && <p className="hg-tray-empty">{isConnected ? "No sessions working" : lastError ? "Open the window to see what went wrong." : "Starting"}</p>}
      <Rule />
    </div>
  );
}

function SlingshotRow({ shortcut }: { shortcut: string }) {
  const isOn = useSyncExternalStore(
    (listener) => {
      window.addEventListener("storage", listener);
      return () => window.removeEventListener("storage", listener);
    },
    () => window.localStorage.getItem(SLINGSHOT_KEY) !== null
  );
  return (
    <button
      type="button"
      className={`hg-tray-slingshot${isOn ? " is-on" : ""}`}
      onClick={() => (isOn ? void sendEvent(APP_EVENTS.globalKey, "slingshot") : leave(() => openWindow("slingshot")))}
    >
      <span>{isOn ? "Stop Slingshot" : "Take over my computer"}</span>
      <kbd>{shortcut}</kbd>
    </button>
  );
}

const ROUTES: Record<string, string> = { tailscale: "Via Tailscale", relay: "Via relay" };

function Phone() {
  const devices = useApp((state) => state.devices);
  const connected = devices.find((one) => one.connected);
  return (
    <div className="hg-tray-phone">
      <RowText title={connected ? "Phone connected" : "No phone connected"} note={connected ? (ROUTES[connected.route ?? ""] ?? "Same network") : undefined} />
      <Pill onClick={() => leave(() => openWindow("pair"))}>{devices.length ? "Pair another" : "Pair a device"}</Pill>
    </div>
  );
}

/** Whether Windows starts the app, and the way there when Windows says no. */
function OpenAtLogin({ turn }: { turn: number }) {
  const [login, setLogin] = useState<LoginState | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => {
    void getOpenAtLogin().then(setLogin, () => {});
  }, [turn]);
  const blocked = login?.isBlocked ?? false;
  return (
    <div>
      <SwitchRow
        title="Open at login"
        note="Ready for your phone once you log in."
        isOn={login?.isOn ?? false}
        onChange={(isOn) => {
          setProblem(null);
          void setOpenAtLogin(isOn).then(setLogin, (error) => setProblem(wordsOf(error)));
        }}
      />
      {(blocked || problem) && (
        <div className="hg-tray-login">
          <p className="is-bad">{problem ?? "Turned off in the startup settings of Windows."}</p>
          <Pill small onClick={() => void openSystemSettings("startup")}>
            Open settings
          </Pill>
        </div>
      )}
    </div>
  );
}
