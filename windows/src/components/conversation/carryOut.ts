import { ApiError, api } from "../../api/client";
import { putDetail, refreshSoon, wordsOf } from "../../state/app";
import { goTo } from "../../api/native";
import { isSingle, openSide, sessionOf, showSession, win, type Side } from "../../state/window";
import type { ApprovalDecision, ApprovalRequest, SessionSummary, Work, WorkStep } from "../../types/hypergravity";
import { askForRequest } from "../side/context";
import { askSeveral } from "../side/MultiSheets";
import { act } from "../side/sure";
import type { Live } from "./live";

const CHANGED = "Session state changed, so nothing was done. Review the updated state.";
const DECISIONS: Record<string, ApprovalDecision> = { allow: "approve", refuse: "reject", always_allow: "approve_always", allow_site: "allow_site" };
const PLACES: Record<string, Side> = {
  show_changes: "changes", push_all: "changes", show_checks: "checks", choose_checks: "checks", show_clash: "clash", show_lost: "main", undo_merge: "main",
  keep_race: "race", remove_loser: "race", split_plan: "plan", start_group: "plan", land_group: "plan",
};

const isHook = (approval: ApprovalRequest): boolean => approval.tool_name === "git_hook" || Boolean(approval.hook_name || approval.hook_sha256);

/** Answers an approval. A hook is allowed for the file that was looked at, and for no other. */
export async function decide(live: Live, approval: ApprovalRequest, decision: ApprovalDecision): Promise<void> {
  const hash = approval.hook_sha256 ?? undefined;
  const isForHook = isHook(approval);
  if (isForHook && !hash && decision !== "reject") return live.set({ problem: "This hook wasn’t allowed because its approval has no file hash. Review and trust it again." });
  const answer = isForHook && decision === "approve_always" ? "approve_hook" : decision;
  try {
    await act({ title: "Allow this?", confirmLabel: "Allow" }, (sureCode) => live.decide(approval.id, answer, { hook_sha256: isForHook ? hash : undefined, sureCode }));
  } catch (error) {
    live.set({ problem: wordsOf(error) });
  }
}

/** Has the helper do a step. What the person saw goes along, so that it can refuse what is no longer true. */
export async function runStepOf(session: SessionSummary, live: Live, step: Pick<WorkStep, "do" | "agent"> & { model?: string | null }, work: Work | null): Promise<boolean> {
  if (step.do === "stop" && live.get().state !== "idle") {
    live.stop();
    return true;
  }
  try {
    const answer = await act({ title: "Continue?", confirmLabel: "Continue" }, (code) =>
      api.sessionDo(session.id, {
        do: step.do === "clean_switch" ? "switch" : step.do,
        // Whatever it is at by now, stopping it is what was meant.
        why: step.do === "stop" ? undefined : work?.why,
        agent: step.agent ?? undefined,
        model: step.model ?? undefined,
        clean: step.do === "clean_switch" || undefined,
      }, code)
    );
    if (answer === undefined) return false;
    if (answer?.why) live.take(answer);
    live.putAwayNotice();
    // Without its copy the session stands in another folder.
    if (step.do === "clean_up") void live.load();
    refreshSoon();
    return true;
  } catch (error) {
    live.putAwayNotice();
    const now = error instanceof ApiError && error.status === 409 ? (error.body?.work as Work | undefined) : undefined;
    if (now) {
      live.take(now);
      live.set({ refusal: (error as ApiError).detail || CHANGED });
    } else live.set({ problem: wordsOf(error) });
    return false;
  }
}

/** Does what a button of the row says, or goes where that is done. */
export async function takeStep(session: SessionSummary, live: Live, step: WorkStep, now: { work: Work | null; approval?: ApprovalRequest; goBack: () => void }): Promise<void> {
  if (askSeveral(session.id, step, now.work)) return;
  const place = PLACES[step.do];
  if (place) openSide(place);
  else if (step.do === "go_back") now.goBack();
  else if (step.do === "open_request" && now.work?.request) openSide("request");
  else if (step.do === "pull_request" || step.do === "open_request") askForRequest(session.id);
  else if (now.approval && DECISIONS[step.do]) await decide(live, now.approval, DECISIONS[step.do]);
  else await runStepOf(session, live, step, now.work);
}

/** Opens the session where a conversation went on, at the message it belongs to. */
export async function openFork(live: Live, id: string, message?: string | null): Promise<void> {
  try {
    putDetail(await api.getSession(id));
    if (isSingle()) void goTo({ to: "session", id });
    else if (sessionOf(win.get()) === live.id) showSession(id, { message: message ?? undefined });
  } catch (error) {
    live.set({ problem: wordsOf(error) });
  }
}

/** Goes on in another session after a message, or takes this one back to before it. */
export async function branch(live: Live, messageId: string, isBack: boolean, takesFiles: boolean): Promise<void> {
  const last = live.get().messages.at(-1)?.id;
  if (!last) return;
  try {
    if (!isBack) {
      const made = await api.forkSession(live.id, messageId);
      void live.load();
      return await openFork(live, made.fork_id);
    }
    const answer = await act({ title: takesFiles ? "Go back and restore files?" : "Go back before this message?", confirmLabel: "Go back", destructive: true }, (code) => api.rewindSession(live.id, messageId, last, takesFiles, code));
    if (answer) await live.load();
  } catch (error) {
    live.set({ problem: wordsOf(error) });
  }
}
