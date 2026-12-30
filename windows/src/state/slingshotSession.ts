import { api } from "../api/client";
import { liveOf } from "../components/conversation/live";
import type { ChatMessage } from "../types/hypergravity";
import { app, putSession, refreshSoon, wordsOf } from "./app";
import { preferences } from "./preferences";

export const NEEDS_UPDATE = "Update the helper to use live Slingshot.";
export const DISCONNECTED = "The helper is unavailable. Waiting to reconnect.";

/** When words were said and sent, in seconds since 1970. */
export interface Times {
  speech?: number;
  submitted: number;
}

/** A new session as `POST /api/slingshot` takes it. */
export type NewSession = Record<string, unknown>;

export interface SlingshotService {
  startsLive(): boolean;
  startLive(session: NewSession, words: string, ticket: string, times: Times): Promise<string>;
  cancelStart(ticket: string): Promise<void>;
  create(session: NewSession, words: string): Promise<string>;
  /** Gives this PC to the session, or takes it back without an app. Returns whether the session has it. */
  front(id: string, app: string | null): Promise<boolean>;
  setStrict(id: string, strict: boolean): Promise<void>;
  post(words: string, id: string, isInterrupt: boolean, times: Times): Promise<void>;
  stopRun(id: string): Promise<void>;
}

export const helper: SlingshotService = {
  startsLive: () => app.get().status?.starts_live === true,
  async startLive(session, words, ticket, times) {
    const made = await api.slingshotStart({ ticket, session, content: words, live_times: { ...times }, strict: preferences().slingshotStrict });
    putSession(made);
    refreshSoon();
    return made.id;
  },
  async cancelStart(ticket) {
    await api.slingshotStop(ticket).catch(() => {});
  },
  async create(session, words) {
    const made = await api.createSession({ ...session, first_words: words.slice(0, 200) });
    putSession(made);
    return made.id;
  },
  async front(id, appId) {
    const state = await api.frontSessionComputer(id, appId, appId !== null, appId !== null ? preferences().slingshotStrict : undefined);
    return state.live === true;
  },
  async setStrict(id, strict) {
    const state = await api.updateSessionComputer(id, { strict });
    if (!state.live || state.strict !== strict) throw new Error(NEEDS_UPDATE);
  },
  async post(words, id, isInterrupt, times) {
    const live = liveOf(id);
    const sent = await live.send({ content: words, images: [], isNow: isInterrupt || live.get().state !== "idle", times });
    if (!sent) throw new Error(live.get().problem ?? DISCONNECTED);
  },
  async stopRun(id) {
    const live = liveOf(id);
    if (live.get().connection === "connected") live.stop();
    else await api.sessionDo(id, { do: "stop" }).catch(() => {});
  },
};

/** Words said while the agent works come as a correction, not as a new message. */
export const isFromPerson = (message: ChatMessage): boolean => message.role === "user" || message.role === "steer";

export interface Submission {
  session: NewSession;
  words: string;
  /** The app that was in front when Slingshot opened. */
  front: string;
  isWorking: boolean;
  /** When the person stopped speaking. Typed words have none. */
  speech?: number;
  /** The last message of the person that the conversation shows already. */
  after: string | null;
}

/**
 * One conversation, as `SlingshotSession.swift`. A spoken correction can arrive while the session is
 * being made, and Stop while the screen is being asked for, so everything has its turn and its time.
 */
export class SlingshotSession {
  id: string | null = null;
  isLive = false;
  isSending = false;
  /** What was said last, until the conversation shows it itself. */
  pending = "";
  problem: string | null = null;
  isChangingStrict = false;

  onChange: () => void = () => {};
  attached: (id: string) => void = () => {};
  willSend: () => void = () => {};
  unsent: (words: string, wasTyped: boolean) => void = () => {};

  private before: string | null = null;
  private generation = 0;
  private sequence = 0;
  private changes = 0;
  private turn: Promise<void> = Promise.resolve();
  private strictness: Promise<void> = Promise.resolve();
  private cleanup: Promise<void> = Promise.resolve();
  private starting: string | null = null;

  constructor(private service: SlingshotService = helper) {}

  submit(what: Submission): void {
    const times: Times = { ...(what.speech === undefined ? {} : { speech: what.speech }), submitted: Date.now() / 1000 };
    const { generation, turn: earlier, strictness, cleanup } = this;
    const number = ++this.sequence;
    const isInterrupt = what.isWorking || this.isSending;
    this.isSending = true;
    this.pending = what.words;
    this.before = what.after;
    this.problem = null;
    this.onChange();
    const isOver = () => this.generation !== generation;

    this.turn = (async () => {
      await earlier;
      await strictness;
      await cleanup;
      if (isOver()) return;
      try {
        await this.deliver(what, isInterrupt, times, isOver);
      } catch (error) {
        if (isOver()) return;
        this.problem = wordsOf(error);
        this.unsent(what.words, what.speech === undefined);
        if (this.starting) {
          const ticket = this.starting;
          this.starting = null;
          await this.service.cancelStart(ticket);
        }
      } finally {
        if (this.sequence === number && !isOver()) {
          this.isSending = false;
          if (this.problem !== null) this.pending = "";
        }
        this.onChange();
      }
    })();
  }

  private async deliver(what: Submission, isInterrupt: boolean, times: Times, isOver: () => boolean): Promise<void> {
    const { service } = this;
    if (this.id === null && service.startsLive()) {
      const ticket = crypto.randomUUID();
      this.starting = ticket;
      const made = await service.startLive(what.session, what.words, ticket, times);
      if (isOver()) return;
      this.starting = null;
      this.id = made;
      this.isLive = true;
      this.willSend();
      this.attached(made);
      return;
    }
    if (this.id === null) {
      const made = await service.create(what.session, what.words);
      if (isOver()) return;
      this.id = made;
      this.attached(made);
    }
    const id = this.id;
    if (!this.isLive) {
      const isGranted = await service.front(id, what.front);
      if (isOver()) return;
      if (!isGranted) {
        this.problem = NEEDS_UPDATE;
        this.unsent(what.words, what.speech === undefined);
        await service.front(id, null).catch(() => {});
        return;
      }
      this.isLive = true;
    }
    this.willSend();
    await service.post(what.words, id, isInterrupt, times);
  }

  shown(messages: ChatMessage[]): void {
    if (!this.pending) return;
    const last = messages.findLast(isFromPerson);
    if (!last || last.id === this.before) return;
    if (last.content === this.pending || !this.isSending) this.pending = "";
  }

  /** A spoken stop only ends the run. Sleep or loss of the helper also gives up the screen. */
  halt(alsoRelease: boolean, closes = false): void {
    const { service, id, starting, turn: unfinished } = this;
    const releases = alsoRelease || this.isChangingStrict;
    const isAsking = !this.isLive && this.isSending;
    this.generation += 1;
    this.isChangingStrict = false;
    this.strictness = Promise.resolve();
    this.turn = Promise.resolve();
    this.pending = "";
    this.isSending = false;
    if (releases) this.isLive = false;
    if (starting) {
      this.starting = null;
      this.cleanup = this.cleanup.then(() => service.cancelStart(starting));
    }
    if (id !== null) {
      if (closes) this.id = null;
      const giveBack = () => service.front(id, null).catch(() => false);
      this.cleanup = this.cleanup.then(async () => {
        await service.stopRun(id);
        if (releases && !isAsking) await giveBack();
        await unfinished;
        if (isAsking) await giveBack();
      });
    }
    this.onChange();
  }

  updateStrict(strict: boolean): void {
    if (!this.isLive && !this.isSending) return;
    const { generation, strictness: previous } = this;
    const launching = this.isLive ? Promise.resolve() : this.turn;
    const isOver = () => this.generation !== generation;
    this.isChangingStrict = true;
    this.onChange();
    const number = ++this.changes;
    this.strictness = (async () => {
      await previous;
      await launching;
      if (isOver()) return;
      try {
        if (this.id !== null && this.isLive) await this.service.setStrict(this.id, strict);
      } catch (error) {
        if (isOver()) return;
        this.halt(true);
        this.problem = wordsOf(error);
      } finally {
        if (!isOver() && this.changes === number) this.isChangingStrict = false;
        this.onChange();
      }
    })();
  }

  async settled(): Promise<void> {
    await this.strictness;
    await this.cleanup;
    await this.turn;
  }
}
