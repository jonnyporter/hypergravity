import Foundation
import Testing
@testable import Shared

/// What the helper says, word for word as in docs/plan/files-contract.md.
@Suite struct FilesServiceTests {
    private func read<T: Decodable>(_ json: String) throws -> T { try JSONDecoder().decode(T.self, from: Data(json.utf8)) }

    @Test func anOpenedFile() throws {
        let file: OpenedFile = try read(#"""
        {"path": "src/dates.py", "kind": "text", "text": "a\nb", "version": "v1", "can_write": true, "why_not": null, "size": 3, "line_end": "crlf",
         "is_in_copy": true, "is_ignored": false, "is_in_git": true, "branch": "session/dates",
         "marks": [{"line": 1, "count": 1, "kind": "changed"}, {"line": 2, "count": 0, "kind": "gone", "lines": 2}], "unseen": [{"line": 1, "column": 2, "code": "202E"}]}
        """#)
        #expect(file.text == "a\nb" && file.canWrite && file.isInCopy && file.branch == "session/dates")
        #expect(file.marks == [LineMark(line: 1, count: 1, kind: .changed), LineMark(line: 2, count: 0, kind: .gone, lines: 2)])
    }

    @Test(arguments: [("large", OpenedFile.Reason.large), ("binary", .binary), ("encoding", .encoding), ("read_only", .readOnly), ("alone", .alone)])
    func whyNobodyCanWrite(word: String, reason: OpenedFile.Reason) throws {
        let file: OpenedFile = try read(#"{"path": "a", "kind": "text", "text": null, "version": "v", "can_write": false, "why_not": "\#(word)", "line_end": null, "branch": null}"#)
        #expect(file.whyNot == reason && !file.canWrite && file.text == nil && file.branch == nil)
    }

    /// A newer helper may know more kinds than this app.
    @Test func aKindThatNobodyKnowsYet() throws {
        let file: OpenedFile = try read(#"{"path": "a", "kind": "film", "version": "v", "why_not": "moving"}"#)
        #expect(file.kind == .binary && file.whyNot == nil && !file.canWrite)
    }

    @Test func answersToASave() throws {
        #expect(try read(#"{"state": "saved", "version": "v2", "marks": []}"#) == SaveAnswer.saved(version: "v2", marks: []))
        #expect(try read(#"{"state": "merged", "version": "v2", "marks": [], "who": "Codex", "changes": [{"line": 12, "count": 2, "lines": ["x"]}]}"#)
            == SaveAnswer.merged(changes: [LineChange(line: 12, count: 2, lines: ["x"])], version: "v2", marks: [], who: "Codex"))
        #expect(try read(#"{"state": "clash", "theirs": "a", "version": "v2", "who": null, "places": [{"mine": [1, 1], "theirs": [1, 1], "base": [1, 1]}]}"#)
            == SaveAnswer.clash(theirs: "a", version: "v2", who: nil))
        #expect(try read(#"{"state": "base_needed"}"#) == SaveAnswer.baseNeeded)
        #expect(try read(#"{"state": "other_branch", "branch": "main"}"#) == SaveAnswer.otherBranch("main"))
        #expect(throws: DecodingError.self) { let _: SaveAnswer = try read(#"{"state": "eaten"}"#) }
    }

    @Test func newsAboutOpenFiles() throws {
        func news(_ json: String) throws -> (FileKey, FileNews) { try #require(FilesSocket.read(Data(json.utf8))) }
        let (key, changed) = try news(#"{"type": "changed", "session": "s1", "path": "a.py", "from": "v1", "version": "v2", "changes": null, "marks": [], "by": "agent", "who": "Codex"}"#)
        guard case .changed("v1", "v2", nil, [], "Codex") = changed else { Issue.record("\(changed)"); return }
        #expect(key == FileKey(place: .session("s1"), path: "a.py"))
        let (other, gone) = try news(#"{"type": "gone", "project": "/Users/sam/orders", "path": "a.py", "to": "b.py"}"#)
        guard case .gone("b.py") = gone else { Issue.record("\(gone)"); return }
        #expect(other.place == .project("/Users/sam/orders"))
        guard case .branch("main") = try news(#"{"type": "branch", "session": "s1", "path": "a.py", "branch": "main"}"#).1 else { Issue.record("branch"); return }
        guard case .dropped(let lines) = try news(#"{"type": "dropped", "session": "s1", "path": "a.py", "id": "d1", "lines": ["x"], "who": null}"#).1 else { Issue.record("dropped"); return }
        #expect(lines == DroppedLines(id: "d1", path: "a.py", lines: ["x"], who: nil))
        // Something newer, or nothing at all, does no harm.
        #expect(FilesSocket.read(Data(#"{"type": "painted", "session": "s1", "path": "a.py"}"#.utf8)) == nil)
        #expect(FilesSocket.read(Data(#"{"type": "changed"}"#.utf8)) == nil && FilesSocket.read(Data("no".utf8)) == nil)
    }

    @Test func whatWasFound() throws {
        let file: FoundFile = try read(#"{"path": "src/dates.py", "at": [4, 5], "is_changed": true, "kind": "text"}"#)
        #expect(file.at == [4, 5] && file.isChanged)
        let line: FoundLine = try read(#"{"path": "src/dates.py", "line": 12, "text": "for form in FORMATS:", "at": [4, 4]}"#)
        #expect(line.line == 12 && line.at == [4, 4])
        let folder: FolderFile = try read(#"{"name": "src", "path": "src", "is_folder": true, "is_ignored": false, "state": "changed"}"#)
        #expect(folder.isFolder && folder.state == .changed)
    }

    @Test func byHandInWorkAndMessages() throws {
        let work: Work = try read(#"{"state": "ready", "why": "unchecked", "line": "2 files changed", "by_hand": ["src/dates.py", "src/billing.ts"]}"#)
        #expect(work.byHand == ["src/dates.py", "src/billing.ts"])
        #expect(try JSONDecoder().decode(Work.self, from: JSONEncoder().encode(work)) == work)

        // An older helper omits by_hand, and blank paths are ignored.
        let oldWork: Work = try read(#"{"state": "done", "why": "answered", "line": "Answered"}"#)
        #expect(oldWork.byHand.isEmpty)
        let nullWork: Work = try read(#"{"state": "done", "why": "answered", "line": "Answered", "by_hand": null}"#)
        #expect(nullWork.byHand.isEmpty)
        let emptyWork: Work = try read(#"{"state": "done", "why": "answered", "line": "Answered", "by_hand": [""]}"#)
        #expect(emptyWork.byHand.isEmpty)
        let mixedWork: Work = try read(#"{"state": "ready", "why": "unchecked", "line": "1 file changed", "by_hand": ["", "src/dates.py", ""]}"#)
        #expect(mixedWork.byHand == ["src/dates.py"])

        let user: ChatMessage = try read(#"{"id": "m1", "session_id": "s1", "role": "user", "content": "Check this", "by_hand": ["src/dates.py"]}"#)
        #expect(user.byHand == ["src/dates.py"])
        let steer: ChatMessage = try read(#"{"id": "m2", "session_id": "s1", "role": "steer", "content": "Also this", "by_hand": ["src/dates.py", "src/times.py"]}"#)
        #expect(steer.byHand == ["src/dates.py", "src/times.py"])
        let oldMessage: ChatMessage = try read(#"{"id": "m3", "session_id": "s1", "role": "user", "content": "Hi"}"#)
        #expect(oldMessage.byHand.isEmpty)
        let nullMessage: ChatMessage = try read(#"{"id": "m4", "session_id": "s1", "role": "user", "content": "Hi", "by_hand": null}"#)
        #expect(nullMessage.byHand.isEmpty)
        let emptyMessage: ChatMessage = try read(#"{"id": "m5", "session_id": "s1", "role": "user", "content": "Hi", "by_hand": [""]}"#)
        #expect(emptyMessage.byHand.isEmpty)
        let mixedMessage: ChatMessage = try read(#"{"id": "m6", "session_id": "s1", "role": "user", "content": "Hi", "by_hand": ["", "src/dates.py", ""]}"#)
        #expect(mixedMessage.byHand == ["src/dates.py"])
    }

    @Test func byHandSaysOneToThreeNamesAndCountsMore() {
        #expect(ByHand.line([]) == nil)
        #expect(ByHand.line([""]) == nil)
        #expect(ByHand.line(["src/dates.py"]) == "You changed dates.py")
        #expect(ByHand.line(["src/dates.py", "src/billing.ts"]) == "You changed dates.py and billing.ts")
        #expect(ByHand.line(["src/dates.py", "src/billing.ts", "src/importer.py"]) == "You changed dates.py, billing.ts, and importer.py")
        #expect(ByHand.line(["a.py", "b.py", "c.py", "d.py"]) == "You changed 4 files")
        #expect(ByHand.line(["a.py", "b.py", "c.py", "d.py", "e.py"]) == "You changed 5 files")
        // Same basenames show enough folders to tell them apart.
        #expect(ByHand.line(["src/dates.py", "tests/dates.py"]) == "You changed src/dates.py and tests/dates.py")
        #expect(ByHand.line(["a/x/dates.py", "b/y/dates.py", "src/billing.ts"]) == "You changed x/dates.py, y/dates.py, and billing.ts")
        #expect(ByHand.line(["dates.py", "src/dates.py"]) == "You changed dates.py and src/dates.py")
    }

    @Test func byHandLinksOpenEachNamedFile() throws {
        func runs(in paths: [String], linked: Bool = true) throws -> [(text: String, path: String?)] {
            let attributed = try #require(ByHand.attributed(paths, linked: linked))
            return attributed.runs.map { run in
                (String(attributed[run.range].characters), run.link.flatMap { FileSpot($0)?.path })
            }
        }

        let two = try runs(in: ["src/dates.py", "src/billing.ts"])
        #expect(two.map(\.text) == ["You changed ", "dates.py", " and ", "billing.ts"])
        #expect(two.map(\.path) == [nil, "src/dates.py", nil, "src/billing.ts"])

        // File names matching words in the sentence link only the file names, not the surrounding words.
        let tricky = try runs(in: ["src/changed", "src/and"])
        #expect(tricky.map(\.text) == ["You changed ", "changed", " and ", "and"])
        #expect(tricky.map(\.path) == [nil, "src/changed", nil, "src/and"])

        let unlinked = try runs(in: ["src/dates.py"], linked: false)
        #expect(unlinked.map(\.text) == ["You changed ", "dates.py"])
        #expect(unlinked.allSatisfy { $0.path == nil })

        #expect(ByHand.attributed([], linked: true) == nil)
        #expect(ByHand.attributed([""], linked: true) == nil)
        let counted = try runs(in: ["a.py", "b.py", "c.py", "d.py"])
        #expect(counted.map(\.text) == ["You changed 4 files"])
        #expect(counted.allSatisfy { $0.path == nil })
    }

    @Test func byHandCopyStaysShort() {
        #expect(Copy.Files.changedByHand([""]).count <= 34)
        #expect(Copy.Files.changedByHand(["", ""]).count <= 34)
        #expect(Copy.Files.changedByHand(["", "", ""]).count <= 34)
        #expect(Copy.Files.changedByHand(4).count <= 34)
        #expect(Copy.Files.changedByHand(1200).count <= 34)
    }
}
