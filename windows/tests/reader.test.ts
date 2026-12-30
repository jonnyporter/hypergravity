import assert from "node:assert/strict";
import { test } from "node:test";
import { liveSentences } from "../src/model/speechScript";
import { localVoice, Reader, type Voice } from "../src/state/reader";
import type { ChatMessage } from "../src/types/hypergravity";
import { TestMicrophone } from "./microphone";

class TestVoice implements Voice {
  said: string[] = [];
  private ended: ((isDone: boolean) => void) | null = null;

  get isSpeaking(): boolean {
    return this.ended !== null;
  }

  say(sentence: string, ended: (isDone: boolean) => void): boolean {
    this.said.push(sentence);
    this.ended = ended;
    return true;
  }

  finish(isDone = true): void {
    const { ended } = this;
    this.ended = null;
    ended?.(isDone);
  }

  stop(): void {
    this.finish(false);
  }
}

const answer = (content: string): ChatMessage => ({ id: "a", session_id: "s", role: "assistant", content }) as ChatMessage;

test("reads only once, after a success, if chosen", () => {
  const voice = new TestVoice();
  const reader = new Reader(() => 0, voice);
  for (const [isEnabled, outcome] of [[false, "completed"], [true, "stopped"], [true, "error"]] as const) {
    reader.begin(null);
    reader.ended(outcome, answer("Done."), "s", isEnabled);
  }
  reader.begin("a");
  reader.ended("completed", answer("Done."), "s", true);
  assert.deepEqual(voice.said, []);
  reader.begin(null);
  for (let time = 0; time < 2; time += 1) {
    reader.ended("completed", answer("Done."), "s", true);
    voice.stop();
  }
  assert.deepEqual(voice.said, ["Done."]);
});

test("sentences are read once, before the answer ends", () => {
  const voice = new TestVoice();
  const reader = new Reader(() => 0, voice);
  reader.begin("old");
  const update = (text: string) => reader.update(answer(text), "s", true);
  update("Looking for the report");
  assert.deepEqual(voice.said, []);
  update("Looking for the report.");
  assert.deepEqual(voice.said, ["Looking for the report."]);
  update("Looking for the report. It is");
  update("Looking for the report. It is here. All done");
  assert.equal(voice.said.length, 1);
  voice.finish();
  assert.equal(voice.said.at(-1), "It is here.");
  reader.ended("completed", answer("Looking for the report. It is here. All done"), "s", true);
  voice.finish();
  assert.deepEqual(voice.said, ["Looking for the report.", "It is here.", "All done."]);
  voice.finish();
  assert.ok(!voice.isSpeaking);
});

test("steps, code, paths and tables are not read", () => {
  const markdown = `
I found the notes.
1. Open Finder.
- Click Notes.
* Close it.
\`\`\`swift
print("Not read.")
\`\`\`
| File | Result |
| ---- | ------ |
| One | Done. |
/var/example/demo.txt
They are ready.
`;
  assert.deepEqual(liveSentences(markdown, true), ["I found the notes.", "They are ready."]);
  for (const fragment of [
    "`let secret = 42.", "```\nDo not read.", "   3) Choose this.", "In src/file.swift.", "print(value).",
    "See https://test.example/item.", "See [the page](page.html).", "| One | Done.", "1.",
  ]) {
    assert.deepEqual(liveSentences(fragment, false), [], fragment);
  }
  assert.deepEqual(liveSentences("Ready. More to", false), ["Ready."]);
  assert.deepEqual(liveSentences("Run `npm test` in the folder. It works.", false), ["Run in the folder.", "It works."]);
  assert.deepEqual(liveSentences("I changed **two** files, notes.md and 3f2a9c1d.", true), ["I changed two files, notes and."]);
});

test("an answer that grows letter by letter never takes back a sentence", () => {
  const whole = `I looked at the folder and found that the report was saved
twice. It costs 3.5 dollars, e.g. for “paper”. Here is \`x.y\` too:

1. Open it.
2. Close it.

| One | Done. |

Everything else
is ready! Should I go on?`;
  let before: string[] = [];
  for (let length = 1; length <= whole.length; length += 1) {
    const now = liveSentences(whole.slice(0, length), false);
    assert.deepEqual(now.slice(0, before.length), before, whole.slice(0, length));
    before = now;
  }
  assert.deepEqual(before.slice(-2), ["Everything else is ready.", "Should I go on?"]);
});

test("a voice silences the reader, and its echo is dropped even after it stopped", () => {
  const voice = new TestVoice();
  const mic = new TestMicrophone();
  const ear = mic.ear();
  const reader = new Reader(() => mic.time, voice);
  reader.connect(ear);
  ear.start();
  const tasks: string[] = [];
  ear.sent = (words) => tasks.push(words);
  reader.begin(null);
  const message = answer("I found it. Here it is.");
  reader.update(message, "s", true);
  assert.ok(voice.isSpeaking);
  mic.hear("I found");
  assert.equal(ear.partial, "");
  mic.pause(0.01, 0.08);
  assert.ok(voice.isSpeaking, "The reading itself can be that sound.");
  mic.hear("I found it", true);
  mic.pause(0.9);
  assert.deepEqual(tasks, []);
  mic.hear("No");
  assert.ok(!voice.isSpeaking);
  mic.hear("", true);
  assert.deepEqual(tasks, []);
  mic.hear("Find another one", true);
  mic.pause(0.8);
  assert.deepEqual(tasks, ["Find another one"]);
  reader.ended("completed", message, "s", true);
  assert.deepEqual(voice.said, ["I found it."]);
  mic.pause(2);
  mic.hear("I found it", true);
  mic.pause(0.8);
  assert.equal(tasks.at(-1), "I found it");
  ear.stop();
});

test("a reading heard a little wrong is not a task", () => {
  const voice = new TestVoice();
  const reader = new Reader(() => 0, voice);
  reader.begin(null);
  reader.update(answer("I added all three receipts to the travel sheet."), "s", true);
  assert.ok(reader.repeats("I had it all three receipts to the travel"));
  assert.ok(reader.repeats("added all tree receipts to the"));
  for (const words of ["Now add the hotel", "Delete all three", "Open the travel sheet and make it green", "Send it to me"]) {
    assert.ok(!reader.repeats(words), words);
  }
});

test("speaking over a question still lets the result be read", () => {
  const voice = new TestVoice();
  const reader = new Reader(() => 0, voice);
  reader.begin(null);
  reader.question("Use Notes? This time only.");
  reader.interrupt();
  assert.ok(!voice.isSpeaking);
  reader.ended("completed", answer("Opened Notes."), "s", true);
  assert.deepEqual(voice.said, ["Use Notes?", "Opened Notes."]);
});

test("a question takes the place of what waits", () => {
  const voice = new TestVoice();
  const reader = new Reader(() => 0, voice);
  reader.begin(null);
  reader.update(answer("Looking now. One moment."), "s", true);
  reader.question("Use Notes?");
  voice.finish();
  assert.deepEqual(voice.said, ["Looking now.", "Use Notes?"]);
});

test("only a voice of this computer reads", () => {
  const voices = [
    { name: "Online (Natural)", lang: "en-US", localService: false, default: true },
    { name: "Hedda", lang: "de-DE", localService: true, default: false },
    { name: "Hazel", lang: "en-GB", localService: true, default: false },
    { name: "Zira", lang: "en-US", localService: true, default: false },
  ] as SpeechSynthesisVoice[];
  assert.equal(localVoice(voices, "en-US")?.name, "Zira");
  assert.equal(localVoice(voices, "en-GB")?.name, "Hazel");
  assert.equal(localVoice(voices, "fr-FR"), undefined);
});
