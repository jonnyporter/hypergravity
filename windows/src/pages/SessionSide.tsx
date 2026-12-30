import { useLayoutEffect, useMemo, useRef, useState, type ComponentType, type CSSProperties, type ReactNode } from "react";
import { useLive, type LiveState } from "../components/conversation/live";
import { filledOf } from "../components/conversation/row";
import { useStanding } from "../components/conversation/standing";
import { HGIcon, HGIconButton } from "../components/Icons";
import { Quiet } from "../components/mac";
import { Agents as AgentsPage } from "../components/side/Agents";
import { agentsOf } from "../components/side/agentsWork";
import { Approval as ApprovalPage } from "../components/side/Approval";
import { ChangeRange } from "../components/side/ChangeRange";
import { Changes } from "../components/side/Changes";
import { changesOf } from "../components/side/changesWork";
import { Checks as ChecksPage } from "../components/side/Checks";
import { Clash as ClashPage } from "../components/side/Clash";
import type { PanelProps } from "../components/side/context";
import { Env as EnvPage } from "../components/side/Env";
import { Files as FilesPage } from "../components/side/Files";
import { gitOf } from "../components/side/git";
import { Main as MainPage } from "../components/side/Main";
import { Plan as PlanPage } from "../components/side/Plan";
import { Preview as PreviewPage } from "../components/side/Preview";
import { Race as RacePage } from "../components/side/Race";
import { Request as RequestPage } from "../components/side/Request";
import { useNewerQuestion, useWaiting } from "../components/side/waiting";
import { Agents, Checks, Clash, Computer, Env, Helpers, List, Preview, PullRequest, Screen } from "../components/side/words";
import { WorkList } from "../components/side/WorkList";
import { TopBar } from "../components/TopBar";
import type { IconName } from "../graphics/iconPaths";
import { hasNoProject } from "../model/sessions";
import { useApp } from "../state/app";
import { useKeys, type AppCommand } from "../state/keymap";
import { closeSide, openSide, SIDES, useWindow, type Side } from "../state/window";
import type { SessionSummary } from "../types/hypergravity";

const PAGES: Record<Side, { icon: IconName; title: string; command?: AppCommand; page: ComponentType<PanelProps> }> = {
  request: { icon: "request", title: PullRequest.fallbackTab, command: "request", page: RequestPage },
  changes: { icon: "changes", title: Screen.labelChanges, command: "changes", page: AllChanges },
  checks: { icon: "checks", title: Checks.name, command: "checks", page: ChecksPage },
  preview: { icon: "preview", title: Preview.title, command: "preview", page: PreviewPage },
  files: { icon: "folder", title: Screen.labelFiles, command: "files", page: FilesPage },
  env: { icon: "key", title: Env.title, command: "env", page: EnvPage },
  plan: { icon: "plan", title: Screen.labelPlan, command: "plan", page: PlanPage },
  clash: { icon: "clash", title: Clash.name, page: ClashPage },
  main: { icon: "branch", title: "main", page: MainPage },
  race: { icon: "race", title: Screen.labelRace, page: RacePage },
  workList: { icon: "tasks", title: Computer.workList, page: WorkList },
  agents: { icon: "talk", title: Agents.name, command: "agents", page: AgentsPage },
};

function AllChanges(props: PanelProps) {
  return (
    <ChangeRange session={props.session}>
      <Changes {...props} />
    </ChangeRange>
  );
}

/** The panel at the right of a session: an approval, or a page about its work. */
export function SessionSide(props: { covers: boolean; width: number; widest: number }) {
  const { place } = useWindow((state) => state);
  const id = place.to === "session" ? place.id : "";
  const session = useApp((state) => state.sessions.find((one) => one.id === id) ?? state.details[id]?.session);
  if (!session) return <Bar covers={props.covers} />;
  return <SidePanel key={id} session={session} {...props} />;
}

function Bar({ covers, children }: { covers: boolean; children?: ReactNode }) {
  return (
    <TopBar>
      {children ?? <div className="hg-side-tabs" data-tauri-drag-region />}
      <HGIconButton icon="close" label={covers ? Screen.labelBackToConversation : Screen.labelClosePanel} onClick={closeSide} />
    </TopBar>
  );
}

const NOTHING: ReadonlySet<string> = new Set();

function SidePanel({ session, covers, width, widest }: { session: SessionSummary; covers: boolean; width: number; widest: number }) {
  const [, live] = useLive(session.id);
  const side = useWindow((state) => state.side) ?? "changes";
  const open = useWindow((state) => state.approval);
  const waiting = useApp((state) => state.pending.approvals);
  const now = useStanding(session, live, null);
  // The session itself says it first. Until it has, the list of everything that waits does.
  const pending = live.approvals.some((one) => one.id === open) ? live.approvals : waiting;
  const approval = pending.find((one) => one.id === open);
  useWaiting(now.approval);
  useNewerQuestion(approval, live.approvals);

  const { row, work } = now;
  // The window has one filled button. Where the panel covers the conversation, nobody sees the one above the message box.
  const elsewhere = useMemo(() => (covers || !row ? NOTHING : new Set([row.next, ...row.also].flatMap((one) => one?.do ?? []))), [covers, row]);
  const Page = PAGES[side].page;
  return (
    <section className="hg-column-page" aria-label={Screen.labelSidePanel}>
      {approval ? (
        <>
          <Bar covers={covers}>
            <p className="hg-side-tabs side-needs-you" data-tauri-drag-region>{List.needsYou}</p>
          </Bar>
          <ApprovalPage key={approval.id} approval={approval} session={session} live={live} pending={pending} work={work} covers={covers} />
        </>
      ) : (
        <>
          <Tabs session={session} live={live} open={side} covers={covers} />
          <Page session={session} live={live} work={work} covers={covers} width={width} widest={widest} isQuiet={!covers && filledOf(row) !== undefined} elsewhere={elsewhere} />
        </>
      )}
    </section>
  );
}

function Tabs({ session, live, open, covers }: { session: SessionSummary; live: LiveState; open: Side; covers: boolean }) {
  const work = live.work ?? session.work;
  const isRepo = changesOf(session.id).use((state) => state.changes?.is_git_repo);
  const madeRequest = gitOf(session.id).use((state) => state.facts?.pull_request?.number);
  const request = work?.request?.number ?? madeRequest;
  const agents = agentsOf(live.messages, session.agent_id ?? "");
  const active = agents.reduce((sum, one) => sum + one.active, 0);
  const isAgentOpen = useWindow((state) => state.agent !== null);
  const has: Partial<Record<Side, boolean>> = {
    request: request !== undefined,
    changes: (work?.repos?.length ?? 0) > 0 || (isRepo ?? !hasNoProject(session)),
    checks: Boolean(work?.checks || work?.proof?.has_proof),
    preview: true,
    files: true,
    env: true,
    plan: live.plan.length > 0 || session.plan_steps.length > 0 || Boolean(work?.group),
    race: Boolean(work?.race),
    workList: Boolean(live.computer?.work_list),
    agents: agents.length > 0 || isAgentOpen,
  };
  const titleOf = (side: Side) => {
    if (side === "main") return work?.main?.branch || PAGES.main.title;
    if (side === "agents" && active > 0) return Helpers.active(active);
    if (side === "request" && request !== undefined) return PullRequest.tab(request);
    return PAGES[side].title;
  };
  const tabs = SIDES.filter((side) => has[side] || side === open);
  const words = tabs.map(titleOf).join("\n");

  // Where it gets narrow, only the open page keeps its word.
  const bar = useRef<HTMLDivElement>(null);
  const probe = useRef<HTMLDivElement>(null);
  const [showsWords, setShowsWords] = useState(true);
  const [ends, setEnds] = useState({ from: 0, to: 0 });
  const lookAtEnds = () => {
    const box = bar.current!;
    const far = box.scrollWidth - box.clientWidth;
    const next = { from: Math.min(24, box.scrollLeft), to: Math.max(0, Math.min(24, far - box.scrollLeft)) };
    setEnds((now) => (now.from === next.from && now.to === next.to ? now : next));
  };
  useLayoutEffect(() => {
    const box = bar.current!;
    const chosen = box.querySelector("[aria-selected=true]")!;
    const settle = () => {
      setShowsWords(probe.current!.offsetWidth <= box.clientWidth);
      box.scrollTo({ left: 0 });
      chosen.scrollIntoView({ block: "nearest", inline: "nearest" });
      lookAtEnds();
    };
    settle();
    const watch = new ResizeObserver(settle);
    for (const one of [box, probe.current!, chosen]) watch.observe(one);
    return () => watch.disconnect();
  }, [open, words, showsWords]);

  return (
    <Bar covers={covers}>
      <div
        ref={bar}
        className={`hg-side-tabs side-tabs ${showsWords ? "" : "is-narrow"} ${ends.from || ends.to ? "goes-on" : ""}`}
        style={{ "--from": `${ends.from}px`, "--to": `${ends.to}px` } as CSSProperties}
        role="tablist"
        data-tauri-drag-region
        onScroll={lookAtEnds}
        onWheel={(event) => (event.currentTarget.scrollLeft += event.deltaX || event.deltaY)}
      >
        <div className="side-tabs-probe" aria-hidden="true">
          <div ref={probe}>
            {tabs.map((side) => (
              <span key={side}>{titleOf(side)}</span>
            ))}
          </div>
        </div>
        {tabs.map((side) => (
          <Tab key={side} side={side} title={titleOf(side)} isOpen={side === open} showsWords={showsWords} />
        ))}
      </div>
    </Bar>
  );
}

function Tab({ side, title, isOpen, showsWords }: { side: Side; title: string; isOpen: boolean; showsWords: boolean }) {
  const { icon, command } = PAGES[side];
  const keys = useKeys(command ?? "changes");
  const shortcut = command ? keys : undefined;
  if (!showsWords && !isOpen) return <HGIconButton icon={icon} label={title} shortcut={shortcut} role="tab" aria-selected={false} onClick={() => openSide(side)} />;
  return (
    <Quiet row tone={isOpen ? "ink" : "muted"} role="tab" aria-selected={isOpen} title={shortcut ? `${title} (${shortcut})` : title} onClick={() => openSide(side)}>
      <HGIcon name={icon} size={16} />
      <span>{title}</span>
    </Quiet>
  );
}
