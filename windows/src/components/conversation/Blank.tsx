import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { BlackHole } from "../../graphics/BlackHole";
import { HoleLeaving } from "../../graphics/HoleBehind";
import { hasNoProject } from "../../model/sessions";
import { useApp } from "../../state/app";
import { useColors } from "../../state/colors";
import { draftOf, putDraftOf, useDrafts } from "../../state/drafts";
import { modeOf } from "../../state/start";
import { win } from "../../state/window";
import type { SessionSummary, WorkspaceStartersResponse } from "../../types/hypergravity";
import { editDraft, readDraft } from "../composer/draft";
import { explainMode } from "../composer/ModeChoice";
import { PointsToStart } from "../composer/PointsToStart";
import { mayFill, offerOf, startPoints } from "../composer/startPoints";
import { isStill } from "./following";
import "../../styles/conversation.css";

const HOLE = 230;

/** A session in which nothing was said yet, such as one that was begun on the phone or in the terminal. */
export function BlankSession({ session }: { session: SessionSummary }) {
  const { palette, dot } = useColors();
  const text = readDraft(useDrafts()[session.id]?.text ?? "").prompt;
  const isConnected = useApp((state) => state.isConnected);
  const [found, setFound] = useState<WorkspaceStartersResponse | null>(null);
  const folder = session.workspace_path;
  useEffect(() => {
    if (hasNoProject(session) || !isConnected) return;
    let isGone = false;
    void api.getWorkspaceStarters(folder).then((answer) => !isGone && setFound({ ...answer, path: folder })).catch(() => {});
    return () => { isGone = true; };
  }, [folder, isConnected]);
  const points = startPoints(folder, found, []).filter((one) => "write" in one.does);
  const offer = offerOf(points);

  // The black hole goes first where it gets low, then what one could begin with.
  const page = useRef<HTMLDivElement>(null);
  const words = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState({ hasHole: true, hasPoints: true });
  useLayoutEffect(() => {
    const look = () => {
      const height = (page.current?.clientHeight ?? 0) - 48;
      const said = words.current?.offsetHeight ?? 0;
      const below = list.current?.scrollHeight ?? 0;
      setRoom({ hasHole: height >= HOLE + 14 + said + (below ? 24 + below : 0), hasPoints: height >= said + 24 + below });
    };
    look();
    const watch = new ResizeObserver(look);
    for (const one of [page, words, list]) if (one.current) watch.observe(one.current);
    return () => watch.disconnect();
  }, [offer?.points.length]);

  const isAway = !mayFill(text, points) || !room.hasPoints;
  return (
    <div ref={page} className="talk-blank">
      {room.hasHole && (
        <div ref={(element) => { HoleLeaving.from = element?.getBoundingClientRect() ?? HoleLeaving.from; }} style={{ width: HOLE, height: HOLE }} aria-hidden="true">
          <BlackHole state="idle" size={HOLE} framing="open" hasSky touch="turnAndRipple" kelvin={palette.kelvin} dot={dot} onPhase={(phase) => { HoleLeaving.phase = phase; }} />
        </div>
      )}
      <div ref={words} className="talk-blank-words">
        <h2>What do you want to work on?</h2>
        <p>{explainMode(modeOf(session), !session.auto_approve)}</p>
      </div>
      {offer && (
        <div ref={list} className="talk-blank-points">
          <PointsToStart
            points={points}
            isAway={isAway}
            onBegin={({ does }) => {
              if (!("write" in does)) return;
              putDraftOf(session.id, editDraft(draftOf(session.id), () => ({ prompt: does.write })));
              win.set(({ focus }) => ({ focus: focus + 1 }));
            }}
          />
        </div>
      )}
    </div>
  );
}

/** While an existing session is read. A quick one shows nothing, so that nothing flashes. */
export function OpeningSession({ isConnected }: { isConnected: boolean }) {
  const { palette, dot } = useColors();
  const [isSlow, setIsSlow] = useState(false);
  useEffect(() => {
    setIsSlow(false);
    const timer = window.setTimeout(() => setIsSlow(true), 5000);
    return () => window.clearTimeout(timer);
  }, [isConnected]);
  const words = isConnected
    ? isSlow ? "Waiting for the conversation history" : "Reading the conversation"
    : isSlow ? "Waiting for the session to connect" : "Opening session";
  return (
    <div className="talk-opening">
      <div className={isStill() ? undefined : "is-arriving"} aria-hidden="true"><BlackHole state="opening" size={148} kelvin={palette.kelvin} dot={dot} /></div>
      <p role="status">{words}</p>
    </div>
  );
}
