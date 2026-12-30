import { questionOf } from "../../model/computer";
import { useApp } from "../../state/app";
import { useActiveApps } from "../../state/activeApps";
import { useWindow } from "../../state/window";
import type { ApprovalRequest, PlanStep, SessionSummary, UserQuestion, Work } from "../../types/hypergravity";
import type { LiveState } from "./live";
import { withoutPlace, workRow, type RowChoice, type WorkRow } from "./row";
import { canAllowHere } from "./stepWords";

/** How a session stands on this page, put together from what the connection and the list say. */
export interface Standing {
  work: Work | null;
  isWorking: boolean;
  approval?: ApprovalRequest;
  question?: UserQuestion;
  isInReach: boolean;
  /** An answer is on its way to the PC. */
  isSending: boolean;
  row: WorkRow | null;
  plan: PlanStep[];
}

const isWorkingIn = (state: LiveState["state"]): boolean => state !== "idle";

/** `boxInSight` is the approval of which all can be read on the page right now. */
export function useStanding(session: SessionSummary, live: LiveState, boxInSight: string | null): Standing {
  const { isConnected, pending } = useApp((state) => state);
  const { approval: opened, side } = useWindow((state) => state);
  const isInApp = useActiveApps().some((one) => one.session === session.id);
  // Once the conversation has been read, the connection knows best what is open. Before that, and while it is lost, the list does.
  const isLive = live.hasHistory && live.connection === "connected";
  const approval = live.approvals[0] ?? (isLive ? undefined : pending.approvals.find((one) => one.session_id === session.id));
  const question = live.questions[0] ?? (isLive ? undefined : pending.questions.find((one) => one.session_id === session.id));
  const isInReach = isConnected && (live.connection === "connected" || !live.hasHistory);
  const work = live.work ?? session.work ?? null;
  // The card of work in another app has its own buttons, so no second row asks the same.
  const isOnCard = approval ? questionOf(approval) !== null : false;
  let row = isOnCard ? null : workRow(session, work, live, {
    approval, question, isInReach, isInSight: approval ? opened === approval.id || canAllowHere(approval, boxInSight === approval.id) : false,
  });
  if (row) {
    // It goes on by itself once Windows allows it, so the filled button is the way to that.
    if (live.computer?.waits_for === "permission" && row.next?.do === "answer") row = { ...row, next: { ...row.next, quiet: true } as RowChoice };
    if (isInApp) row = { ...row, next: row.next?.do === "stop" ? undefined : row.next, also: row.also.filter((one) => one.do !== "stop") };
    if (!opened) row = withoutPlace(row, side);
  }
  return {
    work, approval, question, isInReach, row,
    isWorking: isWorkingIn(live.state),
    isSending: Boolean(approval && live.sending.includes(approval.id)) || Boolean(question && live.sending.includes(question.id)),
    plan: live.plan.length ? live.plan : session.plan_steps ?? [],
  };
}
