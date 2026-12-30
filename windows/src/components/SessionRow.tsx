import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type MouseEvent, type ReactNode, type RefObject } from "react";
import { api, openExternalUrl } from "../api/client";
import { openTerminalAt, openWindow, revealPath } from "../api/native";
import { hasNoProject, laterChoices, lineOf, projectOf, runsSince, type SessionLine } from "../model/sessions";
import { canArchive, isWaiting, markOf } from "../model/work";
import { clock, nameOf, shortTime } from "../model/words";
import { app, deleteSession, putSession, refresh, useApp, wordsOf } from "../state/app";
import { preferences, setPreferences } from "../state/preferences";
import { setArchived, setLater, setPinned } from "../state/commands";
import { showProject, showSession, startNew, win, type Side } from "../state/window";
import type { ApprovalRequest, SessionSummary, UserQuestion, WorkStep } from "../types/hypergravity";
import { hasDraft, useDrafts } from "../state/drafts";
import { HGIconButton, StatusMark } from "./Icons";
import { Menu, Pill, ProblemLine, Quiet, type MenuEntry } from "./mac";
import "../styles/sidebar.css";

/** A sentence of the helper, in which code stands between backticks. */
export function Marked({ text }: { text: string }) {
  return (
    <>
      {text.split("`").map((part, index) => (index % 2 ? <code key={index}>{part}</code> : part))}
    </>
  );
}

/** When something last happened, or how long it has been running. */
export function SessionTime({ session }: { session: SessionSummary }) {
  const since = runsSince(session)?.getTime();
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (since === undefined) return;
    setNow(Date.now());
    const timer = window.setInterval(() => !document.hidden && setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [since]);
  return <time className="hg-row-time">{since === undefined ? shortTime(session.updated_at) : clock((now - since) / 1000)}</time>;
}

/**
 * The reason, and the folder after it where both fit in one line. In a single line the folder goes
 * first, but never the end of the reason. With more lines the folder has one of its own.
 */
function Reason({ line, lines }: { line: SessionLine; lines: number }) {
  const { reason, folder } = line;
  const box = useRef<HTMLSpanElement>(null);
  const whole = useRef<HTMLSpanElement>(null);
  const [fits, setFits] = useState(true);
  useLayoutEffect(() => {
    const look = () => box.current && whole.current && setFits(whole.current.offsetWidth <= box.current.clientWidth);
    const watch = new ResizeObserver(look);
    if (box.current) watch.observe(box.current);
    look();
    return () => watch.disconnect();
  }, [reason, folder]);
  return (
    <span ref={box} className="hg-row-reason" style={{ WebkitLineClamp: fits ? 1 : Math.max(2, lines) }}>
      <Marked text={reason} />
      {folder && (fits || lines > 1) && <span className={`hg-row-folder${fits ? "" : " is-below"}`}>{fits ? `, ${folder}` : folder}</span>}
      <span ref={whole} className="hg-row-whole" aria-hidden="true">
        <Marked text={reason} />
        {folder && `, ${folder}`}
      </span>
    </span>
  );
}

export type RowActions =
  | { kind: "approval"; approval: ApprovalRequest; canAllow: boolean; same: Array<{ id: string; title: string }> }
  | { kind: "question"; question: UserQuestion }
  | { kind: "work"; next: WorkStep | null; also: WorkStep[]; stops: boolean }
  | null;

/** What can be answered or started right in the list, as `ListRowActions`. */
export function actionsOf(session: SessionSummary, approval?: ApprovalRequest, question?: UserQuestion, same: Array<{ id: string; title: string }> = []): RowActions {
  if (approval) {
    const canAllow = canAllowInList(approval);
    return { kind: "approval", approval, canAllow, same: canAllow && approval.command ? same : [] };
  }
  if (question) return { kind: "question", question };
  const { work } = session;
  if (isWaiting(session) || work?.why === "secret" || work?.why === "approval" || work?.why === "question") return null;
  const next = work?.next ?? null;
  const also = work?.also ?? [];
  const stops = next?.do === "stop" || also.some((step) => step.do === "stop") || (session.is_active === true && work?.why !== "landing");
  return next || also.length || stops ? { kind: "work", next, also, stops } : null;
}

/** Whether the row has something to do that deserves the one filled button of a panel. */
export function isActionable(actions: RowActions): boolean {
  if (actions?.kind === "question") {
    const { options, allow_custom } = actions.question;
    const isShort = options.length <= 3 && options.every((option) => option.length <= 24);
    return options.length > 0 && !isShort && (Boolean(allow_custom) || options.length > 4);
  }
  return actions?.kind === "approval" || (actions?.kind === "work" && actions.next !== null && actions.next.do !== "stop" && !actions.next.quiet);
}

/** Only what can be read as a whole in the row, and cannot reach out of the sandbox. */
function canAllowInList(approval: ApprovalRequest): boolean {
  if (approval.tool_name.startsWith("computer")) return false;
  if (!approval.command) return Boolean(approval.diff_preview);
  // Characters that do not show could make it look like another command.
  const hidesSomething = /[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u.test(approval.command);
  return approval.sandboxed === true && approval.command.trim().length > 0 && approval.command.length <= 80 && !hidesSomething;
}

const PLACES: Record<string, Side> = {
  show_changes: "changes",
  show_checks: "checks",
  choose_checks: "checks",
  show_clash: "clash",
  show_lost: "main",
  undo_merge: "main",
  push_all: "main",
  pull_request: "request",
  keep_race: "race",
  remove_loser: "race",
  split_plan: "plan",
  start_group: "plan",
  land_group: "plan",
};

/** Does a step of a session, or leads to where it is decided. */
export async function takeStep(session: SessionSummary, step: WorkStep): Promise<void> {
  const url = session.work?.request?.url;
  if (step.do === "open_request" && url) return openExternalUrl(url);
  const side = PLACES[step.do] ?? (step.do === "open_request" ? "request" : undefined);
  if (side) return showSession(session.id, { side });
  if (step.do === "answer" || step.do === "go_back") return showSession(session.id);
  // What the row showed goes along, so that the helper can refuse what is no longer true.
  const why = step.do === "stop" ? undefined : session.work?.why;
  await api.sessionDo(session.id, { do: step.do, why, ...(step.agent ? { agent: step.agent } : {}) }).catch((error) => {
    // An older helper knows some of them by another way.
    if (step.do === "stop") return api.triggerNextStep(session.id, "stop");
    throw error;
  });
}

export interface SessionRowProps {
  session: SessionSummary;
  isOpen: boolean;
  /** The reason is whole as long as someone may have to do something. */
  lines?: number;
  showsActions?: boolean;
  /** Not under a heading that says the folder already. */
  showsFolder?: boolean;
  indent?: number;
  onOpen: () => void;
  onMove?: (by: number) => void;
  onEditing?: (isEditing: boolean) => void;
  /** A quieter line and one action, for those that are put aside. */
  aside?: { note?: string; title: string; onChoose: () => void };
  /** In the tray panel, where only the first thing to do has a filled button. */
  panel?: { isFirst: boolean };
}

export function SessionRow({ session, isOpen, lines = 1, showsActions = false, showsFolder = true, indent = 0, onOpen, onMove, onEditing, aside, panel }: SessionRowProps) {
  const approval = useApp((state) => state.pending.approvals.find((one) => one.session_id === session.id));
  const question = useApp((state) => state.pending.questions.find((one) => one.session_id === session.id));
  const same = useApp((state) => (approval ? state.pending.same_in_project?.[approval.id] : undefined));
  useDrafts();
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  const line = lineOf(session, approval, question);
  if (!showsFolder) line.folder = null;
  const actions = showsActions ? actionsOf(session, approval, question, same) : null;
  const onlyStops = actions?.kind === "work" && actions.stops && ![actions.next, ...actions.also].some((step) => step && step.do !== "stop");
  const command = actions?.kind === "approval" && actions.canAllow && approval?.command && !line.reason.includes(`\`${approval.command.trim()}\``) ? approval.command.trim() : null;
  const stop = () => void run("Stopping", () => takeStep(session, { do: "stop", title: "Stop" }));

  async function run(label: string, act: () => Promise<unknown>): Promise<void> {
    if (busy) return;
    setBusy(label);
    setProblem(null);
    try {
      await act();
    } catch (error) {
      setProblem(wordsOf(error));
    } finally {
      setBusy(null);
      void refresh();
    }
  }

  const time = busy === "Stopping" ? <span className="hg-row-note">Stopping</span> : <SessionTime session={session} />;
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.ctrlKey || event.altKey || event.shiftKey || !onMove) return;
    if (event.key === "ArrowUp" || event.key === "ArrowDown") {
      event.preventDefault();
      onMove(event.key === "ArrowUp" ? -1 : 1);
    }
  };
  const onContextMenu = (event: MouseEvent) => {
    event.preventDefault();
    setMenu({ x: event.clientX, y: event.clientY });
  };

  return (
    <div className={`hg-row${isOpen ? " is-open" : ""}${panel ? " is-panel" : ""}`} style={panel ? undefined : { marginInlineStart: 10 + indent }} onContextMenu={panel ? undefined : onContextMenu}>
      <button
        type="button"
        className="hg-row-main"
        data-session={session.id}
        aria-current={isOpen ? "page" : undefined}
        title={[session.title, line.reason.replace(/`/g, "")].join("\n")}
        onClick={onOpen}
        onKeyDown={onKeyDown}
      >
        <StatusMark kind={markOf(session)} size={panel ? 16 : 13} />
        <span className="hg-row-words">
          <span className="hg-row-head">
            <span className="hg-row-title">{session.title || "New session"}</span>
            {hasDraft(session.id) && <span className="hg-row-draft">Draft</span>}
            {!panel && time}
          </span>
          {aside?.note !== undefined ? <span className="hg-row-folder">{aside.note}</span> : <Reason line={line} lines={command ? 99 : lines} />}
          {command && <code className="hg-row-command">{command}</code>}
          {actions?.kind === "approval" && actions.same.length > 0 && (
            <span className="hg-row-reason">
              {actions.same.length === 1 ? `Same command in ${actions.same[0].title}` : `Same command in ${actions.same.length} other sessions`}
            </span>
          )}
          {actions?.kind === "work" && actions.next?.note && !session.work?.line.includes(actions.next.note) && <span className="hg-row-reason">{actions.next.note}</span>}
        </span>
        {panel && time}
      </button>
      {onlyStops && busy !== "Stopping" && <HGIconButton className="hg-row-stop" icon="stop" label="Stop current action" size={12} onClick={stop} />}
      {aside && (
        <div className="hg-row-actions">
          <Quiet tone="accent" onClick={aside.onChoose}>
            {aside.title}
          </Quiet>
        </div>
      )}
      {actions?.kind === "approval" && <ApprovalActions session={session} actions={actions} filled={panel?.isFirst} busy={busy} run={run} />}
      {actions?.kind === "question" && <QuestionActions key={actions.question.id} filled={panel?.isFirst} question={actions.question} busy={busy} run={run} onOpen={onOpen} onEditing={onEditing} />}
      {actions?.kind === "work" && !onlyStops && !(isOpen && actions.next?.do === "fix_checks" && !actions.also.length) && (
        <WorkActions session={session} actions={actions} filled={panel?.isFirst} busy={busy} run={run} onStop={stop} />
      )}
      {problem && (
        <div className="hg-row-actions">
          <ProblemLine text={problem} onClose={() => setProblem(null)} />
        </div>
      )}
      <Menu at={menu} entries={menu ? sessionMenu(session) : []} onClose={() => setMenu(null)} />
    </div>
  );
}

type Run = (label: string, act: () => Promise<unknown>) => Promise<void>;

/** An answer counts only once the question stood there for a moment. */
function useSettled(key: string): () => boolean {
  const since = useRef(0);
  useEffect(() => {
    since.current = Date.now();
  }, [key]);
  return () => Date.now() - since.current > 400;
}

function ApprovalActions({ session, actions, filled, busy, run }: { session: SessionSummary; actions: Extract<RowActions, { kind: "approval" }>; filled?: boolean; busy: string | null; run: Run }) {
  const { approval, canAllow, same } = actions;
  const isSettled = useSettled([approval.id, ...same.map((one) => one.id)].join());
  const work = session.work?.why === "approval" ? session.work : null;
  const titleOf = (action: string) => [work?.next, ...(work?.also ?? [])].find((step) => step?.do === action)?.title;
  const decide = (decision: "approve" | "reject" | "approve_always", label: string) => {
    if (!isSettled()) return;
    void run(label, async () => {
      await api.decideApproval(approval.id, decision);
      if (decision === "approve") for (const one of same) await api.decideApproval(one.id, decision);
    });
  };
  const always = canAllow && approval.command ? titleOf("always_allow") : undefined;
  return (
    <div className="hg-row-actions">
      {canAllow ? (
        <Pill small filled={filled} disabled={busy !== null} onClick={() => decide("approve", "Allowing")}>
          {busy === "Allowing" ? busy : same.length ? `Allow all ${same.length + 1}` : (titleOf("allow") ?? "Allow")}
        </Pill>
      ) : (
        <Pill
          small
          filled={filled}
          onClick={() => {
            showSession(session.id);
            win.set({ approval: approval.id });
          }}
        >
          Review
        </Pill>
      )}
      <Quiet disabled={busy !== null} onClick={() => decide("reject", "Sending")}>
        {titleOf("refuse") ?? "Deny"}
      </Quiet>
      {always && (
        <Quiet disabled={busy !== null} title="“Always here” allows only this exact command in this project." onClick={() => decide("approve_always", "Allowing")}>
          {always}
        </Quiet>
      )}
      <Counts diff={approval.diff_preview} />
    </div>
  );
}

function Counts({ diff }: { diff?: string | null }) {
  if (!diff) return null;
  const lines = diff.split("\n");
  const added = lines.filter((line) => line.startsWith("+") && !line.startsWith("+++")).length;
  const removed = lines.filter((line) => line.startsWith("-") && !line.startsWith("---")).length;
  return added || removed ? <ChangeCounts added={added} removed={removed} /> : null;
}

export function ChangeCounts({ added, removed }: { added: number; removed: number }) {
  return (
    <span className="hg-counts" aria-label={`${added} added, ${removed} removed`}>
      {added > 0 && <span className="is-added">+{added.toLocaleString("en-US")}</span>}
      {removed > 0 && <span className="is-removed">−{removed.toLocaleString("en-US")}</span>}
    </span>
  );
}

function QuestionActions({ question, filled, busy, run, onOpen, onEditing }: { question: UserQuestion; filled?: boolean; busy: string | null; run: Run; onOpen: () => void; onEditing?: (isEditing: boolean) => void }) {
  const isSettled = useSettled(question.id);
  const [showsField, setShowsField] = useState(false);
  const [text, setText] = useState("");
  const { options } = question;
  const isShort = options.length <= 3 && options.every((option) => option.length <= 24);
  const isStacked = !isShort && !question.allow_custom && options.length <= 4;
  const answer = (value: string) => {
    if (value.trim() && isSettled()) void run("Sending", () => api.answerQuestion(question.id, value.trim()));
  };
  if (options.length > 0 && !isShort && !isStacked) {
    return (
      <div className="hg-row-actions">
        <Pill small filled={filled} onClick={onOpen}>
          Answer
        </Pill>
      </div>
    );
  }
  return (
    <div className={`hg-row-actions ${isStacked ? "is-stacked" : ""}`}>
      {options.map((option) => (
        <Pill key={option} small disabled={busy !== null} onClick={() => answer(option)}>
          {option}
        </Pill>
      ))}
      {options.length > 0 && question.allow_custom && !showsField && <Quiet onClick={() => setShowsField(true)}>Other…</Quiet>}
      {(options.length === 0 || showsField) && (
        <form
          className="hg-row-field"
          onSubmit={(event) => {
            event.preventDefault();
            answer(text);
          }}
        >
          <input
            value={text}
            placeholder="Type an answer"
            aria-label="Type an answer"
            autoFocus={showsField}
            disabled={busy !== null}
            onChange={(event) => setText(event.target.value)}
            onFocus={() => onEditing?.(true)}
            onBlur={() => onEditing?.(false)}
          />
          <HGIconButton type="submit" icon="send" label="Send" size={14} disabled={busy !== null || !text.trim()} />
        </form>
      )}
    </div>
  );
}

/**
 * What a row leaves out so that the rest stands on one line: first the other steps, then the stop button.
 * They stay in the right click and in the session.
 */
function useLeaving(words: string): [RefObject<HTMLDivElement | null>, number] {
  const box = useRef<HTMLDivElement>(null);
  const [now, setNow] = useState({ key: "", leaves: 0 });
  const [width, setWidth] = useState(0);
  const key = `${width}|${words}`;
  const leaves = now.key === key ? now.leaves : 0;
  useLayoutEffect(() => {
    const watch = new ResizeObserver(([entry]) => setWidth(Math.round(entry.contentRect.width)));
    watch.observe(box.current!);
    return () => watch.disconnect();
  }, []);
  useLayoutEffect(() => {
    if (leaves < 2 && box.current!.scrollWidth > box.current!.clientWidth) setNow({ key, leaves: leaves + 1 });
  }, [key, leaves]);
  return [box, leaves];
}

function WorkActions({ session, actions, filled, busy, run, onStop }: { session: SessionSummary; actions: Extract<RowActions, { kind: "work" }>; filled?: boolean; busy: string | null; run: Run; onStop: () => void }) {
  const isSettled = useSettled([actions.next, ...actions.also].map((step) => step?.do).join());
  const take = (step: WorkStep) => isSettled() && void run(step.title, () => takeStep(session, step));
  const others = actions.also.filter((step) => step.do !== "stop");
  const [box, leaves] = useLeaving([actions.next, ...actions.also].map((step) => step?.title).join("|"));
  return (
    <div ref={box} className={`hg-row-actions ${actions.next ? "is-work" : ""}`}>
      {actions.next && actions.next.do !== "stop" && (
        actions.next.quiet ? (
          <Quiet disabled={busy !== null} onClick={() => take(actions.next!)}>{actions.next.title}</Quiet>
        ) : (
          <Pill small filled={filled} disabled={busy !== null} onClick={() => take(actions.next!)}>{actions.next.title}</Pill>
        )
      )}
      {(!actions.next || leaves < 1) && others.map((step) => (
        <Quiet key={step.do} disabled={busy !== null} onClick={() => take(step)}>
          {step.title}
        </Quiet>
      ))}
      {actions.stops && (!actions.next || leaves < 2) && <HGIconButton className="hg-row-stop is-inline" icon="stop" label="Stop current action" size={12} onClick={onStop} />}
    </div>
  );
}

/** What a right click on a session offers, in the list and on its title. */
export function sessionMenu(session: SessionSummary): MenuEntry[] {
  const say = (error: unknown) => app.set({ problem: wordsOf(error) });
  return [
    { title: "Open in separate window", icon: "outside", onChoose: () => void openWindow("session", { id: session.id }) },
    ...(hasNoProject(session) ? [] : [{ title: "Open project", icon: "home" as const, onChoose: () => showProject(projectOf(session)) }]),
    "line",
    ...(session.archived_at
      ? []
      : [
          { title: session.pinned ? "Unpin" : "Pin", icon: "pin" as const, onChoose: () => void setPinned(session, !session.pinned) },
          ...(session.later_until ? [{ title: "Bring back", icon: "clock" as const, onChoose: () => void setLater(session, "off") }] : []),
          { title: "Later", icon: "clock" as const, onChoose: () => {}, entries: laterChoices().map((choice) => ({ title: choice.title, onChoose: () => void setLater(session, choice.value()) })) },
        ]),
    {
      title: session.archived_at ? "Unarchive" : "Archive",
      icon: "archive",
      disabled: !session.archived_at && !canArchive(session),
      onChoose: () => void setArchived(session, !session.archived_at),
    },
    "line",
    { title: "Show folder in File Explorer", icon: "folder", onChoose: () => void revealPath(session.workspace_path).catch(say) },
    { title: "Open Terminal in folder", icon: "terminal", onChoose: () => void openTerminalAt(session.workspace_path).catch(say) },
    "line",
    { title: "Hide steps", icon: "eye", isOn: preferences().quietSteps, onChoose: () => setPreferences({ quietSteps: !preferences().quietSteps }) },
    {
      title: "Generate title again",
      icon: "refresh",
      onChoose: () =>
        void api
          .askSideQuestion(session.id, "Title", true)
          .then(async (reply) => {
            if (reply.answer) putSession(await api.updateSession(session.id, { title: reply.answer }));
          })
          .catch(say),
    },
    { title: "Rename…", icon: "edit", onChoose: () => win.set({ renames: session.id }) },
    {
      title: "Delete",
      icon: "trash",
      removes: true,
      onChoose: () => {
        const { place } = win.get();
        void deleteSession(session);
        if (place.to === "session" && place.id === session.id) startNew();
      },
    },
  ];
}

/** The picture of a project, or the first letter of its name. */
export function ProjectIcon({ path, name }: { path: string; name?: string }): ReactNode {
  const [image, setImage] = useState<string | null>(null);
  const changes = useApp((now) => now.iconChanges);
  useEffect(() => setImage(null), [path]);
  useEffect(() => {
    let isOver = false;
    void api
      .getProjectIcon(path)
      .then((reply) => !isOver && setImage(reply.image ?? null))
      .catch(() => {});
    return () => {
      isOver = true;
    };
  }, [path, changes]);
  const title = name || nameOf(path);
  return image ? <img className="hg-project-icon" src={image} alt="" /> : <span className="hg-project-icon" aria-hidden="true">{title.slice(0, 1).toUpperCase()}</span>;
}
