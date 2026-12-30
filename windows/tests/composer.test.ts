import assert from "node:assert/strict";
import { test, type TestContext } from "node:test";
import type { CaptureEvent } from "../src/api/native";
import type { RecordOptions } from "../src/api/speech";
import { Capture, appOf, windowLabel, type Boxed } from "../src/components/composer/captured";
import { readWorker, workerName } from "../src/components/composer/choices";
import { canPush, canSendToCloud, cloudNotice, type CloudStartState } from "../src/components/composer/cloudProject";
import { PromptHistory } from "../src/components/composer/draft";
import { ClipRecorder, clipLength } from "../src/components/composer/recorder";
import { accepts, inOrder, lookOf, requestOf, type WaitingMessage } from "../src/state/delivery";
import type { CapturedWindow, VoiceClip } from "../src/state/drafts";
import type { ModelInfo } from "../src/types/hypergravity";

const settle = async () => {
  for (let turn = 0; turn < 10; turn += 1) await Promise.resolve();
};
const windowOf = (id: string): CapturedWindow => ({ kind: "window", id, title: "", source: "window:Notepad", text: "" });
const captured: CaptureEvent = { kind: "captured", title: "Harbor notes", source: "window:Notepad", text: "Friday", picture: "AAAA" };

function setUpCapture(boxed: Partial<Boxed> = {}) {
  let hear: (event: CaptureEvent) => void = () => {};
  const box: Boxed = { text: "", pictures: [], windows: [], ...boxed };
  const found: Array<[CapturedWindow, string]> = [];
  const said = { arms: 0, disarms: 0 };
  let encode: (picture: string | null) => void = () => {};
  const capture = new Capture({
    arm: async (onEvent) => {
      said.arms += 1;
      hear = onEvent;
    },
    disarm: async () => void (said.disarms += 1),
    encode: () => new Promise((resolve) => (encode = resolve)),
  });
  capture.look = () => box;
  capture.onCaptured = (window, picture) => void found.push([window, picture]);
  return { capture, box, found, said, hear: (event: CaptureEvent) => hear(event), encode: (picture: string | null) => encode(picture) };
}

test("a window that somebody clicks goes into the message", async () => {
  const { capture, found, hear, encode } = setUpCapture({ text: "Look" });
  await capture.start();
  assert.equal(capture.is, "waiting");
  hear({ kind: "capturing" });
  assert.equal(capture.is, "reading");
  hear(captured);
  encode("data:image/jpeg;base64,AA");
  await settle();
  assert.equal(capture.is, "idle");
  assert.equal(capture.problem, null);
  assert.equal(found.length, 1);
  assert.equal(found[0][0].title, "Harbor notes");
  assert.equal(found[0][1], "data:image/jpeg;base64,AA");
});

test("nothing comes into a message that was sent meanwhile, nor after somebody cancelled", async () => {
  const one = setUpCapture({ text: "Look" });
  await one.capture.start();
  one.hear(captured);
  one.box.text = "";
  one.encode("data:,");
  await settle();
  assert.deepEqual([one.found.length, one.capture.is, one.capture.problem], [0, "idle", null]);

  const other = setUpCapture();
  await other.capture.start();
  other.hear(captured);
  other.capture.cancel();
  other.encode("data:,");
  await settle();
  assert.deepEqual([other.found.length, other.said.disarms, other.capture.is], [0, 1, "idle"]);
});

test("a full message doesn’t wait for a window, and a refused one says why", async () => {
  const full = setUpCapture({ windows: ["1", "2", "3", "4"].map(windowOf) });
  await full.capture.start();
  assert.equal(full.capture.problem, "A message can include at most 4 window captures.");
  const pictures = setUpCapture({ pictures: Array.from({ length: 20 }, String) });
  await pictures.capture.start();
  assert.equal(pictures.capture.problem, "A message can include at most 20 images.");
  assert.equal(full.said.arms + pictures.said.arms, 0);

  const refused = setUpCapture();
  await refused.capture.start();
  refused.hear({ kind: "refused", reason: "secureField" });
  assert.equal(refused.capture.problem, "This window has a password field, so it can’t be captured.");
  await refused.capture.start();
  assert.equal(refused.capture.problem, null);
});

/** A recorder with made-up sound. */
function setUpRecorder(t: TestContext) {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  let options: RecordOptions = {};
  const said = { starts: 0, stops: 0 };
  const recorder = new ClipRecorder((given) => {
    options = given;
    said.starts += 1;
    return { stop: () => void (said.stops += 1) };
  });
  const clips: VoiceClip[] = [];
  recorder.onClip = (clip) => void clips.push(clip);
  return { recorder, clips, said, heard: () => options };
}

test("a recording becomes a clip once it is stopped", (t) => {
  const { recorder, clips, said, heard } = setUpRecorder(t);
  recorder.start();
  assert.equal(recorder.is, "preparing");
  heard().onReady?.();
  assert.equal(recorder.is, "recording");
  recorder.stop();
  recorder.stop();
  assert.deepEqual([recorder.is, said.stops, clips.length], ["finishing", 1, 0]);
  heard().onClip?.({ data: "AAAA", seconds: 2.5, size: 3 });
  assert.equal(recorder.is, "idle");
  assert.deepEqual({ ...clips[0], id: "" }, { id: "", mime: "audio/mp4", data: "AAAA", duration_seconds: 2.5, size_bytes: 3 });
  assert.match(clips[0].id, /^[A-Za-z0-9_-]{1,128}$/);
});

test("a cancelled recording is forgotten, and a clip that never comes is a problem", (t) => {
  const { recorder, clips, heard } = setUpRecorder(t);
  recorder.start();
  heard().onReady?.();
  recorder.cancel();
  heard().onClip?.({ data: "AAAA", seconds: 1, size: 3 });
  assert.deepEqual([clips.length, recorder.is, recorder.error], [0, "idle", null]);
  recorder.start();
  heard().onReady?.();
  recorder.stop();
  t.mock.timers.tick(10_000);
  assert.equal(recorder.error?.message, "Couldn’t record audio. No clip was attached.");
  recorder.start();
  assert.equal(recorder.error, null);
  heard().onError?.("notAllowed");
  assert.equal(recorder.error!.recovery, "openSettings");
});

test("the length of a clip is told in minutes and seconds", () => {
  assert.deepEqual([0, 9.9, 83, 300, 400].map(clipLength), ["0:00", "0:09", "1:23", "5:00", "5:00"]);
});

test("Claude’s cloud says what is still missing, and takes a message only when nothing is", () => {
  const ready = { repository: "harbor/harbor", branch: "main", available: true, pushed: true, commits: 0, files: 0 };
  const chosen: CloudStartState = { project: ready, isChosen: true, isBusy: false, isChecking: false, isOffline: false, isAsking: false, problem: null, opened: null };
  assert.equal(cloudNotice(chosen), "");
  assert.equal(canSendToCloud(chosen, "Fix it"), true);
  assert.equal(canSendToCloud(chosen, " "), false);
  assert.equal(canPush(chosen), false);

  const away = { ...chosen, project: { ...ready, pushed: false, commits: 1, files: 0 } };
  assert.equal(cloudNotice(away), "Push this branch to GitHub first. 1 commit stays on this computer");
  assert.deepEqual([canSendToCloud(away, "Fix it"), canPush(away)], [false, true]);
  assert.equal(cloudNotice({ ...chosen, project: { ...ready, commits: 2, files: 1 } }), "2 commits and 1 file stay on this computer");
  assert.equal(cloudNotice({ ...chosen, project: { ...ready, pushed: null } }), "Couldn’t check this branch. Check GitHub access on this computer.");
  assert.equal(cloudNotice({ ...chosen, project: { ...ready, available: false } }), "Check the project and your Claude sign-in.");
  assert.equal(cloudNotice({ ...away, isChosen: false }), "");
  assert.equal(canSendToCloud({ ...chosen, isOffline: true }, "Fix it"), false);
});

const FILE = "~~~File-3F2504E0-4F89-41D3-9A0C-0305E82C3301\n4096 Lease.pdf\n~~~End-3F2504E0-4F89-41D3-9A0C-0305E82C3301";
const waitingFor = (sessionId: string, text: string, more: Partial<WaitingMessage> = {}): WaitingMessage => ({
  id: `row-${sessionId}`, sessionId, title: "", address: { server_id: "here", stamp: "s1" }, lastId: null, afterId: null, writtenAt: 1, text, images: [], worker: null, state: "waiting", ...more,
});

test("a message that waited names its documents and says its words without them", () => {
  const row = waitingFor("one", `Read this\n\n${FILE}`, { images: ["data:a"] });
  assert.deepEqual(requestOf(row, [{ id: "ab12", title: "Lease.pdf" }]), {
    ...lookOf(row),
    file_message: { content: "Read this", images: ["data:a"], worker: null, files: [{ id: "ab12", title: "Lease.pdf" }] },
  });
  assert.deepEqual(Object.keys(lookOf(row)).filter((key) => key.includes("message") || key === "content"), []);
  assert.equal(requestOf(waitingFor("one", "Only words"), []).content, "Only words");
});

test("a document alone is a message, and a key in the words stops it", () => {
  assert.equal(accepts(FILE, []), true);
  assert.equal(accepts(" ", []), false);
  assert.equal(accepts(`sk-ant-api03-${"a1B2c3D4e5".repeat(9)}\n\n${FILE}`, []), false);
});

test("messages with documents go after those that are only words", () => {
  assert.deepEqual(inOrder([waitingFor("long", "First"), waitingFor("short", "Second"), waitingFor("long", FILE, { id: "row-2" })]), ["short", "long"]);
});

test("what was in the box comes back after an earlier prompt was sent again", () => {
  const history = new PromptHistory();
  assert.equal(history.move(true, true, "Half a thought", ["First", "Second"]), "Second");
  assert.equal(history.afterSend("Second", "Second"), "Half a thought");
  assert.equal(history.afterSend("Third", "Third"), "");
});

test("what was typed while a message was on its way stays, and what was sent doesn’t", () => {
  const history = new PromptHistory();
  assert.equal(history.afterSend("Run it again", "Run"), "it again");
  assert.equal(history.afterSend("Running", "Run"), "Running");
  assert.equal(history.afterSend("Something else", "Run"), "Something else");
  assert.equal(history.afterSend(`Read this and that\n\n${FILE}`, `Read this\n\n${FILE}`), "and that");
  assert.equal(history.afterSend(`Other words\n\n${FILE}`, `Read this\n\n${FILE}`), "Other words");
});

test("a model that is still downloading has its name, and so has a session from an iPhone", () => {
  const models = [{ id: "qwen-old", display_name: "Qwen3" }, { id: "qwen-new", display_name: "Qwen4", download_id: "d1" }] as ModelInfo[];
  const nameOf = (worker: string) => workerName(readWorker(worker, [])!, models, []);
  assert.equal(nameOf("download:d1"), "Qwen4");
  assert.equal(nameOf("qwen-old"), "Qwen3");
  assert.equal(workerName({ agent: "phone", model: "" }, models, []), "iPhone");
});

test("a captured window is called the same way in the box and in the message", () => {
  assert.equal(windowLabel(appOf("window:Notepad"), "The cutoff is at five."), "Window: Notepad, text 22 B");
  assert.equal(windowLabel("Harbor notes", "é".repeat(770)), "Window: Harbor notes, text 1.5 KB");
});
