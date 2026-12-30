import { questionOf } from "../../model/computer";
import { openFile } from "../../state/window";
import type { ApprovalRequest, SessionSummary, Work } from "../../types/hypergravity";
import { ComputerCard } from "../ComputerCard";
import { CommandReach } from "../conversation/ApprovalBox";
import { decide } from "../conversation/carryOut";
import { OutputBox } from "../conversation/CodeBlock";
import { liveOf, type LiveState } from "../conversation/live";
import { approvalText, changeOf, readableArguments } from "../conversation/stepWords";
import { reasonFor } from "../conversation/timeline";
import { CommandBox } from "../conversation/ToolDetails";
import { Pill, Quiet, Rule } from "../mac";
import { MarkdownContent } from "../MarkdownContent";
import { DiffBody } from "./DiffBody";
import { Counts } from "./parts";
import { isFileChange, useArmed } from "./waiting";
import { Approval as Words, Row, Screen } from "./words";

interface Props {
  approval: ApprovalRequest;
  session: SessionSummary;
  live: LiveState;
  /** Everything that the session asks now. */
  pending: ApprovalRequest[];
  work: Work | null;
  /** Nobody sees the buttons above the message box, so they stand here. */
  covers: boolean;
}

/** What would be allowed, all of it. */
export function Approval({ approval, session, live, pending, work, covers }: Props) {
  const question = questionOf(approval);
  const isSending = live.sending.includes(approval.id);
  if (question) {
    return (
      <div className="side-work side-approval-card">
        <ComputerCard
          approval={approval}
          question={question}
          pending={pending}
          isSending={isSending}
          onDecide={(decision) => void decide(liveOf(session.id), approval, decision)}
        />
      </div>
    );
  }
  const text = approvalText(approval);
  const change = changeOf(text.diff);
  const reason = reasonFor(approval, live.messages);
  return (
    <>
      <div className="side-work side-approval">
        <h2>{text.title}</h2>
        {reason && <div className="side-approval-reason"><MarkdownContent content={reason} /></div>}
        {text.command ? (
          <div className="side-approval-command">
            <CommandBox command={text.command} />
            <CommandReach approval={approval} folder={session.workspace_path} />
          </div>
        ) : change ? (
          <div className="side-approval-diff">
            <div className="side-box-head">
              <button type="button" className="side-path" title={text.path} onClick={() => text.path && openFile({ path: text.path, line: change.firstLine })}>
                <bdi>{text.path ?? Screen.labelChanges}</bdi>
              </button>
              <Counts added={change.added} removed={change.removed} />
            </div>
            <DiffBody places={change.places} path={text.path ?? ""} side={20} />
          </div>
        ) : (
          <div className="side-approval-command">
            <OutputBox text={readableArguments(approval)} limit={Infinity} />
          </div>
        )}
      </div>
      <Foot approval={approval} work={work} live={live} covers={covers} />
    </>
  );
}

function Foot({ approval, work, live, covers }: Omit<Props, "session" | "pending">) {
  const isArmed = useArmed(approval.id);
  const isSending = live.sending.includes(approval.id);
  const answer = (decision: Parameters<typeof decide>[2]) => void decide(liveOf(approval.session_id), approval, decision);
  // The PC confirms commands one at a time outside Auto, so this is only for files.
  const allChanges = isFileChange(approval) && <Quiet row={covers} disabled={!isArmed || isSending} onClick={() => answer("approve_session")}>{Words.allChanges}</Quiet>;
  if (!covers) {
    return allChanges && (
      <>
        <Rule />
        <footer className="side-approval-all">{allChanges}</footer>
      </>
    );
  }
  const isKnown = work?.why === "approval" && (!work.asks || work.asks.id === approval.id);
  const offered = (step: string) => (isKnown ? [work.next, ...(work.also ?? [])].find((one) => one?.do === step) : undefined);
  const always = offered("always_allow");
  return (
    <>
      <Rule />
      <footer className="side-approval-foot">
        <div>
          <Pill disabled={isSending} onClick={() => answer("reject")}>{offered("refuse")?.title ?? Row.refuse}</Pill>
          <Pill filled disabled={!isArmed || isSending} onClick={() => answer("approve")}>{offered("allow")?.title ?? Row.allow}</Pill>
        </div>
        {always && (
          <>
            <Quiet row disabled={!isArmed || isSending} onClick={() => answer("approve_always")}>{always.title}</Quiet>
            <p>{Row.alwaysNote}</p>
          </>
        )}
        {allChanges}
      </footer>
    </>
  );
}
