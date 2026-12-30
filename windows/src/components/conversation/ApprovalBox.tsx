import { useEffect, useRef } from "react";
import { count } from "../../model/words";
import type { ApprovalRequest } from "../../types/hypergravity";
import { Quiet } from "../mac";
import { DiffBody } from "../side/DiffBody";
import { Counts } from "../side/parts";
import { approvalText, changeOf, hidesSomething, readableArguments } from "./stepWords";
import { shortPath } from "../pc/tools/model";

/** More lines than this are opened on a page of their own. */
const MOST_LINES = 14;

function wholeOf(approval: ApprovalRequest) {
  const text = approvalText(approval);
  const change = changeOf(text.diff);
  const words = text.command ?? readableArguments(approval);
  const all = words.split(/\r\n|\r|\n/);
  // A long line wraps, so it counts for as many as it takes.
  return { text, change, words, all, lines: change ? change.lineCount : all.reduce((sum, line) => sum + Math.max(1, Math.ceil(line.length / 72)), 0) };
}

export const fitsApproval = (approval: ApprovalRequest): boolean => wholeOf(approval).lines <= MOST_LINES;

/**
 * An open approval at the end of a conversation: what would be allowed, all of it as long as it is not very long. The
 * buttons stand in the row above the message box, and only while all of this can be seen.
 */
export function ApprovalBox({ approval, folder, onInSight, onOpen }: { approval: ApprovalRequest; folder: string; onInSight: (isIt: boolean) => void; onOpen: () => void }) {
  const { text, change, words, all, lines } = wholeOf(approval);
  const isCut = lines > MOST_LINES;
  const box = useRef<HTMLDivElement>(null);
  const tell = useRef(onInSight);
  tell.current = onInSight;
  useEffect(() => {
    const element = box.current;
    if (!element || isCut) return void tell.current(false);
    // Once all of it was on the page it may lose a little: the row below grows by a line when its buttons change.
    let isAll = false;
    const watch = new IntersectionObserver(([entry]) => {
      const hidden = entry.boundingClientRect.height - entry.intersectionRect.height;
      const next = hidden <= 9 ? true : hidden <= 64 ? isAll : false;
      if (next !== isAll) tell.current((isAll = next));
    }, { root: element.closest(".talk-page"), threshold: Array.from({ length: 41 }, (_, index) => index / 40) });
    watch.observe(element);
    return () => {
      watch.disconnect();
      tell.current(false);
    };
  }, [approval.id, isCut]);

  return (
    <div ref={box} className="talk-approval" role="group" aria-label="Approval request">
      {text.path && <header><span><bdi>{text.path}</bdi></span>{change && <Counts added={change.added} removed={change.removed} />}</header>}
      {change ? (
        <DiffBody path={text.path ?? ""} places={change.places} limit={isCut ? MOST_LINES : undefined} side={14} />
      ) : (
        <pre className={text.path ? "is-below" : undefined}>{isCut ? all.slice(0, MOST_LINES).join("\n").slice(0, MOST_LINES * 72) : words}</pre>
      )}
      {isCut && <Quiet onClick={onOpen}>Show all {count(lines, "line")}</Quiet>}
      {text.isCommand && <CommandReach approval={approval} folder={folder} />}
    </div>
  );
}

/** Where a command may write. The warning stays even when everything else is quiet. */
export function CommandReach({ approval, folder }: { approval: ApprovalRequest; folder: string | null }) {
  const command = approvalText(approval).command ?? "";
  return (
    <div className="talk-reach">
      {approval.sandboxed === true && <p>Can only write inside {folder ? shortPath(folder) : "this folder"} and build caches.</p>}
      {approval.sandboxed === false && <p className="is-bad">This command can write anywhere on your computer.</p>}
      {hidesSomething(command) && <p className="is-bad">Command contains invisible characters. Review carefully before allowing.</p>}
    </div>
  );
}
