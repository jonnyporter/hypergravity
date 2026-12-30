import { useEffect, useSyncExternalStore } from "react";
import { api } from "../../api/client";
import { ManagedSocket } from "../../api/ws";
import { parseTime } from "../../model/words";
import { app, putDetail, putSession, refreshSoon, wordsOf } from "../../state/app";
import type { DeliveryAddress } from "../../state/delivery";
import type { VoiceClip } from "../../state/drafts";
import { areKept } from "../../state/given";
import { deliver, enqueue, outbox, serverOf, waitingIn } from "../../state/outbox";
import type {
  ActiveState,
  ApprovalDecision,
  ApprovalRequest,
  ChatMessage,
  MessagePin,
  ComputerState,
  ComputerStep,
  LastRun,
  MessageAttachment,
  PlanStep,
  QueuedSteer,
  SecretRequest,
  SessionDetail,
  SessionWsServerEvent,
  ToolCallItem,
  TurnWorker,
  UserQuestion,
  Work,
} from "../../types/hypergravity";
import { readDraft } from "../composer/draft";
import { changesOf } from "../side/changesWork";
import type { ChangeReview } from "../side/diff";
import type { AskedAnswer } from "./AskedLine";

/** The first message, which stands there at once and until the helper tells it itself. */
export interface FirstWords {
  message: ChatMessage;
  isOnItsWay: boolean;
}

/** A document by the name that the helper gave it, or what a window of another app says. */
export type MessageExtra = { kind: "file"; id: string; title: string } | Pick<MessageAttachment, "kind" | "title" | "source" | "text">;

/** Another session that began at a message of this one, or this one at a message of another. */
export interface ForkLink {
  session_id: string;
  message_id: string | null;
  target_id: string | null;
  title: string;
  parent: boolean;
  saved: boolean;
}

/** A message that someone with a guest link proposes. Nothing runs until it is accepted. */
export interface GuestSuggestion {
  id: string;
  label?: string | null;
  text: string;
  status: "pending" | "accepted" | "dismissed" | (string & {});
}

export interface LiveState {
  connection: "off" | "connecting" | "connected" | "reconnecting";
  /** The helper refused this session, so nothing is tried again until someone asks. */
  needsRetry: boolean;
  /** Off until the helper has told once what was said so far. */
  hasHistory: boolean;
  isLoading: boolean;
  loadProblem: string | null;
  firstWords: FirstWords | null;
  /** Where a message goes that is kept until the helper is back. */
  delivery: DeliveryAddress | null;
  messages: ChatMessage[];
  state: ActiveState;
  detail: string | null;
  startedAt: number | null;
  lastRun: LastRun | null;
  work: Work | null;
  plan: PlanStep[];
  focus: string | null;
  approvals: ApprovalRequest[];
  questions: UserQuestion[];
  secret: SecretRequest | null;
  steers: QueuedSteer[];
  /** Messages in the queue that are being changed or taken back. */
  changing: string[];
  loading: { model: string; progress: number } | null;
  reading: { progress: number; tokens: number; total: number; secondsLeft: number | null } | null;
  toolDraft: { tool: string; path: string; field: string; text: string } | null;
  /** Something went wrong. It stays until someone puts it away. */
  problem: string | null;
  /** Why the helper did not take a step. Nothing went wrong. */
  refusal: string | null;
  /** It has just stopped working, and what comes next is not said yet. */
  isSettling: boolean;
  /** The approvals and questions whose answer is on its way. */
  sending: string[];
  /** When a thought began, by message. */
  thinking: Record<string, number>;
  /** How long a step took, by its id in the transcript. */
  seconds: Record<string, number>;
  computer: ComputerState | null;
  computerSteps: ComputerStep[];
  /** Another agent for the next message only. */
  worker: TurnWorker | null;
  /** Where this conversation went on elsewhere. Null where the helper knows nothing of that. */
  forks: ForkLink[] | null;
  suggestions: GuestSuggestion[];
  /** The finished work held against what was asked, and who would read it. */
  asked: AskedAnswer | null;
  /** Messages that were quoted under a name they had before. */
  quoteIds: Record<string, string>;
}

const EMPTY: LiveState = {
  connection: "off",
  needsRetry: false,
  hasHistory: false,
  isLoading: false,
  loadProblem: null,
  firstWords: null,
  delivery: null,
  messages: [],
  state: "idle",
  detail: null,
  startedAt: null,
  lastRun: null,
  work: null,
  plan: [],
  focus: null,
  approvals: [],
  questions: [],
  secret: null,
  steers: [],
  changing: [],
  loading: null,
  reading: null,
  toolDraft: null,
  problem: null,
  refusal: null,
  isSettling: false,
  sending: [],
  thinking: {},
  seconds: {},
  computer: null,
  computerSteps: [],
  forks: null,
  suggestions: [],
  asked: null,
  quoteIds: {},
  worker: null,
};

const MOST_OUTPUT = 131_072;
/** A little less than the 12 MB that the helper takes in one piece. */
const LARGEST = (12 << 20) - 4096;
const rank = (status: ToolCallItem["status"]) => (status === "running" ? 1 : status === "pending_approval" || status === "waiting_answer" ? 0 : 2);

/** What it says of the run that is under way. Once that ends, something else is true. */
const isAboutTheRun = (work: Work | null) => !!work && ["writing", "approval", "question", "secret"].includes(work.why);

/** One session as it is open in this window: what `SessionSocket.swift` keeps of it. */
export class Live {
  private value: LiveState = EMPTY;
  private listeners = new Set<() => void>();
  private reviewed = new Set<string>();
  private socket: ManagedSocket | null = null;
  private users = 0;
  /** What each kind of news had come to when something was asked, so that an older answer can't undo a newer one. */
  private clocks = { event: 0, state: 0, work: 0 };
  private loads = 0;
  private revision = 0;
  private settleTimer = 0;
  private flushTimer = 0;
  private deltas = new Map<string, { content: string; reasoning: string }>();
  private outputs = new Map<string, { message: string; call: string; text: string }>();
  private running = new Map<string, number>();
  /** The message that an approval or a question belongs to. */
  private owners = new Map<string, string>();

  constructor(readonly id: string) {
    const known = app.get().details[id];
    if (known) this.apply(known, { ...this.clocks }, 0);
  }

  get = (): LiveState => this.value;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  set(patch: Partial<LiveState>): void {
    if (Object.entries(patch).every(([key, one]) => Object.is(this.value[key as keyof LiveState], one))) return;
    const hasNews = patch.messages !== undefined && patch.messages !== this.value.messages;
    this.value = { ...this.value, ...patch };
    if (hasNews) {
      if (this.value.messages.length) this.value.firstWords = null;
      this.watchSteps();
    }
    this.listeners.forEach((listener) => listener());
  }

  // Connection

  open(): () => void {
    this.users += 1;
    if (this.users === 1) this.connect();
    return () => {
      this.users -= 1;
      if (this.users === 0) this.close();
    };
  }

  /** Drops whatever state the connection is in and connects again now. */
  reconnect(): void {
    this.close();
    if (this.users > 0) this.connect();
  }

  private connect(): void {
    this.set({ connection: "connecting", needsRetry: false, loadProblem: null });
    let isFirst = true;
    this.socket = new ManagedSocket(
      { kind: "session", id: this.id },
      {
        onOpen: () => {
          this.set({ connection: "connected" });
          if (!isFirst) void this.load();
          isFirst = false;
        },
        onMessage: (raw) => {
          let event: SessionWsServerEvent;
          try {
            event = JSON.parse(raw) as SessionWsServerEvent;
          } catch {
            return;
          }
          this.hear(event);
        },
        onClose: (code) => this.set(code >= 4400 && code < 4500 ? { connection: "off", needsRetry: true } : { connection: "reconnecting" }),
        onError: () => this.set({ connection: "reconnecting" }),
      }
    );
    void this.load();
    void this.lookAtComputer();
  }

  private close(): void {
    this.flush();
    this.socket?.close();
    this.socket = null;
    this.set({ connection: "off", reading: null, toolDraft: null, isLoading: false });
  }

  async load(): Promise<void> {
    const asked = { ...this.clocks };
    const count = this.value.messages.length;
    this.loads += 1;
    this.set({ isLoading: true });
    try {
      this.apply(await api.getSession(this.id), asked, count);
      this.set({ loadProblem: null });
    } catch (error) {
      this.set({ loadProblem: wordsOf(error) });
    } finally {
      this.loads -= 1;
      this.set({ isLoading: this.loads > 0 });
    }
  }

  async lookAtComputer(): Promise<void> {
    try {
      this.takeComputer((await api.getSessionComputer(this.id)) as unknown as ComputerState);
    } catch {
      // A helper that can't work in other apps says nothing about them.
    }
  }

  /** A proposal of a guest that is new, or was decided here or elsewhere. */
  takeSuggestion(one: GuestSuggestion): void {
    if (one.status !== "pending") this.reviewed.add(one.id);
    const others = this.value.suggestions.filter((other) => other.id !== one.id);
    this.set({ suggestions: this.reviewed.has(one.id) ? others : [...others, one] });
  }

  private takeComputer(computer: ComputerState | null | undefined): void {
    if (!computer) return;
    this.set({ computer });
    for (const step of computer.steps ?? []) this.takeStep(step);
  }

  private takeStep(step: ComputerStep): void {
    const others = this.value.computerSteps.filter((one) => one.n !== step.n);
    this.set({ computerSteps: [...others, step].sort((a, b) => a.n - b.n) });
  }

  private apply(detail: SessionDetail, asked: Live["clocks"], count: number): void {
    this.flush();
    const { session } = detail;
    const known = detail as SessionDetail & { forks?: ForkLink[]; suggestions?: GuestSuggestion[]; quote_ids?: Record<string, string>; history_revision?: number };
    const revision = known.history_revision ?? 0;
    // An answer from before somebody went back says nothing about what is there now.
    if (revision < this.revision) return;
    // After going back, what followed is gone, so the messages are taken as they are.
    const isNew = revision > this.revision && this.value.hasHistory;
    this.revision = revision;
    const patch: Partial<LiveState> = {
      hasHistory: true, delivery: detail.delivery ?? null, messages: isNew ? detail.messages : this.merged(detail.messages, count), forks: known.forks ?? null, quoteIds: known.quote_ids ?? {},
      suggestions: (known.suggestions ?? []).filter((one) => one.status === "pending" && !this.reviewed.has(one.id)),
    };
    if (this.clocks.event === asked.event) {
      patch.approvals = detail.pending_approvals;
      patch.questions = detail.pending_questions;
      patch.steers = detail.queued_steers;
      patch.changing = this.value.changing.filter((id) => detail.queued_steers.some((one) => one.id === id));
      patch.plan = session.plan_steps ?? [];
      patch.focus = session.current_focus?.trim() || null;
      if (this.clocks.state === asked.state) {
        patch.state =
          detail.active_state !== "idle"
            ? detail.active_state
            : detail.pending_approvals.length
              ? "waiting_approval"
              : detail.pending_questions.length
                ? "waiting_answer"
                : detail.is_active
                  ? "thinking"
                  : "idle";
        patch.detail = patch.state === "idle" ? null : (detail.active_detail ?? this.value.detail);
      }
    } else {
      if (!this.value.plan.length && session.plan_steps?.length) patch.plan = session.plan_steps;
      if (!this.value.focus && session.current_focus?.trim()) patch.focus = session.current_focus;
    }
    if ((patch.state ?? this.value.state) !== "idle") {
      patch.lastRun = null;
      patch.startedAt = parseTime(detail.active_started_at ?? session.active_started_at)?.getTime() ?? this.value.startedAt ?? Date.now();
    } else {
      patch.startedAt = null;
      if (session.last_run) patch.lastRun = session.last_run;
    }
    this.set(patch);
    if (this.clocks.work === asked.work) this.show(session.work ?? null);
    if (this.users > 0) putDetail({ ...detail, session: { ...session, work: this.value.work } });
  }

  /** The order of the helper, with what came here in the meantime behind it. */
  private merged(fetched: ChatMessage[], count: number): ChatMessage[] {
    const here = new Map(this.value.messages.map((one) => [one.id, one]));
    const known = new Set(fetched.map((one) => one.id));
    const next = fetched.map((one) => {
      const local = here.get(one.id);
      if (!local) return one;
      const both = mergeMessage(one, local);
      return JSON.stringify(both) === JSON.stringify(local) ? local : both;
    });
    next.push(...this.value.messages.slice(count).filter((one) => !known.has(one.id)));
    for (const message of next) for (const call of message.tool_calls ?? []) this.own(call, message.id);
    const isSame = next.length === this.value.messages.length && next.every((one, index) => one === this.value.messages[index]);
    return isSame ? this.value.messages : next;
  }

  private own(call: ToolCallItem, message: string): void {
    if (call.approval_id) this.owners.set(call.approval_id, message);
    if (call.question_id) this.owners.set(call.question_id, message);
  }

  // Events

  private hear(event: SessionWsServerEvent): void {
    const now = this.value;
    switch (event.type) {
      case "model_reading":
        return this.set({
          reading: { progress: event.progress ?? 0, tokens: event.tokens ?? 0, total: event.total ?? 0, secondsLeft: event.seconds_left ?? null },
        });
      case "tool_draft":
        return this.set({
          reading: null,
          toolDraft: { tool: event.tool_name ?? "", path: event.path ?? "", field: event.field ?? "", text: event.text ?? "" },
        });
      case "status":
        return this.hearStatus(event);
      case "model_load_progress": {
        const progress = event.progress ?? 0;
        if (progress >= 1) {
          this.set({ loading: null });
          return refreshSoon();
        }
        return this.set({
          loading: { model: event.model_id || now.loading?.model || "", progress },
          state: now.state === "idle" ? "loading_model" : now.state,
          startedAt: now.startedAt ?? Date.now(),
        });
      }
      case "focus_updated":
        return this.set({ focus: event.focus?.trim() || null });
      case "plan_updated":
        return this.set({ plan: event.steps ?? [] });
      case "steers_reordered": {
        this.clocks.event += 1;
        const ids = event.ids ?? [];
        const byId = new Map(now.steers.map((one) => [one.id, one]));
        return this.set({ steers: [...ids.flatMap((id) => byId.get(id) ?? []), ...now.steers.filter((one) => !ids.includes(one.id))] });
      }
      case "steer_queued": {
        const steer = event.steer;
        if (!steer) return;
        this.clocks.event += 1;
        const isKnown = now.steers.some((one) => one.id === steer.id);
        return this.set({ firstWords: null, steers: isKnown ? now.steers.map((one) => (one.id === steer.id ? steer : one)) : [...now.steers, steer] });
      }
      case "steer_applied":
      case "steer_cancelled":
        this.flush();
        this.clocks.event += 1;
        this.set({
          steers: now.steers.filter((one) => one.id !== event.steer_id),
          changing: now.changing.filter((id) => id !== event.steer_id),
        });
        if (event.type === "steer_applied" && typeof event.message === "object") this.putMessage(event.message);
        return;
      case "message_created":
        this.flush();
        this.clocks.event += 1;
        if (typeof event.message === "object") this.putMessage(event.message);
        return;
      case "reasoning_delta":
      case "content_delta":
        return this.hearText(event);
      case "tool_output_delta": {
        if (!event.message_id || !event.tool_call_id) return;
        this.clocks.event += 1;
        const key = `${event.message_id}\n${event.tool_call_id}`;
        const text = (this.outputs.get(key)?.text ?? "") + (event.delta ?? "");
        this.outputs.set(key, { message: event.message_id, call: event.tool_call_id, text });
        return this.flushSoon();
      }
      case "tool_call_started":
      case "tool_call_updated":
        if (event.message_id && event.tool_call) this.putCall(event.message_id, event.tool_call, event.type === "tool_call_started");
        return;
      case "approval_required": {
        const { approval, message_id: message } = event;
        if (!approval || !message) return;
        this.flush();
        this.clocks.event += 1;
        this.owners.set(approval.id, message);
        this.link(message, {
          id: approval.tool_call_id,
          name: approval.tool_name,
          arguments_json: approval.arguments_json,
          status: "pending_approval",
          diff_preview: approval.diff_preview,
          approval_id: approval.id,
        });
        return this.set({
          approvals: now.approvals.some((one) => one.id === approval.id) ? now.approvals : [...now.approvals, approval],
          state: "waiting_approval",
          detail: approval.summary,
          startedAt: now.startedAt ?? Date.now(),
        });
      }
      case "question_required": {
        const { question, message_id: message } = event;
        if (!question || !message) return;
        this.flush();
        this.clocks.event += 1;
        this.owners.set(question.id, message);
        this.link(message, { id: question.tool_call_id, name: "ask_user", arguments_json: "{}", status: "waiting_answer", question_id: question.id });
        return this.set({
          questions: now.questions.some((one) => one.id === question.id) ? now.questions : [...now.questions, question],
          state: "waiting_answer",
          detail: question.question,
          startedAt: now.startedAt ?? Date.now(),
        });
      }
      case "approval_cancelled":
        this.flush();
        this.clocks.event += 1;
        this.set({ approvals: now.approvals.filter((one) => one.id !== event.approval_id) });
        return this.withdraw(event.approval_id ?? "", event.tool_call_id, "pending_approval");
      case "question_cancelled":
        this.flush();
        this.clocks.event += 1;
        this.set({ questions: now.questions.filter((one) => one.id !== event.question_id) });
        return this.withdraw(event.question_id ?? "", event.tool_call_id, "waiting_answer");
      case "secret_required":
        return this.set({ secret: event.secret ?? null });
      case "secret_cancelled":
        return now.secret?.id === event.id ? this.set({ secret: null }) : undefined;
      case "turn_completed": {
        this.flush();
        this.clocks.event += 1;
        const { message } = event;
        if (typeof message === "object") {
          const known = this.value.messages.find((one) => one.id === message.id);
          this.putMessage({ ...message, thinking_seconds: message.thinking_seconds ?? known?.thinking_seconds ?? this.endThought(message.id) });
        }
        return refreshSoon();
      }
      case "work_updated":
        return event.work ? this.take(event.work) : undefined;
      case "guest_suggestion_created":
      case "guest_suggestion_updated":
        return this.takeSuggestion((event as unknown as { suggestion: GuestSuggestion }).suggestion);
      case "asked_updated":
        return this.set({ asked: { ...now.asked, asked: (event as AskedAnswer).asked } });
      case "review_updated":
        return changesOf(this.id).hearReview((event as unknown as { review: ChangeReview }).review);
      case "conversation_changed":
        void this.load();
        return;
      case "computer_changed":
        return this.takeComputer(event.computer as unknown as ComputerState);
      case "computer_step":
        return this.takeStep(event.step as unknown as ComputerStep);
      case "work_list_updated":
        return now.computer ? this.set({ computer: { ...now.computer, work_list: event as unknown as ComputerState["work_list"] } }) : undefined;
      case "error":
        this.flush();
        return this.set({ problem: (typeof event.message === "string" ? event.message : "").trim() || null, loading: null });
    }
  }

  private hearStatus(event: SessionWsServerEvent): void {
    const state = event.state ?? "idle";
    const isActive = state !== "idle";
    if (state !== "streaming" || this.value.state !== "streaming") this.flush();
    this.clocks.state += 1;
    const now = this.value;
    this.set({
      state,
      detail: event.detail || null,
      reading: state === "thinking" ? now.reading : null,
      toolDraft: state === "streaming" ? now.toolDraft : null,
      loading: state === "loading_model" ? now.loading : null,
      lastRun: isActive ? null : (event.last_run ?? now.lastRun),
      startedAt: isActive ? (parseTime(event.started_at)?.getTime() ?? now.startedAt ?? Date.now()) : null,
      ...(isActive ? {} : { thinking: {}, approvals: [], questions: [], steers: now.steers.filter((one) => one.paused), changing: [] }),
    });
    if (isActive) return;
    this.settle(1200);
    this.owners.clear();
    void this.load();
    refreshSoon();
  }

  private hearText(event: SessionWsServerEvent): void {
    const id = event.message_id;
    if (!id) return;
    this.clocks.event += 1;
    const waiting = this.deltas.get(id) ?? { content: "", reasoning: "" };
    if (event.type === "reasoning_delta") {
      if (!(id in this.value.thinking)) this.set({ reading: null, thinking: { ...this.value.thinking, [id]: Date.now() } });
      this.deltas.set(id, { ...waiting, reasoning: waiting.reasoning + (event.delta ?? "") });
    } else {
      this.deltas.set(id, { ...waiting, content: waiting.content + (event.delta ?? "") });
    }
    this.flushSoon();
  }

  /** Ends the thought of a message and says how many seconds it took. */
  private endThought(id: string): number | null {
    const { [id]: began, ...thinking } = this.value.thinking;
    if (began === undefined) return null;
    this.set({ thinking });
    return Math.max(0.1, (Date.now() - began) / 1000);
  }

  private flushSoon(): void {
    this.flushTimer ||= window.setTimeout(() => this.flush(), 33);
  }

  private flush(): void {
    window.clearTimeout(this.flushTimer);
    this.flushTimer = 0;
    if (!this.deltas.size && !this.outputs.size) return;
    const [deltas, outputs] = [this.deltas, this.outputs];
    [this.deltas, this.outputs] = [new Map(), new Map()];
    const messages = [...this.value.messages];
    const at = (id: string) => {
      const index = messages.findIndex((one) => one.id === id);
      return index >= 0 ? index : messages.push(this.blank(id)) - 1;
    };
    for (const [id, text] of deltas) {
      const index = at(id);
      const one = messages[index];
      messages[index] = {
        ...one,
        content: one.content + text.content,
        reasoning_content: text.reasoning ? (one.reasoning_content ?? "") + text.reasoning : one.reasoning_content,
        thinking_seconds: one.thinking_seconds ?? (text.content ? this.endThought(id) : null),
      };
    }
    for (const { message, call, text } of outputs.values()) {
      const index = at(message);
      messages[index] = {
        ...messages[index],
        tool_calls: messages[index].tool_calls?.map((one) => {
          if (one.id !== call || (one.output?.length ?? 0) >= MOST_OUTPUT) return one;
          const all = (one.output ?? "") + text;
          return { ...one, output: all.length > MOST_OUTPUT ? `${all.slice(0, MOST_OUTPUT)}\n[Output shortened]` : all };
        }),
      };
    }
    this.set({ messages });
  }

  private blank(id: string): ChatMessage {
    return { id, session_id: this.id, role: "assistant", content: "", tool_calls: [], created_at: new Date().toISOString() };
  }

  private with(id: string): ChatMessage[] {
    const { messages } = this.value;
    return messages.some((one) => one.id === id) ? messages : [...messages, this.blank(id)];
  }

  private putMessage(message: ChatMessage): void {
    for (const call of message.tool_calls ?? []) this.own(call, message.id);
    this.set({ messages: this.with(message.id).map((one) => (one.id === message.id ? message : one)) });
  }

  private putCall(messageId: string, call: ToolCallItem, isNew: boolean): void {
    this.flush();
    this.clocks.event += 1;
    const seconds = isNew ? this.endThought(messageId) : null;
    this.own(call, messageId);
    const belongs = (id: string, callId: string) => {
      const linked = call.approval_id ?? call.question_id;
      return linked ? linked === id : callId === call.id && (this.owners.get(id) ?? messageId) === messageId;
    };
    const { approvals, questions, toolDraft } = this.value;
    this.set({
      toolDraft: isNew ? null : toolDraft,
      messages: this.with(messageId).map((one) => {
        if (one.id !== messageId) return one;
        const calls = one.tool_calls ?? [];
        return {
          ...one,
          thinking_seconds: one.thinking_seconds ?? seconds,
          tool_calls: calls.some((other) => other.id === call.id) ? calls.map((other) => (other.id === call.id ? call : other)) : [...calls, call],
        };
      }),
      approvals: call.status === "pending_approval" ? approvals : approvals.filter((one) => !belongs(one.id, one.tool_call_id)),
      questions: call.status === "waiting_answer" ? questions : questions.filter((one) => !belongs(one.id, one.tool_call_id)),
    });
  }

  /** Marks the call that waits, or puts one there where the message has none yet. */
  private link(messageId: string, call: ToolCallItem): void {
    this.set({
      messages: this.with(messageId).map((one) => {
        if (one.id !== messageId) return one;
        const calls = one.tool_calls ?? [];
        if (!calls.some((other) => other.id === call.id)) return { ...one, tool_calls: [...calls, call] };
        const { status, approval_id, question_id, diff_preview } = call;
        return {
          ...one,
          tool_calls: calls.map((other) =>
            other.id === call.id
              ? {
                  ...other,
                  status,
                  approval_id: approval_id ?? other.approval_id,
                  question_id: question_id ?? other.question_id,
                  diff_preview: other.diff_preview ?? diff_preview,
                }
              : other
          ),
        };
      }),
    });
  }

  /** Nobody has to answer it any more. */
  private withdraw(id: string, callId: string | undefined, was: ToolCallItem["status"]): void {
    const owner = this.owners.get(id);
    this.owners.delete(id);
    this.changeCalls(
      (call, message) =>
        call.status === was && (!owner || message === owner) && ((call.approval_id ?? call.question_id) === id || (Boolean(owner) && call.id === callId)),
      { status: "rejected" }
    );
  }

  private changeCalls(isIt: (call: ToolCallItem, message: string) => boolean, patch: Partial<ToolCallItem>): void {
    this.set({
      messages: this.value.messages.map((one) =>
        one.tool_calls?.some((call) => isIt(call, one.id))
          ? { ...one, tool_calls: one.tool_calls.map((call) => (isIt(call, one.id) ? { ...call, ...patch } : call)) }
          : one
      ),
    });
  }

  /** Notes when tools begin and end. Only the last messages can still change. */
  private watchSteps(): void {
    for (const message of this.value.messages.slice(-3)) {
      for (const call of message.tool_calls ?? []) {
        const id = `STEP_${message.id}_${call.id}`;
        const began = this.running.get(id);
        if (call.status === "running") {
          if (began === undefined) this.running.set(id, Date.now());
        } else if (began !== undefined) {
          this.running.delete(id);
          this.value.seconds = { ...this.value.seconds, [id]: (Date.now() - began) / 1000 };
        }
      }
    }
  }

  // Where it stands

  /** News of where the session stands, from the connection or as the answer to a step. */
  take(work: Work): void {
    this.clocks.work += 1;
    this.show(work);
    const session = app.get().sessions.find((one) => one.id === this.id);
    if (session) putSession({ ...session, work });
  }

  private show(work: Work | null): void {
    const { work: old, state, isSettling } = this.value;
    const isNewRun = isAboutTheRun(work) && !isAboutTheRun(old) && state === "idle";
    if (isSettling && !isAboutTheRun(work)) {
      window.clearTimeout(this.settleTimer);
      this.set({ isSettling: false });
    }
    // It said why something was not possible as things stood then.
    if (work?.why !== old?.why) this.set({ refusal: null });
    if (JSON.stringify(work) !== JSON.stringify(old)) this.set({ work });
    // The run itself follows in a moment. A copy of a large folder can take longer.
    if (isNewRun) this.settle(15_000);
  }

  /** The words about the work that just ended come right after it. Until then what stood there stays. */
  private settle(time: number): void {
    if (!this.value.work) return;
    this.set({ isSettling: true });
    window.clearTimeout(this.settleTimer);
    this.settleTimer = window.setTimeout(() => this.set({ isSettling: false }), time);
  }

  /** The run that `work` is about has just ended here, or is about to begin. */
  isBetweenRuns(): boolean {
    const { isSettling, work, state, messages, lastRun } = this.value;
    if (isSettling) return true;
    const last = [...messages].reverse().find((one) => one.role !== "tool");
    if (!isAboutTheRun(work) || state !== "idle" || last?.role !== "user") return false;
    const [end, said] = [parseTime(lastRun?.ended_at), parseTime(last.created_at)];
    return !end || !said || said > end;
  }

  // What a person does

  putAwayNotice(): void {
    this.set({ problem: null, refusal: null });
  }

  /** The first message of a conversation stands there before the helper has it. */
  says(content: string, images: string[], attachments: MessageExtra[] = [], audio: VoiceClip | null = null): void {
    const { messages, steers } = this.value;
    if (messages.length || steers.length) return;
    const message: ChatMessage = {
      id: `first-${this.id}`,
      session_id: this.id,
      role: "user",
      content,
      image_data_urls: images,
      attachments: attachments.map((one) => ({ source: "", ...one })),
      audio_clips: audio ? [{ id: audio.id, duration_seconds: audio.duration_seconds }] : [],
      created_at: new Date().toISOString(),
    };
    this.set({ firstWords: { isOnItsWay: true, message } });
  }

  /** What did not arrive is back in the box. */
  hasSaid(arrived: boolean): void {
    const words = this.value.firstWords;
    if (words) this.set({ firstWords: arrived ? { ...words, isOnItsWay: false } : null });
  }

  private write(event: Record<string, unknown>, problem: string): boolean {
    if (this.value.connection !== "connected" || !this.socket) {
      this.set({ problem });
      return false;
    }
    this.socket.sendJson(event);
    this.set({ problem: null });
    return true;
  }

  private get isOnline(): boolean {
    const { connection } = this.value;
    return connection === "connected" || (connection === "connecting" && app.get().isConnected);
  }

  private get waiting() {
    return waitingIn(outbox.get().messages, serverOf(), this.id);
  }

  /**
   * Keeps a message with its documents for later while the helper is away, and behind others that already wait. Null when
   * it belongs on the live connection.
   */
  async keepIfOffline(text: string, images: string[], hasExtras: boolean): Promise<boolean | null> {
    if (this.isOnline && !this.waiting.length) return null;
    if (hasExtras) {
      this.set({ problem: "Send recordings, pins, or interruptions once connected." });
      return false;
    }
    const hasCopies = await areKept(readDraft(text).given);
    const { isOnline, waiting } = this;
    const { delivery, hasHistory, state, messages, worker } = this.value;
    const target = delivery ?? (hasHistory ? null : { server_id: serverOf(), stamp: "" });
    if (!target?.server_id) {
      this.set({ problem: "Update Hypergravity on your computer and connect before sending offline." });
      return false;
    }
    const title = app.get().sessions.find((one) => one.id === this.id)?.title ?? "";
    // An answer that was being written may have changed while keeping its id.
    const address = state !== "idle" && !waiting.length ? { ...target, stamp: "" } : target;
    if (!hasCopies || worker?.blocked || !enqueue({ sessionId: this.id, title, address, lastId: messages.at(-1)?.id ?? null, text: text.trim(), images, worker })) {
      this.set({ problem: "Couldn’t save this message. Check for secrets and free disk space." });
      return false;
    }
    this.set({ problem: null, worker: null });
    if (isOnline) void deliver();
    return true;
  }

  /** Sends what is in the box, or puts it into the queue while the agent works. */
  async send(message: {
    content: string;
    images: string[];
    attachments?: MessageExtra[];
    pins?: MessagePin[];
    audio?: VoiceClip | null;
    isNow?: boolean;
    /** When the words were said and sent, in seconds since 1970. */
    times?: { speech?: number; submitted: number };
  }): Promise<boolean> {
    const content = message.content.trim();
    const { images, attachments = [], pins = [], audio = null, isNow = false, times } = message;
    const hasExtras = attachments.length > 0 || pins.length > 0 || audio !== null;
    if (!content && !images.length && !hasExtras) return false;
    const { worker, state, connection } = this.value;
    // Only the connection of the session takes more than words and pictures.
    if (hasExtras && connection !== "connected") {
      this.set({ problem: "Send recordings, pins, or interruptions once connected." });
      return false;
    }
    if (JSON.stringify([content, images, attachments, pins, audio]).length > LARGEST) {
      this.set({ problem: "This message is over the 12 MB limit. Remove an image or shorten the clip." });
      return false;
    }
    this.says(content, images, attachments, audio);
    let arrived: boolean;
    if (connection === "connected") {
      const more = {
        content,
        images,
        ...(attachments.length ? { attachments } : {}),
        ...(pins.length ? { pins } : {}),
        ...(audio ? { audio } : {}),
        ...(times ? { live_times: times } : {}),
        ...(worker ? { worker: { agent_id: worker.agent_id, model_id: worker.model_id, ...(worker.effort ? { effort: worker.effort } : {}) } } : {}),
      };
      const isWorking = state !== "idle";
      // Words for right now can come before it is known here that the agent works. An idle session starts a message with them.
      arrived = this.write(isWorking || isNow ? { type: "steer", mode: isNow ? "interrupt" : "queue", ...more } : { type: "send_message", ...more }, "");
      if (arrived && !isWorking) this.set({ startedAt: this.value.startedAt ?? Date.now() });
    } else {
      try {
        await api.sendSessionMessage(this.id, { content, images: images.length ? images : undefined });
        this.set({ problem: null });
        arrived = true;
      } catch {
        this.set({ problem: "Your computer isn’t responding. Your message isn’t sent yet." });
        arrived = false;
      }
    }
    this.hasSaid(arrived);
    if (arrived && worker) this.set({ worker: null });
    return arrived;
  }

  stop(): void {
    this.write({ type: "stop_generation" }, "Not stopped. Your computer isn’t responding.");
  }

  /** Throws what asks for a second look, so that whoever asked can show it. */
  async decide(id: string, decision: ApprovalDecision, opts?: { hook_sha256?: string; sureCode?: string }): Promise<boolean> {
    if (this.value.sending.includes(id)) return false;
    this.set({ sending: [...this.value.sending, id] });
    try {
      await api.decideApproval(id, decision, opts);
      this.clocks.event += 1;
      this.changeCalls((call) => call.approval_id === id, { status: decision === "reject" ? "rejected" : "running" });
      this.set({ approvals: this.value.approvals.filter((one) => one.id !== id), problem: null });
      refreshSoon();
      return true;
    } catch (error) {
      const { status, sure } = error as { status?: number; sure?: unknown };
      if (sure) throw error;
      if (status === 409) {
        this.clocks.event += 1;
        this.set({ approvals: this.value.approvals.filter((one) => one.id !== id), problem: wordsOf(error) });
        void this.load();
      } else {
        this.set({ problem: "Your decision didn’t reach your computer. Try again." });
      }
      return false;
    } finally {
      this.set({ sending: this.value.sending.filter((one) => one !== id) });
    }
  }

  async answer(id: string, text: string): Promise<boolean> {
    const answer = text.trim();
    if (!answer || this.value.sending.includes(id)) return false;
    this.set({ sending: [...this.value.sending, id] });
    try {
      await api.answerQuestion(id, answer);
      this.clocks.event += 1;
      this.changeCalls((call) => call.question_id === id, { status: "completed", output: `User answered: ${answer}` });
      this.set({ questions: this.value.questions.filter((one) => one.id !== id), problem: null });
      refreshSoon();
      return true;
    } catch (error) {
      if ((error as { status?: number }).status === 409) {
        this.clocks.event += 1;
        this.set({ questions: this.value.questions.filter((one) => one.id !== id), problem: wordsOf(error) });
        void this.load();
      } else {
        this.set({ problem: "Your answer didn’t reach your computer. Try again." });
      }
      return false;
    } finally {
      this.set({ sending: this.value.sending.filter((one) => one !== id) });
    }
  }

  /** It stays in the queue until the helper says that it is out of it. */
  cancelSteer(id: string): boolean {
    if (this.value.changing.includes(id)) return false;
    if (!this.write({ type: "cancel_steer", steer_id: id }, "Your computer isn’t responding. The message is still in line.")) return false;
    this.set({ changing: [...this.value.changing, id] });
    return true;
  }

  /** New words for a message in the queue, or without words: it goes now. */
  changeSteer(steer: QueuedSteer, original: string, content: string | null): Promise<boolean> {
    return this.patchSteers([steer.id], steer.id, { original, content, interrupt: content === null });
  }

  moveSteer(id: string, target: string, group: string, order: string[]): Promise<boolean> {
    return this.patchSteers(order, id, { group, order, target });
  }

  private async patchSteers(busy: string[], id: string, payload: Record<string, unknown>): Promise<boolean> {
    if (busy.some((one) => this.value.changing.includes(one))) return false;
    this.set({ changing: [...this.value.changing, ...busy] });
    try {
      await api.updateSessionSteer(this.id, id, payload);
      return true;
    } catch (error) {
      this.set({ problem: wordsOf(error) });
      return false;
    } finally {
      this.set({ changing: this.value.changing.filter((one) => !busy.includes(one)) });
    }
  }

  /** Gives a file that a step emptied its text from before. */
  async putBack(callId: string): Promise<void> {
    try {
      await api.putBackStep(this.id, callId);
    } catch (error) {
      this.set({ problem: wordsOf(error) });
    }
  }
}

function mergeMessage(server: ChatMessage, local: ChatMessage): ChatMessage {
  const longer = (one?: string | null, other?: string | null) => ((other?.length ?? 0) > (one?.length ?? 0) ? other : one);
  const here = new Map((local.tool_calls ?? []).map((one) => [one.id, one]));
  const known = new Set((server.tool_calls ?? []).map((one) => one.id));
  const calls = (server.tool_calls ?? []).map((one) => {
    const other = here.get(one.id);
    if (!other) return one;
    const [first, second] = rank(other.status) > rank(one.status) ? [other, one] : [one, other];
    return {
      ...first,
      diff_preview: first.diff_preview ?? second.diff_preview,
      approval_id: first.approval_id ?? second.approval_id,
      question_id: first.question_id ?? second.question_id,
      output: longer(first.output, second.output),
      arguments_json: longer(first.arguments_json, second.arguments_json) ?? "",
    };
  });
  return {
    ...server,
    content: longer(server.content, local.content) ?? "",
    reasoning_content: longer(server.reasoning_content, local.reasoning_content),
    image_data_urls: (local.image_data_urls?.length ?? 0) > (server.image_data_urls?.length ?? 0) ? local.image_data_urls : server.image_data_urls,
    thinking_seconds: server.thinking_seconds ?? local.thinking_seconds,
    tool_calls: [...calls, ...(local.tool_calls ?? []).filter((one) => !known.has(one.id))],
  };
}

const lives = new Map<string, Live>();

/** The one of a session, which keeps what it knows while another session is shown. */
export function liveOf(id: string): Live {
  let live = lives.get(id);
  if (!live) lives.set(id, (live = new Live(id)));
  return live;
}

/** Keeps the connection open while the conversation is on the screen. */
export function useLive(id: string): [Live, LiveState] {
  const live = liveOf(id);
  useEffect(() => live.open(), [live]);
  return [live, useSyncExternalStore(live.subscribe, live.get)];
}
