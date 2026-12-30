import { api } from "../../api/client";
import { isTauriRuntime } from "../../api/connection";

const PATIENCE = 8000;
const NO_VOICE = "No system voice is available to read this aloud.";
const FAILED = "Couldn’t recognize speech. Your draft is unchanged.";

interface SpeechEvent {
  kind: "ready" | "segment" | "level" | "ended" | "error";
  words?: string;
  final?: boolean;
  reason?: "notAllowed" | "noMicrophone" | "missingLanguage" | "unavailable";
}

/** Says something in the voice of the helper, or in the one of this PC while there is none. `ended` hears whether it was said to its end. */
export function say(text: string, ended: (finished: boolean, problem?: string) => void): () => void {
  let isOver = false;
  let audio: HTMLAudioElement | null = null;
  const end = (finished: boolean, problem?: string) => {
    if (isOver) return;
    isOver = true;
    ended(finished, problem);
  };
  const sayHere = () => {
    if (isOver) return;
    if (!("speechSynthesis" in window)) return end(false, NO_VOICE);
    const words = new SpeechSynthesisUtterance(text);
    words.onend = () => end(true);
    words.onerror = () => end(false, NO_VOICE);
    window.speechSynthesis.cancel();
    window.speechSynthesis.speak(words);
  };
  const late = window.setTimeout(() => {
    if (audio === null) sayHere();
  }, PATIENCE);
  void api
    .speakText(text)
    .then(async (sound) => {
      if (isOver || window.speechSynthesis?.speaking) return;
      window.clearTimeout(late);
      audio = new Audio(`data:${sound.mime_type || "audio/wav"};base64,${sound.data_base64}`);
      audio.onended = () => end(true);
      await audio.play();
    })
    .catch(() => {
      window.clearTimeout(late);
      if (!window.speechSynthesis?.speaking) sayHere();
    });
  return () => {
    isOver = true;
    window.clearTimeout(late);
    audio?.pause();
    window.speechSynthesis?.cancel();
  };
}

export interface Listener {
  /** Closes the microphone. What was said until now still comes. */
  finish: () => void;
  /** Closes the microphone, and nothing comes. */
  cancel: () => void;
}

function troubleOf(reason: SpeechEvent["reason"], language: string): string {
  if (reason === "notAllowed") return "Microphone access is off in Windows Settings. Turn it on to speak.";
  if (reason === "missingLanguage") return `Speech recognition for ${new Intl.DisplayNames(["en"], { type: "language" }).of(language) ?? language} isn’t installed.`;
  return reason === "unavailable" ? "Speech recognition isn’t available on this device." : FAILED;
}

/** Hears one answer with the recognizer of this PC. `names` are words it should expect. */
export function listen(names: string[], heard: (words: string) => void, failed: (problem: string) => void): Listener {
  const language = navigator.language || "en-US";
  let id: number | null = null;
  let isOver = false;
  let isFinishing = false;
  let last = "";
  const stop = async () => {
    const { invoke } = await import("@tauri-apps/api/core");
    if (id !== null) await invoke("speech_stop", { id });
  };
  const take = (words: string) => {
    if (isOver) return;
    isOver = true;
    void stop().catch(() => undefined);
    heard(words);
  };
  const fail = (problem: string) => {
    if (isOver) return;
    isOver = true;
    failed(problem);
  };
  void (async () => {
    if (!isTauriRuntime()) return fail(FAILED);
    const { Channel, invoke } = await import("@tauri-apps/api/core");
    if (isOver) return;
    const events = new Channel<SpeechEvent>();
    events.onmessage = (event) => {
      if (event.kind === "error") fail(troubleOf(event.reason, language));
      else if (event.kind === "ended") {
        if (last) take(last);
        else fail(FAILED);
      } else if (event.kind === "segment") {
        last = event.words?.trim() ?? "";
        if (event.final && last) take(last);
      }
    };
    id = await invoke<number>("speech_start", { language, words: names, onEvent: events });
    if (isOver || isFinishing) await stop();
  })().catch(() => fail(FAILED));
  return {
    finish: () => {
      isFinishing = true;
      void stop().catch(() => undefined);
    },
    cancel: () => {
      isOver = true;
      void stop().catch(() => undefined);
    },
  };
}
