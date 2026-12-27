import Foundation
import Testing
@testable import Shared

struct DictationCleanerTests {
    private let checkoutDict = DictationDictionary(
        branch: "hyg/checkout-fix",
        files: ["Checkout.tsx", "useCart.ts", "router.ts", "main.py"],
        terms: ["useEffect", "Checkout", "applyDiscount", "order_id", "Parser"]
    )

    @Test func stripsFillersAndStuttersAndKeepsRawForUndo() {
        let raw = "Um, uh, fix the the bug in, um, checkout."
        let result = DictationCleaner.clean(raw, dictionary: checkoutDict)
        #expect(result.cleaned == "Fix the bug in `Checkout.tsx`.")
        #expect(result.raw == raw)
        #expect(result.undone == raw)
        #expect(result.didChange)
        #expect(result.removedFillers == 3)
    }

    @Test func preservesMeaningfulLikeAndLegitimateRepeats() {
        let likeSentence = "It looks like a timeout, like, if it retries."
        let cleanedLike = DictationCleaner.clean(likeSentence, dictionary: checkoutDict)
        #expect(cleanedLike.cleaned == likeSentence)
        #expect(!cleanedLike.didChange)

        let hadHad = "If it had had a value, I think that that would work."
        #expect(DictationCleaner.clean(hadHad).cleaned == hadHad)

        let acrossSentence = "Wait. Wait a second."
        #expect(DictationCleaner.clean(acrossSentence).cleaned == acrossSentence)
    }

    @Test func collapsesHyphenatedStuttersWithoutBreakingRealPrefixes() {
        let result = DictationCleaner.clean("I-I want to f-fix and re-read th-the router")
        #expect(result.cleaned == "I want to fix and re-read the router")

        #expect(DictationCleaner.clean("s-s-save and de-dup").cleaned == "save and de-dup")
        #expect(DictationCleaner.clean("re-re-run the check").cleaned == "re-run the check")
        #expect(DictationCleaner.clean("It was a win-win.").cleaned == "It was a win-win.")
        #expect(DictationCleaner.clean("The results are so-so.").cleaned == "The results are so-so.")
        #expect(DictationCleaner.clean("Use a log-log scale.").cleaned == "Use a log-log scale.")
        #expect(DictationCleaner.clean("Say bye-bye.").cleaned == "Say bye-bye.")
    }

    @Test func dropsOrphanedPunctuationAfterLeadingFillersAndRecapitalizes() {
        #expect(DictationCleaner.clean("Um. Fix it.").cleaned == "Fix it.")
        #expect(DictationCleaner.clean("Um... fix it.").cleaned == "Fix it.")
        #expect(DictationCleaner.clean("Hello. Um. Fix it.").cleaned == "Hello. Fix it.")
        #expect(DictationCleaner.clean("Uh? Fix it.").cleaned == "Fix it.")
    }

    @Test func preservesCommaSeparatedWordsAcrossClauses() {
        #expect(DictationCleaner.clean("If you use Swift, Swift handles that.").cleaned == "If you use Swift, Swift handles that.")
        #expect(DictationCleaner.clean("We should check main, main changed yesterday.").cleaned == "We should check main, main changed yesterday.")
        #expect(
            DictationCleaner.clean("Fix Checkout, Checkout broke.", dictionary: checkoutDict).cleaned
                == "Fix `Checkout.tsx`, `Checkout.tsx` broke."
        )
        #expect(DictationCleaner.clean("I, I think the, the bug broke.").cleaned == "I think the bug broke.")
    }

    @Test func avoidsSubstringsInURLsOrPathsAndFormatsDotfilesCleanly() {
        #expect(DictationCleaner.clean("Update Checkout.test.tsx", dictionary: checkoutDict).cleaned == "Update Checkout.test.tsx")
        #expect(DictationCleaner.clean("Go to https://example.com/checkout", dictionary: checkoutDict).cleaned == "Go to https://example.com/checkout")
        #expect(DictationCleaner.clean("Check branch other/checkout-fix", dictionary: checkoutDict).cleaned == "Check branch other/checkout-fix")

        let dotfiles = DictationDictionary(files: [".gitignore", ".env.local"])
        #expect(DictationCleaner.clean("Update .gitignore", dictionary: dotfiles).cleaned == "Update `.gitignore`")
        #expect(DictationCleaner.clean("Check .env.local", dictionary: dotfiles).cleaned == "Check `.env.local`")
        #expect(DictationCleaner.clean("Check the env variable", dictionary: dotfiles).cleaned == "Check the env variable")
    }

    @Test func mapsSpokenSymbolsAndFilesUsingProjectDictionary() {
        let result = DictationCleaner.clean("use effect in checkout", dictionary: checkoutDict)
        #expect(result.cleaned == "`useEffect` in `Checkout.tsx`")
        #expect(result.replacements == [
            .init(spoken: "use effect", replacement: "`useEffect`"),
            .init(spoken: "checkout", replacement: "`Checkout.tsx`"),
        ])

        let more = DictationCleaner.clean(
            "call apply discount from use cart with order id on branch checkout fix",
            dictionary: checkoutDict
        )
        #expect(more.cleaned == "call `applyDiscount` from `useCart.ts` with `order_id` on branch `hyg/checkout-fix`")
    }

    @Test func keepsAmbiguousBranchNamesAndPlainTermsUntouched() {
        let result = DictationCleaner.clean(
            "merge into main and check err in parser",
            dictionary: checkoutDict
        )
        #expect(result.cleaned == "merge into main and check err in parser")

        let explicitFile = DictationCleaner.clean("open main dot py", dictionary: checkoutDict)
        #expect(explicitFile.cleaned == "open `main.py`")
    }

    @Test func leavesExistingBackticksUntouchedAndIsIdempotent() {
        let raw = "Um, keep `um um` and use effect in checkout"
        let first = DictationCleaner.clean(raw, dictionary: checkoutDict)
        let second = DictationCleaner.clean(first.cleaned, dictionary: checkoutDict)
        #expect(first.cleaned == "Keep `um um` and `useEffect` in `Checkout.tsx`")
        #expect(second.cleaned == first.cleaned)
    }

    @Test func fillerOnlyAndEmptyInputsReturnEmptyString() {
        #expect(DictationCleaner.clean("").cleaned == "")
        #expect(!DictationCleaner.clean("").didChange)

        let fillersOnly = DictationCleaner.clean("Um, uh, erm.")
        #expect(fillersOnly.cleaned == "")
        #expect(fillersOnly.raw == "Um, uh, erm.")
    }

    @Test func decodesDictionaryKindlyFromOlderPayload() throws {
        let data = Data(#"{"files":["Checkout.tsx"],"terms":["useEffect"]}"#.utf8)
        let decoded = try JSONDecoder().decode(DictationDictionary.self, from: data)
        #expect(decoded.branch == nil)
        #expect(decoded.files == ["Checkout.tsx"])
        #expect(decoded.terms == ["useEffect"])
        #expect(decoded.updatedAt == nil)
    }
}

struct SpeechScriptTests {
    @Test func stripsCodeBlocksPathsHashesTablesAndMarkdownFromAnswers() {
        let raw = """
        ## Summary

        Updated `/Users/sam/Developer/app/src/Checkout.tsx:42` in commit `9a8b7c6d5e4f`.
        Check `items.filter { $0.count > 0 }.isEmpty` before saving.

        ```swift
        let secretToken = compute(42)
        ```

        | File | Lines |
        | --- | --- |
        | Checkout.tsx | 12 |

        See [the notes](https://example.com/notes?id=1) for details!
        """

        let spoken = SpeechScript.answer(raw)
        #expect(spoken == "Summary.\nUpdated Checkout. Check before saving.\nSee the notes for details.")
        #expect(!spoken.contains("/"))
        #expect(!spoken.contains("9a8b7c6d5e4f"))
        #expect(!spoken.contains("secretToken"))
        #expect(!spoken.contains("`"))
        #expect(!spoken.contains("|"))
        #expect(!spoken.contains("https://"))
        #expect(!spoken.contains("!"))
    }

    @Test func scrubsUnbacktickedHashesPathsAndKeepsNormalWordsAndDates() {
        let raw = "Merged commit a1b2c3d4e5f6 into main on 12/26/2026. The facade stayed intact for decade 20261226, and/or check ./src/router.ts."
        let spoken = SpeechScript.answer(raw)
        #expect(!spoken.contains("a1b2c3d4e5f6"))
        #expect(!spoken.contains("./src/"))
        #expect(spoken.contains("12/26/2026"))
        #expect(spoken.contains("facade"))
        #expect(spoken.contains("decade 20261226"))
        #expect(spoken.contains("and/or"))
        #expect(spoken.contains("router."))
        #expect(SpeechScript.answer("Updated Checkout.tsx. See https://example.com.") == "Updated Checkout. See.")
    }

    @Test func preservesTimesAndSlashPhrasesWhileScrubbingHexAndTwoSegmentPaths() {
        #expect(
            SpeechScript.answer("Checks run at 7:00 a.m. and 5:00 p.m. tomorrow.")
                == "Checks run at 7:00 a.m. and 5:00 p.m. tomorrow."
        )
        #expect(
            SpeechScript.answer("It is a yes/no/maybe question about read/write/execute on Mac/iPhone/iPad.")
                == "It is a yes/no/maybe question about read/write/execute on Mac/iPhone/iPad."
        )
        #expect(
            SpeechScript.answer("Address `0x9a8b7c6d5e4f` or 0xdeadbeef1234 failed.")
                == "Address or failed."
        )
        #expect(
            SpeechScript.answer("Look in `src/Makefile` or docs/plan.")
                == "Look in Makefile or plan."
        )
    }

    @Test func handlesPlainUnifiedDiffsBlankContextLinesAndModeChanges() {
        let plainDiff = """
        --- old.py
        +++ new.py
        @@ -1,1 +1,1 @@
        -x = 1
        +x = 2
        """
        #expect(SpeechScript.answer(plainDiff) == "One file changed, new, one line added and one removed.")

        let embedded = "Here is the change:\n\ndiff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1,3 +1,3 @@\n-a = 1\n+a = 2\n \n-b = 1\n+b = 2"
        #expect(SpeechScript.answer(embedded) == "Here is the change.")

        let modeDiff = """
        diff --git a/script.sh b/script.sh
        old mode 100644
        new mode 100755
        index 1234567..89abcdef
        --- a/script.sh
        +++ b/script.sh
        @@ -1,1 +1,1 @@
        -echo old
        +echo new
        """
        #expect(SpeechScript.answer(modeDiff) == "One file changed, script, one line added and one removed.")
    }

    @Test func readsParagraphsWrappedLinesAndListsAsAPersonWould() {
        // A line that was only full goes on. A short one of its own does not.
        #expect(
            SpeechScript.answer("The importer gave up when a row had two dates, so it skipped\nforty rows without telling you.\nI fixed it.")
                == "The importer gave up when a row had two dates, so it skipped forty rows without telling you. I fixed it."
        )
        #expect(SpeechScript.answer("Tests: 14 passed\nTime: 3 seconds") == "Tests: 14 passed. Time: 3 seconds.")
        #expect(
            SpeechScript.answer("## Done ✅\nThree things changed:\n\n- Faster start\n- Clearer words\n  in the menu\n\n---\nWant more?")
                == "Done.\nThree things changed.\nFaster start. Clearer words in the menu.\nWant more?"
        )
    }

    @Test func namesInACodeSpanAreSaid() {
        #expect(
            SpeechScript.answer("I renamed `getUserData()` to `store.loadUser(id)` and ran `npm run build`.")
                == "I renamed getUserData to store loadUser and ran npm run build."
        )
        #expect(SpeechScript.answer("Use `git push --force origin main` or `--verbose`.") == "Use git push force origin main or verbose.")
        #expect(SpeechScript.answer("Set `const a = { b: 1 }` first.") == "Set first.")
        #expect(SpeechScript.answer("Went from 3 → 5.") == "Went from 3 to 5.")
    }

    @Test func replacesOnlyCodeAndReturnsShortFallbackWhenNothingElseRemains() {
        let onlyCode = "```python\ndef run():\n    return 1\n```"
        #expect(SpeechScript.answer(onlyCode) == "Code omitted.")
    }

    @Test func summarizesUnifiedDiffsWithoutCodePathsOrHashes() {
        let rawDiff = """
        diff --git a/src/components/Checkout.tsx b/src/components/Checkout.tsx
        index a1b2c3d..e4f5a6b 100644
        --- a/src/components/Checkout.tsx
        +++ b/src/components/Checkout.tsx
        @@ -1,2 +1,5 @@
        -const old = 1
        +const next = 2
        +const extra = 3
        +const more = 4
        diff --git a/src/useCart.ts b/src/useCart.ts
        --- a/src/useCart.ts
        +++ b/src/useCart.ts
        @@ -10,1 +10,2 @@
        +return total
        diff --git a/src/styles.css b/src/styles.css
        --- a/src/styles.css
        +++ b/src/styles.css
        @@ -1,1 +1,1 @@
        -color: red
        +color: blue
        """

        let spoken = SpeechScript.diff(rawDiff)
        #expect(spoken == "Three files changed. The biggest is Checkout.")
        #expect(!spoken.contains("/"))
        #expect(!spoken.contains("a1b2c3d"))
        #expect(!spoken.contains("const"))
    }

    @Test func summarizesSingleAndEmptyDiffs() {
        let oneFile = [SpeechScript.FileChange(path: "server/router.py", added: 1, removed: 2)]
        #expect(SpeechScript.changes(oneFile) == "One file changed, router, one line added and two removed.")
        #expect(SpeechScript.diff("") == "No changes.")

        let renamed = """
        --- a/old_name.py
        +++ b/new_name.py
        @@ -1,1 +1,1 @@
        -pass
        +return True
        """
        #expect(SpeechScript.diff(renamed) == "One file changed, new name, one line added and one removed.")
    }

    @Test func turnsMorningReportJSONIntoPlainSpeechWithoutDuplicatesOrHashes() throws {
        let json = """
        {
          "shift_id": "ns-1",
          "is_unread": true,
          "ended_at": "2026-12-27T05:12:00Z",
          "stop_reason": "Disk space fell to 4.8 GB, floor is 5.0 GB",
          "ready": [
            {"task_id": "nt-1", "session_id": "s-1", "title": "Fix CSV header wrap in src/csv.py", "proof": "+18 -4, 14 checks passed, no clash"}
          ],
          "needs_you": [
            {"task_id": "nt-3", "session_id": "s-3", "title": "Handle empty invoice", "question": "Which value for empty tax?", "why": "question"}
          ],
          "not_done": [
            {"task_id": "nt-4", "session_id": null, "title": "Rename fee column", "reason": "Disk space fell to 4.8 GB, floor is 5.0 GB"}
          ],
          "cost": {
            "duration_seconds": 6480,
            "local_tasks": 2,
            "estimated_usd": 0.42
          }
        }
        """

        let report = try JSONDecoder().decode(SpeechScript.MorningReport.self, from: Data(json.utf8))
        let spoken = SpeechScript.morningReport(report)
        #expect(spoken == "Last night, one ready, one needs you, and one not done. Stopped because disk space fell to 4.8 GB, floor is 5.0 GB. Ready: Fix CSV header wrap in csv, 14 checks passed, no clash. Needs you: Handle empty invoice. Which value for empty tax? Not done: Rename fee column. Total time 1 hour 48 minutes, about $0.42.")
        #expect(!spoken.contains("src/"))
        #expect(!spoken.contains("+18"))
    }

    @Test func capsLongMorningReportsAndHandlesEmptyAndLocalOnlyReports() {
        let ready = (1...5).map { SpeechScript.MorningReport.ReadyItem(title: "Task \($0)") }
        let report = SpeechScript.MorningReport(
            ready: ready,
            cost: .init(durationSeconds: 1800, localTasks: 5, estimatedUSD: 0)
        )
        #expect(SpeechScript.morningReport(report) == "Last night, five ready. Ready: Task 1. Task 2. Task 3. And two more. Total time 30 minutes, free.")
        #expect(SpeechScript.morningReport(.init()) == "Last night, nothing ran.")
    }

    @Test func decodesMinimalMorningReportKindly() throws {
        let report = try JSONDecoder().decode(SpeechScript.MorningReport.self, from: Data("{}".utf8))
        #expect(report.ready.isEmpty)
        #expect(report.needsYou.isEmpty)
        #expect(report.notDone.isEmpty)
        #expect(report.cost == nil)
    }
}
