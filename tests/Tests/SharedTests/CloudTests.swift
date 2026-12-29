import Foundation
import Testing
@testable import Shared

struct CloudTests {
    @Test func refreshDoesNotSwitchAnExplicitChoice() {
        let first = CloudBranch(name: "first", commit: "abc", timestamp: nil)
        let second = CloudBranch(name: "second", commit: "abc", timestamp: nil)
        var receipt = CloudReceipt(id: "one", remote: nil, messages: [], local: nil, candidates: [first, second])
        #expect(receipt.choice(nil) == nil)
        #expect(receipt.choice(second) == second)
        receipt.candidates = [first]
        #expect(receipt.choice(second) == nil)
        #expect(receipt.choice(nil) == first)
        #expect(receipt.choice(CloudBranch(name: "first", commit: "new", timestamp: nil)) == nil)
    }

    @Test func olderAndOffline() throws {
        let decoder = JSONDecoder()
        let old = try decoder.decode(CloudProject.self, from: Data("{}".utf8))
        #expect(!old.offersStart)
        let data = Data(#"{"available":false,"sessions":[{"id":"one","messages":["test"],"remote":"cse_123456"}]}"#.utf8)
        let project = try decoder.decode(CloudProject.self, from: data)
        #expect(!project.offersStart)
        #expect(project.receipt("one")?.page?.absoluteString == "https://claude.ai/code/cse_123456")
        #expect(project.receipt("missing") == nil)
    }

    @Test func onlySessionLinks() {
        for remote in [nil, "session_123456/..", "session_123456?next=elsewhere", "https://example.org"] {
            #expect(CloudReceipt(id: "one", remote: remote, messages: [], local: nil).page == nil)
        }
    }
}

extension CloudTests {
    @Test func branchEvidence() throws {
        let data = Data(#"{"branch":"main","repository":"a/b","available":true,"pushed":false,"commits":2,"files":1,"sessions":[{"id":"1","messages":[],"candidates":[]},{"id":"2","messages":[],"candidates":[{"name":"claude/change","commit":"abc","timestamp":1700000000}]},{"id":"3","messages":[],"local":"here"}]}"#.utf8)
        let project = try JSONDecoder().decode(CloudProject.self, from: data)
        #expect(project.offersStart)
        #expect(project.pushed == false)
        #expect(project.remaining == "2 commits and 1 file stay on this computer")
        #expect(Copy.Cloud.remaining(0, 0).isEmpty)
        #expect(Copy.Cloud.remaining(1, 0) == "1 commit stays on this computer")
        #expect(project.consent.warning == nil)
        #expect(project.consent.context.contains(Copy.Cloud.stay))
        #expect(project.consent.undo == Copy.Sure.undo)
        var warned = project
        warned.warning = true
        #expect(warned.consent.warning == Copy.Cloud.history)
        #expect(!warned.consent.acceptsReturn)
        #expect(project.receipt("1")?.status == "Nothing pushed yet")
        #expect(project.receipt("2")?.status.contains("claude/change") == true)
        #expect(project.receipt("3")?.status == "Brought home")
    }
}

extension CloudTests {
    @MainActor @Test func forgetOnlyHidesThisReceiptHere() throws {
        let name = "cloud-test-" + UUID().uuidString
        let defaults = try #require(UserDefaults(suiteName: name))
        defer { defaults.removePersistentDomain(forName: name) }
        let history = CloudHistory(defaults: defaults)
        let first = CloudReceipt(id: "1", remote: nil, messages: ["one"], local: nil)
        let second = CloudReceipt(id: "2", remote: nil, messages: ["two"], local: "copy")
        history.update("/project", sessions: [first, second])
        history.forget(first.id)
        #expect(history.items("/project") == [second])
        let reopened = CloudHistory(defaults: defaults)
        reopened.update("/project", sessions: [first, second])
        #expect(reopened.items("/project") == [second])
        reopened.forget(second.id)
        #expect(reopened.folders.isEmpty)
    }
}
