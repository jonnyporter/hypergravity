import assert from "node:assert/strict";
import { test } from "node:test";
import { quotedPaths } from "../src/model/quotedPaths.ts";

const PATHS = ["C:\\it's a ‘plan’.pdf", "C:\\x.txt"];

test("dropped files are quoted for the shell that runs", () => {
  assert.equal(quotedPaths(PATHS, "powershell", true), "'C:\\it''s a ‘‘plan’’.pdf' 'C:\\x.txt'");
  assert.equal(quotedPaths(PATHS, "bash", true), "'C:\\it'\\''s a ‘plan’.pdf' 'C:\\x.txt'");
  assert.equal(quotedPaths(PATHS, "cmd", true), "\"C:\\it's a ‘plan’.pdf\" \"C:\\x.txt\"");
  assert.equal(quotedPaths(["/home/it's"], "Dev server", false), "'/home/it'\\''s'");
});
