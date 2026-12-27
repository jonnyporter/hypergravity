import Foundation
import Testing
@testable import Shared

@Test @MainActor func rewindKeepsNewLiveMessagesAndRejectsTheOldEnding() throws {
    let server = ConnectionConfig(macName: "Test", lanURL: "http://127.0.0.1:1", token: "")
    let socket = SessionSocket(sessionID: "s", apiClient: APIClient(config: server))
    let session = SessionSummary(id: "s", title: "Session", workspacePath: "/", modelID: "", createdAt: "", updatedAt: "")
    func message(_ id: String) -> ChatMessage {
        ChatMessage(id: id, sessionID: "s", role: .user, content: id, imageDataURLs: [], toolCalls: [], createdAt: "")
    }
    let old = SessionDetail(session: session, messages: [message("first"), message("last")])
    #expect(socket.acceptHistory(old, previousCount: 0))
    #expect(socket.forks == nil)
    socket.messages.append(message("live"))
    let encoded = try JSONEncoder().encode(SessionDetail(session: session))
    var response = try #require(JSONSerialization.jsonObject(with: encoded) as? [String: Any])
    response["forks"] = [["session_id": "saved", "target_id": "first",
                          "title": "Earlier", "saved": true, "parent": false] as [String: Any]]
    response["history_revision"] = 1
    response["quote_ids"] = ["original": "copy"]
    let fresh = try JSONDecoder().decode(SessionDetail.self, from: JSONSerialization.data(withJSONObject: response))
    #expect(socket.acceptHistory(fresh, previousCount: 2))
    #expect(socket.messages.map(\.id) == ["live"])
    #expect(socket.forks?.first?.sessionID == "saved")
    #expect(socket.forks?.first?.messageID == nil)
    #expect(ForkLinks.positions(socket.forks, in: [])[""]?.first?.targetID == "first")
    #expect(socket.quotedMessage("original") == "copy")
    var history = PromptHistory()
    let source = ChatMessage(id: "p", sessionID: "s", role: .user, content: "> [message original]\n> Blue")
    let recalled = history.move(older: true, atStart: true, draft: "", messages: [source])
    let draft = try #require(recalled)
    var target: String?
    let links = QuoteLinks(text: draft, socket: socket) { target = $0 }
    let quote = try #require(AnswerQuote.references(in: links.text).first)
    links.jump(quote.id)
    #expect(target == "copy")
    #expect(!socket.acceptHistory(old, previousCount: 3))
    #expect(socket.messages.map(\.id) == ["live"])
    #expect(socket.acceptHistory(fresh, previousCount: 1))
    #expect(socket.messages.map(\.id) == ["live"])
}

@Test func aForkNamesThePointAndRewindAlsoNamesTheTail() throws {
    let fork = BranchRequest(messageID: "one", lastID: nil, files: false)
    let rewind = BranchRequest(messageID: "one", lastID: "three", files: true)
    let body = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(fork)) as? [String: Any])
    #expect(body["message_id"] as? String == "one")
    #expect(body["last_id"] == nil)
    let back = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(rewind)) as? [String: Any])
    #expect(back["last_id"] as? String == "three" && back["files"] as? Bool == true)
    let changed = try JSONDecoder().decode(ServerEvent.self, from: Data(#"{"type":"conversation_changed"}"#.utf8))
    guard case .conversationChanged = changed else {
        Issue.record("Missing conversation change")
        return
    }
}
