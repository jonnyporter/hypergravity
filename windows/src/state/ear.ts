import { listen as listenHere, speechProblem, type Listen, type Listening, type SpeechProblem, type SpeechTrouble } from "../api/speech";
import { clean } from "../model/dictation";

/** What Slingshot understands without asking a model. */
export const SPOKEN = { yes: "yes", no: "no" };

const STOP = new Set([
  "stop", "wait", "cancel", "actually stop", "no stop", "stop now", "stop please", "please stop", "never mind",
  "nevermind", "cancel that",
]);
/** Somebody who ends with one of these is not done yet. */
const UNFINISHED = new Set(
  (
    "and then or but if because with without in into on of for from to at by the a an my that um uh actually open " +
    "launch show switch bring put click press search find hey"
  ).split(" ")
);
const NOISE = new Set(["um", "uh", "umm", "uhh", "hmm", "hm", "erm", "cough", "coughing", "noise", "silence", "breathing"]);

/** The loudness of a voice. */
const VOICE = 0.018;
/** Longer than anybody says without a pause. */
const MOST_LETTERS = 16_384;

/** Only letters and numbers, in small letters. */
export function spokenWords(text: string): string {
  return text.toLowerCase().split(/[^\p{L}\p{N}]+/u).filter(Boolean).join(" ");
}

/** `phrase` as `spokenWords` gives it. */
export function isStop(phrase: string): boolean {
  return STOP.has(phrase);
}

/**
 * A finished request to move the page takes a shorter pause. The marks count here, so that a question, a hanging comma
 * or a third clause never does.
 */
const VIEWPORT = (() => {
  const amount = "(?:a little(?: bit)?|a bit|half a page|(?:a|one|1) page|(?:two|three|2|3) pages)";
  const direction = "(?:up|down)";
  const distance = `(?:${direction}(?: ${amount})?|${amount} ${direction})`;
  const edge = "to (?:the )?(?:top|bottom)";
  const scroll = `(?:scroll ${distance}|page ${direction}|(?:scroll|go) ${edge}|back to the top)`;
  const zoom = "zoom (?:in|out)";
  const move = `(?:${scroll}|${zoom})`;
  const repair = "(?:(?:no,? )?(?:actually|i mean|i meant)|no),? ";
  const join = `(?:,? (?:and(?: then)?|then) |[,.]? ${repair})`;
  const afterScroll = `${scroll}${join}(?:${move}|${direction}(?: ${amount})?|${edge})`;
  const afterZoom = `${zoom}${join}(?:${move}|in|out)`;
  const single = `(?:${repair})?${move}|next tab|previous tab|find on this page`;
  return new RegExp(`^(?:${single}|${afterScroll}|${afterZoom})[.!]?$`, "i");
})();

const AWAITS_CORRECTION = /^(?:scroll|page|zoom|go to|back to) .*(?<= )(?:no|i mean|i meant)$/;

export type Pause = "ignore" | "listening" | "send" | "stop";

export interface Quiet {
  /** Seconds since the last audible syllable. */
  pause: number;
  rms: number;
  /** Seconds since the words last changed. */
  still?: number;
  isFinal?: boolean;
  /** As `still`, once both are measured. */
  wordsPause?: number;
}

/**
 * The pause counts from the later of the last change of words and the last audible syllable. In a room that is never
 * quiet the words alone decide: once they stand still for a while, the person is done.
 */
export function decide(text: string, { pause, rms, still = 0, isFinal = false, wordsPause }: Quiet): Pause {
  const raw = text.trim();
  const phrase = spokenWords(raw);
  if (!phrase || phrase.split(" ").every((word) => NOISE.has(word)) || /^\[.*\]$/s.test(raw)) return "ignore";
  // A partial “stop” in “stop by the mailbox” is not cut off.
  if (isStop(phrase)) return isFinal || still >= 0.5 || (pause >= 0.16 && rms < VOICE) ? "stop" : "listening";

  const voiceQuiet = rms < VOICE ? pause : 0;
  const quiet = Math.max(voiceQuiet, still - 1.1);
  const isShort = wordsPause !== undefined && raw.length <= 80 && VIEWPORT.test(raw);
  if (wordsPause === undefined) {
    if (quiet < 0.7) return "listening";
  } else {
    const isSettled = voiceQuiet >= (isShort ? 0.4 : 0.65) && wordsPause >= 0.25;
    const isFinished = isFinal && voiceQuiet >= (isShort ? 0.22 : 0.35);
    if (!isSettled && !isFinished && still - 1.1 < 0.7) return "listening";
  }
  if (quiet >= 1.5) return "send";
  if (AWAITS_CORRECTION.test(phrase)) return "listening";
  // “Zoom in” is complete even though “in” usually goes on.
  const isHanging = !isShort && UNFINISHED.has(phrase.slice(phrase.lastIndexOf(" ") + 1));
  return isHanging || /[,，、:：;…-]$|\.\.\.$/.test(raw) ? "listening" : "send";
}

const tokens = (text: string) => text.split(/\s+/).filter(Boolean);

/**
 * The words since the last request. A final segment can revise words that were already taken long after the pause, so
 * their part of it is left out, even when the recognizer splits or merges them.
 */
class LivePhrase {
  private fixed = "";
  private provisional = "";
  private taken = 0;
  private takenWords: string[] = [];
  isTooLong = false;

  get text(): string {
    return [this.fixed, this.provisional].filter(Boolean).join(" ");
  }

  update(segment: string, isFinal: boolean): void {
    const raw = segment.trim();
    if (raw.length + this.fixed.length > MOST_LETTERS) this.isTooLong = true;
    else this.provisional = this.taken === 0 ? raw : tokens(raw).slice(this.countTaken(tokens(raw))).join(" ");
    if (isFinal) this.newSegment();
  }

  take(): void {
    const words = tokens(this.provisional);
    this.taken += words.length;
    this.takenWords.push(...words.map(spokenWords).filter(Boolean));
    this.fixed = "";
    this.provisional = "";
  }

  private newSegment(): void {
    this.fixed = this.text;
    this.provisional = "";
    this.taken = 0;
    this.takenWords = [];
  }

  private countTaken(words: string[]): number {
    const usual = Math.min(this.taken, words.length);
    if (!this.takenWords.length) return usual;
    const heard = words.map(spokenWords);
    if (this.takenWords.every((word, index) => heard[index] === word)) return this.takenWords.length;
    // “hyper gravity” and “Hypergravity” are the same.
    const target = this.takenWords.join("");
    let built = "";
    for (const [index, word] of heard.entries()) {
      built += word;
      if (built === target) return index + 1;
      if (built.length > target.length + 4) break;
    }
    return usual;
  }
}

/** Listens for one request after the other on one open microphone, and tells when each is complete. */
export class Ear {
  partial = "";
  /** The microphone is open. */
  isListening = false;
  /** It wants to listen, also while it starts or waits for a microphone. */
  isOn = false;
  error: SpeechProblem | null = null;

  /** Something above has changed. */
  onChange: () => void = () => {};
  /** The first word of a request. */
  began: () => void = () => {};
  sent: (words: string) => void = () => {};
  stopped: () => void = () => {};
  /** New words of the person, not of the voice that reads aloud. */
  talks: () => void = () => {};
  isEcho: (words: string) => boolean = () => false;
  /** Names that are likely to be said. */
  words: () => string[] = () => [];

  private readonly input: Listen;
  private readonly now: () => number;
  private listening: Listening | null = null;
  private phrase = new LivePhrase();
  private lastVoice = 0;
  private lastWords = 0;
  private lastLevel = 0;
  private rms = 0;
  private hasVoice = false;
  private isFinal = false;
  /** Callbacks of an earlier microphone are late and do not count. */
  private ticket = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private watch: ReturnType<typeof setInterval> | undefined;

  /** `now` in seconds. */
  constructor(input: Listen = listenHere, now: () => number = () => performance.now() / 1000) {
    this.input = input;
    this.now = now;
  }

  start(): void {
    if (this.isOn) return;
    this.isOn = true;
    this.error = null;
    this.listen(0, 0);
    this.onChange();
  }

  stop(): void {
    this.isOn = false;
    this.reset();
    this.error = null;
    this.onChange();
  }

  /** After a problem that the person has solved. */
  async recover(): Promise<void> {
    this.start();
  }

  /** Listens anew, for example when there are other names to know. */
  refresh(): void {
    if (this.isOn) this.restart();
  }

  /** When the person last spoke, before the pause that sent the words, in seconds since 1970. */
  get speechEnd(): number {
    const last = this.hasVoice ? this.lastVoice : this.lastWords;
    return Date.now() / 1000 - Math.max(0, this.now() - last);
  }

  /** A microphone that is open always tells its loudness. One that says nothing is stuck. */
  checkInput(): void {
    if (this.isListening && this.now() - this.lastLevel > 3) this.restart();
  }

  private reset(): void {
    this.ticket += 1;
    clearTimeout(this.timer);
    clearInterval(this.watch);
    this.listening?.stop();
    this.listening = null;
    this.isListening = false;
    this.phrase = new LivePhrase();
    this.partial = "";
    this.hasVoice = false;
    this.isFinal = false;
    this.rms = 0;
  }

  private restart(): void {
    this.reset();
    this.listen(150, 0);
    this.onChange();
  }

  private listen(delay: number, retry: number): void {
    const ticket = ++this.ticket;
    const isCurrent = () => ticket === this.ticket;
    const open = () => {
      if (!isCurrent()) return;
      this.listening = this.input({
        language: "en-US",
        words: [...STOP, ...this.words()].slice(0, 100),
        onReady: () => isCurrent() && this.ready(),
        onSegment: (words, isFinal) => isCurrent() && this.heard(words, isFinal),
        onLevel: (rms) => isCurrent() && this.level(rms),
        onEnd: () => isCurrent() && this.stop(),
        onError: (reason) => isCurrent() && this.failed(reason, this.isListening ? 0 : retry),
      });
    };
    clearTimeout(this.timer);
    if (delay) this.timer = setTimeout(open, delay);
    else open();
  }

  private ready(): void {
    this.lastLevel = this.now();
    this.isListening = true;
    this.error = null;
    this.watch = setInterval(() => this.checkInput(), 1000);
    this.onChange();
  }

  private failed(reason: SpeechTrouble, retry: number): void {
    const isLasting = reason === "notAllowed" || reason === "missingLanguage";
    this.reset();
    if (isLasting) this.isOn = false;
    else this.listen(1000 * Math.min(8, 2 ** retry), retry + 1);
    this.error = speechProblem(reason, "en");
    this.onChange();
  }

  private heard(segment: string, isFinal: boolean): void {
    this.phrase.update(segment, isFinal);
    const words = this.phrase.text;
    const now = this.now();
    if (this.phrase.isTooLong) {
      this.error = { message: "That was too long to take in. Say it in smaller parts.", recovery: null };
      this.partial = "";
      this.lastVoice = now;
      this.lastWords = now;
      return this.onChange();
    }
    const decision = decide(words, { pause: 0, rms: 0, isFinal });
    if (decision === "ignore" || (decision !== "stop" && this.isEcho(words))) {
      this.partial = "";
      this.isFinal = false;
      if (isFinal) this.phrase.take();
      return this.onChange();
    }
    const isFirst = !this.partial;
    if (isFirst && now - this.lastVoice > 1.5) this.hasVoice = false;
    if (spokenWords(words) !== spokenWords(this.partial)) {
      this.lastWords = now;
      this.talks();
    }
    this.partial = words;
    this.isFinal = isFinal;
    if (decision === "stop") return this.finish("stop");
    if (isFirst) this.began();
    if (isFinal && this.hasVoice && this.rms < VOICE && this.isDone(now - this.lastVoice, this.rms) === "send") {
      return this.finish("send");
    }
    this.onChange();
  }

  private isDone(pause: number, rms: number): Pause {
    const still = this.now() - this.lastWords;
    return decide(this.partial, { pause, rms, still, isFinal: this.isFinal, wordsPause: still });
  }

  private level(rms: number): void {
    const now = this.now();
    this.lastLevel = now;
    this.rms = rms;
    // A sound alone never silences the reading: it can be the reading itself, a fan or the keyboard.
    if (rms >= VOICE) {
      this.lastVoice = now;
      this.hasVoice = true;
    }
    const still = now - this.lastWords;
    const voicePause = this.hasVoice ? now - this.lastVoice : still;
    if (this.phrase.isTooLong && Math.max(Math.min(voicePause, still), still - 1.1) >= 1.5) return this.restart();
    if (!this.partial) return;
    const decision = this.isDone(voicePause, rms);
    if (decision === "send" || decision === "stop") this.finish(decision);
  }

  private finish(decision: "send" | "stop"): void {
    const raw = this.partial;
    this.phrase.take();
    this.partial = "";
    this.isFinal = false;
    this.listening?.finishSegment();
    if (decision === "stop") this.stopped();
    else this.sent(clean(raw).cleaned || raw);
    this.hasVoice = false;
    this.onChange();
  }
}
