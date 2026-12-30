import { liveSentences } from "../model/speechScript";
import type { ChatMessage } from "../types/hypergravity";
import { spokenWords, type Ear } from "./ear";

const MOST_LETTERS = 4096;
const MOST_WAITING = 12;
/** What was read longer ago is no echo any more. */
const REMEMBERED = 3000;

/** Says one sentence after the other. */
export interface Voice {
  /** `ended` gets false when it was stopped or could not speak. */
  say(sentence: string, ended: (isDone: boolean) => void): boolean;
  stop(): void;
}

/** The best one that speaks without a network. Others would send the words away. */
export function localVoice(voices: SpeechSynthesisVoice[], language: string): SpeechSynthesisVoice | undefined {
  const tag = (one: string) => one.replace("_", "-").toLowerCase();
  const wanted = tag(language);
  const isSame = (voice: SpeechSynthesisVoice) => tag(voice.lang).split("-")[0] === wanted.split("-")[0];
  const worth = (voice: SpeechSynthesisVoice) =>
    (voice.name.includes("Natural") ? 4 : 0) + (tag(voice.lang) === wanted ? 2 : 0) + (voice.default ? 1 : 0);
  return voices.filter((voice) => voice.localService && isSame(voice)).sort((a, b) => worth(b) - worth(a))[0];
}

/** The voices of this PC, through the page. */
export class PageVoice implements Voice {
  private saying: { utterance: SpeechSynthesisUtterance; ended: (isDone: boolean) => void } | null = null;

  say(sentence: string, ended: (isDone: boolean) => void): boolean {
    if (typeof speechSynthesis === "undefined") return false;
    const utterance = new SpeechSynthesisUtterance(sentence);
    // Kept, because the page forgets one that nobody holds and never says that it ended.
    this.saying = { utterance, ended };
    utterance.onend = () => this.finish(utterance, true);
    utterance.onerror = () => this.finish(utterance, false);
    void voicesHere().then((voices) => {
      if (this.saying?.utterance !== utterance) return;
      const language = navigator.language.startsWith("en") ? navigator.language : "en-US";
      const voice = localVoice(voices, language);
      if (!voice) return this.finish(utterance, false);
      utterance.voice = voice;
      utterance.lang = voice.lang;
      speechSynthesis.speak(utterance);
    });
    return true;
  }

  stop(): void {
    if (!this.saying) return;
    const { utterance } = this.saying;
    speechSynthesis.cancel();
    this.finish(utterance, false);
  }

  private finish(utterance: SpeechSynthesisUtterance, isDone: boolean): void {
    if (this.saying?.utterance !== utterance) return;
    const { ended } = this.saying;
    this.saying = null;
    ended(isDone);
  }
}

/** The page knows its voices only a moment after it was asked for them. */
async function voicesHere(): Promise<SpeechSynthesisVoice[]> {
  const known = speechSynthesis.getVoices();
  if (known.length) return known;
  await new Promise<void>((resolve) => {
    speechSynthesis.addEventListener("voiceschanged", () => resolve(), { once: true });
    setTimeout(resolve, 1000);
  });
  return speechSynthesis.getVoices();
}

/** Reads answers aloud while they arrive. Each revision has the whole message, and only new sentences are said. */
export class Reader {
  private readonly now: () => number;
  private readonly voice: Voice;
  private isWaiting = false;
  private isAsking = false;
  private previous: string | null = null;
  private message: string | null = null;
  private spoken = 0;
  private lastContent = "";
  private queue: string[] = [];
  private isPlaying = false;
  private recent = "";
  private endedAt = -Infinity;

  /** `now` in seconds. */
  constructor(now: () => number = () => performance.now() / 1000, voice: Voice = new PageVoice()) {
    this.now = now;
    this.voice = voice;
  }

  /** The person interrupts the reading, and the microphone does not take the reading for the person. */
  connect(ear: Ear): void {
    ear.talks = () => this.interrupt();
    ear.isEcho = (words) => this.repeats(words);
  }

  /** The next answer after the message `after` is read. */
  begin(after: string | null): void {
    this.cancel();
    this.previous = after;
    this.isWaiting = true;
  }

  cancel(): void {
    this.isAsking = false;
    this.isWaiting = false;
    this.message = null;
    this.lastContent = "";
    this.queue = [];
    this.voice.stop();
  }

  /** Speaking over a question leaves the answer that follows it. */
  interrupt(): void {
    if (!this.isPlaying) return;
    if (this.isAsking) this.voice.stop();
    else this.cancel();
  }

  forget(): void {
    this.cancel();
    this.recent = "";
    this.endedAt = -Infinity;
  }

  /** Whether these words are what was just read. */
  repeats(transcript: string): boolean {
    if (!this.isPlaying && this.now() - this.endedAt >= 2) return false;
    const words = spokenWords(transcript);
    return words !== "" && (` ${this.recent} `.includes(` ${words} `) || this.isMisheard(words));
  }

  update(answer: ChatMessage, session: string, isEnabled: boolean): void {
    this.take(answer, session, isEnabled, false);
  }

  ended(outcome: string, answer: ChatMessage, session: string, isEnabled: boolean): void {
    if (outcome === "completed") this.take(answer, session, isEnabled, true);
    else this.cancel();
  }

  question(words: string): void {
    this.queue = [];
    this.voice.stop();
    this.queue = liveSentences(words, true);
    this.isAsking = this.queue.length > 0;
    this.next();
  }

  private take(answer: ChatMessage, session: string, isEnabled: boolean, isFinal: boolean): void {
    const isNew = answer.session_id === session && answer.id !== this.previous && answer.role === "assistant";
    if (!this.isWaiting || !isNew || answer.tool_calls?.length) return;
    if (isFinal) this.isWaiting = false;
    if (!isEnabled) return;
    const content = answer.content.slice(0, MOST_LETTERS);
    if (this.message !== answer.id) {
      this.spoken = 0;
      this.message = answer.id;
    } else if (!isFinal && content === this.lastContent) {
      return;
    }
    this.lastContent = content;
    const sentences = liveSentences(answer.content, isFinal);
    if (sentences.length <= this.spoken) return;
    this.queue.push(...sentences.slice(this.spoken).slice(0, Math.max(0, MOST_WAITING - this.queue.length)));
    this.spoken = sentences.length;
    this.next();
  }

  private next(): void {
    if (this.isPlaying) return;
    const sentence = this.queue.shift();
    if (sentence === undefined) return;
    this.isPlaying = true;
    const isStarted = this.voice.say(sentence, (isDone) => {
      this.isPlaying = false;
      this.endedAt = this.now();
      if (!isDone) this.queue = [];
      if (this.queue.length) this.next();
      else this.isAsking = false;
    });
    if (!isStarted) {
      this.isPlaying = false;
      this.isAsking = false;
      this.queue = [];
      return;
    }
    const last = this.now() - this.endedAt < 2 ? `${this.recent} ` : "";
    this.recent = (last + spokenWords(sentence)).slice(-REMEMBERED);
  }

  /** The microphone can hear the reading a little wrong. Three words out of four in the same order are still the reading. */
  private isMisheard(words: string): boolean {
    const heard = words.split(" ");
    const said = this.recent.split(" ").slice(-30);
    if (heard.length < 4 || heard.length > said.length + 4) return false;
    const row = new Array<number>(heard.length + 1).fill(0);
    for (const word of said) {
      let before = 0;
      for (const [index, one] of heard.entries()) {
        const above = row[index + 1];
        row[index + 1] = word === one ? before + 1 : Math.max(above, row[index]);
        before = above;
      }
    }
    return row[heard.length] * 4 >= heard.length * 3;
  }
}
