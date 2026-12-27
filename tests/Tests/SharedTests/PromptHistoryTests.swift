import Testing
@testable import Shared

@Test func promptHistoryRestoresDraft() {
    var history = PromptHistory()
    let messages = [
        ChatMessage(id: "1", sessionID: "s", role: .user, content: "earlier"),
        ChatMessage(id: "2", sessionID: "s", role: .steer, content: "last"),
        ChatMessage(id: "3", sessionID: "s", role: .assistant, content: "reply")
    ]
    let draft = "  unsent\n文"
    #expect(history.move(older: true, atStart: false, draft: draft, messages: messages) == nil)
    #expect(history.move(older: false, atStart: true, draft: draft, messages: messages) == nil)
    #expect(history.move(older: true, atStart: true, draft: draft, messages: messages) == "last")
    #expect(history.original == draft)
    #expect(history.move(older: true, atStart: false, draft: "edit", messages: []) == "earlier")
    #expect(history.move(older: false, atStart: false, draft: "earlier", messages: []) == "edit")
    #expect(history.move(older: false, atStart: false, draft: "edit", messages: []) == draft)
    #expect(history.original == nil)
    #expect(history.move(older: true, atStart: true, draft: draft, messages: messages) == "last")
    #expect(history.afterSend() == draft)
    #expect(history.afterSend() == "")
}

@Test func whatWasSentDoesNotStayBehindWhatWasTypedSince() {
    var history = PromptHistory()
    #expect(history.afterSend("Run the tests", sent: "Run the tests") == "")
    #expect(history.afterSend("Run the tests\nthen commit", sent: "Run the tests") == "then commit")
    #expect(history.afterSend("Running late", sent: "Run") == "Running late")
    #expect(history.afterSend("Something else", sent: "Run the tests") == "Something else")
    #expect(history.afterSend("Typed with a picture only", sent: "") == "Typed with a picture only")
}
