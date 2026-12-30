import { armCapture, disarmCapture, type CaptureEvent } from "../../api/native";
import type { CapturedWindow } from "../../state/drafts";
import { MOST_PICTURES, encodePicture } from "./pictures";

/** How many windows of other apps one message takes. */
export const MOST_WINDOWS = 4;

const REFUSED: Record<Extract<CaptureEvent, { kind: "refused" }>["reason"], string> = {
  blockedApp: "This app can’t be captured for your privacy.",
  secureField: "This window has a password field, so it can’t be captured.",
  unverified: "Couldn’t check this window for password fields, so it wasn’t captured.",
  failed: "Couldn’t capture that window.",
};

/** What stands in a message box when a window comes. */
export interface Boxed {
  text: string;
  pictures: string[];
  windows: CapturedWindow[];
}

/** How a captured window is called, in the box by its app and in the message by its title. */
export function windowLabel(name: string, text: string): string {
  const size = new TextEncoder().encode(text).length;
  return `Window: ${name}, text ${size < 1000 ? `${size} B` : `${(size / 1000).toLocaleString("en-US", { maximumFractionDigits: 1 })} KB`}`;
}

/** The app that a window belongs to. */
export const appOf = (source: string): string => source.replace(/^window:/, "").trim();

/** Why no other window fits into the message. */
export function noRoom({ pictures, windows }: Pick<Boxed, "pictures" | "windows">): string | null {
  if (windows.length >= MOST_WINDOWS) return `A message can include at most ${MOST_WINDOWS} window captures.`;
  return pictures.length >= MOST_PICTURES ? `A message can include at most ${MOST_PICTURES} images.` : null;
}

/** A message that was sent or cleared while its window was read doesn’t get it any more. */
export const isStillThere = (before: Boxed, now: Boxed): boolean =>
  !((before.text && !now.text) || (before.pictures.length && !now.pictures.length) || (before.windows.length && !now.windows.length));

interface Native {
  arm: typeof armCapture;
  disarm: typeof disarmCapture;
  encode: (png: string) => Promise<string | null>;
}

const NATIVE: Native = {
  arm: armCapture,
  disarm: disarmCapture,
  // The rules of the app's pages let nothing be fetched, not even a picture that is there already.
  encode: async (png) => encodePicture(new Blob([Uint8Array.from(atob(png), (letter) => letter.charCodeAt(0))], { type: "image/png" })),
};

/** Waits until somebody clicks a window, and puts it into the message that stood in the box then. */
export class Capture {
  is: "idle" | "waiting" | "reading" = "idle";
  problem: string | null = null;
  onChange: () => void = () => {};
  /** What is in the box right now. */
  look: () => Boxed = () => ({ text: "", pictures: [], windows: [] });
  onCaptured: (window: CapturedWindow, picture: string) => void = () => {};

  private readonly native: Native;
  /** What an earlier click still brings does not count. */
  private ticket = 0;

  constructor(native: Native = NATIVE) {
    this.native = native;
  }

  async start(): Promise<void> {
    const full = noRoom(this.look());
    if (full) return this.show("idle", full);
    const ticket = ++this.ticket;
    this.show("waiting");
    try {
      await this.native.arm((event) => void (ticket === this.ticket && this.hear(event, ticket)));
    } catch {
      if (ticket === this.ticket) this.show("idle", REFUSED.failed);
    }
  }

  cancel(): void {
    if (this.is === "idle") return;
    this.ticket += 1;
    this.show("idle");
    void this.native.disarm().catch(() => {});
  }

  private async hear(event: CaptureEvent, ticket: number): Promise<void> {
    if (event.kind === "capturing") return this.show("reading");
    if (event.kind === "cancelled") return this.show("idle");
    if (event.kind === "refused") return this.show("idle", REFUSED[event.reason]);
    const before = { ...this.look() };
    const picture = await this.native.encode(event.picture).catch(() => null);
    if (ticket !== this.ticket) return;
    const now = this.look();
    if (!isStillThere(before, now)) return this.show("idle");
    const full = picture ? noRoom(now) : "Couldn’t read this image.";
    this.show("idle", full);
    if (picture && !full) this.onCaptured({ kind: "window", id: crypto.randomUUID(), title: event.title, source: event.source, text: event.text }, picture);
  }

  private show(is: Capture["is"], problem: string | null = null): void {
    this.is = is;
    this.problem = problem;
    this.onChange();
  }
}
