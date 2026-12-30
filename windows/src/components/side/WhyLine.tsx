import { useEffect, useLayoutEffect, useState } from "react";
import { ApiError, api } from "../../api/client";
import { shortTime } from "../../model/words";
import { wordsOf } from "../../state/app";
import { isSingle, showSession } from "../../state/window";
import { goTo } from "../../api/native";
import { HGMark } from "../Icons";
import { Popover, Quiet, RowText, Rule } from "../mac";
import { CloseButton, Problem } from "./parts";
import { Changes, WhyLine as Words } from "./words";

export interface WhyTarget {
  /** The project, and the file and line in it. */
  path: string;
  file: string;
  line: number;
  sessionId: string;
}

interface Answer {
  kind?: string | null;
  is_held_back?: boolean;
  commit?: string | null;
  author?: string | null;
  date?: string | null;
  session?: string | null;
  message_id?: string | null;
  message?: string | null;
  note?: string;
  is_looking?: boolean;
  origins?: Array<{ is_held_back?: boolean }>;
}

function noteOf({ note, kind, date, author }: Answer): string {
  if (note) return note;
  if (kind === "git") return Words.outside(author, date ? shortTime(date) : null);
  return Words.missing;
}

/** Answers "Why is this line here?" with the way back to the message that asked for it. It stands at the line, which lies in the `page`. */
export function WhyLinePopover({ target, page, onClose, onUnsupported }: { target: WhyTarget; page: HTMLElement | null; onClose: () => void; onUnsupported: () => void }) {
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [tries, setTries] = useState(0);
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  useLayoutEffect(() => {
    const line = page?.querySelector<HTMLElement>(`[data-number="${target.line}"]`) ?? null;
    line?.scrollIntoView({ block: "nearest" });
    setAnchor(line ?? page);
  }, [page, target]);
  useEffect(() => {
    let isOld = false;
    setAnswer(null);
    setProblem(null);
    api.getProjectWhyLine(target.path, target.file, target.line, target.sessionId)
      .then((found) => !isOld && setAnswer(found as Answer))
      .catch((error) => {
        if (isOld) return;
        if (error instanceof ApiError && (error.status === 404 || error.status === 405)) {
          onUnsupported();
          onClose();
        } else setProblem(wordsOf(error));
      });
    return () => {
      isOld = true;
    };
  }, [target, tries]);

  const isHeldBack = answer?.is_held_back || answer?.origins?.[0]?.is_held_back;
  const openMessage = () => {
    onClose();
    if (!answer?.session) return;
    if (isSingle() && answer.session !== target.sessionId) void goTo({ to: "session", id: answer.session });
    else showSession(answer.session, { message: answer.message_id ?? undefined });
  };
  return (
    <Popover anchor={anchor} open onClose={onClose} width={320} label={Words.heading}>
      <div className="side-why">
        <header>
          <h2>{Words.heading}</h2>
          <CloseButton label={Words.cancel} onClose={onClose} />
        </header>
        <code>{`${target.file}:${target.line}`}</code>
        <Rule />
        {problem ? (
          <>
            <Problem text={problem} />
            <Quiet tone="accent" onClick={() => setTries(tries + 1)}>{Changes.tryAgain}</Quiet>
          </>
        ) : !answer || answer.is_looking ? (
          <div className="side-working" role="status">
            <HGMark kind="working" size={13} />
            <span>{Words.checking}</span>
            <Quiet onClick={onClose}>{Words.cancel}</Quiet>
          </div>
        ) : (
          <>
            <RowText title={noteOf(answer)} note={isHeldBack ? undefined : answer.message?.trim() || undefined} />
            <footer>
              {answer.commit && <code>{answer.commit.slice(0, 7)}</code>}
              {!isHeldBack && answer.session && answer.message_id && <Quiet tone="accent" className="side-end" onClick={openMessage}>{Words.openMessage}</Quiet>}
            </footer>
          </>
        )}
      </div>
    </Popover>
  );
}
