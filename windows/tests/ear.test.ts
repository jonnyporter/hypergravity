import assert from "node:assert/strict";
import { test } from "node:test";
import { decide, isStop, spokenWords, type Pause } from "../src/state/ear";
import { TestMicrophone } from "./microphone";

test("only finished viewport corrections and pairs take the short pause", () => {
  for (const phrase of [
    "Scroll down 2 pages.", "Scroll half a page down", "Scroll down two pages, no, up a little.",
    "Scroll down, I mean up.", "Zoom in, actually out.", "Scroll to the top then down half a page",
    "Scroll down and then zoom in.",
  ]) {
    assert.equal(decide(phrase, { pause: 0.4, rms: 0, wordsPause: 0.26 }), "send", phrase);
    assert.equal(decide(phrase, { pause: 0.22, rms: 0, isFinal: true, wordsPause: 0.05 }), "send", phrase);
    assert.equal(decide(phrase, { pause: 0.4, rms: 0, wordsPause: 0.1 }), "listening", phrase);
  }
  for (const phrase of [
    "Up a little", "Actually, up.", "Scroll down, up", "Turn it up", "Scroll down, no, undo",
    "Scroll down and send", "Type scroll down then zoom in", "Zoom in then out?",
    "Open Mail and scroll up", "Scroll down 4 pages", "Scroll up, no, down,",
    "Scroll down then scroll up then zoom in", "Scroll up; zoom in", "Scroll up, then cancel",
  ]) {
    assert.equal(decide(phrase, { pause: 0.4, rms: 0, wordsPause: 0.26 }), "listening", phrase);
  }
  for (const phrase of ["Scroll down, no", "Scroll down. I mean", "Zoom out, I meant", "Scroll up then"]) {
    assert.equal(decide(phrase, { pause: 1, rms: 0, isFinal: true, wordsPause: 1 }), "listening", phrase);
  }
});

test("only complete viewport commands take the short pause", () => {
  for (const phrase of ["Scroll down", "Zoom in.", "Page up", "Scroll to the top"]) {
    assert.equal(decide(phrase, { pause: 0.4, rms: 0, wordsPause: 0.26 }), "send", phrase);
    assert.equal(decide(phrase, { pause: 0.22, rms: 0, isFinal: true, wordsPause: 0.05 }), "send", phrase);
    assert.equal(decide(phrase, { pause: 0.4, rms: 0.04, wordsPause: 0.26 }), "listening", phrase);
    assert.equal(decide(phrase, { pause: 0.4, rms: 0, wordsPause: 0.1 }), "listening", phrase);
  }
  for (const phrase of ["Scroll up,", "Scroll up and", "Open Mail", "Send that", "Undo", "Yes"]) {
    assert.equal(decide(phrase, { pause: 0.4, rms: 0, wordsPause: 0.26 }), "listening", phrase);
  }
});

test("the end of speech", () => {
  const table: [string, number, number, Pause][] = [
    ["", 20, 0, "ignore"], ["   ", 3, 0, "ignore"], ["...", 2, 0, "ignore"],
    ["♪", 9, 0.09, "ignore"], ["[noise]", 2, 0, "ignore"], ["(cough)", 2, 0, "ignore"],
    ["[Music playing]", 1, 0, "ignore"], ["uh", 2, 0, "ignore"], ["Um, hmm", 2, 0, "ignore"],
    ["Open Notes.", 0.69, 0, "listening"], ["Open Notes.", 0.7, 0.001, "send"],
    ["Open Notes", 0.7, 0, "send"], ["Where is it?", 0.71, 0.008, "send"],
    ["Open Notes", 3, 0.1, "listening"], ["Open Notes", 0.9, 0.018, "listening"],
    ["Scroll up", 0.8, 0, "send"], ["Go back", 0.7, 0, "send"],
    ["Down", 0.7, 0, "send"], ["Tomorrow", 0.7, 0, "send"],
    ["Open Notes and", 1.49, 0, "listening"], ["Open Notes and", 1.5, 0, "send"],
    ["Open Notes AND.", 1, 0, "listening"], ["And then", 1.2, 0, "listening"],
    ["And then", 1.51, 0, "send"], ["put it in the", 1.49, 0, "listening"],
    ["put it in the", 1.5, 0.1, "listening"], ["put it in the", 1.5, 0, "send"],
    ["put it into", 1.45, 0, "listening"], ["call my", 1, 0, "listening"],
    ["This one,", 1.49, 0, "listening"], ["This one, ", 1.5, 0, "send"],
    ["This one…", 1, 0, "listening"], ["I think...", 1.1, 0, "listening"],
    ["Include:", 1.2, 0, "listening"], ["Find a", 1, 0, "listening"],
    ["select 2", 0.7, 0, "send"], ["12", 0.7, 0, "send"], ["0", 0.7, 0, "send"],
    ["12.4", 0.7, 0, "send"], ["3:15", 0.8, 0, "send"], ["$1,500", 0.8, 0, "send"],
    ["Call Marina", 0.8, 0, "send"], ["Alex Chen", 0.8, 0, "send"],
    ["Anne-Marie", 0.8, 0, "send"], ["O’Connor", 0.8, 0, "send"],
    ["No, actually", 1, 0, "listening"], ["No, actually blue", 0.7, 0, "send"],
    ["green, um", 1, 0, "listening"], ["green, um, no, red.", 0.7, 0, "send"],
    ["No, wait, make it blue.", 0.7, 0, "send"], ["Wait for it", 1, 0, "send"],
    ["Stop recording", 1, 0, "send"], ["Cancel tomorrow's meeting", 1, 0, "send"],
    ["Stop", 0, 0.1, "listening"], ["Stop.", 0.16, 0, "stop"], [" WAIT ", 0.3, 0, "stop"],
    ["cancel", 0.2, 0, "stop"], ["Stopwatch", 1, 0, "send"],
    ["Look. Then", 0.9, 0, "listening"], ["Look. Then press it.", 0.71, 0, "send"],
    ["Open it. Scroll.", 0.6, 0, "listening"], ["Open it. Scroll.", 1, 0, "send"],
    ["Yes", 0.7, 0, "send"], ["No", 0.7, 0, "send"],
  ];
  for (const [text, pause, rms, expected] of table) assert.equal(decide(text, { pause, rms }), expected, text);
  assert.ok(isStop(spokenWords("Please, STOP!")));
  assert.ok(!isStop(spokenWords("Stop by the mailbox")));
});

test("a spoken repair sends one corrected request, even after a late final", () => {
  const mic = new TestMicrophone();
  const ear = mic.ear();
  const sent: string[] = [];
  ear.sent = (words) => sent.push(words);
  ear.start();
  mic.hear("Scroll down two pages");
  mic.pause(0.3);
  mic.hear("Scroll down two pages, no");
  mic.pause(0.8);
  assert.deepEqual(sent, []);
  mic.pause(0.1, 0.1);
  const corrected = "Scroll down two pages, no, up a little.";
  mic.hear(corrected);
  mic.pause(0.41);
  assert.deepEqual(sent, [corrected]);
  mic.hear(corrected, true);
  mic.pause(2);
  assert.deepEqual(sent, [corrected]);
  ear.stop();
});

test("two turns and a late final on one microphone", () => {
  const mic = new TestMicrophone();
  const ear = mic.ear();
  const sent: string[] = [];
  let stopped = 0;
  ear.sent = (words) => sent.push(words);
  ear.stopped = () => (stopped += 1);
  ear.start();
  mic.hear("Make it");
  assert.equal(ear.partial, "Make it");
  mic.pause(0.5);
  mic.hear("Make it green");
  mic.pause(0.65, 0.2);
  mic.pause(0.4);
  assert.deepEqual(sent, []);
  mic.hear("Make it green.");
  mic.pause(0.31);
  assert.deepEqual(sent, ["Make it green."]);
  assert.equal(mic.finishes, 1);
  mic.hear("Make it green.", true);
  mic.pause(2);
  mic.hear("Now", true);
  mic.hear("try red");
  mic.hear("try blue", true);
  mic.pause(0.71);
  assert.deepEqual(sent, ["Make it green.", "Now try blue"]);
  mic.hear("Stop.", true);
  assert.equal(stopped, 1);
  assert.ok(ear.isListening);
  ear.stop();
  mic.hear("Cancel", true);
  assert.equal(stopped, 1);
  assert.ok(!mic.isOpen);
  assert.equal(mic.starts, 1);
});

test("a room that is never quiet still sends and stops", () => {
  const mic = new TestMicrophone();
  const ear = mic.ear();
  const sent: string[] = [];
  let stopped = 0;
  let talks = 0;
  ear.sent = (words) => sent.push(words);
  ear.stopped = () => (stopped += 1);
  ear.talks = () => (talks += 1);
  const hum = (times: number) => {
    for (let time = 0; time < times; time += 1) mic.pause(0.1, 0.09);
  };
  ear.start();
  hum(40);
  assert.equal(talks, 0);
  for (const words of ["Open", "Open my", "Open my calendar"]) {
    mic.hear(words);
    hum(9);
    assert.deepEqual(sent, [], words);
  }
  assert.equal(talks, 3);
  hum(10);
  assert.deepEqual(sent, ["Open my calendar"]);
  mic.hear("Open my calendar", true);
  mic.hear("Write to");
  hum(24);
  assert.equal(sent.length, 1);
  hum(4);
  assert.deepEqual(sent, ["Open my calendar", "Write to"]);
  mic.hear("Write to", true);
  mic.hear("Stop");
  hum(6);
  assert.equal(stopped, 1);
  assert.equal(sent.length, 2);
  ear.stop();
});

test("a stuck microphone and other names open it anew", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "setInterval"] });
  const mic = new TestMicrophone();
  const ear = mic.ear();
  ear.start();
  const late = mic.options.onSegment;
  mic.hear("unfinished");
  ear.words = () => ["Checkout"];
  ear.refresh();
  assert.ok(!ear.isListening && ear.isOn);
  t.mock.timers.tick(150);
  assert.equal(mic.starts, 2);
  assert.ok(mic.options.words?.includes("Checkout"));
  late?.("stale", true);
  assert.equal(ear.partial, "");
  mic.time += 4;
  t.mock.timers.tick(1000);
  assert.ok(!ear.isListening);
  t.mock.timers.tick(150);
  assert.ok(ear.isListening);
  assert.equal(mic.starts, 3);
  ear.refresh();
  ear.stop();
  t.mock.timers.tick(1000);
  assert.equal(mic.starts, 3);
});

test("hours of input, and one that is too long", () => {
  const mic = new TestMicrophone();
  const ear = mic.ear();
  let sent = 0;
  ear.sent = (words) => assert.equal(words, `Turn ${sent++}`);
  ear.start();
  for (let turn = 0; turn < 4000; turn += 1) {
    mic.pause(2);
    mic.hear(`Turn ${turn}`, true);
    mic.pause(0.8);
    assert.equal(ear.partial, "");
  }
  mic.hear("a".repeat(17_000), true);
  assert.match(ear.error?.message ?? "", /too long/);
  mic.pause(2);
  assert.equal(sent, 4000);
  assert.equal(mic.starts, 1);
  ear.stop();
});

test("a denied microphone is not tried again, a missing one is", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "setInterval"] });
  const denied = new TestMicrophone();
  denied.trouble = "notAllowed";
  const deaf = denied.ear();
  deaf.start();
  assert.equal(deaf.error?.recovery, "openSettings");
  assert.ok(!deaf.isOn);

  const missing = new TestMicrophone();
  missing.trouble = "noMicrophone";
  const ear = missing.ear();
  ear.start();
  assert.equal(ear.error?.recovery, null);
  assert.ok(ear.isOn);
  t.mock.timers.tick(1000);
  t.mock.timers.tick(1000);
  assert.equal(missing.starts, 2);
  missing.trouble = null;
  t.mock.timers.tick(1000);
  assert.equal(missing.starts, 3);
  assert.ok(ear.isListening);
  assert.equal(ear.error, null);
  assert.equal(denied.starts, 1);
  ear.stop();
});

test("late words do not count the silence twice, and a final sends early", () => {
  const mic = new TestMicrophone();
  const ear = mic.ear();
  const sent: string[] = [];
  ear.sent = (words) => sent.push(words);
  ear.start();
  // The voice ends at 1.0 and the words arrive at 1.4.
  mic.pause(1, 0.1);
  mic.pause(0.4);
  mic.hear("Open Notes");
  mic.pause(0.2);
  assert.deepEqual(sent, []);
  mic.pause(0.06);
  assert.deepEqual(sent, ["Open Notes"]);
  mic.hear("Open Notes", true);

  mic.pause(0.5, 0.1);
  mic.pause(0.36);
  mic.hear("Open Mail and", true);
  assert.equal(sent.length, 1);
  mic.pause(1.15);
  assert.deepEqual(sent, ["Open Notes", "Open Mail and"]);

  mic.pause(0.5, 0.1);
  mic.pause(0.36);
  mic.hear("Close tab", true);
  assert.deepEqual(sent, ["Open Notes", "Open Mail and", "Close tab"]);
  ear.stop();
});

test("names go to the recognizer, hesitation goes, and revised words are not sent twice", () => {
  const mic = new TestMicrophone();
  const ear = mic.ear();
  ear.words = () => ["Hypergravity", "Claude Duet"];
  const sent: string[] = [];
  ear.sent = (words) => sent.push(words);
  ear.start();
  assert.deepEqual(mic.options.words?.slice(-2), ["Hypergravity", "Claude Duet"]);
  assert.ok(mic.options.words?.includes("cancel"));
  assert.equal(decide("Open", { pause: 0.9, rms: 0 }), "listening");
  assert.equal(decide("Open", { pause: 1.5, rms: 0 }), "send");

  mic.hear("Um, open open hyper gravity");
  mic.pause(0.8);
  assert.deepEqual(sent, ["Open hyper gravity"]);
  mic.hear("Um, open open Hypergravity check status");
  assert.equal(ear.partial, "check status");
  mic.pause(0.8);
  assert.deepEqual(sent, ["Open hyper gravity", "check status"]);
  ear.stop();
});
