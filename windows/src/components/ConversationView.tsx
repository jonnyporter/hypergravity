import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client";
import { box } from "../state/box";
import { draftOf, putDraftOf } from "../state/drafts";
import { onCommand } from "../state/keymap";
import { openAgent, openSide, toggleSide, useWindow, win } from "../state/window";
import type { ApprovalRequest, ChatMessage, SessionSummary } from "../types/hypergravity";
import { saidIn } from "./composer/draft";
import { RaceSheet } from "./composer/RaceSheet";
import { AgreedStrip } from "./conversation/Agreed";
import { toggleAloud } from "./conversation/aloud";
import { fitsApproval } from "./conversation/ApprovalBox";
import type { Around } from "./conversation/around";
import { branch, openFork } from "./conversation/carryOut";
import { isStill, usePageEnd } from "./conversation/following";
import { Foot } from "./conversation/Foot";
import { useLive } from "./conversation/live";
import { PlanLine, planWords } from "./conversation/PlanLine";
import { withQuote } from "./conversation/quotes";
import { GuestReplies } from "./conversation/Sharing";
import { QuoteSheet, SideQuestion } from "./conversation/sheets";
import { useStanding, type Standing } from "./conversation/standing";
import { isLook } from "./conversation/stepWords";
import { TaintBanner, useResetCare } from "./conversation/Taint";
import { TranscriptPage } from "./conversation/TranscriptPage";
import { Sheet } from "./mac";
import { SessionHeader } from "./SessionHeader";
import { changesOf } from "./side/changesWork";
import { RestoreSheet } from "./side/Restore";
import { AskedOfSeveral } from "./side/MultiSheets";
import { SetupStrip } from "./side/SetupStrip";
import "../styles/conversation.css";

/** While a session is on its way to another PC, or lives there, nothing can be said to it here. */
const MOVED = ["transferring", "verifying", "awaiting_finalize", "committed", "moved", "unknown"];

type Asking = { is: "side"; words: string } | { is: "quote"; message: ChatMessage } | { is: "restore"; message?: string } | { is: "race" };

/** A session: its name and where it stands, everything that was said and done, and the message box. */
export function ConversationView({ session }: { session: SessionSummary }) {
  const id = session.id;
  const [live, state] = useLive(id);
  const [inSight, setInSight] = useState<string | null>(null);
  const now = useStanding(session, state, inSight);
  const { side, approval: opened } = useWindow((all) => all);
  const { end, isAtEnd, page, column } = usePageEnd();
  const care = useResetCare(live);
  const [asking, setAsking] = useState<Asking | null>(null);
  const [toggles, setToggles] = useState(0);
  const isMoved = MOVED.includes(session.move?.move_state ?? "");

  useNews(session, live.id, state.messages, now);
  useSeen(live, now);

  const latest = useRef(state);
  latest.current = state;
  useEffect(() => {
    const all = [
      onCommand("agreed", () => setToggles((times) => times + 1)),
      onCommand("readAloud", () => {
        const answer = latest.current.messages.findLast((one) => one.role === "assistant" && one.content.trim());
        if (answer) toggleAloud(id, answer.content);
      }),
    ];
    return () => all.forEach((stop) => stop());
  }, [id]);

  // A command that asks who should work leads to the end of the page, where that is chosen.
  const asked = box.use((all) => all.whoRequest);
  const before = useRef(asked);
  useEffect(() => {
    if (asked !== before.current) end.go(!isStill());
    before.current = asked;
  }, [asked]);

  const look = useCallback((approval: ApprovalRequest) => {
    // All of it stands at the end, so nothing has to open.
    if (!end.isFollowing && fitsApproval(approval)) end.go(!isStill());
    else win.set({ approval: approval.id });
  }, [end]);
  const around = useMemo<Around>(() => ({
    sessionId: id,
    isInReach: now.isInReach,
    putBack: (call) => void live.putBack(call),
    openAsked: openAgent,
    openAgents: (call) => (call ? openAgent(call) : openSide("agents")),
  }), [id, live, now.isInReach]);
  const show = useCallback((message: string) => win.set({ message: latest.current.quoteIds[message] ?? message }), []);
  const canBranch = state.forks !== null && !session.move;
  const actions = useMemo(() => ({
    onQuote: (message: ChatMessage) => setAsking({ is: "quote", message }),
    onRestore: (message: string) => setAsking({ is: "restore", message }),
    onShow: show,
    onBranch: canBranch ? (message: string, isBack: boolean, takesFiles: boolean) => void branch(live, message, isBack, takesFiles) : null,
  }), [live, show, canBranch]);
  const close = () => setAsking(null);

  return (
    <>
      <SessionHeader session={session} live={live} state={state} onAsk={() => setAsking({ is: "side", words: "" })} />
      <SetupStrip key={id} session={session} />
      <AskedOfSeveral session={session} work={now.work} />
      <TaintBanner session={session} work={now.work} isInReach={now.isInReach} care={care} />
      <AgreedStrip sessionId={id} isInReach={now.isInReach} isIdle={!now.isWorking} toggles={toggles} />
      {planWords(now.plan, state.focus, now.isWorking) && (side !== "plan" || opened) && (
        <PlanLine steps={now.plan} focus={state.focus} isWorking={now.isWorking} onOpen={() => toggleSide("plan")} />
      )}
      <TranscriptPage
        {...actions}
        session={session}
        live={live}
        state={state}
        now={now}
        end={end}
        isAtEnd={isAtEnd}
        page={page}
        column={column}
        around={around}
        care={care}
        onInSight={setInSight}
        onLook={look}
        onOpenFork={(link) => void openFork(live, link.session_id, link.target_id)}
      />
      <GuestReplies live={live} state={state} />
      {isMoved ? <p className="talk-moved">Moved</p> : (
        <Foot
          session={session}
          live={live}
          state={state}
          now={now}
          onLook={look}
          onGoBack={() => setAsking({ is: "restore" })}
          onSide={(words) => setAsking({ is: "side", words })}
          onRace={() => setAsking({ is: "race" })}
          onShow={show}
        />
      )}
      <Sheet open={asking?.is === "side"} onClose={close} width={480} label="Side question">{asking?.is === "side" && <SideQuestion sessionId={id} words={asking.words} onClose={close} />}</Sheet>
      <Sheet open={asking?.is === "quote"} onClose={close} width={500} label="Quote">
        {asking?.is === "quote" && (
          <QuoteSheet
            message={asking.message}
            onClose={close}
            onQuote={(quote) => {
              putDraftOf(id, withQuote(draftOf(id), quote));
              close();
              win.set(({ focus }) => ({ focus: focus + 1 }));
            }}
          />
        )}
      </Sheet>
      <Sheet open={asking?.is === "race"} onClose={close} width={460} padding={25} label="Start race">{asking?.is === "race" && <RaceSheet session={session} prompt={saidIn(draftOf(id))} onClose={close} />}</Sheet>
      {asking?.is === "restore" && <RestoreSheet sessionId={id} messages={state.messages} messageId={asking.message} onChanged={() => void live.load()} onClose={close} />}
    </>
  );
}

const isHelperCall = (message: ChatMessage | undefined) => message?.tool_calls?.some((one) => one.name === "helper") ?? false;

/** What follows from new messages outside the page: the changes are read again, and new agents show themselves. */
function useNews(session: SessionSummary, id: string, messages: ChatMessage[], { work, isWorking }: Standing): void {
  const last = useRef(messages);
  useEffect(() => {
    const old = last.current;
    last.current = messages;
    const latest = messages.at(-1);
    const { side, approval } = win.get();
    if (old.length && !side && !approval && document.hasFocus() && latest?.role === "assistant" &&
      latest.tool_calls?.some((one) => one.name === "helper" && one.status === "running") && !(old.at(-1)?.id === latest.id && isHelperCall(old.at(-1)))) {
      win.set({ agent: null });
      openSide("agents");
    }
  }, [messages]);

  // Something may have been written to disk, or a message may have taken the comments along.
  const done = messages.slice(-4).reduce((count, one) => count + (one.tool_calls ?? []).filter((tool) => tool.status === "completed" && !isLook(tool.name)).length, 0);
  const sent = messages.filter((one) => one.role === "user" || one.role === "steer").length;
  const changes = JSON.stringify(work?.changes ?? null);
  useEffect(() => void changesOf(id).load(), [id, done, sent, changes, isWorking, session.workspace_path]);
}

/** Tells the PC that somebody has looked at how it stands now. Whoever only comes past has not. */
function useSeen(live: ReturnType<typeof useLive>[0], { work }: Standing): void {
  const [isHere, setIsHere] = useState(() => document.hasFocus());
  useEffect(() => {
    const look = () => setIsHere(document.hasFocus() && !document.hidden);
    const back = () => {
      look();
      void live.lookAtComputer();
    };
    window.addEventListener("focus", back);
    window.addEventListener("blur", look);
    document.addEventListener("visibilitychange", look);
    return () => {
      window.removeEventListener("focus", back);
      window.removeEventListener("blur", look);
      document.removeEventListener("visibilitychange", look);
    };
  }, [live]);
  const isCovered = useWindow((all) => all.isSearching || all.isImporting || all.sure !== null);
  const isDue = isHere && !isCovered && Boolean(work && !work.seen && work.state !== "working");
  useEffect(() => {
    if (!isDue) return;
    const timer = window.setTimeout(() => {
      void api.markSessionSeen(live.id).then((next) => next.work && live.take(next.work), () => {});
    }, 1000);
    return () => window.clearTimeout(timer);
  }, [isDue, work?.why, work?.order, live]);
}
