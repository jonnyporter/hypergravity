import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { api } from "../../api/client";
import { count } from "../../model/words";
import { wordsOf } from "../../state/app";
import type { SessionSummary } from "../../types/hypergravity";
import { Chevron, Menu, Quiet } from "../mac";
import { CommentDrafts } from "./comments";
import { diffOf, wholeAnswer, type ChangedFile, type ChangesAnswer, type LineComment } from "./diff";
import { DiffBox } from "./DiffBox";
import type { DiffActions } from "./DiffBody";
import { Problem } from "./parts";
import { Changes, Multi, Project, Review, Summary } from "./words";

interface Choice {
  id: string;
  title: string;
  count: number;
}

/** What was chosen, or what shows something. After a commit nothing is open any more, and the work is still there. */
function chosen(ranges: Record<string, number>, choices: Choice[], saved: string | null): string {
  if (saved && choices.some((one) => one.id === saved)) return saved;
  return ["pending", "session", "main"].find((id) => (ranges[id] ?? 0) > 0) ?? (ranges.session === undefined ? "pending" : "session");
}

/** Which of the changes are shown: those of the session, of this turn, not committed yet, or of one commit. */
export function ChangeRange({ session, children }: { session: SessionSummary; children: ReactNode }) {
  const key = `Changes.range.${session.id}`;
  const [choices, setChoices] = useState<Choice[]>([]);
  const [selected, setSelected] = useState("pending");
  const [readsPending, setReadsPending] = useState(false);
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);

  useEffect(() => {
    let isOld = false;
    api.getSessionChanges(session.id, { scope: "list" })
      .then((answer) => {
        if (isOld) return;
        const { ranges = {}, commits = [] } = answer as unknown as { ranges?: Record<string, number>; commits?: Choice[] };
        const titles: Array<[string, string]> = [["session", Summary.thisSession], ["turn", Changes.thisTurn], ["pending", Project.uncommitted], ["main", Changes.againstMain]];
        const all = [...titles.filter(([id]) => ranges[id] !== undefined).map(([id, title]) => ({ id, title, count: ranges[id] })), ...commits];
        setChoices(all);
        setSelected(chosen(ranges, all, localStorage.getItem(key)));
      })
      .catch(() => {});
    return () => {
      isOld = true;
    };
  }, [session.id, session.updated_at, key]);

  const choice = choices.find((one) => one.id === selected);
  const label = (one: Choice) => `${one.title} · ${count(one.count, "file")}`;
  const showsPending = selected === "pending" && !readsPending;
  return (
    <div className="side-page">
      {choice && (
        <div className="side-range">
          <Quiet
            row
            aria-haspopup="menu"
            aria-expanded={menu !== null}
            onClick={(event) => {
              const place = event.currentTarget.getBoundingClientRect();
              setMenu({ x: place.left, y: place.bottom });
            }}
          >
            <span>{label(choice)}</span>
            <Chevron to="down" width={7} />
          </Quiet>
          <Menu
            at={menu}
            onClose={() => setMenu(null)}
            entries={choices.map((one) => ({
              title: label(one),
              isOn: one.id === selected,
              onChoose: () => {
                localStorage.setItem(key, one.id);
                setReadsPending(false);
                setSelected(one.id);
              },
            }))}
          />
          {selected === "pending" && (session.work?.repos?.length ?? 0) > 0 && (
            <Quiet row tone="accent" className="side-end" onClick={() => setReadsPending(!readsPending)}>{readsPending ? Project.changes : Review.startReview}</Quiet>
          )}
        </div>
      )}
      {showsPending ? children : <RangeChanges key={selected} session={session} scope={selected} />}
    </div>
  );
}

function RangeChanges({ session, scope }: { session: SessionSummary; scope: string }) {
  const [answer, setAnswer] = useState<ChangesAnswer | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const drafts = useRef(new CommentDrafts()).current;
  const load = useCallback(async () => {
    setProblem(null);
    try {
      setAnswer(wholeAnswer((await api.getSessionChanges(session.id, { scope })) as Partial<ChangesAnswer>));
    } catch (error) {
      setProblem(wordsOf(error));
    }
  }, [session.id, scope]);
  useEffect(() => void load(), [load, session.updated_at]);

  const tell = async (work: () => Promise<(now: LineComment[]) => LineComment[]>) => {
    try {
      const change = await work();
      setAnswer((now) => now && { ...now, comments: change(now.comments) });
      return null;
    } catch (error) {
      return wordsOf(error);
    }
  };
  const actions: DiffActions = {
    isInReach: true,
    drafts,
    onCreate: ({ path, line, side, excerpt }, body) =>
      tell(async () => {
        const made = (await api.createSessionComment(session.id, { path, line, side, excerpt, body })) as unknown as LineComment;
        return (now) => [...now, made];
      }),
    onUpdate: (comment, body) =>
      tell(async () => {
        const made = (await api.updateSessionComment(session.id, comment.id, body)) as unknown as LineComment;
        return (now) => now.map((one) => (one.id === comment.id ? made : one));
      }),
    onDelete: (comment) =>
      tell(async () => {
        await api.deleteSessionComment(session.id, comment.id);
        return (now) => now.filter((one) => one.id !== comment.id);
      }),
  };
  const mark = async (file: ChangedFile) => {
    try {
      await api.markSessionFine(session.id, { scope, path: file.path, content_hash: file.content_hash!, fine: !file.is_fine });
      await load();
    } catch (error) {
      setProblem(wordsOf(error));
    }
  };

  return (
    <div className="side-scroll side-range-files" data-keys="changes">
      {problem && (
        <>
          <Problem text={problem} />
          <Quiet row tone="accent" onClick={() => void load()}>{Changes.tryAgain}</Quiet>
        </>
      )}
      {!answer && !problem && <p className="side-row-note" role="status">{Changes.checking}</p>}
      {answer?.files.length === 0 && <p className="side-body-note">{Multi.noChanges}</p>}
      {answer?.files.map((file) => (
        <div key={file.path}>
          <DiffBox path={file.path} diff={diffOf(file.diff)} file={file} comments={answer.comments} actions={actions} />
          {file.content_hash && <Quiet row tone={file.is_fine ? "muted" : "accent"} onClick={() => void mark(file)}>{file.is_fine ? Changes.unmark : Changes.fine}</Quiet>}
        </div>
      ))}
    </div>
  );
}
