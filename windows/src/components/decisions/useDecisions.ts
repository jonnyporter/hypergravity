import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "../../api/client";
import { wordsOf } from "../../state/app";
import { askSure, showRules, showSession } from "../../state/window";
import { answerTo, EMPTY, goneBack, putAside, refreshed, targetOf, without, type Decision, type DecisionTarget, type Queue } from "./queue";
import { listen, say, type Listener } from "./speech";
import { CONFIRM_SECONDS, isConfirmed, MUST_REVIEW, NOT_CAUGHT, understand, type Pending } from "./spoken";

/** Long enough to notice that another card came under the pointer. */
const GUARD = 600;
const LISTEN_SECONDS = 30;
const STALE = "Session state changed, so nothing was done. Review the updated state.";
const UNAVAILABLE = "Couldn’t check the details. Nothing was changed.";
const CANCELLED = Symbol("cancelled");

export interface Decisions {
  queue: Queue;
  current: Decision | null;
  isBusy: boolean;
  /** The card was there long enough for an answer. */
  isReady: boolean;
  isReading: boolean;
  isListening: boolean;
  confirmation: string | null;
  problem: string | null;
  answer: string;
  setAnswer: (answer: string) => void;
  refresh: () => Promise<void>;
  move: (back?: boolean) => void;
  choose: (action: string) => void;
  reply: (words: string, isOwn?: boolean) => void;
  read: () => void;
  voice: () => void;
}

/** One queue of what waits, with one answer at a time. */
export function useDecisions(only: string[] | undefined, isConnected: boolean): Decisions {
  const [queue, setQueue] = useState<Queue>(EMPTY);
  const [isBusy, setIsBusy] = useState(false);
  const [isReady, setIsReady] = useState(false);
  const [isReading, setIsReading] = useState(false);
  const [isListening, setIsListening] = useState(false);
  const [confirmation, setConfirmation] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [answer, setAnswer] = useState("");
  /** What runs belongs to one card. A higher number makes it forget its result. */
  const turn = useRef(0);
  const guard = useRef(0);
  const voiceTimer = useRef(0);
  const stopVoice = useRef<(() => void) | null>(null);
  const microphone = useRef<Listener | null>(null);
  const now = useRef({ queue, isReady, isBusy });
  now.current = { queue, isReady, isBusy };
  const sessions = only?.join("\n");

  const silence = useCallback(() => {
    window.clearTimeout(voiceTimer.current);
    stopVoice.current?.();
    stopVoice.current = null;
    microphone.current?.cancel();
    microphone.current = null;
    setIsReading(false);
    setIsListening(false);
    setConfirmation(null);
  }, []);

  /** Another card is there, so nothing of the last one goes on. */
  const show = useCallback(
    (next: Queue) => {
      turn.current += 1;
      silence();
      setQueue(next);
      setAnswer("");
      setIsBusy(false);
      setIsReady(false);
      window.clearTimeout(guard.current);
      if (next.items.length > 0) guard.current = window.setTimeout(() => setIsReady(true), GUARD);
    },
    [silence]
  );

  const refresh = useCallback(
    async (note: string | null = null) => {
      const mine = (turn.current += 1);
      silence();
      window.clearTimeout(guard.current);
      setIsReady(false);
      setIsBusy(true);
      setProblem(null);
      try {
        const found = await api.listDecisions();
        if (turn.current !== mine) return;
        show(refreshed(now.current.queue, found, sessions?.split("\n")));
        setProblem(note);
      } catch (error) {
        if (turn.current !== mine) return;
        setIsBusy(false);
        setProblem(wordsOf(error));
      }
    },
    [sessions, show, silence]
  );

  useEffect(() => {
    if (isConnected) void refresh();
  }, [isConnected, refresh]);

  useEffect(
    () => () => {
      turn.current += 1;
      window.clearTimeout(guard.current);
      silence();
    },
    [silence]
  );
  useEffect(() => {
    const leave = () => document.hidden && silence();
    document.addEventListener("visibilitychange", leave);
    return () => document.removeEventListener("visibilitychange", leave);
  }, [silence]);

  const canAct = () => now.current.isReady && !now.current.isBusy;

  const submit = async (target: DecisionTarget | null, item: Decision, code?: string) => {
    if (!canAct() || item !== now.current.queue.items[now.current.queue.at]) return;
    silence();
    setProblem(null);
    if (!target) return setProblem(MUST_REVIEW);
    if (target.to === "review") return target.ruleID ? showRules("rules", target.ruleID) : target.sessionID ? showSession(target.sessionID) : undefined;
    const mine = turn.current;
    setIsBusy(true);
    try {
      await send(target, item, code);
      if (turn.current === mine) show(without(now.current.queue, item.id));
    } catch (error) {
      if (turn.current !== mine) return;
      setIsBusy(false);
      if (error === CANCELLED) return;
      if (error instanceof ApiError && error.status === 409) await refresh(STALE);
      else setProblem(wordsOf(error));
    }
  };

  const reply = (words: string, item: Decision, isOwn: boolean) => {
    if (item.canDecide && (!isOwn || item.allowsOwnAnswer)) void submit(answerTo(item, words, isOwn), item);
  };

  const move = (back = false) => {
    const { queue } = now.current;
    if (!canAct() || queue.items.length < 2) return;
    setProblem(null);
    show(back ? goneBack(queue) : putAside(queue));
  };

  const speak = (words: string, item: Decision, then?: { pending: Pending; code?: string }) => {
    setIsReading(true);
    setConfirmation(then?.pending.prompt ?? null);
    stopVoice.current = say(words, (finished, trouble) => {
      stopVoice.current = null;
      silence();
      if (finished && then) hear(item, then);
      else if (trouble) setProblem(trouble);
    });
  };

  const read = () => {
    const item = now.current.queue.items[now.current.queue.at];
    if (!canAct() || !item) return;
    if (stopVoice.current) return silence();
    silence();
    const parts = [item.projectLabel, item.title, item.line, item.proof.text, item.mustRead ?? "", ...item.options, ...item.actions.map((action) => action.title)];
    speak(parts.filter(Boolean).join(". ").replace(/`/g, ""), item);
  };

  const hear = (item: Decision, then?: { pending: Pending; code?: string }) => {
    const started = performance.now();
    setIsListening(true);
    setConfirmation(then?.pending.prompt ?? null);
    const fail = (message: string) => {
      silence();
      setProblem(message);
    };
    microphone.current = listen(
      item.options,
      (words) => {
        silence();
        if (then) {
          const said = isConfirmed(words, then.pending, (performance.now() - started) / 1000);
          if (said === "unclear") setProblem(NOT_CAUGHT);
          else if (said === "yes" && then.pending.itemID === item.id) void submit(targetOf(then.pending.action, item), item, then.code);
          return;
        }
        const meant = understand(words, item);
        if (meant.is === "action") void submit(targetOf(meant.name, item), item);
        else if (meant.is === "answer") reply(meant.words, item, meant.isOwn);
        else if (meant.is === "problem") setProblem(meant.message);
        else if (meant.is === "confirm") void askAgain(item, meant.pending);
        else if (meant.is === "aside" || meant.is === "previous") move(meant.is === "previous");
        else if (meant.is === "read") read();
        else void submit(targetOf(meant.is, item), item);
      },
      fail
    );
    voiceTimer.current = window.setTimeout(() => fail(NOT_CAUGHT), (then ? CONFIRM_SECONDS : LISTEN_SECONDS) * 1000);
  };

  /** The facts are read aloud with the question, and the yes that follows counts for those facts alone. */
  const askAgain = async (item: Decision, pending: Pending) => {
    const mine = turn.current;
    const target = targetOf(pending.action, item);
    try {
      const facts = target?.to === "do" ? await api.checkSure("POST", `/api/sessions/${target.sessionID}/do`, bodyOf(target)) : null;
      if (turn.current !== mine || !canAct()) return;
      const known = facts && facts.required !== false ? [facts.title, facts.warning, ...(Array.isArray(facts.facts) ? facts.facts : []), facts.undo] : [];
      const spoken = known.filter((one): one is string => typeof one === "string" && one !== "").map((one) => one.replace(/(?<![.?!])$/, "."));
      speak([...spoken, pending.prompt].join(" "), item, { pending, code: facts?.code });
    } catch {
      if (turn.current === mine) setProblem(UNAVAILABLE);
    }
  };

  const voice = () => {
    const item = now.current.queue.items[now.current.queue.at];
    if (!canAct() || !item) return;
    if (microphone.current) return microphone.current.finish();
    silence();
    setProblem(null);
    hear(item);
  };

  const current = queue.items[queue.at] ?? null;
  return {
    queue, current, isBusy, isReady, isReading, isListening, confirmation, problem, answer, setAnswer,
    refresh: () => refresh(),
    move,
    choose: (action) => {
      if (current) void submit(targetOf(action, current), current);
    },
    reply: (words, isOwn = false) => {
      if (current) reply(words, current, isOwn);
    },
    read,
    voice,
  };
}

const bodyOf = ({ action, why, asksID }: Extract<DecisionTarget, { to: "do" }>) => ({ do: action, why, ...(asksID ? { asks: asksID } : {}) });

async function send(target: Exclude<DecisionTarget, { to: "review" }>, item: Decision, code?: string): Promise<void> {
  if (target.to === "answer") return void (await api.answerQuestion(target.questionID, target.answer));
  if (target.to === "later") return void (await api.updateSession(target.sessionID, { later: target.until }));
  if (target.to === "step") return void (await api.decideRuleStep(target.ruleID, target.stepRunID, { decision: target.decision, payload_sha256: target.payloadHash }));
  const body = bodyOf(target);
  const run = (code?: string) => api.sessionDo(target.sessionID, body, code);
  if (code) return void (await run(code));
  // Only what the helper wants confirmed opens the sheet.
  const facts = await api.checkSure("POST", `/api/sessions/${target.sessionID}/do`, body);
  if (facts.required === false) return void (await run());
  const title = item.actions.find((action) => action.name === target.action)?.title ?? target.action;
  await new Promise<void>((resolve, reject) =>
    askSure({
      title: `${title}?`,
      body: "",
      confirmLabel: title,
      facts,
      sureCode: facts.code,
      onConfirm: async (code) => {
        await run(code);
        resolve();
      },
      onCancel: () => reject(CANCELLED),
    })
  );
}
