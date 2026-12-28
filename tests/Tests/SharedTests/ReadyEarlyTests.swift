import Foundation
import Testing
@testable import Shared

struct ReadyEarlyTests {
    private let local = ComingMessage(worker: Worker(modelID: "one"), folder: "/work", mode: .bypass, effort: .low, contextLength: 0)

    @Test func theHelperHearsOfAMessageOnce() {
        var early = ReadyEarly()
        let start = Date(timeIntervalSince1970: 1_000)
        #expect(early.tells(local, text: " \n", now: start) == nil)
        #expect(early.tells(local, text: "a", now: start) == local)
        #expect(early.tells(local, text: "ab", now: start.addingTimeInterval(5)) == nil)
        #expect(early.tells(local, text: "abc", now: start.addingTimeInterval(ReadyEarly.again)) == local)
        var other = local
        other?.modelID = "two"
        #expect(early.tells(other, text: "abc", now: start.addingTimeInterval(91)) == other)
        #expect(early.tells(nil, text: "abc", now: start.addingTimeInterval(500)) == nil)
    }

    @Test func onlyAModelOnTheMacGetsReady() throws {
        #expect(ComingMessage(worker: Worker(agentID: "claude", modelID: "haiku"), folder: "/work", mode: .auto, effort: .low, contextLength: 0) == nil)
        #expect(ComingMessage(worker: Worker(modelID: "one", placeID: "elsewhere"), folder: "/work", mode: .auto, effort: .low, contextLength: 0) == nil)
        #expect(ComingMessage(worker: nil, folder: "/work", mode: .auto, effort: .low, contextLength: 0) == nil)
        let sent = try JSONSerialization.jsonObject(with: JSONEncoder().encode(#require(local))) as? [String: Any]
        #expect(sent?["agent_mode"] as? String == "auto")
        #expect(sent?["workspace_path"] as? String == "/work")
        #expect(sent?["session_id"] == nil)
    }
}
