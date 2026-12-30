import assert from "node:assert/strict";
import { test } from "node:test";
import { clean, sayableNames, withWords, type Dictionary } from "../src/model/dictation";

const checkout: Dictionary = {
  branch: "hyg/checkout-fix",
  files: ["Checkout.tsx", "useCart.ts", "router.ts", "main.py"],
  terms: ["useEffect", "Checkout", "applyDiscount", "order_id", "Parser"],
};

const cases: [string, Dictionary | undefined, [string, string][]][] = [
  ["hesitation and stutter go", checkout, [["Um, uh, fix the the bug in, um, checkout.", "Fix the bug in `Checkout.tsx`."]]],
  ["words with a meaning and grammar stay", checkout, [
    ["It looks like a timeout, like, if it retries.", "It looks like a timeout, like, if it retries."],
    ["If it had had a value, I think that that would work.", "If it had had a value, I think that that would work."],
    ["Wait. Wait a second.", "Wait. Wait a second."],
  ]],
  ["hyphens of a stutter go, those of a word stay", undefined, [
    ["I-I want to f-fix and re-read th-the router", "I want to fix and re-read the router"],
    ["s-s-save and de-dup", "save and de-dup"],
    ["re-re-run the check", "re-run the check"],
    ["It was a win-win.", "It was a win-win."],
    ["The results are so-so.", "The results are so-so."],
    ["Use a log-log scale.", "Use a log-log scale."],
    ["Say bye-bye.", "Say bye-bye."],
  ]],
  ["marks of a hesitation go with it", undefined, [
    ["Um. Fix it.", "Fix it."],
    ["Um... fix it.", "Fix it."],
    ["Hello. Um. Fix it.", "Hello. Fix it."],
    ["Uh? Fix it.", "Fix it."],
    ["Um, uh, erm.", ""],
    ["", ""],
  ]],
  ["words repeated across clauses stay", checkout, [
    ["If you use Swift, Swift handles that.", "If you use Swift, Swift handles that."],
    ["We should check main, main changed yesterday.", "We should check main, main changed yesterday."],
    ["Fix Checkout, Checkout broke.", "Fix `Checkout.tsx`, `Checkout.tsx` broke."],
    ["I, I think the, the bug broke.", "I think the bug broke."],
  ]],
  ["parts of addresses and paths stay", checkout, [
    ["Update Checkout.test.tsx", "Update Checkout.test.tsx"],
    ["Go to https://example.com/checkout", "Go to https://example.com/checkout"],
    ["Check branch other/checkout-fix", "Check branch other/checkout-fix"],
  ]],
  ["files that begin with a dot", { files: [".gitignore", ".env.local"] }, [
    ["Update .gitignore", "Update `.gitignore`"],
    ["Check .env.local", "Check `.env.local`"],
    ["Check the env variable", "Check the env variable"],
  ]],
  ["names are written as the project writes them", checkout, [
    ["use effect in checkout", "`useEffect` in `Checkout.tsx`"],
    [
      "call apply discount from use cart with order id on branch checkout fix",
      "call `applyDiscount` from `useCart.ts` with `order_id` on branch `hyg/checkout-fix`",
    ],
    ["merge into main and check err in parser", "merge into main and check err in parser"],
    ["open main dot py", "open `main.py`"],
  ]],
  ["code stays, and a second pass changes nothing", checkout, [
    ["Um, keep `um um` and use effect in checkout", "Keep `um um` and `useEffect` in `Checkout.tsx`"],
    ["Keep `um um` and `useEffect` in `Checkout.tsx`", "Keep `um um` and `useEffect` in `Checkout.tsx`"],
  ]],
];

for (const [name, dictionary, pairs] of cases) {
  test(name, () => {
    for (const [raw, cleaned] of pairs) assert.deepEqual(clean(raw, dictionary), { raw, cleaned });
  });
}

test("dictated words join the draft", () => {
  assert.equal(withWords("", "fix it"), "Fix it");
  assert.equal(withWords("Please", "fix it"), "Please fix it");
  assert.equal(withWords("Done. ", "fix it"), "Done. Fix it");
  assert.equal(withWords("First line\n", "fix it"), "First line\nFix it");
  assert.equal(withWords("", "`main.py` is broken"), "`main.py` is broken");
  assert.equal(withWords("Draft", ""), "Draft");
});

test("the recognizer gets names the way they are said", () => {
  assert.deepEqual(sayableNames(checkout), ["checkout", "use cart", "router", "use effect", "apply discount", "order id", "parser"]);
});
