import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { HoleBehind, HoleLeaving, type LeavingWay } from "../../graphics/HoleBehind";
import { coversMuch, HolePhotograph } from "../../graphics/photograph";
import { questionOf } from "../../model/computer";
import { useApp } from "../../state/app";
import { useColors } from "../../state/colors";
import { draftOf, putDraftOf, putPicturesOf } from "../../state/drafts";
import { giveAgain } from "../../state/given";
import { outbox } from "../../state/outbox";
import { useWindow, win } from "../../state/window";
import { paletteToPhotographPalette } from "../../theme/colorStore";
import type { ApprovalRequest, ChatMessage, QueuedSteer, SessionSummary } from "../../types/hypergravity";
import { editDraft } from "../composer/draft";
import { workerWords } from "../composer/references";
import { ComputerCard } from "../ComputerCard";
import { HGDiscButton, StatusMark } from "../Icons";
import { Quiet } from "../mac";
import { ApprovalBox } from "./ApprovalBox";
import { AroundContext, type Around } from "./around";
import { askedIn } from "./asked";
import { BlankSession, OpeningSession } from "./Blank";
import { EarlierMessages, QueuedMessage, SentMessage } from "./Bubbles";
import { decide } from "./carryOut";
import { isStill, TranscriptPart, type PageEnd } from "./following";
import type { ForkLink, Live, LiveState } from "./live";
import { MadeFiles } from "./MadeFiles";
import { answerOf, newAnswer, QuestionForm } from "./QuestionForm";
import type { Standing } from "./standing";
import { ApprovalTaintLine } from "./Taint";
import { itemIndexOf, itemsOf, type Item } from "./timeline";
import { ForkLinks, TranscriptItem, type MessageActions } from "./Transcript";
import { WaitingMessages } from "./WaitingMessages";

interface TranscriptPageProps extends MessageActions {
  session: SessionSummary;
  live: Live;
  state: LiveState;
  now: Standing;
  end: PageEnd;
  isAtEnd: boolean;
  page: (element: HTMLElement | null) => void;
  column: (element: HTMLElement | null) => void;
  around: Around;
  care: { isBusy: boolean; reset: () => void };
  onInSight: (approval: string | null) => void;
  onLook: (approval: ApprovalRequest) => void;
  onOpenFork: (link: ForkLink) => void;
}

/** Everything that was said and done, from the oldest to what waits for an answer now. */
export function TranscriptPage({ session, live, state, now, end, isAtEnd, page, column, around, care, onInSight, onLook, onOpenFork, ...actions }: TranscriptPageProps) {
  const agents = useApp((all) => all.agents);
  const { approval: opened, message: target, leaving } = useWindow((all) => all);
  const { messages, steers, firstWords, hasHistory } = state;
  const { approval, question, work, isWorking } = now;
  const items = useItems(state);
  const numbers = useMemo(() => new Map(messages.map((one, index) => [one.id, index + 1])), [messages]);
  const links = useMemo(() => placesOf(state.forks, items), [state.forks, items]);
  const hasWaiting = outbox.use((all) => all.messages.some((one) => one.sessionId === session.id));
  const isBlank = hasHistory && !hasWaiting && !messages.length && !steers.length && !state.forks?.length && !firstWords && !isWorking;

  // Only the newest part of a long conversation stands on the page.
  const [cut, setCut] = useState<number | null>(null);
  const hidden = TranscriptPart.of(cut, items.length);
  useEffect(() => setCut((before) => TranscriptPart.changed(before, items.length, isAtEnd)), [items.length]);

  // Whoever says something wants to see it, wherever they were reading.
  const before = useRef({ messages: messages.length, steers: steers.length });
  useEffect(() => {
    const was = before.current;
    before.current = { messages: messages.length, steers: steers.length };
    if (target) return;
    const hasSaid = messages.length > was.messages && (was.messages > 0 || end.isFollowing) && messages.at(-1)?.role === "user";
    const hasQueued = steers.length > was.steers && (was.steers > 0 || end.isFollowing);
    if (hasSaid || hasQueued) end.go(false);
  }, [messages.length, steers.length]);

  const frame = useRef<HTMLDivElement>(null);
  const whole = useTarget({ target, live, state, items, end, frame, reveal: (index) => setCut((past) => TranscriptPart.reveal(past, items.length, index)) });

  const saidFirst = firstWords?.message ?? null;
  const lastAnswer = items.findLast((one) => one.kind === "message" && one.message.role === "assistant")?.id;
  const latestHandOver = messages.findLast((one) => askedIn(one)?.do === "hand_over")?.id;
  const computer = approval ? questionOf(approval) : null;
  const queue = (steer: QueuedSteer) => steers.filter((one) => one.queue_group === steer.queue_group && one.mode === "queue").map((one) => one.id);
  return (
    <AroundContext.Provider value={around}>
      <div ref={frame} className="talk-frame">
        {!isBlank && (items.length > 0 || saidFirst) && <Hole begins={saidFirst !== null} leaving={leaving} isRead={Boolean(approval || question) || isRead(items, saidFirst)} />}
        <div ref={page} className="talk-page" tabIndex={0} aria-label="Conversation">
          <div ref={column} className="talk-column">
            <ForkLinks links={links.get("")} onOpen={onOpenFork} />
            {hidden > 0 && (
              <EarlierMessages
                hidden={hidden}
                onShow={() => {
                  end.keepPlace();
                  setCut(TranscriptPart.earlier(cut, items.length));
                }}
              />
            )}
            {items.slice(hidden).map((item) => (
              <div key={item.id} className="talk-item" data-item={item.id}>
                <TranscriptItem
                  {...actions}
                  item={item}
                  numbers={numbers}
                  seconds={state.seconds}
                  computer={state.computerSteps}
                  handover={work?.handover}
                  isLatestHandOver={item.id === latestHandOver}
                  isLastAnswer={item.id === lastAnswer}
                  isWhole={item.id === whole}
                  agents={agents}
                />
                <ForkLinks links={links.get(item.id)} onOpen={onOpenFork} />
              </div>
            ))}
            {saidFirst && <SentMessage message={saidFirst} />}
            <MadeFiles session={session} messages={messages.length} isWorking={isWorking} />
            <WaitingMessages live={live} state={state} />
            {approval && opened !== approval.id && (computer ? (
              <ComputerCard key={approval.id} approval={approval} question={computer} pending={state.approvals} isSending={now.isSending} disabled={!now.isInReach} onDecide={(decision) => void decide(live, approval, decision)} />
            ) : (
              <div className="talk-asks">
                {work?.outside_read?.[0] && <ApprovalTaintLine source={work.outside_read[0]} approval={approval} isDisabled={!now.isInReach || care.isBusy} onReset={care.reset} />}
                <ApprovalBox key={approval.id} approval={approval} folder={session.workspace_path} onInSight={(isIt) => onInSight(isIt ? approval.id : null)} onOpen={() => onLook(approval)} />
              </div>
            ))}
            {question && (now.row
              ? <div className="talk-waits"><StatusMark kind="waiting" size={12} />Waiting for your answer</div>
              : <LoneQuestion key={question.id} live={live} question={question} disabled={now.isSending} />)}
            {steers.map((steer, index) => (
              <div key={steer.id} className="talk-item">
                {steer.worker && <small className="talk-worker">{workerWords(steer.worker)}</small>}
                <QueuedMessage
                  steer={steer}
                  place={steer.paused ? "Paused, not sent" : index === 0 ? "Next in queue" : `Number ${index + 1} in queue`}
                  isBusy={state.changing.includes(steer.id)}
                  canChange={Boolean(steer.can_change) && steer.mode === "queue"}
                  order={steer.queue_group && steer.mode === "queue" ? queue(steer) : []}
                  onChange={(original, content) => live.changeSteer(steer, original, content)}
                  onMove={(place) => void live.moveSteer(steer.id, place, steer.queue_group!, queue(steer))}
                  onRemove={() => {
                    // Taking it back keeps the words: they return to the box if it is free.
                    if (!live.cancelSteer(steer.id) || draftOf(session.id)) return;
                    const files = (steer.attachments ?? []).filter((one) => one.kind === "file" && one.id).map(giveAgain);
                    putDraftOf(session.id, editDraft(steer.content, ({ given }) => ({ given: [...given, ...files] })));
                    if (steer.image_data_urls?.length) putPicturesOf(session.id, steer.image_data_urls);
                  }}
                  onRecover={(text) => putDraftOf(session.id, [draftOf(session.id), text].filter(Boolean).join("\n\n"))}
                />
              </div>
            ))}
          </div>
        </div>
        {isBlank ? <BlankSession session={session} /> : !items.length && !hasHistory && (state.loadProblem ? (
          <div className="talk-lost">
            <p>{state.loadProblem}</p>
            <Quiet tone="accent" onClick={() => live.reconnect()}>Try again</Quiet>
          </div>
        ) : !saidFirst && <OpeningSession isConnected={state.connection === "connected"} />)}
        {!isAtEnd && items.length > 0 && <div className="talk-to-end"><HGDiscButton icon="toEnd" label="Go to end" filled={false} onClick={() => end.go(!isStill())} /></div>}
      </div>
    </AroundContext.Provider>
  );
}

/** A question whose answer has no row above the message box, because nobody can reach the PC. */
function LoneQuestion({ live, question, disabled }: { live: Live; question: NonNullable<Standing["question"]>; disabled: boolean }) {
  const [draft, setDraft] = useState(() => newAnswer(question));
  const send = async () => {
    const words = answerOf(draft, question);
    if (words) setDraft({ ...draft, didFail: !(await live.answer(question.id, words)) });
  };
  return <QuestionForm question={question} draft={draft} disabled={disabled} focus={0} onDraft={setDraft} onSend={() => void send()} />;
}

/** The black hole behind the words. It comes along from the start page, or from the blank page of this session. */
function Hole({ begins, leaving, isRead }: { begins: boolean; leaving: LeavingWay | null; isRead: boolean }) {
  const { palette } = useColors();
  const way = useRef<LeavingWay | null>(leaving);
  if (begins) way.current ??= HoleLeaving.recent() ?? HoleLeaving.begin();
  useEffect(() => {
    if (!leaving) return;
    const rest = HolePhotograph.settles - (performance.now() / 1000 - leaving.since);
    const timer = window.setTimeout(() => win.set({ leaving: null }), Math.max(0, rest) * 1000 + 40);
    return () => window.clearTimeout(timer);
  }, [leaving]);
  const photograph = useMemo(() => paletteToPhotographPalette(palette), [palette]);
  return <HoleBehind way={way.current ?? undefined} isRead={isRead} palette={photograph} />;
}

/** The picture is bright as long as only a few first words stand in front of it. */
function isRead(items: Item[], said: ChatMessage | null): boolean {
  const only = items.length ? items[0].kind === "message" && items[0].message.role === "user" && items[0].message : said;
  if (items.length > 1 || !only) return true;
  return coversMuch({ content: only.content, imageCount: only.image_data_urls?.length, attachmentCount: only.attachments?.length });
}

function useItems({ messages, state, startedAt, thinking, approvals, questions }: LiveState): Item[] {
  return useMemo(() => {
    // Two messages can use the same id for a call. Only the last one is the one that waits.
    const holds = (tool: string, message: string) => messages.findLast((one) => one.tool_calls?.some((call) => call.id === tool))?.id === message;
    return itemsOf(messages, {
      state, startedAt, thinking,
      isPending: (tool, message) =>
        approvals.some((one) => one.id === tool.approval_id || (tool.status === "pending_approval" && one.tool_call_id === tool.id && holds(tool.id, message))) ||
        questions.some((one) => one.id === tool.question_id || (tool.status === "waiting_answer" && one.tool_call_id === tool.id && holds(tool.id, message))),
      question: questions[0]?.question,
    });
  }, [messages, state, startedAt, thinking, approvals, questions]);
}

/** Every link under the item it belongs to, or on top where its message is not here. */
function placesOf(forks: ForkLink[] | null, items: Item[]): Map<string, ForkLink[]> {
  const places = new Map<string, ForkLink[]>();
  for (const link of forks ?? []) {
    const id = (link.message_id && items[itemIndexOf(link.message_id, items)]?.id) || "";
    places.set(id, [...(places.get(id) ?? []), link]);
  }
  return places;
}

/** Goes to the message that a search or a link has named. Answers with the item whose steps all have to stand there. */
function useTarget({ target, live, state, items, end, frame, reveal }: {
  target: string | null;
  live: Live;
  state: LiveState;
  items: Item[];
  end: PageEnd;
  frame: { current: HTMLDivElement | null };
  reveal: (index: number) => void;
}): string | null {
  const [whole, setWhole] = useState<string | null>(null);
  const asked = useRef<string | null>(null);
  const go = useCallback((id: string, index: number) => {
    const item = items[index];
    const isLast = index === items.length - 1;
    if (!isLast) end.pause();
    if (item.kind === "activity") setWhole(item.id);
    reveal(index);
    return window.setTimeout(() => {
      const place = frame.current?.querySelector(`[data-item="${CSS.escape(item.id)}"]`);
      (place?.querySelector(`[data-sources~="${CSS.escape(id)}"]`) ?? place)?.scrollIntoView({ block: isLast ? "end" : "center" });
      win.set({ message: null });
    }, 40);
  }, [items, end, frame, reveal]);
  useEffect(() => {
    if (!target) return void (asked.current = null);
    const index = itemIndexOf(target, items);
    if (index >= 0) {
      const timer = go(target, index);
      return () => window.clearTimeout(timer);
    }
    if (state.connection === "off" || state.needsRetry || state.isLoading) return;
    // It may be newer than what stands here. After one more look nobody waits for it.
    if (asked.current !== target) {
      asked.current = target;
      void live.load();
    } else if (state.hasHistory && !state.loadProblem) win.set({ message: null });
  }, [target, items.length, state.hasHistory, state.isLoading, state.connection]);
  return whole;
}
