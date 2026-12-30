import { useEffect, useRef, useState } from "react";
import { openWindow } from "../../api/native";
import { count } from "../../model/words";
import { app, useApp } from "../../state/app";
import { askWho } from "../../state/box";
import { clips as clipStore, pictures as pictureStore, useDrafts, windows as windowStore } from "../../state/drafts";
import { onCommand } from "../../state/keymap";
import { useWaiting } from "../../state/outbox";
import { openChanges, openSide, useWindow } from "../../state/window";
import type { ApprovalRequest, SessionSummary, WorkStep } from "../../types/hypergravity";
import { HelperCard, ModelNotice, useHelperProblem } from "../composer/HelperState";
import { SessionBox } from "../composer/SessionBox";
import { StatusMark } from "../Icons";
import { Chevron, Pill, ProblemLine } from "../mac";
import { changesOf } from "../side/changesWork";
import { multiOf } from "../side/multiWork";
import { ByHandLine } from "./Bubbles";
import { decide, runStepOf, takeStep } from "./carryOut";
import { ComputerStrip } from "./ComputerSteps";
import type { Live, LiveState } from "./live";
import { RunNotices, SecretCard } from "./Notices";
import { answerOf, newAnswer, QuestionForm, type AnswerDraft } from "./QuestionForm";
import { placeOf, type RowChoice } from "./row";
import type { Standing } from "./standing";
import { WorkRowView } from "./WorkRow";

interface FootProps {
  session: SessionSummary;
  live: Live;
  state: LiveState;
  now: Standing;
  onLook: (approval: ApprovalRequest) => void;
  onGoBack: () => void;
  onSide: (question: string) => void;
  onRace: () => void;
  onShow: (messageId: string) => void;
}

/** Everything below the conversation: how it stands, what can be done about it, and the message box. */
export function Foot({ session, live, state, now, onLook, onGoBack, onSide, onRace, onShow }: FootProps) {
  const isConnected = useApp((all) => all.isConnected);
  const hasLoaded = useApp((all) => all.hasLoaded);
  const problem = useApp((all) => all.problem);
  const changes = changesOf(session.id).use((all) => all.changes);
  const pending = (changes?.comments ?? []).filter((one) => !one.sent_in_message_id);
  // What the line of the run says already is not said twice.
  const own = state.state === "idle" && state.lastRun?.outcome === "error" && state.lastRun.detail === state.problem ? null : state.problem;
  // What several repositories have to say stands in the panel, if that is open.
  const side = useWindow((all) => all.side);
  const news = multiOf(session.id).use((all) => all.news);
  const told = side === "changes" || side === "main" ? null : news;
  const helper = useHelperProblem();
  const notice = problem || own || state.refusal || told?.text;
  const byHand = (now.work?.by_hand as string[] | undefined)?.filter(Boolean) ?? [];
  const words = useDrafts()[session.id]?.text ?? "";
  const pictures = pictureStore.use((all) => all[session.id]);
  const windows = windowStore.use((all) => all[session.id]);
  const clip = clipStore.use((all) => all[session.id]);
  const hasDraft = words.trim() !== "" || Boolean(pictures?.length || windows?.length || clip);
  const hasWaiting = useWaiting(session.id).length > 0;
  const isSteering = now.isWorking && hasDraft && state.connection === "connected" && !hasWaiting;
  return (
    <div className={`talk-foot${isSteering ? " is-steering" : ""}`}>
      <div className="talk-above">
        {helper ? <HelperCard {...helper} /> : hasLoaded && (!isConnected || state.needsRetry) && (
          <div className="talk-connection" role="status"><StatusMark kind="working" size={14} />Reconnecting to Hypergravity. Your conversation is safe.</div>
        )}
        {session.agent_id === "local" && <ModelNotice />}
        {notice && (
          <ProblemLine
            text={notice}
            isNote={!problem && !own && (Boolean(state.refusal) || !told?.isProblem)}
            onClose={() => {
              live.putAwayNotice();
              app.set({ problem: null });
              if (told) multiOf(session.id).set({ news: null });
            }}
          />
        )}
        <ComputerStrip live={state} sessionId={session.id} onStop={() => live.stop()} />
        <NextStep session={session} live={live} state={state} now={now} stopsBelow={!hasDraft} onLook={onLook} onGoBack={onGoBack} />
        {pending.length > 0 && (
          <button type="button" className="talk-comments" title="Opens the changes" onClick={() => openChanges(pending[0].path, pending[0].line ?? undefined, pending[0].side)}>
            {count(pending.length, "line comment")}
            <Chevron to="forward" width={5} />
          </button>
        )}
        <RunNotices sessionId={session.id} isIdle={!now.isWorking} />
      </div>
      <SessionBox
        session={session}
        live={live}
        state={state}
        now={now}
        isGitRepo={changes?.is_git_repo ?? false}
        above={
          <>
            {byHand.length > 0 && <ByHandLine paths={byHand} />}
            {state.secret && <SecretCard key={state.secret.id} secret={state.secret} sessionId={session.id} onDone={() => live.set({ secret: null })} />}
          </>
        }
        onSide={onSide}
        onRace={onRace}
        onShow={onShow}
      />
    </div>
  );
}

/** The row above the message box, and the answer to a question below it. */
function NextStep({ session, live, state, now, stopsBelow, onLook, onGoBack }: Pick<FootProps, "session" | "live" | "state" | "now" | "onLook" | "onGoBack"> & { stopsBelow: boolean }) {
  const [running, setRunning] = useState(false);
  const [draft, setDraft] = useState<AnswerDraft | null>(null);
  const [asks, setAsks] = useState(0);
  const { side, approval: opened } = useWindow((all) => all);
  const { question, approval, work, row } = now;
  const answering = question ? (draft?.question === question.id ? draft : newAnswer(question)) : null;

  const answer = async () => {
    if (!question || !answering) return;
    const words = answerOf(answering, question);
    if (!words) return setAsks((times) => times + 1);
    const isSent = await live.answer(question.id, words);
    setDraft({ ...answering, didFail: !isSent });
  };
  const choose = async (choice: RowChoice) => {
    if (choice.do === "look") return approval && onLook(approval);
    if (choice.do === "others") return askWho();
    if (choice.do === "answer") return answer();
    setRunning(true);
    try {
      await takeStep(session, live, choice as WorkStep, { work, approval, goBack: onGoBack });
    } finally {
      setRunning(false);
    }
  };

  // The keys for an approval count only for what can be read right now, and not in the moment it appears.
  const isReadable = Boolean(approval && row?.next?.do === "allow");
  const seen = useRef<{ id: string; at: number } | null>(null);
  useEffect(() => {
    seen.current = isReadable && approval ? { id: approval.id, at: Date.now() } : null;
  }, [isReadable, approval?.id]);
  const byKey = useRef<(isYes: boolean) => void>(() => {});
  byKey.current = (isYes) => {
    if (!approval) return;
    if (seen.current?.id === approval.id && Date.now() - seen.current.at >= 600) void decide(live, approval, isYes ? "approve" : "reject");
    else onLook(approval);
  };
  const stop = useRef<() => void>(() => {});
  stop.current = () => void runStepOf(session, live, { do: "stop" }, work);
  useEffect(() => {
    const all = [onCommand("approve", () => byKey.current(true)), onCommand("reject", () => byKey.current(false)), onCommand("stop", () => stop.current())];
    return () => all.forEach((end) => end());
  }, []);

  if (!row) return null;
  const opens = placeOf(work);
  const more = approval ? (opened === approval.id ? undefined : () => onLook(approval)) : question || !opens || (side === opens && !opened) ? undefined : () => openSide(opens);
  const form = question && answering && (
    <QuestionForm question={question} draft={answering} disabled={now.isSending} focus={asks} onDraft={setDraft} onSend={() => void answer()} />
  );
  return (
    <div className="talk-next">
      <WorkRowView
        row={row}
        subject={approval?.id ?? question?.id}
        isInReach={now.isInReach}
        isRunning={running || now.isSending}
        isReady={(choice) => choice.do !== "answer" || Boolean(question && answering && answerOf(answering, question))}
        isWhole={Boolean(question)}
        stopsBelow={stopsBelow}
        onOpen={more}
        onChoose={(choice) => void choose(choice)}
      />
      {question && state.computer?.waits_for === "permission" && <Pill filled onClick={() => void openWindow("settings", { path: "computer" })}>Open computer settings</Pill>}
      {form}
    </div>
  );
}
