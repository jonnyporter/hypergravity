import { DesktopUpdates } from "./DesktopUpdates";
import { useEffect, useMemo, useRef, useState } from "react";
import { WaitingList } from "./conversation/WaitingMessages";
import { openWindow } from "../api/native";
import { api } from "../api/client";
import { entriesOf, hasNoProject, listSessions, NO_FOLDER, updates, type PlanRoof, type SessionGroup } from "../model/sessions";
import { stateOf } from "../model/work";
import { count, nameOf, number, samePath, shortTime } from "../model/words";
import { app, offerUndo, refresh, undoLast, useApp, wordsOf } from "../state/app";
import { setArchived, setLater, setListOrder } from "../state/commands";
import { onCommand, useKeys } from "../state/keymap";
import { useFrozenList } from "../state/listFreeze";
import { usePreferences } from "../state/preferences";
import { showDecisions, showProject, showRules, showSession, showThisPc, startNew, useWindow, win } from "../state/window";
import type { ProjectSummary, SessionSummary } from "../types/hypergravity";
import { HGDiscButton, HGIcon, HGIconButton, StatusMark } from "./Icons";
import { Chevron, MacLabel, Menu, ProblemLine, Quiet, Segments, type MenuEntry } from "./mac";
import { ProjectIcon, SessionRow } from "./SessionRow";
import { HoleOfThisPc, PcLines } from "./ThisPcSummary";
import { SidebarButton } from "./TopBar";
import { CloudRows } from "./side/CloudRows";
import "../styles/sidebar.css";

const FEW_PROJECTS = 4;

/** The name, this PC with its black hole, the order of the list, and all sessions. */
export function Sidebar() {
  const sessions = useApp((state) => state.sessions);
  const projects = useApp((state) => state.projects);
  const archivedCount = useApp((state) => state.archivedCount);
  const hasLoaded = useApp((state) => state.hasLoaded);
  const activeRules = useApp((state) => state.activeRules);
  const undo = useApp((state) => state.undo);
  const place = useWindow((state) => state.place);
  const { listOrder, slingshotEnabled, slingshotShortcut } = usePreferences();
  const newKeys = useKeys("newSession");
  const searchKeys = useKeys("search");

  const openID = place.to === "session" ? place.id : null;
  const live = useMemo(() => listSessions(sessions, listOrder, projects), [listOrder, projects, sessions]);
  const { groups, pending, control } = useFrozenList(live, listOrder, openID);
  const [expanded, toggleExpanded] = useToggles();
  const [collapsed, toggleCollapsed] = useToggles();
  const [openPlans, toggleOpenPlan, setPlanOpen] = useToggles();
  const [aside, setAside] = useState<"later" | "archived" | null>(null);
  const scrollEnd = useRef(0);
  const list = useRef<HTMLDivElement>(null);

  const undoID = undo?.sessionId;
  useEffect(() => {
    if (undoID) control.reorder();
  }, [control, undoID]);

  const openPlan = sessions.find((one) => one.id === openID)?.work?.group?.id;
  useEffect(() => {
    if (openPlan) setPlanOpen(openPlan);
  }, [openPlan, setPlanOpen]);

  // The keys follow the list as it stands on the screen.
  useEffect(() => {
    const ids = () => live.all.map((one) => one.id);
    const step = (by: number) => () => {
      const all = ids();
      if (!all.length) return false;
      const at = openID ? all.indexOf(openID) : -1;
      showSession(all[at < 0 ? (by > 0 ? 0 : all.length - 1) : (at + by + all.length) % all.length]);
    };
    const stops = [
      onCommand("previousSession", step(-1)),
      onCommand("nextSession", step(1)),
      onCommand("nextWaiting", () => {
        const { waiting } = live;
        if (!waiting.length) return false;
        showSession(waiting[(waiting.findIndex((one) => one.id === openID) + 1) % waiting.length].id);
      }),
    ];
    return () => stops.forEach((stop) => stop());
  }, [live, openID]);

  const onScroll = () => {
    control.hold("scrolling");
    window.clearTimeout(scrollEnd.current);
    scrollEnd.current = window.setTimeout(() => control.release("scrolling"), 180);
  };
  const move = (from: string, by: number) => {
    const rows = [...(list.current?.querySelectorAll<HTMLElement>("[data-session]") ?? [])];
    const next = rows[rows.findIndex((row) => row.dataset.session === from) + by];
    next?.focus();
    next?.scrollIntoView({ block: "nearest" });
  };

  const row = (session: SessionSummary, showsFolder: boolean, indent = 0) => (
    <SessionRow
      key={session.id}
      session={session}
      isOpen={session.id === openID}
      lines={stateOf(session) === "done" ? 1 : 3}
      showsActions
      showsFolder={showsFolder}
      indent={indent}
      onOpen={() => {
        control.touch();
        showSession(session.id);
      }}
      onMove={(by) => move(session.id, by)}
      onEditing={(isEditing) => (isEditing ? control.hold("editing") : control.release("editing"))}
    />
  );

  const listed = new Set(groups.filter((group) => group.kind === "project").map((group) => samePath(group.path ?? "")));
  const quiet = listOrder === "project" ? projects.filter((project) => !listed.has(samePath(project.path))) : [];
  const hasAside = live.later.length > 0 || archivedCount > 0;

  return (
    <nav
      className="hg-sidebar"
      aria-label="Sessions"
      onPointerEnter={() => control.hold("hover")}
      onPointerLeave={() => control.release("hover")}
    >
      <div className="hg-sidebar-drag" data-tauri-drag-region>
        <SidebarButton isOpen onClick={() => win.set({ showsSidebar: false })} />
      </div>
      <div className="hg-sidebar-brand">
        <h1>Hypergravity</h1>
        <HGDiscButton icon="new" label="New session" shortcut={newKeys} filled={false} onClick={() => startNew()} />
      </div>
      <button type="button" className="hg-this-pc" title="Models and memory" onClick={() => showThisPc()}>
        <HoleOfThisPc size={62} />
        <PcLines />
      </button>
      <div className="hg-sidebar-kept"><WaitingList /></div>
      {(groups.length > 0 || hasAside) && (
        <div className="hg-sidebar-order">
          <Segments
            label="Session order"
            options={[
              { value: "state", title: "By state" },
              { value: "project", title: "By project" },
            ]}
            value={listOrder}
            onChange={(next) => void setListOrder(next)}
          />
        </div>
      )}
      <div className={`hg-sidebar-pending ${pending > 0 ? "has-updates" : ""}`}>
        {pending > 0 && (
          <>
            <span>{updates(pending)}</span>
            <Quiet tone="accent" onClick={control.reorder}>
              Reorder
            </Quiet>
          </>
        )}
      </div>

      <div ref={list} className="hg-sidebar-scroll" style={{ paddingBottom: undo ? 64 : 16 }} onScroll={onScroll}>
        {activeRules > 0 && (
          <button type="button" className="hg-sidebar-top" onClick={() => showRules()}>
            <strong>Rules</strong>
            <span>{number(activeRules)} on</span>
          </button>
        )}
        {live.waiting.length >= 2 && (
          <button type="button" className="hg-sidebar-top is-accent" onClick={() => showDecisions()}>
            <strong>{decisionsLine(live.waiting.length)}</strong>
          </button>
        )}
        <div className="hg-sidebar-groups">
          <CloudRows excluding={groups.flatMap((group) => (group.kind === "project" && group.path ? [group.path] : []))} />
          {groups.map((group) => {
            const isCollapsed = group.kind === "project" && collapsed.has(group.id);
            const { shown, hidesSome } = entriesOf(group, live.plans, openID, expanded.has(group.id));
            if (!shown.length) return null;
            return (
              <section key={group.id}>
                <Heading group={group} project={projects.find((one) => samePath(one.path) === samePath(group.path ?? ""))} isCollapsed={isCollapsed} onToggle={() => { control.touch(); toggleCollapsed(group.id); }} />
                {!isCollapsed && (
                  <>
                    {group.kind === "project" && group.path && <CloudRows folder={group.path} />}
                    {shown.map((entry) =>
                      entry.session ? (
                        row(entry.session, group.kind !== "project")
                      ) : (
                        <Plan key={entry.id} plan={entry.plan} isOpen={openPlans.has(entry.plan.id)} onToggle={() => { control.touch(); toggleOpenPlan(entry.plan.id); }}>
                          {entry.plan.sessions.map((session) => row(session, group.kind !== "project", 18))}
                        </Plan>
                      )
                    )}
                    {hidesSome && (
                      <Quiet className="hg-sidebar-all" onClick={() => { control.touch(); toggleExpanded(group.id); }}>
                        {expanded.has(group.id) ? "Show fewer" : `Show all ${number(group.sessions.length)}`}
                      </Quiet>
                    )}
                  </>
                )}
              </section>
            );
          })}
          {quiet.length > 0 && <QuietProjects projects={quiet} openPath={place.to === "project" ? place.path : null} />}
          {hasLoaded && !groups.length && !hasAside && <p className="hg-sidebar-empty">No sessions yet.</p>}
          {hasAside && (
            <section>
              <div className="hg-sidebar-aside">
                {live.later.length > 0 && (
                  <Quiet tone={aside === "later" ? "ink" : "muted"} aria-expanded={aside === "later"} onClick={() => setAside(aside === "later" ? null : "later")}>
                    Later, {number(live.later.length)}
                  </Quiet>
                )}
                {archivedCount > 0 && (
                  <Quiet tone={aside === "archived" ? "ink" : "muted"} aria-expanded={aside === "archived"} onClick={() => setAside(aside === "archived" ? null : "archived")}>
                    Archived, {number(archivedCount)}
                  </Quiet>
                )}
              </div>
              {aside === "later" && live.later.length > 0 && (
                <>
                  <MacLabel>Later</MacLabel>
                  {live.later.map((session) => (
                    <SessionRow
                      key={session.id}
                      session={session}
                      isOpen={session.id === openID}
                      onOpen={() => showSession(session.id)}
                      aside={{ note: untilWords(session), title: "Bring back", onChoose: () => void setLater(session, "off") }}
                    />
                  ))}
                </>
              )}
              {aside === "archived" && archivedCount > 0 && <Archived openID={openID} />}
            </section>
          )}
        </div>
      </div>

      {undo && (
        <div className="hg-undo" role="status">
          <span>
            {undo.verb} “{undo.title}”
          </span>
          <Quiet tone="accent" onClick={() => void undoLast()}>
            Undo
          </Quiet>
        </div>
      )}

      <DesktopUpdates sidebar />
      <footer className="hg-sidebar-foot">
        <HGIconButton icon="search" label="Search and open a session" shortcut={searchKeys} onClick={() => win.set({ isSearching: true })} />
        <span />
        {activeRules === 0 && (
          <Quiet onClick={() => showRules()}>
            <HGIcon name="clock" size={14} color="var(--hg-dim)" />
            Rules
          </Quiet>
        )}
        <span />
        {slingshotEnabled && <HGIconButton icon="sling" label="Slingshot" shortcut={slingshotShortcut} onClick={() => void openWindow("slingshot")} />}
        <HGIconButton icon="phone" label="Pair a device" onClick={() => void openWindow("pair")} />
        <HGIconButton icon="settings" label="Settings" shortcut="Ctrl+," onClick={() => void openWindow("settings")} />
      </footer>
    </nav>
  );
}

function useToggles(): [Set<string>, (id: string) => void, (id: string) => void] {
  const [ids, setIds] = useState<Set<string>>(() => new Set());
  const actions = useMemo(
    () => ({
      toggle: (id: string) =>
        setIds((now) => {
          const next = new Set(now);
          if (!next.delete(id)) next.add(id);
          return next;
        }),
      add: (id: string) => setIds((now) => (now.has(id) ? now : new Set(now).add(id))),
    }),
    []
  );
  return [ids, actions.toggle, actions.add];
}

/** "3 decisions, about a minute". Each takes about 20 seconds. */
function decisionsLine(waiting: number): string {
  const seconds = waiting * 20;
  const long = seconds < 45 ? "under a minute" : seconds < 90 ? "about a minute" : `about ${Math.max(2, Math.round(seconds / 60))} minutes`;
  return `${count(waiting, "decision")}, ${long}`;
}

function untilWords(session: SessionSummary): string {
  const until = session.later_until === "needs_you" ? "" : shortTime(session.later_until);
  return until ? `Until ${until}` : "Until it needs you";
}

function Heading({ group, project, isCollapsed, onToggle }: { group: SessionGroup; project?: ProjectSummary; isCollapsed: boolean; onToggle: () => void }) {
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  if (group.kind !== "project") return <MacLabel>{group.title}</MacLabel>;
  const path = group.path && group.path !== NO_FOLDER && !hasNoProject(group.sessions[0]) ? group.path : null;
  return (
    <div className="hg-project-heading">
      <button type="button" className="hg-project-fold" aria-label={group.title} aria-expanded={!isCollapsed} onClick={onToggle}>
        <Chevron to={isCollapsed ? "forward" : "down"} width={5} />
      </button>
      <button
        type="button"
        className="hg-project-name"
        disabled={!path}
        title={path ? "Open project" : undefined}
        onClick={() => path && showProject(path)}
        onContextMenu={(event) => {
          if (!project) return;
          event.preventDefault();
          setMenu({ x: event.clientX, y: event.clientY });
        }}
      >
        {path && <ProjectIcon path={path} name={group.title} />}
        <h3>{group.title}</h3>
        <span>{number(group.sessions.length)}</span>
      </button>
      {project && <Menu at={menu} entries={menu ? projectMenu(project) : []} onClose={() => setMenu(null)} />}
    </div>
  );
}

/** Moves a project in the list, with the way back. */
async function organizeProject(project: ProjectSummary, patch: { pinned?: boolean; archived?: boolean }): Promise<void> {
  const back = { ...(patch.pinned === undefined ? {} : { pinned: !patch.pinned }), ...(patch.archived === undefined ? {} : { archived: !patch.archived }) };
  const verb = patch.pinned === undefined ? (patch.archived ? "Archived" : "Unarchived") : patch.pinned ? "Pinned" : "Unpinned";
  try {
    await api.updateProject(project.path, patch);
    offerUndo({ sessionId: project.path, title: project.name, verb, undo: async () => void (await api.updateProject(project.path, back)) });
  } catch (error) {
    app.set({ problem: wordsOf(error) });
  }
  await refresh();
}

function projectMenu(project: ProjectSummary): MenuEntry[] {
  return [
    ...(project.missing ? [] : [{ title: project.pinned ? "Unpin" : "Pin", icon: "pin" as const, onChoose: () => void organizeProject(project, { pinned: !project.pinned }) }]),
    {
      title: project.archived ? "Unarchive" : project.missing ? "Archive missing folder" : "Archive",
      icon: "archive",
      onChoose: () => void organizeProject(project, { archived: !project.archived }),
    },
  ];
}

/** Parts of a plan under one line. */
function Plan({ plan, isOpen, onToggle, children }: { plan: PlanRoof; isOpen: boolean; onToggle: () => void; children: React.ReactNode }) {
  const kind = { needs_you: "waiting", ready: "ready", working: "working", done: "done" } as const;
  return (
    <>
      <div className="hg-row" style={{ marginInlineStart: 10 }}>
        <button type="button" className="hg-row-main" aria-expanded={isOpen} onClick={onToggle}>
          <StatusMark kind={kind[plan.state]} size={13} />
          <span className="hg-row-words">
            <span className="hg-row-head">
              <span className="hg-row-title">{plan.title}</span>
              <Chevron to={isOpen ? "down" : "forward"} width={5} />
            </span>
            <span className="hg-row-reason">{plan.summary}</span>
          </span>
        </button>
      </div>
      {isOpen && children}
    </>
  );
}

/** By project, those without a session still have their place. */
function QuietProjects({ projects, openPath }: { projects: ProjectSummary[]; openPath: string | null }) {
  const [showsAll, setShowsAll] = useState(false);
  const [showsArchived, setShowsArchived] = useState(false);
  const [menu, setMenu] = useState<{ x: number; y: number; project: ProjectSummary } | null>(null);
  const archived = projects.filter((project) => project.archived);
  const all = projects.filter((project) => !project.archived);
  const row = (project: ProjectSummary) => {
    const isOpen = openPath !== null && samePath(openPath) === samePath(project.path);
    return (
      <button
        key={project.path}
        type="button"
        className={`hg-project-row ${isOpen ? "is-open" : ""}`}
        aria-current={isOpen ? "page" : undefined}
        title={project.path}
        onClick={() => showProject(project.path)}
        onContextMenu={(event) => {
          event.preventDefault();
          setMenu({ x: event.clientX, y: event.clientY, project });
        }}
      >
        {isOpen && <Chevron width={4.5} />}
        <ProjectIcon path={project.path} name={project.name} />
        <span>{project.name || nameOf(project.path)}</span>
      </button>
    );
  };
  return (
    <section>
      <MacLabel>Projects</MacLabel>
      {(showsAll ? all : all.slice(0, FEW_PROJECTS)).map(row)}
      {archived.length > 0 && (
        <Quiet className="hg-sidebar-all is-flush" aria-expanded={showsArchived} onClick={() => setShowsArchived(!showsArchived)}>
          Archived projects
        </Quiet>
      )}
      {showsArchived && archived.map(row)}
      {all.length > FEW_PROJECTS && (
        <Quiet className="hg-sidebar-all is-flush" onClick={() => setShowsAll(!showsAll)}>
          {showsAll ? "Show fewer" : `Show all ${number(all.length)}`}
        </Quiet>
      )}
      <Menu at={menu} entries={menu ? projectMenu(menu.project) : []} onClose={() => setMenu(null)} />
    </section>
  );
}

function Archived({ openID }: { openID: string | null }) {
  const [sessions, setSessions] = useState<SessionSummary[] | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const archivedCount = useApp((state) => state.archivedCount);
  const load = async (from: SessionSummary[]) => {
    try {
      const page = await api.listSessionsPage({ archived_only: true, limit: 50, offset: from.length });
      setSessions([...from, ...page.sessions]);
      setHasMore(page.has_more ?? false);
      setProblem(null);
    } catch (error) {
      setProblem(error instanceof Error ? error.message : String(error));
    }
  };
  useEffect(() => void load([]), [archivedCount]);
  return (
    <>
      <MacLabel>Archived</MacLabel>
      {problem && (
        <div className="hg-sidebar-problem">
          <ProblemLine text={problem} onClose={() => setProblem(null)} />
          <Quiet tone="accent" onClick={() => void load(sessions ?? [])}>
            Try again
          </Quiet>
        </div>
      )}
      {!sessions && !problem && <p className="hg-sidebar-empty">Loading</p>}
      {sessions?.map((session) => (
        <SessionRow
          key={session.id}
          session={session}
          isOpen={session.id === openID}
          onOpen={() => showSession(session.id)}
          aside={{ title: "Unarchive", onChoose: () => void setArchived(session, false) }}
        />
      ))}
      {hasMore && (
        <Quiet className="hg-sidebar-all" onClick={() => void load(sessions ?? [])}>
          Show more
        </Quiet>
      )}
    </>
  );
}
