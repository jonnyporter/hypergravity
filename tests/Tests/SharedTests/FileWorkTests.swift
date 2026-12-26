#if os(macOS)
import AppKit
import Testing
@testable import Shared

/// A page with the real text view, its file, and a made-up helper that has it.
@MainActor
final class OpenPage {
    static let key = FileKey(place: .session("s1"), path: "src/dates.py")
    let helper: MadeUpFiles
    let files: OpenFiles
    let work: FileWork
    private(set) var page: CodePage!
    private var window: NSWindow?

    init(_ text: String, drafts: FileDrafts? = nil, helper: MadeUpFiles? = nil, isTableText: Bool = false, _ change: (inout MadeUpFiles.File) -> Void = { _ in }) async {
        Editor.prepare
        self.helper = helper ?? MadeUpFiles([Self.key: MadeUpFiles.file(text, change)])
        files = OpenFiles(self.helper, MadeUpEnv(), drafts: drafts, pause: .milliseconds(4)) { _ in Editor.look(false) }
        work = files.work(Self.key, asText: isTableText, isTable: isTableText)
        await show()
    }

    /// The page opens. Also a second time, with a new text view.
    func show() async {
        files.show(work)
        await work.settled()
        await until { await self.helper.watched[Self.key] != nil }
        guard let text = work.text else { return }
        page = CodePage(text, Editor.look(false))
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 700, height: 500), styleMask: [.titled], backing: .buffered, defer: false)
        window?.isReleasedWhenClosed = false
        window?.contentView = page
        page.layoutSubtreeIfNeeded()
        window?.makeFirstResponder(page.text)
        page.text.onLeave = { [work] in work.save() }
    }

    func close() {
        page.close()
        window?.contentView = nil
        files.hide(work)
    }

    func type(_ text: String, line: Int? = nil, _ column: Int = 0) {
        if let line { page.text.selection = NSRange(location: work.text!.lines.starts[line - 1] + column, length: 0) }
        for letter in text { page.text.insertText(String(letter), replacementRange: NSRange(location: NSNotFound, length: 0)) }
    }

    var text: String { work.text!.string }
    var disk: String { get async { await helper.text(Self.key) } }

    func agent(_ change: @Sendable (inout [String]) -> Void) async { await helper.change(Self.key, who: "Codex", change) }

    /// Waits for something, two seconds at most.
    func until(_ isTrue: @MainActor () async -> Bool) async {
        for _ in 0..<2000 {
            if await isTrue() { return }
            try? await Task.sleep(for: .milliseconds(1))
        }
    }

    /// Everything that was typed is on the disk, or there is a question.
    func saved() async {
        await until { [self] in !self.work.hasUnsaved && self.work.saving == .saved || self.work.question != nil }
        await work.settled()
    }
}

@MainActor
@Suite(.serialized) struct FileWorkTests {
    @Test func backFromTheTextTheTableHasWhatWasTyped() async {
        let page = await OpenPage("a,b\n", isTableText: true)
        page.type("c,", line: 1)
        #expect(page.work.hasUnsaved)
        // The table comes up before the text has gone away, and reads only what is written.
        let table = page.files.work(OpenPage.key)
        page.files.show(table)
        await page.work.settled()
        await page.until { table.text != nil }
        #expect(table.text?.string == "c,a,b\n")
        #expect(!page.work.hasUnsaved && page.files.typed(OpenPage.key) === page.work)
        page.close()
    }

    @Test func typingIsSavedAfterAPause() async {
        let page = await OpenPage("one\ntwo\n")
        #expect(page.work.saving == .saved && page.work.canType)
        page.type(" and a half", line: 1, 3)
        #expect(page.work.saving == .underWay)
        await page.saved()
        #expect(await page.disk == "one and a half\ntwo\n")
        #expect(await page.helper.saves <= 2)
        #expect(page.work.text!.states[0] == .changed)
        #expect(page.work.saving == .saved && !page.work.hasUnsaved)
    }

    @Test func leavingTheFieldSavesAtOnce() async {
        let page = await OpenPage("one\n")
        page.type("x", line: 1)
        page.page.window?.makeFirstResponder(nil)
        await page.work.settled()
        #expect(await page.disk == "xone\n")
    }

    /// Case 3: the answer to a save takes long, and typing goes on.
    @Test func aSlowSaveWhileTypingGoesOn() async {
        let page = await OpenPage("one\ntwo\nthree\n")
        await page.helper.set(delay: .milliseconds(30))
        page.type("a", line: 3, 5)
        page.work.save()
        try? await Task.sleep(for: .milliseconds(5))
        page.type("b")
        // Meanwhile an agent writes elsewhere, so the answer brings a change along.
        await page.agent { $0[0] = "ONE"; $0.insert("new", at: 1) }
        page.type("c")
        await page.saved()
        #expect(page.text == "ONE\nnew\ntwo\nthreeabc\n")
        #expect(await page.disk == page.text)
        #expect(page.page.text.selection.location == ("ONE\nnew\ntwo\nthreeabc" as NSString).length)
    }

    @Test func whatAnAgentWritesAppearsWhileOneTypes() async {
        let page = await OpenPage("one\ntwo\nthree\nfour\nfive\n")
        page.type("x", line: 5, 4)
        await page.agent { $0[1] = "TWO" }
        await page.until { page.text.contains("TWO") }
        page.type("y")
        await page.saved()
        #expect(await page.disk == "one\nTWO\nthree\nfour\nfivexy\n")
        #expect(page.text == "one\nTWO\nthree\nfour\nfivexy\n")
    }

    /// Case 4: both write into the same line at the same time.
    @Test(arguments: [FileClash.Choice.mine, .theirs, .both]) func theSameLineAtTheSameTime(choice: FileClash.Choice) async {
        let page = await OpenPage("one\ntwo\nthree\nfour\n")
        page.type(" mine", line: 2, 3)
        await page.agent { $0[1] = "two theirs"; $0[3] = "FOUR" }
        await page.saved()
        guard case .clash(let clash) = page.work.question else {
            Issue.record("nobody asked")
            return
        }
        // Nothing was written, and nothing is gone.
        #expect(await page.disk == "one\ntwo theirs\nthree\nFOUR\n")
        #expect(page.text == "one\ntwo mine\nthree\nfour\n")
        #expect(clash.merge.places.count == 1 && clash.who == "Codex")
        page.work.decide([0: choice])
        await page.saved()
        let line = [FileClash.Choice.mine: "two mine", .theirs: "two theirs", .both: "two mine\ntwo theirs"][choice]!
        #expect(await page.disk == "one\n\(line)\nthree\nFOUR\n")
        #expect(page.text == "one\n\(line)\nthree\nFOUR\n" && page.work.question == nil)
        // A choice can be taken back.
        if choice != .mine {
            page.page.text.undo(nil)
            #expect(page.text == "one\ntwo mine\nthree\nFOUR\n")
        }
    }

    /// Case 5: the page was closed, the file was changed, and what was typed can be taken back.
    @Test func undoAfterClosing() async {
        let page = await OpenPage("one\ntwo\nthree\n")
        page.type("x", line: 3, 5)
        page.close()
        await page.saved()
        #expect(await page.disk == "one\ntwo\nthreex\n")
        await page.until { await page.helper.watched.isEmpty }
        await page.agent { $0.insert("above", at: 0) }
        #expect(page.text == "one\ntwo\nthreex\n")
        await page.show()
        #expect(page.text == "above\none\ntwo\nthreex\n")
        page.page.text.undo(nil)
        await page.saved()
        #expect(await page.disk == "above\none\ntwo\nthree\n")
        page.page.text.redo(nil)
        #expect(page.text == "above\none\ntwo\nthreex\n")
    }

    /// Case 9: one letter more, and everything else stays as it was.
    @Test func oneLetterInAFileOfAnotherSystem() async {
        let page = await OpenPage("") { $0.raw = "\u{FEFF}one\r\ntwo\r\nthree"; $0.first = $0.raw; $0.mode = 0o755 }
        #expect(page.text == "one\ntwo\nthree")
        #expect(page.work.text!.unseen.isEmpty)
        page.type("!", line: 2, 3)
        await page.saved()
        let file = await page.helper.files[OpenPage.key]!
        #expect(file.raw == "\u{FEFF}one\r\ntwo!\r\nthree" && file.mode == 0o755)
    }

    @Test func theHelperForgotTheVersion() async {
        let page = await OpenPage("one\ntwo\nthree\n")
        await page.helper.set(forgets: true)
        await page.helper.watch([:])
        page.type("x", line: 1)
        page.work.save()
        await page.agent { $0[2] = "THREE" }
        await page.saved()
        page.type("y")
        await page.agent { $0.append("more") }
        await page.saved()
        let disk = await page.disk
        #expect(disk == "xyone\ntwo\nTHREE\n\nmore", "asked \(String(describing: page.work.question))")
    }

    @Test func withoutAConnectionTheTextIsKept() async throws {
        let folder = FileManager.default.temporaryDirectory.appending(path: "drafts-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: folder) }
        let helper = MadeUpFiles([OpenPage.key: MadeUpFiles.file("one\ntwo\nthree\n")])
        let drafts = FileDrafts(folder: folder)
        var page: OpenPage! = await OpenPage("", drafts: drafts, helper: helper)
        await helper.set(failures: Array(repeating: .networkError("away"), count: 1000))
        page.type("kept ", line: 1)
        await page.until { if case .stopped = page.work.saving { true } else { false } }
        #expect(page.work.saving == .stopped(APIError.networkError("away").localizedDescription) && page.work.hasUnsaved)
        page.type("too ")
        #expect(page.work.saving != .saved)
        page.work.keep()
        // The app is gone, the file goes on without it, and a new app starts.
        await page.work.settled()
        #expect(drafts.draft(for: OpenPage.key)?.text == "kept too one\ntwo\nthree\n")
        page = nil
        await helper.change(OpenPage.key, who: "Codex") { $0[2] = "THREE" }
        await helper.set(failures: [])
        let later = await OpenPage("", drafts: FileDrafts(folder: folder), helper: helper)
        await later.saved()
        #expect(await later.disk == "kept too one\ntwo\nTHREE\n")
        await later.until { FileDrafts(folder: folder).draft(for: OpenPage.key) == nil }
        #expect(FileDrafts(folder: folder).draft(for: OpenPage.key) == nil)
    }

    @Test func itComesBackByItself() async {
        let page = await OpenPage("one\n")
        await page.helper.set(failures: [.networkError(""), .serverError(statusCode: 507, message: "No room on the disk.")])
        page.type("x", line: 1)
        await page.until { page.work.saving == .stopped("No room on the disk.") }
        #expect(page.work.saving == .stopped("No room on the disk."))
        await page.saved()
        #expect(await page.disk == "xone\n" && page.work.saving == .saved)
    }

    @Test func aFileThatWasDeletedCanBeMadeAgain() async throws {
        let page = await OpenPage("one\n")
        page.type("x", line: 1)
        _ = try await page.helper.delete(OpenPage.key)
        await page.until { page.work.question == .gone }
        #expect(page.work.question == .gone && !page.work.canType && page.text == "xone\n")
        page.work.makeAgain()
        await page.saved()
        #expect(await page.disk == "xone\n" && page.work.question == nil && page.work.canType)
    }

    @Test func aRenamedFileStaysOpen() async throws {
        let page = await OpenPage("one\n")
        page.type("x", line: 1)
        _ = try await page.helper.rename(OpenPage.key, to: "src/times.py")
        await page.until { page.work.key.path == "src/times.py" }
        page.type("y")
        await page.saved()
        #expect(await page.helper.text(page.work.key) == "xyone\n")
    }

    /// Nothing is brought together by itself when the folder is on another branch.
    @Test(arguments: [true, false]) func anotherBranch(keepsMine: Bool) async {
        let page = await OpenPage("one\ntwo\n")
        page.type("x", line: 1)
        await page.helper.tell(OpenPage.key, .branch("main"))
        await page.until { page.work.question != nil }
        #expect(page.work.question == .otherBranch("main"))
        await page.helper.put(OpenPage.key, MadeUpFiles.file("one\ntwo\nonly on this branch\n"))
        page.work.answerBranch(keepsMine: keepsMine)
        await page.until { page.work.saving == .saved && page.work.question == nil && !page.work.hasUnsaved }
        let wanted = (keepsMine ? "x" : "") + "one\ntwo\nonly on this branch\n"
        #expect(await page.disk == wanted)
        #expect(page.text == wanted)
        // Even what was given up is only one step away.
        page.page.text.undo(nil)
        #expect(page.text.hasPrefix(keepsMine ? "one" : "xone"))
    }

    @Test func anotherBranchWithTheSameLine() async {
        let page = await OpenPage("one\ntwo\n")
        page.type("x", line: 1)
        await page.helper.tell(OpenPage.key, .branch("main"))
        await page.until { page.work.question != nil }
        await page.helper.put(OpenPage.key, MadeUpFiles.file("other\ntwo\n"))
        page.work.answerBranch(keepsMine: true)
        await page.until { if case .clash = page.work.question { true } else { false } }
        guard case .clash(let clash) = page.work.question else {
            Issue.record("nobody asked")
            return
        }
        #expect(clash.theirs == "other\ntwo\n" && page.text == "xone\ntwo\n")
        #expect(await page.disk == "other\ntwo\n")
    }

    /// Git takes files away for a moment, as when a branch is put on top of another one.
    @Test func aFileThatComesBack() async throws {
        let page = await OpenPage("one\ntwo\n")
        let id = try await page.helper.delete(OpenPage.key)
        await page.until { page.work.question == .gone }
        _ = try await page.helper.undo(id, in: OpenPage.key.place)
        await page.until { page.work.question == nil }
        #expect(page.work.question == nil && page.work.canType && page.text == "one\ntwo\n")
    }

    /// The news came, but the question for the new text failed.
    @Test func aRefreshThatFailsIsAskedAgain() async {
        let page = await OpenPage("one\ntwo\n")
        await page.helper.set(failures: [.networkError(""), .networkError("")])
        await page.helper.watch([:])
        await page.helper.write(OpenPage.key, "one\nTWO\n", who: "Codex")
        await page.helper.tell(OpenPage.key, .changed(from: nil, version: "", changes: nil, marks: [], who: nil))
        await page.until { page.text == "one\nTWO\n" }
        #expect(page.text == "one\nTWO\n")
    }

    @Test func aFileThatBelongsToNoProjectIsSavedOnlyWhenAsked() async {
        let page = await OpenPage("one\n") { $0.whyNot = .alone }
        page.type("x", line: 1)
        try? await Task.sleep(for: .milliseconds(40))
        #expect(await page.disk == "one\n")
        #expect(page.work.hasUnsaved)
        page.work.save(isAsked: true)
        await page.saved()
        #expect(await page.disk == "xone\n")
    }

    @Test(arguments: [false, true])
    func aBranchChangeDuringAChoiceAsksOnlyAboutRemainingEdits(hasOtherEdit: Bool) async {
        let page = await OpenPage("one\ntwo\nthree\nfour\n")
        page.type(" mine", line: 1, 3)
        if hasOtherEdit { page.type(" too", line: 4, 4) }
        await page.agent { $0[0] = "one theirs" }
        await page.saved()
        guard case .clash = page.work.question else {
            Issue.record("Expected a choice between the two first lines.")
            return
        }
        await page.helper.set(branch: "main")
        // The listener queues the news just before the person takes the first line on disk.
        page.work.hear(.branch("main"))
        page.work.decide([0: .theirs])
        await page.work.settled()
        let disk = await page.disk
        #expect(disk == "one theirs\ntwo\nthree\nfour\n")
        if hasOtherEdit {
            #expect(page.work.question == .otherBranch("main"))
            #expect(page.text.hasSuffix("four too\n") && page.work.hasUnsaved)
        } else {
            #expect(page.work.question == nil)
            #expect(page.work.saving == .saved && !page.work.hasUnsaved)
            #expect(page.text == disk)
        }
    }

    /// While somebody decides, an agent writes on. Taking the other version leaves nothing to
    /// save, and all the same the page shows what is there.
    @Test func somethingIsWrittenWhileSomebodyDecides() async {
        let page = await OpenPage("one\ntwo\nthree\n")
        page.type(" mine", line: 1, 3)
        await page.agent { $0[0] = "one theirs" }
        await page.saved()
        await page.agent { $0[2] = "THREE" }
        await page.helper.tell(OpenPage.key, .branch("session/dates"))
        page.work.decide([0: .theirs])
        await page.until { page.text == "one theirs\ntwo\nTHREE\n" }
        #expect(page.text == "one theirs\ntwo\nTHREE\n" && page.work.question == nil && page.work.saving == .saved)
    }

    // MARK: - Two writers at once

    /// The letters that stand for typed ones have no picture.
    private static func seen(_ text: String) -> String {
        "[" + text.utf16.map { $0 >= 0xE000 && $0 < 0xF8FF ? "<\($0 - 0xE000)>" : $0 == 10 ? "|" : String(utf16CodeUnits: [$0], count: 1) }.joined() + "]"
    }

    // MARK: - An answer that gets lost

    /// The text was written, but the answer never came. What is on the disk then is one's own, also
    /// when one has typed on in the very line.
    @Test(arguments: [false, true]) func anAnswerThatGetsLostIsNoClash(hearsOfIt: Bool) async {
        let page = await OpenPage("one\ntwo\n")
        if !hearsOfIt { await page.helper.watch([:]) }
        await page.helper.set(loses: 2)
        page.type(" hal", line: 2, 3)
        page.work.save()
        await page.until { await page.helper.saves == 1 }
        page.type("f")
        await page.saved()
        #expect(page.work.question == nil)
        #expect(page.text == "one\ntwo half\n")
        #expect(await page.disk == page.text)
    }

    /// The helper has said that it wrote nothing. Then the same text on the disk would be somebody else's.
    @Test func anErrorIsNoLostAnswer() async {
        let page = await OpenPage("one\ntwo\n")
        await page.helper.set(failures: [.serverError(statusCode: 507, message: "No room.")])
        page.type("x", line: 1)
        page.work.save()
        await page.until { if case .stopped = page.work.saving { true } else { false } }
        #expect(page.text == "xone\ntwo\n")
        await page.saved()
        #expect(await page.disk == "xone\ntwo\n")
    }

    // MARK: - A name that is only a part

    /// An answer says "dates.py:3", or the whole path from the top of the disk.
    @Test(arguments: ["dates.py", "/Users/sam/orders/src/dates.py"]) func theOnlyFileThatFitsOpens(path: String) async {
        let page = await OpenPage("one\ntwo\nthree\n")
        let work = page.files.work(FileKey(place: .session("s1"), path: path))
        work.target = FileTarget(word: "two")
        page.files.show(work)
        await work.settled()
        #expect(work.key == OpenPage.key && work.text?.string == "one\ntwo\nthree\n")
        #expect(work.text.map { $0.range(of: work.target!) } == NSRange(location: 4, length: 3))
        let none = page.files.work(FileKey(place: .session("s1"), path: "other.py"))
        page.files.show(none)
        await none.settled()
        #expect(none.key.path == "other.py")
        guard case .failed = none.phase else { Issue.record("\(none.phase)"); return }
    }

    // MARK: - Lines that somebody took out

    @Test func droppedLinesComeBackWithOneClick() async {
        let page = await OpenPage("one\ntwo\nthree\n")
        await page.helper.drop(OpenPage.key, 1..<2, who: "Codex")
        await page.until { !page.work.dropped.isEmpty && page.text == "one\nthree\n" }
        #expect(page.work.dropped.first?.lines == ["two"] && page.work.dropped.first?.who == "Codex")
        page.work.putBack(page.work.dropped[0])
        await page.work.settled()
        #expect(page.text == "one\ntwo\nthree\n" && page.work.dropped.isEmpty)
        #expect(await page.disk == page.text)
    }

    /// Something else stands where they were. Then both are shown.
    @Test(arguments: [FileClash.Choice.mine, .theirs, .both]) func droppedLinesCanClash(choice: FileClash.Choice) async {
        let page = await OpenPage("one\ntwo\nthree\n")
        await page.helper.drop(OpenPage.key, 1..<2, instead: ["2"], who: "Codex")
        await page.until { !page.work.dropped.isEmpty && page.text == "one\n2\nthree\n" }
        page.work.putBack(page.work.dropped[0])
        await page.work.settled()
        guard case .clash(let clash) = page.work.question, let place = clash.merge.places.first else {
            Issue.record("nobody asked")
            return
        }
        #expect(clash.merge.places.count == 1 && Array(clash.merge.mine[place.mine]) == ["two"] && Array(clash.merge.theirs[place.theirs]) == ["2"])
        page.work.decide([place.id: choice])
        await page.saved()
        await page.until { page.work.dropped.isEmpty }
        let middle = switch choice { case .mine: "two"; case .theirs: "2"; case .both: "two\n2" }
        #expect(page.text == "one\n\(middle)\nthree\n" && page.work.dropped.isEmpty)
        #expect(await page.disk == page.text)
    }

    @Test func droppedLinesOfAnotherBranchStayWhereTheyAre() async {
        let page = await OpenPage("one\ntwo\nthree\n")
        await page.helper.drop(OpenPage.key, 1..<2, who: nil)
        await page.until { !page.work.dropped.isEmpty }
        await page.helper.set(branch: "main")
        let lines = page.work.dropped[0]
        page.work.putBack(lines)
        await page.work.settled()
        #expect(page.work.elsewhere[lines.id] == "main" && page.work.dropped == [lines])
        page.work.letGo(lines)
        #expect(page.work.dropped.isEmpty)
    }

    /// They were taken out while the file was closed.
    @Test func aPageThatOpensLaterSaysSoToo() async {
        let page = await OpenPage("one\ntwo\nthree\n")
        page.close()
        await page.until { await page.helper.watched.isEmpty }
        await page.helper.drop(OpenPage.key, 0..<1, who: "Codex")
        await page.show()
        await page.until { !page.work.dropped.isEmpty }
        #expect(page.work.dropped.map(\.lines) == [["one"]] && page.text == "two\nthree\n")
        // Typed again by hand: the notice goes away.
        page.type("one\n", line: 1)
        await page.saved()
        await page.until { page.work.dropped.isEmpty }
        #expect(page.work.dropped.isEmpty)
    }

    /// What the helper answers when lines can't go back at their place.
    @Test func theAnswerAboutAClashHasNeitherVersionInItsBase() throws {
        let json = #"{"state": "clash", "theirs": "a\nB\nc\n", "mine": "a\nb1\nb2\nc\n", "version": "v2", "who": null, "places": [{"mine": [2, 2], "theirs": [2, 1], "base": [2, 0]}]}"#
        let answer = try JSONDecoder().decode(PutBackAnswer.self, from: Data(json.utf8))
        #expect(answer == .clash(mine: "a\nb1\nb2\nc\n", base: "a\nc\n", theirs: "a\nB\nc\n", version: "v2", who: nil))
    }

    /// A person types and an agent rewrites lines, at any time, over a connection that is slow
    /// and fails. Every letter of the person is only there once, so each can be found again: in
    /// the file, in a question, or among those that the person took out.
    @Test(arguments: 0..<4) func everyLetterIsInTheFileOrInAQuestion(part: Int) async {
        let runs = Int(ProcessInfo.processInfo.environment["TWO_WRITERS"] ?? "") ?? 10
        let seed = Int(ProcessInfo.processInfo.environment["TWO_WRITERS_SEED"] ?? "") ?? 0
        let only = Int(ProcessInfo.processInfo.environment["TWO_WRITERS_RUN"] ?? "")
        var questions = 0, letters = 0, brought = 0
        for run in 0..<runs where only == nil || only == run {
            func say(_ words: @autoclosure () -> String) { if only != nil { print("   ", words()) } }
            var dice = Dice(seed + run * 4 + part + 1), hasBoth = false
            let page = await OpenPage((1...Int.random(in: 1...14, using: &dice)).map { "line \($0)" }.joined(separator: "\n") + "\n")
            let view = page.page.text, file = page.work.text!
            var next = 0xE000, typed: Set<unichar> = [], given: Set<unichar> = []
            func look() {
                guard case .clash(let clash) = page.work.question else { return }
                questions += 1
                for line in clash.merge.places.flatMap({ clash.merge.mine[$0.mine] }) { given.formUnion(line.utf16.filter { $0 >= 0xE000 && $0 < 0xF8FF }) }
                let choices = Dictionary(uniqueKeysWithValues: clash.merge.places.map { ($0.id, [FileClash.Choice.mine, .theirs, .both].randomElement(using: &dice)!) })
                if choices.values.contains(.both) { hasBoth = true }
                say("decide \(choices.values.map { "\($0)" }) in \(clash.merge.places)\n      mine \(Self.seen(Lines.join(clash.merge.mine)))\n      theirs \(Self.seen(clash.theirs))")
                page.work.decide(choices)
                say("now \(Self.seen(page.text))")
            }
            for _ in 0..<Int.random(in: 3...16, using: &dice) {
                look()
                switch Int.random(in: 0...11, using: &dice) {
                case 0...5 where page.work.question == nil:
                    let start = Int.random(in: 0...file.length, using: &dice)
                    view.selection = NSRange(location: start, length: Int.random(in: 0...5, using: &dice) == 0 ? min(file.length - start, 4) : 0)
                    for letter in file.letters.substring(with: view.selection).utf16 where letter >= 0xE000 { typed.remove(letter) }
                    for _ in 0..<Int.random(in: 1...4, using: &dice) {
                        next += 1
                        typed.insert(unichar(next))
                        view.insertText(String(utf16CodeUnits: [unichar(next)], count: 1), replacementRange: NSRange(location: NSNotFound, length: 0))
                        view.selection = NSRange(location: view.selection.upperBound, length: 0)
                    }
                    letters += 1
                    say("typed, now \(Self.seen(file.string))")
                    if Int.random(in: 0...3, using: &dice) == 0 { view.insertNewline(nil) }
                case 6, 7:
                    let line = Int.random(in: 0...20, using: &dice), kind = Int.random(in: 0...2, using: &dice)
                    brought += 1
                    await page.agent { lines in
                        let at = line % lines.count
                        // An agent leaves alone what it does not know, but changes the line around it.
                        if kind == 0 { lines[at] = "agent \(line) " + lines[at] } else { lines.insert("agent new \(line)", at: at) }
                    }
                    let disk = await page.disk
                    say("agent, disk \(Self.seen(disk))")
                case 8: await page.helper.set(delay: .milliseconds(Int.random(in: 0...6, using: &dice)))
                case 9:
                    if Bool.random(using: &dice) { await page.helper.set(failures: [.networkError("")]) } else { await page.helper.set(loses: 1) }
                case 10: page.work.save()
                default: try? await Task.sleep(for: .milliseconds(Int.random(in: 0...8, using: &dice)))
                }
            }
            await page.helper.set(failures: [])
            await page.helper.set(loses: 0)
            for _ in 0..<50 {
                await page.saved()
                guard page.work.question != nil else { break }
                look()
            }
            await page.until { page.text == (await page.disk) }
            let disk = await page.disk, there = Set(disk.utf16)
            #expect(page.text == disk, "run \(run) of part \(part)")
            #expect(typed.subtracting(there).subtracting(given).isEmpty, "run \(run) of part \(part) lost \(typed.subtracting(there).subtracting(given).count)")
            // Who takes both versions of a line has some letters twice.
            #expect(hasBoth || disk.utf16.filter { $0 >= 0xE000 && $0 < 0xF8FF }.count == there.filter { $0 >= 0xE000 && $0 < 0xF8FF }.count, "run \(run) of part \(part) has letters twice")
            page.close()
        }
        print("two writers, part \(part): \(only == nil ? runs : 1) runs, \(letters) times typed, \(brought) times written by an agent, \(questions) questions")
    }
}
#endif
