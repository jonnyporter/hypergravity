import { api } from "../api/client";

/** Tells the helper what is coming, so that a model or an agent is ready when it arrives: `GetsReady.swift`. */
export interface Coming {
  session_id?: string;
  /** Programs of agents that start early belong to this id until the message comes. */
  ready_id?: string;
  live?: boolean;
  [key: string]: unknown;
}

const AGAIN = 90_000;
const PAUSE = 300;

/** At the first letters, and again when somebody else is to answer or the writing goes on after a long pause. */
export class Preparation {
  private told: { key: string; at: number; what: Coming } | null = null;
  private sent: Coming | null = null;
  private timer = 0;
  private line: Promise<unknown> = Promise.resolve();

  tell(what: Coming | null, text: string, isSpeaking = false): void {
    if (this.told?.what.ready_id && this.told.what.ready_id !== what?.ready_id) this.close();
    const isLaunching = Boolean(what?.live && what.ready_id);
    if (!isSpeaking && !isLaunching && !text) return this.sending();
    if (!what || (!isSpeaking && !isLaunching && !text.trim())) return;
    const key = JSON.stringify(what);
    if (this.told?.key === key && Date.now() - this.told.at < AGAIN) return;
    this.told = { key, at: Date.now(), what };
    window.clearTimeout(this.timer);
    const send = () => {
      this.sent = what;
      this.send(what);
    };
    if (what.live) send();
    // Somebody may still be on the way through the list of models.
    else this.timer = window.setTimeout(send, PAUSE);
  }

  /** The message itself is on its way, so nothing more has to get ready. */
  sending(): void {
    window.clearTimeout(this.timer);
    if (!this.sent) this.told = null;
  }

  close(): void {
    window.clearTimeout(this.timer);
    if (this.sent?.ready_id) this.send({ ...this.sent, cancel: true });
    this.told = null;
    this.sent = null;
  }

  private send(what: Coming): void {
    this.line = this.line.then(() => api.readyModel(what).catch(() => {}));
  }
}
