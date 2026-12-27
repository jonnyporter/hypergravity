import SwiftUI
import Testing
@testable import Shared

/// The first message stands there at once, and nothing that was written is lost on its way.
@MainActor
struct FirstWordsTests {
    private func socket() -> SessionSocket {
        SessionSocket(sessionID: "s1", apiClient: APIClient(config: ConnectionConfig(macName: "Mac", lanURL: "http://127.0.0.1:1", token: "t")))
    }

    @Test func itStandsThereUntilTheMacTellsIt() {
        let socket = socket()
        #expect(socket.saidFirst == nil)
        socket.says("Write a letter", pictures: ["data:one"], audio: nil)
        #expect(socket.saidFirst?.content == "Write a letter" && socket.saidFirst?.imageDataURLs == ["data:one"])
        socket.hasSaid(true)
        // The history may be there before the message is in it.
        socket.messages = []
        #expect(socket.saidFirst?.content == "Write a letter")
        socket.messages = [ChatMessage(id: "m1", sessionID: "s1", role: .user, content: "Write a letter")]
        #expect(socket.saidFirst == nil)
        // It never comes back, also when the conversation is taken back to its beginning.
        socket.messages = []
        #expect(socket.saidFirst == nil)
    }

    @Test func onlyTheFirstOneStandsThereByItself() {
        let socket = socket()
        socket.messages = [ChatMessage(id: "m1", sessionID: "s1", role: .user, content: "Write a letter")]
        socket.says("Make it shorter", pictures: [], audio: nil)
        #expect(socket.saidFirst == nil && socket.firstWords == nil)
    }

    @Test func whatDidNotArriveIsInTheBoxAgain() {
        let socket = socket()
        var draft = "Write a letter", pictures = ["data:one"]
        let held = Binding { draft } set: { draft = $0 }, chosen = Binding { pictures } set: { pictures = $0 }
        socket.says(draft, pictures: pictures, audio: nil)
        #expect(socket.firstWords.inBox(held).wrappedValue.isEmpty && socket.firstWords.inBox(chosen).wrappedValue.isEmpty)
        // A field tells what it shows. That is no reason to forget the words.
        socket.firstWords.inBox(held).wrappedValue = ""
        socket.firstWords.inBox(chosen).wrappedValue = []
        #expect(draft == "Write a letter" && pictures == ["data:one"])
        socket.hasSaid(false)
        #expect(socket.saidFirst == nil)
        #expect(socket.firstWords.inBox(held).wrappedValue == "Write a letter" && socket.firstWords.inBox(chosen).wrappedValue == ["data:one"])
    }

    @Test func whatIsTypedMeanwhileStandsBehindIt() {
        var draft = "Write a letter"
        let held = Binding { draft } set: { draft = $0 }
        let words = FirstWords?.some(FirstWords(draft))
        words.inBox(held).wrappedValue = "And"
        words.inBox(held).wrappedValue = "And a table"
        #expect(words.inBox(held).wrappedValue == "And a table" && draft == "Write a letter\nAnd a table")
        // Once it has arrived, only what came after it stays.
        var history = PromptHistory()
        #expect(history.afterSend(draft, sent: "Write a letter") == "And a table")
        // Words that only begin the same way are somebody's own.
        #expect(FirstWords("Run").shown(of: "Running") == "Running")
    }
}
