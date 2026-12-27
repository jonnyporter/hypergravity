import XCTest

extension Journeys {
    func test15Preview() async throws {
        try await agent()
        let html = "<button id='save'>Save now</button>"
        try html.write(to: project.appending(path: "index.html"), atomically: true, encoding: .utf8)
        let (conversation, chat) = try await begin("hello")
        try await answer("hello", conversation, chat)
        let web: Int
        let server = Process()
        let portFile = folder.appending(path: "web-port")
        if FileManager.default.fileExists(atPath: portFile.path) {
            web = try XCTUnwrap(Int(String(contentsOf: portFile, encoding: .utf8)))
        } else {
            let free = await HelperProbe().freePort(after: Int.random(in: 20000...50000))
            web = try XCTUnwrap(free)
            server.executableURL = python
            server.environment = environment
            server.arguments = ["-I", "-m", "http.server", "\(web)", "--bind", "127.0.0.1"]
            server.currentDirectoryURL = project
            try server.run()
        }
        defer {
            if server.isRunning {
                server.terminate()
                server.waitUntilExit()
            }
        }
        let client = try XCTUnwrap(mac.client)
        try await until("project server") {
            let preview = try await client.fetchPreview(sessionID: conversation.id)
            return preview.projectPorts.contains(web)
        }
        let path = "/api/sessions/\(conversation.id)/preview/proxy/\(web)/"
        for app in [client, chat.client] {
            let result = try await app.previewExchange(method: "GET", target: path, headers: [:], body: nil)
            XCTAssertEqual(result.status, 200)
            XCTAssertTrue(String(decoding: result.body, as: UTF8.self).contains(html))
        }
        let pin = PreviewPin(id: UUID().uuidString, label: "Save now", selector: "#save", role: "button")
        conversation.pins = [pin]
        conversation.draft = "Change this label"
        await conversation.send()
        try await until("pin on phone") { chat.socket.messages.contains { $0.pins.contains(pin) } }
        try await agree(conversation.id, .ready, "answered")
        let notes = try String(contentsOf: programs.appending(path: "notes.jsonl"), encoding: .utf8)
        XCTAssertTrue(notes.contains("Change this label") && notes.contains("#save"))
    }
}
