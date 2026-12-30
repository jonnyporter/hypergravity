import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";
import { linuxWords } from "../linuxWords.ts";

test("sentences for Windows read well on Linux", () => {
  assert.equal(linuxWords("Show in File Explorer"), "Show in file manager");
  assert.equal(linuxWords("Move to Recycle Bin?"), "Move to Trash?");
  assert.equal(linuxWords("Microphone access is off in Windows Settings. Turn it on to speak."), "Microphone access is off in the system settings. Turn it on to speak.");
  assert.equal(linuxWords("API keys stay in Windows Credential Manager."), "API keys stay in the system keyring.");
});

test("no sentence names a part of Windows that Linux doesn't have", () => {
  const src = new URL("../src/", import.meta.url);
  for (const name of readdirSync(src, { recursive: true, encoding: "utf8" })) {
    if (!/\.tsx?$/.test(name)) continue;
    const code = readFileSync(new URL(name.replaceAll("\\", "/"), src), "utf8").replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, "");
    const text = linuxWords(code);
    assert.doesNotMatch(text, /File Explorer|Recycle Bin|Credential Manager|Windows Settings/, name);
  }
});
