import Foundation
import Testing
@testable import Shared

@MainActor
struct MessageDraftTests {
    @Test func leavingBeforeTheTimerFiresStillSavesTheLastEdit() async throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: folder) }
        do {
            let drafts = MessageDrafts(folder: folder)
            drafts.put("a", "first")
            drafts.put("a", "last")
        }
        for _ in 0..<100 {
            if MessageDrafts(folder: folder)["a"]?.text == "last" { return }
            try await Task.sleep(for: .milliseconds(100))
        }
        #expect(MessageDrafts(folder: folder)["a"]?.text == "last")
    }

    @Test func restartAndForget() async throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: folder) }
        let drafts = MessageDrafts(folder: folder)
        let project = MessageDrafts.project("a")
        drafts.put("a", "first")
        drafts.put(project, "next", ["image"])
        drafts.put("a", "last")
        await drafts.finish()
        let restored = MessageDrafts(folder: folder)
        #expect(restored["a"]?.text == "last")
        #expect(restored[project]?.pictures == ["image"])
        #expect(try folder.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup == true)
        restored.put("a", "")
        await restored.finish()
        #expect(MessageDrafts(folder: folder)["a"] == nil)
        restored.erase()
        await restored.finish()
        #expect(MessageDrafts(folder: folder)[project] == nil)
    }

    @Test func typingAndLimits() async throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: folder) }
        let drafts = MessageDrafts(folder: folder)
        for i in 0...200 { drafts.put(String(i), "abc") }
        #expect(drafts["0"] == nil)
        drafts.put("1", "still here", [String(repeating: "x", count: 2_000_001)])
        // A second later it is on the disk, on a busy Mac later than that.
        var saved = MessageDrafts(folder: folder)
        for _ in 0..<300 where saved["1"]?.text != "still here" {
            try await Task.sleep(for: .milliseconds(100))
            saved = MessageDrafts(folder: folder)
        }
        #expect(saved["1"]?.text == "still here")
        #expect(saved["1"]?.pictures.isEmpty == true)
    }
}
