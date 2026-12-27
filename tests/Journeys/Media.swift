import PDFKit
import XCTest

extension Journeys {
    func test16Media() async throws {
        try await agent()
        let pdf = PDFDocument()
        pdf.insert(PDFPage(), at: 0)
        let bytes = try XCTUnwrap(pdf.dataRepresentation())
        try bytes.write(to: project.appending(path: "notes.pdf"))
        let (conversation, chat) = try await begin("hello")
        try await answer("hello", conversation, chat)
        let key = FileKey(place: .session(conversation.id), path: "notes.pdf")
        let local = try await FilesCalls(chat.client).downloadRaw(key, expectedSize: Int64(bytes.count), onProgress: nil)
        defer { try? FileManager.default.removeItem(at: local) }
        XCTAssertEqual(try Data(contentsOf: local), bytes)
        XCTAssertEqual(PDFDocument(url: local)?.pageCount, 1)
        let picture = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        let paste = "Read @notes.pdf\n" + String(repeating: "A long line of text.\n", count: 1000) + "end"
        chat.draft = paste
        chat.pictures = [picture, picture]
        chat.send()
        try await answer("end", conversation, chat)
        try await agree(conversation.id, .ready, "answered")
        for socket in [chat.socket, conversation.socket] {
            let sent = try XCTUnwrap(socket.messages.last { $0.role == .user })
            XCTAssertTrue(sent.content == paste)
            XCTAssertEqual(sent.imageDataURLs, [picture, picture])
        }
        XCTAssertTrue(chat.pictures.isEmpty)
        XCTAssertTrue(chat.draft.isEmpty)
    }
}
