import assert from "node:assert/strict";
import test from "node:test";
import { placeOf, readLink } from "../src/model/links.ts";

const KEY = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA";

test("a link leads to a session, a message or a line", () => {
  assert.deepEqual(readLink("hypergravity://session"), { to: "sessions" });
  assert.deepEqual(readLink(" HyperGravity://Session/ab-1 "), { to: "session", id: "ab-1" });
  assert.deepEqual(readLink("hypergravity://session/ab-1?message=m2"), { to: "session", id: "ab-1", message: "m2" });
  assert.deepEqual(readLink("hypergravity://session/ab-1?file=src%2Fa%20b.ts&line=12"), { to: "session", id: "ab-1", file: "src/a b.ts", line: 12 });
  assert.deepEqual(readLink("hypergravity://decisions"), { to: "decisions" });
  assert.deepEqual(readLink("hypergravity://pair?host=a&code=b"), { to: "pair" });
});

test("a project is named by its whole path", () => {
  assert.deepEqual(readLink("hypergravity://project?path=C%3A%5CDeveloper%5Cplums"), { to: "project", path: "C:\\Developer\\plums" });
  assert.deepEqual(readLink("hypergravity://project?path=%2Fhome%2Fjo%2Fplums"), { to: "project", path: "/home/jo/plums" });
  for (const path of ["plums", "C%3A%5Ca%5C..%5Cb", "C%3Aplums", "%5C%5Cserver%5Cshare", "C%3A%5Ca%5C.git", "C%3A%5Ca%3Astream"]) {
    assert.equal(readLink(`hypergravity://project?path=${path}`), null, path);
  }
});

test("what is not exactly as expected leads nowhere", () => {
  for (const link of [
    "", "https://session/a", "hypergravity:session", "hypergravity://user@session/a", "hypergravity://session:80/a", "hypergravity://other",
    "hypergravity://session/a/b", "hypergravity://session/..", "hypergravity://session/%2e%2e", "hypergravity://session/a%2Fb", "hypergravity://session/a%zz",
    "hypergravity://session/a?", "hypergravity://session/a?line=3", "hypergravity://session/a?message=m&file=b", "hypergravity://session/a?other=1",
    "hypergravity://session/a?file=..%2Fb", "hypergravity://session/a?file=%2Fb", "hypergravity://session/a?file=C%3A%5Cb", "hypergravity://session/a?file=a%252Fb",
    "hypergravity://session/a?file=b&line=0", "hypergravity://session/a?file=b&line=-1", "hypergravity://session/a?file=b&file=c", "hypergravity://session/a#x",
    "hypergravity://session/a%E2%80%AEb", "hypergravity://decisions?a=1", "hypergravity://pair",
  ]) {
    assert.equal(readLink(link), null, link);
  }
});

test("a prepared message brings no rights along", () => {
  assert.deepEqual(readLink("hypergravity://new?project=plums&prompt=Fix%20it%0D%0Anow%00%E2%80%AE&from=a%0Ab&mode=auto&agent=claude"), {
    to: "new", project: "plums", prompt: "Fix it\nnow", from: "ab",
  });
  assert.deepEqual(readLink("hypergravity://new"), { to: "new", project: null, prompt: "", from: null });
  const long = readLink(`hypergravity://new?prompt=${"a".repeat(9000)}`);
  assert.ok(long?.to === "new" && long.prompt.length === 8000);
});

test("a guest link needs all of its keys", () => {
  const room = "a".repeat(20);
  assert.deepEqual(readLink(`hypergravity://guest#${room}.${KEY}.${KEY}.g1.${KEY}`), {
    to: "guest", url: `https://oovra-relay.pages.dev/guest#${room}.${KEY}.${KEY}.g1.${KEY}`,
  });
  assert.equal(readLink(`hypergravity://guest#${room}.${KEY}.${KEY}.g1`), null);
  assert.equal(readLink(`hypergravity://guest#${room}.${KEY.slice(1)}B.${KEY}.g1.${KEY}`), null);
});

test("a name means a place only when there is one", () => {
  const paths = ["C:\\Developer\\plums", "C:\\Developer\\plums", "C:\\Work\\pears", "C:\\Old\\pears"];
  assert.equal(placeOf("plums", paths), "C:\\Developer\\plums");
  assert.equal(placeOf("C:/Work/pears", paths), "C:\\Work\\pears");
  assert.equal(placeOf("pears", paths), null);
  assert.equal(placeOf("apples", paths), null);
});
