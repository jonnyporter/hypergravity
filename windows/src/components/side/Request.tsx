import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "../../api/client";
import { openWindow } from "../../api/native";
import { parseTime, shortTime } from "../../model/words";
import { useApp, wordsOf } from "../../state/app";
import { openChanges } from "../../state/window";
import { HGMark, type MarkKind } from "../Icons";
import { MacLabel, Pill, ProblemLine, Quiet, Rule, SwitchRow } from "../mac";
import { safeUrl } from "../project/mergeWork";
import { HOSTS } from "../project/model";
import { openUrl } from "../project/outside";
import { summaryOf } from "../project/Requests";
import type { PanelProps } from "./context";
import { gitOf, unpushedWords } from "./git";
import { GrowingField, names, Problem } from "./parts";
import { act } from "./sure";
import { Changes, Issues, Mark, PullRequest, Row, Screen, Sure } from "./words";

interface Check {
  name: string;
  state?: string | null;
  conclusion?: string | null;
  url?: string | null;
  workflow?: string | null;
  workflow_name?: string | null;
}

interface Thread {
  id: string;
  path?: string | null;
  line?: number | null;
  author?: string | null;
  body?: string | null;
  resolved?: boolean;
  outdated?: boolean;
  at?: string | null;
}

interface Summary {
  number: number;
  title?: string | null;
  url?: string | null;
  state?: string | null;
  is_draft?: boolean;
  failed?: number;
  waits_for?: string | null;
  unresolved_comments?: number;
  base?: string | null;
  head_sha?: string | null;
  host?: string | null;
}

interface Detail {
  request?: Summary | null;
  checks?: Check[];
  threads?: Thread[];
  base?: string | null;
  head_sha?: string | null;
  auto_merge?: boolean;
  watch_auto_fix?: boolean;
  watch_stopped?: boolean;
}

type Action = "merge" | "squash" | "auto_merge" | "ready" | "close" | "reopen" | "update_base";

const wordOf = (text?: string | null) => text?.trim().toLowerCase() ?? "";

const tokenOf = (check: Check) => wordOf(check.conclusion) || wordOf(check.state);
const isFailed = (check: Check) => ["failure", "failed", "error", "timed_out", "startup_failure", "action_required", "cancelled"].includes(tokenOf(check));
const isPassed = (check: Check) => ["success", "passed", "neutral", "skipped"].includes(tokenOf(check));

function resultOf(check: Check): string {
  const token = tokenOf(check);
  if (isFailed(check)) return token === "cancelled" ? Mark.stopped : Mark.failed;
  if (isPassed(check)) return token === "skipped" ? Screen.labelSkipped : Sure.passed;
  return ["queued", "waiting", "requested"].includes(token) ? Screen.labelWaiting : Screen.labelRunning;
}

const markOf = (check: Check): MarkKind => (isFailed(check) ? "failed" : isPassed(check) ? "arrived" : "working");
const isOpen = (detail: Detail) => wordOf(detail.request?.state ?? "open") === "open";
const headOf = (detail: Detail | null) => (detail?.head_sha ?? detail?.request?.head_sha)?.trim() || null;
const baseOf = (detail: Detail) => detail.base || detail.request?.base || "main";
const hostOf = (detail: Detail | null) => HOSTS[(detail?.request?.host ?? "github") as keyof typeof HOSTS]?.name ?? Screen.labelGithub;

/** The request with the counts of its own checks and comments, where the summary leaves them out. */
function known(detail: Detail) {
  const request = detail.request!;
  const checks = detail.checks ?? [];
  const isRunning = checks.some((check) => !isPassed(check) && !isFailed(check));
  return {
    number: request.number,
    url: request.url ?? "",
    title: request.title ?? "",
    author: "",
    state: request.state ?? "open",
    isDraft: request.is_draft === true,
    failed: Math.max(request.failed ?? 0, checks.filter(isFailed).length),
    waitsFor: request.waits_for?.trim() || (isRunning ? "checks" : null),
    unresolved: Math.max(request.unresolved_comments ?? 0, (detail.threads ?? []).filter((thread) => !thread.resolved).length),
  };
}

function stateWords(detail: Detail): string {
  const host = hostOf(detail);
  const state = wordOf(detail.request?.state);
  if (state === "merged") return Screen.labelMergedOn(host);
  if (state === "closed") return Screen.labelClosedOn(host);
  return Screen.labelOpenOn(host, summaryOf(known(detail)).toLowerCase());
}

function actionsOf(detail: Detail, target: string): Action[] {
  if (wordOf(detail.request?.state) === "closed") return ["reopen"];
  if (!isOpen(detail)) return [];
  const actions: Action[] = detail.request?.is_draft ? ["ready", "close"] : ["merge", "squash", "auto_merge", "close"];
  return baseOf(detail) === target ? actions : [...actions, "update_base"];
}

function titleOf(action: Action, isAuto: boolean, target: string): string {
  return {
    merge: PullRequest.merge,
    squash: PullRequest.squash,
    auto_merge: isAuto ? PullRequest.disableAutoMerge : PullRequest.enableAutoMerge,
    ready: PullRequest.markReady,
    close: PullRequest.close,
    reopen: PullRequest.reopen,
    update_base: PullRequest.retargetTo(target),
  }[action];
}

/** The pull request of a session: its checks, its comments and what can be done with it. */
export function Request({ session, work, isQuiet }: PanelProps) {
  const git = gitOf(session.id);
  const { facts, step, problem: gitProblem } = git.use((state) => state);
  const isConnected = useApp((state) => state.isConnected);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [isLoading, setLoading] = useState(true);
  const [isUnsupported, setUnsupported] = useState(false);
  const [isSending, setSending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [replies, setReplies] = useState<Record<string, string>>({});
  const loads = useRef(0);

  const load = useCallback(async (keepsProblem = false) => {
    const mine = (loads.current += 1);
    try {
      const fresh = (await api.getSessionRequest(session.id)) as Detail;
      if (mine !== loads.current) return;
      setDetail(fresh);
      setUnsupported(false);
      if (!keepsProblem) setProblem(null);
    } catch (error) {
      if (mine !== loads.current) return;
      const isMissing = error instanceof ApiError && (error.status === 405 || (error.status === 404 && /^not found$/i.test(error.detail)));
      setUnsupported(isMissing);
      if (isMissing) setDetail(null);
      if (!keepsProblem) setProblem(isMissing ? null : wordsOf(error));
    } finally {
      if (mine === loads.current) setLoading(false);
    }
  }, [session.id]);
  useEffect(() => {
    void load();
    if (!git.get().facts) void git.look();
    return () => void (loads.current += 1);
  }, [load, git]);

  /** Answers whether it was sent. */
  const send = async (action: string, title: string, payload: Record<string, unknown>): Promise<boolean> => {
    if (isSending) return false;
    loads.current += 1;
    setSending(true);
    setLoading(false);
    let isSent = false;
    let needsLook = false;
    try {
      const answer = await act({ title, confirmLabel: title, destructive: action === "close" }, (code) => api.actOnSessionRequest(session.id, action, payload, code));
      if (answer) {
        isSent = true;
        if ((answer as Detail).request) setDetail(answer as Detail);
        else needsLook = true;
        setProblem(null);
      }
    } catch (error) {
      setProblem(wordsOf(error));
      needsLook = error instanceof ApiError && error.status === 409;
    }
    setSending(false);
    if (needsLook) await load(!isSent);
    return isSent;
  };
  const target = (work?.main?.branch ?? facts?.main_branch ?? "").trim() || "main";
  const perform = (action: Action) => {
    const sha = headOf(detail);
    if (!sha) return setProblem(Row.changedMeanwhile);
    const extra = action === "auto_merge" ? { enabled: !detail?.auto_merge } : action === "update_base" ? { base: target } : {};
    void send(action, titleOf(action, Boolean(detail?.auto_merge), target), { head_sha: sha, ...extra });
  };
  const watch = (enabled: boolean) => void send("watch", PullRequest.wakeToggle, { head_sha: headOf(detail), enabled });
  const reply = async (thread: Thread) => {
    const text = replies[thread.id];
    if (await send("reply", PullRequest.postReply, { head_sha: headOf(detail), thread_id: thread.id, body: text.trim() })) {
      setReplies((now) => (now[thread.id] === text ? { ...now, [thread.id]: "" } : now));
    }
  };

  const request = detail?.request;
  const url = safeUrl(request?.url) ?? safeUrl(work?.request?.url) ?? safeUrl(facts?.pull_request?.url);
  const openOn = (look: "filled" | "quiet") =>
    url &&
    (look === "filled" ? (
      <Pill filled={!isQuiet} icon="outside" onClick={() => openUrl(url)}>{PullRequest.openOn(hostOf(detail))}</Pill>
    ) : (
      <Quiet tone="accent" icon="outside" onClick={() => openUrl(url)}>{PullRequest.openOn(hostOf(detail))}</Quiet>
    ));

  if (!detail || !request || isUnsupported) {
    const number = work?.request?.number ?? facts?.pull_request?.number;
    return (
      <div className="side-scroll side-pad">
        {isLoading ? (
          <p className="side-waiting">
            <HGMark kind="working" size={14} />
            {PullRequest.loading}
          </p>
        ) : problem ? (
          <div className="side-stack">
            <Problem text={problem} />
            <div className="side-working">
              <Pill onClick={() => void load()}>{Changes.tryAgain}</Pill>
              {openOn("quiet")}
            </div>
          </div>
        ) : url ? (
          <div className="side-stack">
            {number !== undefined && <h2 className="mac-title">{PullRequest.tab(number)}</h2>}
            {openOn("filled")}
          </div>
        ) : (
          <p className="side-row-note">{PullRequest.noPullRequest}</p>
        )}
      </div>
    );
  }

  const checks = detail.checks ?? [];
  const threads = detail.threads ?? [];
  const title = request.title || PullRequest.tab(request.number);
  const now = known(detail);
  const isLocked = !isConnected || isSending;
  const isReady = isOpen(detail) && !now.isDraft && !now.failed && !now.unresolved && !now.waitsFor;
  const offersPush = Boolean((facts && unpushedWords(facts)) || detail.watch_stopped);
  return (
    <div className="side-scroll side-pad side-request">
      <header>
        <h2 className="mac-title">{title}</h2>
        <p className="side-row-note">{stateWords(detail)}</p>
        <p className="side-request-base">{`${PullRequest.intoBranch(baseOf(detail))}, ${(detail.auto_merge ? PullRequest.autoMergeOn : PullRequest.autoMergeOff).toLowerCase()}`}</p>
        <Pill icon="changes" disabled={!isConnected} onClick={() => void openWindow("request", { id: session.id })}>{PullRequest.openPage}</Pill>
        <Quiet tone="accent" icon="refresh" disabled={isLocked} onClick={() => void load()}>{Screen.labelReload}</Quiet>
        {openOn("quiet")}
      </header>
      {problem && <ProblemLine text={problem} onClose={() => setProblem(null)} />}
      {gitProblem && <ProblemLine text={gitProblem} onClose={() => git.set({ problem: null })} />}
      {(work?.outside_read?.length ?? 0) > 0 && <p className="side-note">{Issues.taintedNote}</p>}

      <section>
        <MacLabel>{PullRequest.checksHeading}</MacLabel>
        {checks.length === 0 && <p className="side-request-none">{PullRequest.noChecks}</p>}
        {checks.map((check, index) => (
          <CheckRow key={index} check={check} />
        ))}
      </section>

      <section>
        <MacLabel>{now.unresolved > 0 && threads.length > 0 ? PullRequest.commentsUnresolved(threads.filter((one) => !one.resolved).length) : PullRequest.commentsHeading}</MacLabel>
        {threads.length === 0 && <p className="side-request-none">{PullRequest.noComments}</p>}
        {threads.map((thread) => (
          <div key={thread.id} className={names("side-thread", thread.resolved && "is-resolved", !isConnected && "is-apart")}>
            <ThreadHead thread={thread} />
            <p>{thread.body}</p>
            {!thread.resolved && (
              <>
                <GrowingField
                  most={5}
                  value={replies[thread.id] ?? ""}
                  placeholder={PullRequest.replyPlaceholder}
                  aria-label={PullRequest.replyPlaceholder}
                  disabled={isSending}
                  onChange={(event) => setReplies({ ...replies, [thread.id]: event.target.value })}
                />
                <Quiet tone="accent" disabled={isLocked || !replies[thread.id]?.trim()} onClick={() => void reply(thread)}>{PullRequest.postReply}</Quiet>
              </>
            )}
          </div>
        ))}
      </section>

      {isOpen(detail) && (
        <section className="side-wake">
          <SwitchRow
            title={PullRequest.wakeToggle}
            note={`${PullRequest.wakeNote} ${detail.watch_stopped ? PullRequest.watchStopped : PullRequest.localEditsOnly}`}
            rule
            isOn={detail.watch_auto_fix === true}
            disabled={isLocked}
            onChange={watch}
          />
          {detail.watch_stopped && <Quiet tone="accent" disabled={isLocked} onClick={() => watch(true)}>{Row.goOn}</Quiet>}
          {offersPush && (
            <Quiet tone="accent" disabled={isLocked || step !== null} onClick={() => void git.push()}>
              {step === "push" ? Screen.labelPushing : PullRequest.pushUpdate}
            </Quiet>
          )}
          <Rule />
        </section>
      )}

      <div className="side-request-actions">
        {actionsOf(detail, target).map((action) => (
          <Pill key={action} filled={!isQuiet && (action === "ready" || (action === "merge" && isReady))} disabled={isLocked || !headOf(detail)} onClick={() => perform(action)}>
            {titleOf(action, detail.auto_merge === true, target)}
          </Pill>
        ))}
      </div>
    </div>
  );
}

function CheckRow({ check }: { check: Check }) {
  const url = safeUrl(check.url);
  const inside = (
    <>
      <HGMark kind={markOf(check)} size={12} />
      <span>
        {check.name}
        <small className={isFailed(check) ? "is-bad" : undefined}>{[check.workflow ?? check.workflow_name, resultOf(check)].filter(Boolean).join(", ")}</small>
      </span>
    </>
  );
  return url ? (
    <button type="button" className="side-request-check" onClick={() => openUrl(url)}>{inside}</button>
  ) : (
    <div className="side-request-check">{inside}</div>
  );
}

function ThreadHead({ thread }: { thread: Thread }) {
  const time = thread.at ? parseTime(thread.at) : null;
  const who = [thread.author, time && shortTime(time), thread.outdated && PullRequest.outdated].filter(Boolean).join(", ");
  const { path } = thread;
  if (!path) return who ? <small>{who}</small> : null;
  const place = thread.line ? `${path}:${thread.line}` : path;
  const open = () => openChanges(path, thread.outdated ? undefined : (thread.line ?? undefined));
  return (
    <button type="button" className="side-thread-place" title={path} onClick={open}>
      <bdi>{who ? `${who}: ${place}` : place}</bdi>
    </button>
  );
}
