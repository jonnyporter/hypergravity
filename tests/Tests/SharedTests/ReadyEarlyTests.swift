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

    @Test func aProgramGetsTheSameChoicesAsTheNewSession() throws {
        for id in ["codex", "claude", "antigravity"] {
            let first = try #require(ComingMessage(
                worker: Worker(agentID: id, modelID: "model"), folder: "/work", mode: .bypass,
                effort: .low, contextLength: 0, readyID: "panel", fast: true, autoApprove: true
            ))
            var early = ReadyEarly()
            #expect(early.tells(first, text: "") == nil)
            #expect(early.tells(first, text: "", speaking: true) == first)
            #expect(early.tells(first, text: "private words") == nil)
            let message = CreateSessionRequest(
                title: nil, workspacePath: "/work", agentID: id, modelID: "model", reasoningEffort: .low,
                agentMode: .bypass, contextLength: 0, autoApprove: true, fast: true, readyID: "panel"
            )
            let encoder = JSONEncoder()
            let hint = try #require(JSONSerialization.jsonObject(with: encoder.encode(first)) as? [String: NSObject])
            let sent = try #require(JSONSerialization.jsonObject(with: encoder.encode(message)) as? [String: NSObject])
            #expect(hint["ready_id"] as? String == "panel")
            #expect(hint["bypass"] as? Bool == true)
            #expect(hint["agent_id"] as? String == id)
            #expect(hint == sent.filter { $0.key != "own_copy" })
            #expect(!String(describing: hint).contains("private words"))
            #expect(try JSONDecoder().decode(CreateSessionRequest.self, from: encoder.encode(message)).readyID == "panel")
        }
        for worker in [Worker(agentID: "other", modelID: "one"), Worker(agentID: "codex", modelID: "one", placeID: "away")] {
            #expect(ComingMessage(worker: worker, folder: "/work", mode: .auto, effort: .low, contextLength: 0, readyID: "panel") == nil)
        }
    }

    @MainActor @Test func aCloseFollowsTheRequestAndQuickSendDoesNotStartAnotherProgram() async throws {
        actor Helper: ReadyClient {
            var received: [ComingMessage] = []

            func getModelReady(for message: ComingMessage) async throws -> String {
                received.append(message)
                return ""
            }
        }

        let helper = Helper()
        let first = try #require(ComingMessage(
            worker: Worker(agentID: "codex", modelID: "one"), folder: WithoutProject.folder,
            mode: .auto, effort: .low, contextLength: 0, readyID: "one"
        ))
        let preparation = MessagePreparation()
        preparation.tell(first, text: "Hi", client: helper)
        preparation.sendingMessage()
        try await Task.sleep(for: .milliseconds(400))
        #expect(await helper.received.isEmpty)
        preparation.close()
        preparation.tell(first, text: "", speaking: true, client: helper)
        for _ in 0..<100 where await helper.received.isEmpty { try await Task.sleep(for: .milliseconds(10)) }
        preparation.close()
        var cancel = first
        cancel.cancel = true
        for _ in 0..<100 where await helper.received.count < 2 { try await Task.sleep(for: .milliseconds(10)) }
        #expect(await helper.received == [first, cancel])

        var live = first
        live.live = true
        preparation.tell(first, text: "", client: helper)
        preparation.tell(local, text: "", client: helper)
        preparation.tell(live, text: "", client: helper)
        preparation.tell(live, text: "Hi", client: helper)
        preparation.close()
        var stop = live
        stop.cancel = true
        for _ in 0..<100 where await helper.received.count < 4 { try await Task.sleep(for: .milliseconds(10)) }
        #expect(await helper.received == [first, cancel, live, stop])
    }
}
