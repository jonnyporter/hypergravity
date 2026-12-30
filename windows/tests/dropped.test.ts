import assert from "node:assert/strict";
import test from "node:test";
import { nameInText, wayOf } from "../src/model/dropped.ts";

const file = (name: string, more: { size?: number; isFolder?: boolean; inside?: string | null } = {}) => ({ name, path: `C:\\Users\\Jo\\${name}`, size: 100, isFolder: false, inside: null, ...more });

test("a file becomes what it is good for", () => {
  assert.equal(wayOf(file("a.png")), "picture");
  assert.equal(wayOf(file("a.PNG", { inside: "img\\a.PNG" })), "picture");
  assert.equal(wayOf(file("a.pdf")), "document");
  assert.equal(wayOf(file("a.ts", { inside: "src\\a.ts" })), "name");
  assert.equal(wayOf(file("a.svg")), "document");
});

test("what is large stays where it is", () => {
  assert.equal(wayOf(file("a.png", { size: 13 << 20 })), "document");
  assert.equal(wayOf(file("a.png", { size: 13 << 20, inside: "a.png" })), "in-place");
  assert.equal(wayOf(file("clip.mov", { size: 1 << 30, inside: "clip.mov" })), "in-place");
  assert.equal(wayOf(file("src", { isFolder: true, inside: "src" })), "in-place");
});

test("a name with spaces stands in quotes", () => {
  assert.equal(nameInText(file("a.ts", { inside: "src\\a.ts" })), "src\\a.ts");
  assert.equal(nameInText(file("my notes.txt")), '"C:\\Users\\Jo\\my notes.txt"');
});
