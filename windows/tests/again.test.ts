import assert from "node:assert/strict";
import test from "node:test";
import { again } from "../src/model/again.ts";

const wait = (time: number) => new Promise((resolve) => setTimeout(resolve, time));

test("a slow answer is never overtaken by the next question", async () => {
  let open = 0;
  let most = 0;
  let answers = 0;
  const stop = again(5, async () => {
    most = Math.max(most, ++open);
    await wait(40);
    open--;
    answers++;
  }, () => true);
  await wait(300);
  stop();
  assert.equal(most, 1);
  assert.ok(answers >= 2, `${answers}`);
});

test("it goes on after a failure, rests while the window is hidden, and ends", async () => {
  let isSeen = true;
  let rounds = 0;
  const stop = again(5, async () => {
    rounds++;
    throw new Error("No answer");
  }, () => isSeen);
  await wait(120);
  assert.ok(rounds >= 2, `${rounds}`);
  isSeen = false;
  await wait(40);
  const hidden = rounds;
  await wait(60);
  assert.equal(rounds, hidden);
  isSeen = true;
  stop();
  await wait(60);
  assert.equal(rounds, hidden);
});
