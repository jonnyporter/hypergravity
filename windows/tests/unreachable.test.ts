import assert from "node:assert/strict";
import { test } from "node:test";
import { parseIpcError, UNREACHABLE } from "../src/api/client.ts";
import { problemOf } from "../src/components/search/imports.ts";

test("a helper that gives no answer is told in words for a person", () => {
  const error = parseIpcError(JSON.stringify({ __hg_api_error__: true, unreachable: true, detail: UNREACHABLE }));
  assert.equal(error.message, "Couldn’t reach your computer.");
  assert.equal(error.isUnreachable, true);
  assert.equal(problemOf(error, "Couldn’t import it."), "Couldn’t reach Hypergravity on this computer. Your original files are unchanged.");
});

test("the words of the helper stay as they are", () => {
  const error = parseIpcError(JSON.stringify({ __hg_api_error__: true, status: 409, detail: "The copy has changed." }));
  assert.equal(error.message, "The copy has changed.");
  assert.equal(error.status, 409);
  assert.equal(error.isUnreachable, false);
  assert.equal(parseIpcError(new Error("")).message, UNREACHABLE);
  assert.equal(parseIpcError(JSON.stringify({ __hg_api_error__: true, status: 500 })).message, "Your computer couldn’t do that (500).");
});
