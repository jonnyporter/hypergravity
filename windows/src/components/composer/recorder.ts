import { recordClip, speechProblem, type RecordClip, type SpeechProblem, type SpeechTrouble } from "../../api/speech";
import type { VoiceClip } from "../../state/drafts";

/** The seconds and the bytes of the longest clip that a message takes. */
const LONGEST = 300;
const LARGEST = 4 << 20;
/** How long a clip may take to come after the microphone closed. */
const LAST = 10_000;

export const NOT_HEARD = "This model doesn’t support audio. Choose another model or dictate instead.";
const FAILED = "Couldn’t record audio. No clip was attached.";

export function clipLength(seconds: number): string {
  const whole = Math.floor(Math.min(LONGEST, Math.max(0, seconds)));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

function problemOf(reason: SpeechTrouble): SpeechProblem {
  return reason === "notAllowed" || reason === "noMicrophone" ? speechProblem(reason, "en-US") : { message: FAILED, recovery: null };
}

/** Records one clip after another. Each goes to the message only when somebody sends it. */
export class ClipRecorder {
  is: "idle" | "preparing" | "recording" | "finishing" = "idle";
  /** When the microphone opened. */
  since = 0;
  error: SpeechProblem | null = null;
  onChange: () => void = () => {};
  onClip: (clip: VoiceClip) => void = () => {};

  private readonly input: RecordClip;
  private recording: { stop(): void } | null = null;
  /** What an earlier microphone still brings does not count. */
  private ticket = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;

  constructor(input: RecordClip = recordClip) {
    this.input = input;
  }

  start(): void {
    if (this.is !== "idle") return;
    const ticket = ++this.ticket;
    const isCurrent = () => ticket === this.ticket;
    this.error = null;
    this.go("preparing");
    // The microphone would hear what is read aloud.
    if (typeof speechSynthesis !== "undefined") speechSynthesis.cancel();
    this.recording = this.input({
      onReady: () => {
        if (!isCurrent()) return;
        this.since = Date.now();
        this.go("recording");
      },
      onClip: ({ data, seconds, size }) => {
        if (!isCurrent()) return;
        this.end();
        if (!size || seconds <= 0) this.error = { message: FAILED, recovery: null };
        else if (size > LARGEST) this.error = { message: "This audio clip is over the 4 MB limit. Shorten it and try again.", recovery: null };
        else this.onClip({ id: crypto.randomUUID(), mime: "audio/mp4", data, duration_seconds: Math.min(LONGEST, seconds), size_bytes: size });
        this.onChange();
      },
      onError: (reason) => {
        if (!isCurrent()) return;
        this.end();
        this.error = problemOf(reason);
        this.onChange();
      },
    });
  }

  /** Closes the microphone and gives the clip. Nothing was said before it opened. */
  stop(): void {
    if (this.is === "preparing") return this.cancel();
    if (this.is !== "recording") return;
    this.recording?.stop();
    this.timer = setTimeout(() => {
      this.end();
      this.error = { message: FAILED, recovery: null };
      this.onChange();
    }, LAST);
    this.go("finishing");
  }

  /** Closes the microphone and forgets what was said. */
  cancel(): void {
    this.end();
    this.onChange();
  }

  dismiss(): void {
    this.error = null;
    this.onChange();
  }

  private end(): void {
    this.ticket += 1;
    clearTimeout(this.timer);
    this.recording?.stop();
    this.recording = null;
    this.is = "idle";
  }

  private go(is: ClipRecorder["is"]): void {
    this.is = is;
    this.onChange();
  }
}
