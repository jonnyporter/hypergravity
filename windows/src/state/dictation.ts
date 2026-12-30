import { useEffect, useRef, useState } from "react";
import { listen as listenHere, speechProblem, speechSupport, type Listen, type Listening, type SpeechProblem } from "../api/speech";
import { clean, sayableNames, type Dictionary } from "../model/dictation";

/** A longer press dictates until it is released. A shorter one starts or stops. */
const HOLD = 250;
/** The last words come within this time after the microphone closed. */
const LAST_WORDS = 3000;
/** Names help, but nobody waits longer for them. */
const NAMES = 500;

/** Writes down what somebody says until they are done. The words are theirs to send. */
export class Dictation {
  /** What was heard so far. */
  partial = "";
  /** The microphone is about to open. Words are lost until it has. */
  isPreparing = false;
  isListening = false;
  error: SpeechProblem | null = null;

  /** Something above has changed. */
  onChange: () => void = () => {};
  /** All words at once, cleaned, after the end. */
  onWords: (words: string, raw: string) => void = () => {};
  /** The names of the project. */
  names: () => Promise<Dictionary> = async () => ({});

  private readonly input: Listen;
  private listening: Listening | null = null;
  private dictionary: Dictionary = {};
  private settled: string[] = [];
  private isFinishing = false;
  /** What an earlier microphone still tells does not count. */
  private ticket = 0;
  private press: { isHeld: boolean; stops: boolean } | null = null;
  private holdTimer: ReturnType<typeof setTimeout> | undefined;
  private endTimer: ReturnType<typeof setTimeout> | undefined;

  constructor(input: Listen = listenHere) {
    this.input = input;
  }

  toggle(): void {
    if (this.isPreparing || this.isListening) this.stop();
    else void this.start();
  }

  /** The button or key goes down. */
  hold(): void {
    if (this.press) return;
    const press = { isHeld: false, stops: this.isPreparing || this.isListening };
    this.press = press;
    if (press.stops) return;
    this.holdTimer = setTimeout(() => {
      press.isHeld = true;
      void this.start();
    }, HOLD);
  }

  /** The button or key goes up. */
  release(): void {
    const { press } = this;
    if (!press) return;
    clearTimeout(this.holdTimer);
    this.press = null;
    if (press.isHeld || press.stops) this.stop();
    else this.toggle();
  }

  /** The words end when the button or key goes up. */
  get isHeld(): boolean {
    return this.press?.isHeld ?? false;
  }

  /** Puts the problem away. */
  dismiss(): void {
    this.error = null;
    this.onChange();
  }

  /** Closes the microphone and gives the words. Nothing was said before it opened. */
  stop(): void {
    if (this.isPreparing) return this.cancel();
    if (!this.isListening) return;
    this.isListening = false;
    this.isFinishing = true;
    this.listening?.stop();
    this.endTimer = setTimeout(() => {
      const hasWords = this.partial !== "";
      this.end();
      if (!hasWords) this.fail({ message: "Couldn’t recognize speech. Your draft is unchanged.", recovery: null });
    }, LAST_WORDS);
    this.onChange();
  }

  /** Closes the microphone and forgets the words. */
  cancel(): void {
    clearTimeout(this.holdTimer);
    this.press = null;
    this.reset();
    this.onChange();
  }

  private async start(): Promise<void> {
    if (this.isFinishing) this.end();
    this.reset();
    const { ticket } = this;
    const isCurrent = () => ticket === this.ticket;
    this.isPreparing = true;
    this.error = null;
    this.onChange();

    const late = new Promise<Dictionary>((resolve) => setTimeout(resolve, NAMES, {}));
    const dictionary = await Promise.race([this.names().catch(() => ({})), late]);
    if (!isCurrent()) return;
    this.dictionary = dictionary;
    // The microphone would hear what is read aloud.
    if (typeof speechSynthesis !== "undefined") speechSynthesis.cancel();
    const language = typeof navigator === "undefined" ? "en-US" : navigator.language;
    this.listening = this.input({
      language,
      words: sayableNames(dictionary),
      onReady: () => {
        if (!isCurrent()) return;
        this.isPreparing = false;
        this.isListening = true;
        this.onChange();
      },
      onSegment: (words, isFinal) => {
        if (!isCurrent()) return;
        if (isFinal && words.trim()) this.settled.push(words.trim());
        this.partial = [...this.settled, isFinal ? "" : words.trim()].filter(Boolean).join(" ");
        this.onChange();
      },
      onEnd: () => isCurrent() && this.end(),
      onError: (reason) => {
        if (!isCurrent()) return;
        this.end();
        this.fail(speechProblem(reason, language));
      },
    });
  }

  private end(): void {
    const { cleaned, raw } = clean(this.partial, this.dictionary);
    this.reset();
    if (cleaned) this.onWords(cleaned, raw);
    this.onChange();
  }

  private fail(error: SpeechProblem): void {
    this.error = error;
    this.onChange();
  }

  private reset(): void {
    this.ticket += 1;
    clearTimeout(this.endTimer);
    this.listening?.stop();
    this.listening = null;
    this.isPreparing = false;
    this.isListening = false;
    this.isFinishing = false;
    this.settled = [];
    this.partial = "";
  }
}

let support: ReturnType<typeof speechSupport> | undefined;

interface DictationOptions {
  /** The words after the end, and what was heard before they were cleaned. `withWords` in `model/dictation.ts` puts them after a draft. */
  onWords: (words: string, raw: string) => void;
  names?: () => Promise<Dictionary>;
}

export function useDictation({ onWords, names }: DictationOptions) {
  const [dictation] = useState(() => new Dictation());
  const [isThere, setIsThere] = useState(false);
  const [, draw] = useState(0);
  const latest = useRef({ onWords, names });
  useEffect(() => {
    latest.current = { onWords, names };
  });

  useEffect(() => {
    let isGone = false;
    dictation.onChange = () => draw((count) => count + 1);
    dictation.onWords = (words, raw) => latest.current.onWords(words, raw);
    dictation.names = async () => (await latest.current.names?.()) ?? {};
    support ??= speechSupport();
    support.then(
      (found) => isGone || setIsThere(found.isThere),
      () => (support = undefined)
    );
    return () => {
      isGone = true;
      dictation.onChange = () => {};
      dictation.cancel();
    };
  }, [dictation]);

  const [actions] = useState(() => ({
    toggle: () => dictation.toggle(),
    hold: () => dictation.hold(),
    release: () => dictation.release(),
    stop: () => dictation.stop(),
    cancel: () => dictation.cancel(),
    dismiss: () => dictation.dismiss(),
  }));
  const { partial, isPreparing, isListening, isHeld, error } = dictation;
  return { isThere, isPreparing, isListening, isHeld, partial, error, ...actions };
}
