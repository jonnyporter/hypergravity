import { api } from "../api/client";
import { APP_EVENTS, closeThisWindow, getIdleState, goTo, onEvent, openSystemSettings, watchEmergencyStop } from "../api/native";
import { liveOf, type LiveState } from "../components/conversation/live";
import { questionOf, standingOf, type ComputerQuestion } from "../model/computer";
import type { ApprovalDecision, ApprovalRequest, ChatMessage, ComputerAbout, ComputerPermission, LastRun, ModelInfo } from "../types/hypergravity";
import { app, wordsOf } from "./app";
import { Ear, isStop, SPOKEN, spokenWords } from "./ear";
import { onPreferences, preferences, setPreferences } from "./preferences";
import { Preparation, type Coming } from "./preparation";
import { Reader } from "./reader";
import { showSlingshotIsOn } from "./slingshotKey";
import { DISCONNECTED, isFromPerson, SlingshotSession } from "./slingshotSession";
import { suggestedWorker, workerParts } from "./start";

/** Work without a project, as `no_project.WORK` in the helper names it. */
const WORK = "hypergravity://work";
const CONNECTED = "Reconnected. Repeat your last request.";
const RESUMED = "Work stopped while you were away. Tell me what to do next.";
const CHOOSE = "Choose on the card to continue.";
const APPROVAL_GUARD = 600;
const EARLY_AGENTS = ["codex", "claude", "antigravity"];

export type Setup = "choose" | "checking" | { loading: ModelInfo };

export interface SlingshotState {
  isActive: boolean;
  isPaused: boolean;
  isOffline: boolean;
  text: string;
  drafts: string[];
  worker: string;
  effort: "low" | "medium" | "high" | "xhigh";
  context: number;
  isFast: boolean;
  about: ComputerAbout | null;
  notice: string | null;
  failure: string | null;
  /** What was said last, until the conversation shows it itself. */
  pending: string;
  sessionId: string | null;
  isSending: boolean;
  isChangingStrict: boolean;
  problem: string | null;
  messages: ChatMessage[];
  isWorking: boolean;
  action: string;
  thinking: string;
  approval: ApprovalRequest | null;
  question: ComputerQuestion | null;
  approvals: ApprovalRequest[];
  isDeciding: boolean;
  hasQuestion: boolean;
  hears: { isOn: boolean; isListening: boolean; partial: string; error: { message: string; recovery: "openSettings" | null } | null };
}

const EMPTY: SlingshotState = {
  isActive: false,
  isPaused: false,
  isOffline: false,
  text: "",
  drafts: [],
  worker: "",
  effort: "low",
  context: 0,
  isFast: false,
  about: null,
  notice: null,
  failure: null,
  pending: "",
  sessionId: null,
  isSending: false,
  isChangingStrict: false,
  problem: null,
  messages: [],
  isWorking: false,
  action: "",
  thinking: "",
  approval: null,
  question: null,
  approvals: [],
  isDeciding: false,
  hasQuestion: false,
  hears: { isOn: false, isListening: false, partial: "", error: null },
};

/** One conversation from the shortcut until Stop, as `Slingshot.swift`. The screen and the microphone have shorter lives. */
export class Slingshot {
  private value = EMPTY;
  private listeners = new Set<() => void>();
  private ear = new Ear();
  private reader = new Reader();
  private session = new SlingshotSession();
  private preparation = new Preparation();
  private readyId = crypto.randomUUID();
  private wantsMic = false;
  private isAway = false;
  /** The helper has answered since the panel was opened. */
  private wasOnline = false;
  private isReconnecting = false;
  private wasConnected = false;
  private isConfirmed = false;
  private spokenApproval: ApprovalRequest | null = null;
  private approvalSince = 0;
  private lastRun: LastRun | null = null;
  private looking = 0;
  private letGo: (() => void) | null = null;

  constructor() {
    const { ear, reader, session } = this;
    reader.connect(ear);
    ear.words = () => this.names();
    ear.onChange = () => this.set({ hears: { isOn: ear.isOn, isListening: ear.isListening, partial: ear.partial, error: ear.error } });
    ear.began = () => this.firstWord();
    ear.sent = (words) => this.heard(words);
    ear.stopped = () => this.stopRun();
    session.onChange = () =>
      this.set({
        sessionId: session.id,
        isSending: session.isSending,
        pending: session.pending,
        problem: session.problem,
        isChangingStrict: session.isChangingStrict,
      });
    session.attached = (id) => this.attach(id);
    session.unsent = (words, wasTyped) => {
      const { isActive, text, drafts } = this.value;
      if (!isActive) return;
      if (!text) this.set({ text: words });
      else if (wasTyped && text !== words && !drafts.includes(words)) this.set({ drafts: [...drafts, words] });
    };
    session.willSend = () => {
      this.preparation.close();
      this.reader.begin(this.value.messages.at(-1)?.id ?? null);
    };
  }

  get = (): SlingshotState => this.value;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  private set(patch: Partial<SlingshotState>): void {
    if (Object.entries(patch).every(([key, one]) => Object.is(this.value[key as keyof SlingshotState], one))) return;
    this.value = { ...this.value, ...patch };
    this.listeners.forEach((listener) => listener());
  }

  // What holds now

  get missing(): ComputerPermission | null {
    return this.value.about?.permissions.find((one) => one.is_needed && !one.is_given) ?? null;
  }

  get isOff(): boolean {
    const { about } = this.value;
    return about !== null && (!about.is_there || about.is_on === false);
  }

  get isReady(): boolean {
    return this.value.isActive && !this.value.isPaused && !this.isOff && this.missing === null;
  }

  get isBusy(): boolean {
    return this.value.isWorking || this.value.isSending || this.value.pending !== "";
  }

  get canSend(): boolean {
    const { approval, hasQuestion, text } = this.value;
    return this.isReady && !approval && !hasQuestion && text.trim() !== "";
  }

  /** Who works is not known yet, so nothing can begin. */
  get setup(): Setup | null {
    const { sessionId, messages } = this.value;
    const { hasLoaded, models, agents } = app.get();
    if (!this.isReady || sessionId || messages.length || this.isBusy || !hasLoaded) return null;
    const worker = this.value.worker || suggestedWorker();
    const all = models?.models ?? [];
    const parts = workerParts(worker, agents);
    if (worker && (parts.agent_id !== "local" ? agents.some((one) => one.id === parts.agent_id) : all.some((one) => one.id === worker && one.state !== "loading"))) return null;
    const loading = all.find((one) => one.state === "loading" && (!worker || one.id === worker));
    if (loading) return { loading };
    return agents.some((one) => one.state === "checking") ? "checking" : "choose";
  }

  // From the shortcut until Stop

  /** Runs for as long as the panel's page is loaded. Returns what ends it. */
  run(): () => void {
    let wasAt = Date.now();
    const look = async () => {
      const now = Date.now();
      // The clock stood still, so the PC slept.
      const slept = now - wasAt > 12_000;
      wasAt = now;
      if (!this.value.isActive) return;
      showSlingshotIsOn(true);
      const { isLocked } = await getIdleState().catch(() => ({ isLocked: false }));
      if (slept) this.away(true);
      this.away(isLocked);
    };
    const timer = window.setInterval(() => void look(), 1000);
    const stops = [
      onEvent(APP_EVENTS.panelShown, () => this.open()),
      onEvent<string>(APP_EVENTS.globalKey, (key) => {
        if (key === "slingshot") this.stop();
      }),
      onEvent(APP_EVENTS.emergencyStop, () => this.stop()),
      app.subscribe(() => this.followHelper()),
      onPreferences(() => {
        if (!preferences().slingshotReadAloud) this.reader.cancel();
        if (!preferences().slingshotEnabled) this.stop();
      }),
    ];
    this.open();
    return () => {
      window.clearInterval(timer);
      stops.forEach((stop) => stop());
      this.stop();
    };
  }

  open(): void {
    if (this.value.isActive) return;
    this.readyId = crypto.randomUUID();
    this.wantsMic = preferences().slingshotListenOnOpen;
    this.isAway = false;
    this.session.problem = null;
    const { isConnected } = app.get();
    this.wasOnline = isConnected;
    this.set({ ...EMPTY, about: this.value.about, isActive: true, isOffline: !isConnected, isPaused: !isConnected });
    showSlingshotIsOn(true);
    void watchEmergencyStop(true).catch(() => {});
    if (isConnected) this.prepareInput();
  }

  stop(): void {
    if (!this.value.isActive) return;
    showSlingshotIsOn(false);
    void watchEmergencyStop(false).catch(() => {});
    this.looking += 1;
    this.preparation.close();
    this.ear.stop();
    this.reader.forget();
    this.wantsMic = false;
    this.set({ isActive: false });
    this.session.halt(true, true);
    this.detach();
    this.set({ ...EMPTY, about: this.value.about });
    void closeThisWindow();
  }

  /** Ends what the agent does. The conversation goes on. */
  stopRun(): void {
    if (!this.value.isActive) return;
    this.preparation.close();
    this.reader.cancel();
    this.session.halt(false);
    this.set({ notice: null });
  }

  private followHelper(): void {
    const { isConnected } = app.get();
    if (!this.value.isActive || isConnected === !this.value.isOffline) return;
    this.set({ isOffline: !isConnected });
    this.set({ isPaused: this.pauses() });
    if (!isConnected) {
      this.suspend();
      this.detach();
      return;
    }
    // The first time there is nothing to repeat.
    if (this.wasOnline) this.set({ notice: CONNECTED });
    this.wasOnline = true;
    if (this.session.id) this.attach(this.session.id);
    if (!this.value.isPaused) this.prepareInput();
  }

  private pauses(): boolean {
    return this.isAway || this.value.isOffline || this.isReconnecting;
  }

  private away(isAway: boolean): void {
    if (isAway === this.isAway || !this.value.isActive) return;
    const was = this.value.isPaused;
    this.isAway = isAway;
    const isPaused = this.pauses();
    if (isPaused === was) return;
    this.set({ isPaused });
    if (isPaused) this.suspend();
    else {
      this.set({ notice: RESUMED });
      this.prepareInput();
    }
  }

  private suspend(): void {
    this.looking += 1;
    this.preparation.close();
    this.reader.forget();
    this.ear.stop();
    this.isConfirmed = false;
    this.spokenApproval = null;
    this.set({ approval: null, question: null, hasQuestion: false, isWorking: false, action: "", thinking: "" });
    this.session.halt(true);
  }

  private prepareInput(): void {
    if (!this.value.isActive || this.value.isPaused) return;
    if (this.value.about) {
      if (this.wantsMic && this.isReady) this.ear.start();
      this.prepare();
    }
    void this.lookUntilReady(++this.looking);
  }

  /** What is missing can be allowed elsewhere at any time, so it is looked for until nothing is. */
  private async lookUntilReady(turn: number): Promise<void> {
    let problem: string | null = null;
    const isOver = () => turn !== this.looking || !this.value.isActive || this.value.isPaused;
    while (!isOver()) {
      const wasReady = this.value.about !== null && this.isReady;
      try {
        const about = await api.getComputer("accessibility");
        if (isOver()) return;
        this.set({ about });
        if (problem !== null && this.session.problem === problem) this.setProblem(null);
        problem = null;
        if (this.isReady) {
          if (!wasReady && !this.session.id && !this.session.isSending) this.setProblem(null);
          if (this.wantsMic && !this.ear.isOn && !this.ear.error) this.ear.start();
          this.prepare();
          return;
        }
        this.preparation.close();
        this.ear.stop();
      } catch (error) {
        if (isOver()) return;
        problem = wordsOf(error);
        this.setProblem(problem);
      }
      await new Promise((done) => window.setTimeout(done, 1000));
    }
  }

  private setProblem(problem: string | null): void {
    this.session.problem = problem;
    this.set({ problem });
  }

  async allow(permission: ComputerPermission): Promise<void> {
    this.setProblem(null);
    try {
      this.set({ about: await api.requestComputerPermission(permission.name as "accessibility" | "screen") });
    } catch (error) {
      this.setProblem(wordsOf(error));
    }
  }

  // Speaking

  toggleMic(): void {
    if (!this.isReady) return;
    this.wantsMic = !this.ear.isOn;
    if (this.wantsMic) this.ear.start();
    else this.ear.stop();
  }

  toggleSound(): void {
    setPreferences({ slingshotReadAloud: !preferences().slingshotReadAloud });
    if (this.ear.isOn && !this.ear.partial) this.ear.refresh();
  }

  toggleStrict(): void {
    const slingshotStrict = !preferences().slingshotStrict;
    setPreferences({ slingshotStrict });
    this.session.updateStrict(slingshotStrict);
  }

  async recoverMic(): Promise<void> {
    if (this.ear.error?.recovery === "openSettings") await openSystemSettings("microphone");
    else if (this.isReady && this.wantsMic) await this.ear.recover();
  }

  /** Back from the settings of Windows, where the microphone may have been allowed. */
  cameBack(): void {
    if (this.isReady && this.wantsMic && this.ear.error?.recovery === "openSettings") void this.ear.recover();
  }

  /** Names that are likely to be said: this app and the projects. */
  private names(): string[] {
    const found = ["Hypergravity", "Slingshot"];
    const seen = new Set(found.map((one) => one.toLowerCase()));
    for (const session of app.get().sessions.slice(0, 24)) {
      const name = (session.project_path ?? session.copy_of ?? session.workspace_path).split(/[\\/]/).filter(Boolean).at(-1)?.trim() ?? "";
      if (name.length < 2 || name.length > 60 || seen.has(name.toLowerCase())) continue;
      seen.add(name.toLowerCase());
      found.push(name);
    }
    return found;
  }

  private firstWord(): void {
    this.reader.interrupt();
    this.spokenApproval = this.value.approval;
    if (!isStop(spokenWords(this.ear.partial))) this.prepare(true);
  }

  private heard(words: string): void {
    if (!this.isReady) return;
    const { approval, question, hasQuestion } = this.value;
    if (approval || this.spokenApproval || hasQuestion) {
      const choice = approval && question && approval === this.spokenApproval ? spokenDecision(words, question) : null;
      if (approval && choice) void this.decide(approval, choice);
      else this.set({ notice: CHOOSE });
      return;
    }
    this.send(words, this.ear.speechEnd);
  }

  // Writing

  write(text: string): void {
    this.set({ text });
    this.prepare();
  }

  choose(patch: Partial<Pick<SlingshotState, "worker" | "effort" | "context" | "isFast">>): void {
    this.set(patch);
    this.prepare();
  }

  submit(): void {
    if (!this.isReady) return;
    const { text, approval, question, hasQuestion } = this.value;
    const words = text.trim();
    if (approval && !text) {
      const yes = question?.choices.find((one) => one.isFilled);
      if (yes) void this.decide(approval, yes.decision);
      return;
    }
    if (!words) return;
    if (this.isBusy && isStop(spokenWords(words))) {
      this.set({ text: "" });
      return this.stopRun();
    }
    if (approval || hasQuestion) return this.set({ notice: CHOOSE });
    this.set({ text: "" });
    this.send(words);
  }

  /** A correction stays apart from a request that failed while it was being typed. */
  openDraft(words: string): void {
    const { drafts, text } = this.value;
    const index = drafts.indexOf(words);
    if (index < 0) return;
    const rest = drafts.filter((one) => one !== words);
    if (text && text !== words && !rest.includes(text)) rest.splice(index, 0, text);
    this.set({ drafts: rest, text: words });
  }

  dismissDraft(words: string): void {
    this.set({ drafts: this.value.drafts.filter((one) => one !== words) });
  }

  private newSession(): Coming {
    const { worker, effort, context, isFast } = this.value;
    return {
      workspace_path: WORK,
      ...workerParts(worker || suggestedWorker(), app.get().agents),
      reasoning_effort: effort,
      context_length: context,
      fast: isFast,
      agent_mode: "auto",
    };
  }

  private prepare(isSpeaking = false): void {
    if (!this.isReady || this.session.id !== null || this.session.isSending) return;
    const what = this.newSession();
    const isLocal = what.agent_id === "local";
    if (!isLocal && (!EARLY_AGENTS.includes(String(what.agent_id)) || !app.get().status?.starts_agents_early)) return;
    this.preparation.tell({ ...what, live: true, ...(isLocal ? {} : { ready_id: this.readyId }) }, this.value.text, isSpeaking);
  }

  private send(words: string, speech?: number): void {
    if (!this.isReady) return;
    this.reader.cancel();
    this.set({ notice: null, failure: null });
    this.preparation.sending();
    this.session.submit({
      session: { ...this.newSession(), ...(app.get().status?.starts_agents_early ? { ready_id: this.readyId } : {}) },
      words,
      front: "",
      isWorking: this.value.isWorking,
      speech,
      after: this.value.messages.findLast(isFromPerson)?.id ?? null,
    });
  }

  // The conversation

  private attach(id: string): void {
    if (!this.value.isActive) return;
    this.detach();
    const live = liveOf(id);
    this.lastRun = live.get().lastRun;
    const close = live.open();
    const stop = live.subscribe(() => this.follow(live.get()));
    this.letGo = () => {
      stop();
      close();
    };
    this.follow(live.get());
  }

  private detach(): void {
    this.letGo?.();
    this.letGo = null;
    this.isReconnecting = false;
    this.wasConnected = false;
    this.isConfirmed = false;
  }

  private follow(live: LiveState): void {
    if (!this.value.isActive || this.value.isOffline || !this.session.id) return;
    if (live.connection === "connected") {
      this.wasConnected = true;
      if (this.isReconnecting) {
        this.isReconnecting = false;
        this.set({ notice: CONNECTED, isPaused: this.pauses() });
        this.prepareInput();
      }
    } else if (this.wasConnected) {
      this.wasConnected = false;
      this.isReconnecting = true;
      this.set({ isPaused: true });
      this.suspend();
      this.set({ notice: DISCONNECTED });
      return;
    }
    if (this.value.isPaused) return;
    const hasScreen = live.computer?.live;
    if ((this.session.isLive || this.session.isSending) && hasScreen === true) this.isConfirmed = true;
    // Somebody took the PC back, with the key or on the window that shows it.
    if (this.isConfirmed && hasScreen === false) return this.stop();

    const { messages, approvals } = live;
    const isWorking = live.state !== "idle";
    const last = messages.at(-1);
    if (isWorking) this.lastRun = null;
    this.session.shown(messages);
    const failure = live.problem ?? (live.lastRun?.outcome === "error" ? (live.lastRun.detail ?? null) : null);
    const action = isWorking ? (live.computer?.now ?? "") : "";
    this.set({
      messages,
      isWorking,
      action,
      thinking: isWorking && !action ? thinkingLine(live) : "",
      failure,
      pending: this.session.pending,
      hasQuestion: live.questions.length > 0,
      approvals,
      isDeciding: approvals.length > 0 && live.sending.includes(approvals[0].id),
    });

    const reads = preferences().slingshotReadAloud;
    if (failure) this.reader.cancel();
    if (last && isWorking) this.reader.update(last, this.session.id, reads);
    else if (last?.role === "assistant" && live.lastRun && live.lastRun !== this.lastRun) {
      this.lastRun = live.lastRun;
      this.reader.ended(live.lastRun.outcome, last, this.session.id, reads);
    }

    const approval = approvals[0] ?? null;
    if (approval?.id === this.value.approval?.id && approval?.arguments_json === this.value.approval?.arguments_json) return;
    const question = approval && questionOf(approval);
    this.approvalSince = Date.now();
    this.set({ approval, question, notice: null });
    if (reads && question) this.reader.question(`${question.title} ${question.text}`.trim());
  }

  async decide(shown: ApprovalRequest, decision: ApprovalDecision): Promise<void> {
    const { approval, question, sessionId, approvals } = this.value;
    if (!this.isReady || !sessionId || approval?.id !== shown.id || approval.arguments_json !== shown.arguments_json) return;
    if (Date.now() - this.approvalSince < APPROVAL_GUARD || standingOf(shown, approvals) !== "open") return;
    if (!question?.choices.some((one) => one.decision === decision)) return;
    this.reader.interrupt();
    this.set({ notice: null });
    const live = liveOf(sessionId);
    try {
      if (!(await live.decide(shown.id, decision))) this.setProblem(live.get().problem);
    } catch (error) {
      this.setProblem(wordsOf(error));
    }
  }

  openInWindow(): void {
    if (this.session.id) void goTo({ to: "session", id: this.session.id });
  }
}

/** The one of this window. Only the panel uses it. */
export const slingshot = new Slingshot();

/** A yes or no that was spoken. It only answers whether an app may be used, never what is sent or bought. */
export function spokenDecision(words: string, question: ComputerQuestion): ApprovalDecision | null {
  if (question.kind !== "app" || /[?？]/.test(words)) return null;
  const answer = spokenWords(words);
  if (answer !== SPOKEN.yes && answer !== SPOKEN.no) return null;
  const has = (decision: ApprovalDecision) => question.choices.some((one) => one.decision === decision);
  const choice: ApprovalDecision = answer === SPOKEN.no ? "reject" : has("approve") ? "approve" : "approve_session";
  return has(choice) ? choice : null;
}

/** What it is at while it does nothing in an app. */
export function thinkingLine(live: Pick<LiveState, "messages" | "loading" | "detail">): string {
  const message = live.messages.findLast((one) => one.role === "assistant");
  if (live.detail?.trim()) return live.detail.trim();
  if (!message || message.content.trim()) return "";
  for (const raw of (message.reasoning_content ?? "").split("\n").reverse()) {
    const line = raw.trim();
    if (/^<\/?\p{L}/u.test(line) && (line.endsWith(">") || !line.includes(" "))) continue;
    const words = line.replace(/\*\*|`/g, "").replace(/^[#>*\-\s]+|[#>*\-\s]+$/g, "");
    if (!/\p{L}/u.test(words)) continue;
    return words.length > 120 ? `${words.slice(0, 119).trimEnd()}…` : words;
  }
  return "";
}
