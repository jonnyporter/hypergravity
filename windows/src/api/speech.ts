import { isTauriRuntime } from "./connection";

/**
 * Speech recognition on this PC. The shell opens the microphone and the recognizer, and neither
 * sound nor words go anywhere else. The commands live in `src-tauri/src/speech`.
 */

export interface SpeechSupport {
  isThere: boolean;
  /** Such as `en-US`. */
  languages: string[];
  /** Why it is not there. */
  note: string | null;
}

export type SpeechTrouble = "notAllowed" | "noMicrophone" | "missingLanguage" | "unavailable";

export interface ListenOptions {
  /** Such as `en` or `en-GB`. */
  language: string;
  /** Up to 100 names that are likely to be said, the way they are said. */
  words?: string[];
  /** The microphone is open. */
  onReady?: () => void;
  /** Each guess takes the place of the one before, until the final one ends the segment. */
  onSegment?: (words: string, isFinal: boolean) => void;
  /** The loudness from 0 to 1, about 20 times a second. A voice is above 0.018. */
  onLevel?: (rms: number) => void;
  /** It was stopped, or somebody else in the app began to listen. */
  onEnd?: () => void;
  onError?: (reason: SpeechTrouble) => void;
}

export interface Listening {
  /** The words so far were taken. Their final form may still come before a new segment. */
  finishSegment(): void;
  /** Closes the microphone. The last words still come, then `onEnd`. */
  stop(): void;
}

export type Listen = (options: ListenOptions) => Listening;

type SpeechEvent =
  | { kind: "ready" }
  | { kind: "segment"; words: string; final: boolean }
  | { kind: "level"; rms: number }
  | { kind: "ended" }
  | { kind: "error"; reason: SpeechTrouble };

/** What was said, as an `.m4a` in base64, and its size without that. */
export interface RecordedClip {
  data: string;
  seconds: number;
  size: number;
}

export interface RecordOptions {
  /** The microphone is open. */
  onReady?: () => void;
  /** It ends the recording, also after five minutes or when somebody else in the app began to listen. */
  onClip?: (clip: RecordedClip) => void;
  onError?: (reason: SpeechTrouble) => void;
}

/** `stop` closes the microphone, and the clip follows. */
export type RecordClip = (options: RecordOptions) => { stop(): void };

type ClipEvent = { kind: "ready" } | ({ kind: "clip" } & RecordedClip) | { kind: "error"; reason: SpeechTrouble };

export async function speechSupport(): Promise<SpeechSupport> {
  if (!isTauriRuntime()) return { isThere: false, languages: [], note: "Only the Hypergravity app can listen." };
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<SpeechSupport>("speech_support");
}

/** Only one listens at a time in the whole app. A new one ends the one before. */
export const listen: Listen = (options) => {
  let isOver = false;
  const fail = (reason: SpeechTrouble) => {
    if (isOver) return;
    isOver = true;
    options.onError?.(reason);
  };
  const hear = (event: SpeechEvent) => {
    if (isOver) return;
    if (event.kind === "ready") options.onReady?.();
    else if (event.kind === "segment") options.onSegment?.(event.words, event.final);
    else if (event.kind === "level") options.onLevel?.(event.rms);
    else if (event.kind === "error") fail(event.reason);
    else {
      isOver = true;
      options.onEnd?.();
    }
  };

  const start = async (): Promise<number> => {
    if (!isTauriRuntime()) throw new Error("Not in the app.");
    const { Channel, invoke } = await import("@tauri-apps/api/core");
    const onEvent = new Channel<SpeechEvent>();
    onEvent.onmessage = hear;
    return invoke<number>("speech_start", { language: options.language, words: options.words ?? [], onEvent });
  };
  const tell = async (command: string) => {
    const id = await started;
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke(command, { id });
  };
  const started = start();
  started.catch(() => fail("unavailable"));

  return {
    finishSegment: () => void tell("speech_finish_segment").catch(() => {}),
    stop: () => void tell("speech_stop").catch(() => {}),
  };
};

/** The microphone is the one of `listen`, so only one of them has it. */
export const recordClip: RecordClip = ({ onReady, onClip, onError }) => {
  const start = async (): Promise<number> => {
    if (!isTauriRuntime()) throw new Error("Not in the app.");
    const { Channel, invoke } = await import("@tauri-apps/api/core");
    const onEvent = new Channel<ClipEvent>();
    onEvent.onmessage = (event) => {
      if (event.kind === "ready") onReady?.();
      else if (event.kind === "error") onError?.(event.reason);
      else onClip?.({ data: event.data, seconds: event.seconds, size: event.size });
    };
    return invoke<number>("clip_start", { onEvent });
  };
  const started = start();
  started.catch(() => onError?.("unavailable"));
  const stop = async () => {
    const id = await started;
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("speech_stop", { id });
  };
  return { stop: () => void stop().catch(() => {}) };
};

export interface SpeechProblem {
  message: string;
  /** What helps: the page of Windows Settings for the microphone, or nothing in the app. */
  recovery: "openSettings" | null;
}

export function speechProblem(reason: SpeechTrouble, language: string): SpeechProblem {
  switch (reason) {
    case "notAllowed":
      return { message: "Microphone access is off in Windows Settings. Turn it on to speak.", recovery: "openSettings" };
    case "noMicrophone":
      return { message: "No microphone is connected. Connect one to speak.", recovery: null };
    case "missingLanguage": {
      const name = new Intl.DisplayNames(["en"], { type: "language" }).of(language) ?? language;
      return { message: `Speech recognition for ${name} isn’t installed.`, recovery: null };
    }
    case "unavailable":
      return { message: "Speech recognition isn’t available on this computer.", recovery: null };
  }
}
