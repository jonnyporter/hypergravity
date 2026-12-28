import Foundation
import Testing
@testable import Shared

/// A Mac that keeps what it is given, and fails when it is told to.
private actor StandInMac: GivenService {
    struct Kept { let name: String, size: Int; var data = Data() }

    let server: String
    private(set) var kept: [String: Kept] = [:]
    private(set) var parts: [Int] = []
    private(set) var calls: [String] = []
    private(set) var dropped: [String] = []
    /// What the next parts are answered with. `nil` takes the part, `lost` takes it and loses the answer.
    var faults: [Fault] = []
    enum Fault { case fine, gone, lost, says(Int, String) }

    init(_ server: String = "mac", faults: [Fault] = []) { (self.server, self.faults) = (server, faults) }

    func fail(_ faults: [Fault]) { self.faults = faults }
    func forget() { kept = [:] }

    private func answer(_ id: String) throws -> GivenAnswer {
        guard let one = kept[id] else { throw APIError.serverError(statusCode: 404, message: "Gone") }
        return GivenAnswer(id: id, size: one.size, has: one.data.count, hidesValues: one.name.contains("secret"))
    }

    func givenServer() -> String { server }

    func beginGiven(name: String, size: Int) throws -> GivenAnswer {
        calls.append("begin")
        if case let .says(status, words) = faults.first { faults.removeFirst(); throw APIError.serverError(statusCode: status, message: words) }
        let id = String(format: "%032x", kept.count + 1)
        kept[id] = Kept(name: name, size: size)
        return try answer(id)
    }

    func given(_ id: String) throws -> GivenAnswer {
        calls.append("ask")
        return try answer(id)
    }

    func addGiven(_ id: String, at: Int, _ part: Data) throws -> GivenAnswer {
        calls.append("part")
        let fault = faults.isEmpty ? .fine : faults.removeFirst()
        if case .gone = fault { throw APIError.networkError("gone") }
        if case let .says(status, words) = fault { throw APIError.serverError(statusCode: status, message: words) }
        guard let one = kept[id], one.data.count == at else { return try answer(id) }
        kept[id]?.data.append(part)
        parts.append(part.count)
        if case .lost = fault { throw APIError.networkError("lost") }
        return try answer(id)
    }

    func dropGiven(_ id: String) { kept[id] = nil; dropped.append(id) }
}

@MainActor
private struct Desk {
    let folder = URL.temporaryDirectory.appendingPathComponent("given-\(UUID().uuidString)")
    let given: GivenFiles

    init() {
        given = GivenFiles(folder: folder.appendingPathComponent("kept"))
        given.patience = Array(repeating: .milliseconds(1), count: 3)
    }

    func write(_ name: String, _ data: Data) throws -> URL {
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let url = folder.appendingPathComponent(name)
        try data.write(to: url)
        return url
    }

    func clear() { try? FileManager.default.removeItem(at: folder) }
}

private func bytes(_ count: Int) -> Data { Data((0..<count).map { UInt8(truncatingIfNeeded: $0 &* 31) }) }

@Suite struct GivenFileTests {
    @Test func severalPastesFoldTogetherWithoutChangingTheirContents() {
        var draft = PastedDraft("Compare")
        draft.files = [.init(text: "First")]
        #expect(draft.groupTitle == nil)
        draft.files.append(.init(text: "Second"))
        let sent = PastedDraft(draft.message)
        #expect(sent.groupTitle == CountWords.files(2))
        #expect(sent.prompt == "Compare")
        #expect(sent.files.map(\.text) == ["First", "Second"])
    }

    private let contract = GivenFile(name: "Contract, final (2).pdf", size: 1_200_000)
    private let table = GivenFile(name: "Übersicht 📊 ~~~End-.xlsx", size: 24_000)

    // MARK: - In a draft

    @Test func standsInTheDraftAndNotInTheWords() {
        let draft = PastedDraft.add([contract, table], to: "Read this and tell me what I sign")
        let parts = PastedDraft(draft)
        #expect(parts.prompt == "Read this and tell me what I sign")
        #expect(parts.given == [contract, table])
        #expect(parts.said == "Read this and tell me what I sign")
        #expect(parts.message == draft)
        #expect(PastedDraft.name(of: draft) == "Read this and tell me what I sign")
        #expect(KeyFinder.keys(in: draft).isEmpty)
    }

    @Test func aDocumentAloneIsAMessageWithItsName() {
        let draft = PastedDraft.add([contract], to: "")
        #expect(PastedDraft(draft).prompt.isEmpty)
        #expect(PastedDraft(draft).said.isEmpty)
        #expect(PastedDraft.name(of: draft) == contract.name)
        #expect(PastedDraft.name(of: "  ") == "  ".trimmingCharacters(in: .whitespaces))
    }

    @Test func aPasteAndADocumentKeepToThemselves() {
        var draft = PastedDraft("Look")
        draft.files = [.init(text: "~~~File-\(UUID())\n12 no.pdf\nmore\n", offset: 4)]
        draft.given = [table]
        let again = PastedDraft(draft.message)
        #expect(again.files.map(\.text) == draft.files.map(\.text))
        #expect(again.given == [table])
        #expect(again.said == "Look\n\n" + draft.files[0].block)
    }

    /// Dictation, a quote and a beginning are put behind whatever stands there.
    @Test func wordsBehindADocumentAreWordsAgain() {
        let draft = PastedDraft.add([contract], to: "Read this")
        #expect(PastedDraft(draft + " and tell me").prompt == "Read this and tell me")
        #expect(PastedDraft(draft + "\n\n> a quote").prompt == "Read this\n\n> a quote")
        #expect(PastedDraft(PastedDraft.add([contract], to: "") + "\n\nWhat is it?").prompt == "What is it?")
        #expect(PastedDraft(draft + " and tell me").given == [contract])
    }

    @Test func otherWordsKeepTheDocuments() {
        let draft = PastedDraft.add([contract], to: "Read this")
        #expect(PastedDraft(PastedDraft(draft).saying("Sum it up")).given == [contract])
        #expect(PastedDraft(PastedDraft(draft).saying("Sum it up")).prompt == "Sum it up")
    }

    /// A document takes its time, and somebody writes on meanwhile.
    @Test func whatWasSentDoesNotComeBackWithItsDocuments() {
        var history = PromptHistory()
        let sent = PastedDraft.add([contract], to: "Read this")
        #expect(history.afterSend(sent, sent: sent) == "")
        #expect(history.afterSend(PastedDraft(sent).saying("Read this\nAnd sum it up"), sent: sent) == "And sum it up")
        #expect(history.afterSend(PastedDraft(sent).saying("Something else"), sent: sent) == "Something else")
        let more = PastedDraft(history.afterSend(PastedDraft.add([table], to: sent), sent: sent))
        #expect(more.given == [table] && more.prompt.isEmpty)
        #expect(history.afterSend(PastedDraft(sent).saying("What is it?"), sent: PastedDraft.add([contract], to: "")) == "What is it?")
    }

    @Test(arguments: [
        "~~~File-nothing\n12 a.pdf\n~~~End-nothing", "~~~File-\(UUID())\n12 a.pdf\n~~~End-\(UUID())",
        "~~~File-00000000-0000-0000-0000-000000000001\na.pdf\n~~~End-00000000-0000-0000-0000-000000000001",
        "x ~~~File-00000000-0000-0000-0000-000000000001\n1 a.pdf\n~~~End-00000000-0000-0000-0000-000000000001",
    ])
    func whatOnlyLooksLikeOneStaysText(_ text: String) {
        #expect(PastedDraft(text).given.isEmpty)
        #expect(PastedDraft(text).message == text)
    }

    @Test func noMoreThanOneMessageTakes() {
        let many = (0..<25).map { GivenFile(name: "\($0).pdf", size: $0) }
        #expect(PastedDraft(PastedDraft.add(many, to: "All")).given.count == GivenFile.most)
    }

    @Test func aNameStaysOnOneLine() {
        #expect(GivenFile(name: "a\nb.pdf", size: -1) == GivenFile(id: contract.id, name: "a b.pdf", size: 0)
                || GivenFile(name: "a\nb.pdf", size: -1).name == "a b.pdf")
        #expect(PastedDraft(PastedDraft.add([GivenFile(name: "a\r\nb.pdf", size: 1)], to: "x")).given.first?.name == "a b.pdf")
    }

    @Test func saysWhatItIsAndHowFar() {
        #expect(contract.note() == "PDF, 1.2 MB")
        #expect(table.note() == "Table, 24 KB")
        #expect(contract.note(.sending(0.404)) == "40% of 1.2 MB")
        #expect(contract.note(.arrived(hidesValues: false)) == "PDF, 1.2 MB")
        #expect(contract.note(.arrived(hidesValues: true)) == "PDF, 1.2 MB, secrets hidden")
        #expect(contract.note(.failed("Why")) == Copy.Given.failed)
        #expect(GivenFile(name: "Pages.zip", size: 0).note() == "Archive")
    }

    @Test func oneLineSaysTheWordsOrWhatGoesAlong() {
        #expect(PastedDraft("").line.isEmpty)
        #expect(PastedDraft(PastedDraft.add([contract, table], to: "")).line == contract.name)
        #expect(PastedDraft(PastedDraft.add([contract], to: "\nRead this")).line == "Read this")
    }

    /// The folder of a conversation without a project is named after it, and the helper takes only so many letters.
    @Test func theFirstWordsNameTheDocumentAndNotItsBlock() throws {
        func name(_ text: String) -> String? {
            CreateSessionRequest(title: nil, workspacePath: WithoutProject.folder, modelID: "m", reasoningEffort: .medium,
                                 agentMode: .auto, contextLength: 0, autoApprove: false, firstWords: text).firstWords
        }
        #expect(name(PastedDraft.add([contract], to: "")) == contract.name)
        #expect(name(PastedDraft.add([contract], to: "Read this")) == "Read this")
    }

    // MARK: - On the wire

    @Test func theMessageNamesWhatHasArrived() throws {
        let attachment = MessageAttachment(given: String(repeating: "a1", count: 16), name: "Contract.pdf", size: 12)
        let event = try #require(SessionSocket.outgoingSendMessageEvent(content: "", images: [], attachments: [attachment]))
        let sent = try #require(try JSONSerialization.jsonObject(with: JSONEncoder().encode(event)) as? [String: Any])
        let named = try #require((sent["attachments"] as? [[String: Any]])?.first)
        #expect(named["kind"] as? String == "file")
        #expect(named["id"] as? String == attachment.id)
        #expect(named["title"] as? String == "Contract.pdf")
        // An older helper gets a window as it always was.
        let window = try JSONEncoder().encode(MessageAttachment(title: "Notes", text: "x"))
        let keys = try #require(try JSONSerialization.jsonObject(with: window) as? [String: Any]).keys
        #expect(Set(keys) == ["kind", "title", "source", "text"])
    }

    @Test func comesBackWithTheMessage() throws {
        let json = #"[{"kind":"file","title":"Contract.pdf","source":"Contract.pdf","size":12,"id":"ab"},{"kind":"window","title":"Notes"}]"#
        let found = try JSONDecoder().decode([MessageAttachment].self, from: Data(json.utf8))
        #expect(MessageAttachment.files(in: found).map(\.name) == ["Contract.pdf"])
        #expect(MessageAttachment.files(in: found).map(\.size) == [12])
        #expect(found[0].id == "ab" && found[1].id == nil)
        #expect(MessageAttachment.files(in: found).map(\.id) == MessageAttachment.files(in: found).map(\.id))
    }

    @Test func windowsAndDocumentsHaveRoomOfTheirOwn() {
        let files = (0..<22).map { MessageAttachment(given: "\($0)", name: "\($0)", size: 1) }
        let windows = (0..<6).map { MessageAttachment(title: "\($0)", text: "x") }
        let kept = MessageAttachment.capped(windows + files)
        #expect(kept.count { $0.knownKind == .file } == GivenFile.most)
        #expect(kept.count { $0.knownKind == .window } == MessageAttachment.maxCount)
    }

    @Test func anOlderHelperTakesNone() throws {
        #expect(try JSONDecoder().decode(ServerStatus.self, from: Data("{}".utf8)).takesFiles == false)
        #expect(try JSONDecoder().decode(ServerStatus.self, from: Data(#"{"takes_files":true}"#.utf8)).takesFiles)
    }

    @Test func whatCameAlongWasNotMade() throws {
        let json = #"[{"name":"Contract.pdf","path":"Contract.pdf","is_folder":false,"is_ignored":false,"is_given":true},{"name":"Answer.docx","path":"Answer.docx","is_folder":false,"is_ignored":false}]"#
        let files = try JSONDecoder().decode([FolderFile].self, from: Data(json.utf8))
        #expect(MadeFiles(files).shown.map(\.name) == ["Answer.docx"])
    }

    // MARK: - On its way

    @MainActor @Test func arrivesWholeAndInGrowingParts() async throws {
        let desk = Desk(), mac = StandInMac(), data = bytes(1_500_000)
        defer { desk.clear() }
        let file = desk.given.keep(try desk.write("Contract.pdf", data))
        #expect(file.name == "Contract.pdf" && file.size == data.count)
        let named = try await desk.given.arrived([file], through: mac)
        #expect(named.map(\.title) == ["Contract.pdf"])
        let id = try #require(named.first?.id)
        #expect(await mac.kept[id]?.data == data)
        #expect(await mac.parts.first == 256 << 10)
        #expect(await mac.parts.count < 5)
        #expect(desk.given.states[file.id] == .arrived(hidesValues: false))
    }

    /// Whoever moves or changes the file afterwards changes nothing about the message.
    @MainActor @Test func theOriginalCanGoMeanwhile() async throws {
        let desk = Desk(), mac = StandInMac()
        defer { desk.clear() }
        let url = try desk.write("Notes.txt", Data("as it was".utf8)), file = desk.given.keep(url)
        desk.given.begin([file], through: mac)
        _ = try await desk.given.arrived([file], through: mac)
        try Data("changed".utf8).write(to: url)
        #expect(await mac.kept.values.map(\.data) == [Data("as it was".utf8)])
        #expect(await mac.calls.filter { $0 == "begin" }.count == 1)
        #expect(try Data(contentsOf: url) == Data("changed".utf8))
    }

    @MainActor @Test func goesOnAfterALostConnection() async throws {
        let desk = Desk(), data = bytes(900_000), mac = StandInMac(faults: [.fine, .gone, .gone, .lost, .fine])
        defer { desk.clear() }
        let file = desk.given.keep(try desk.write("Contract.pdf", data))
        let id = try #require(try await desk.given.arrived([file], through: mac).first?.id)
        #expect(await mac.kept[id]?.data == data)
        // Nothing went twice, and it is one file.
        #expect(await mac.parts.reduce(0, +) == data.count)
        #expect(await mac.kept.count == 1)
    }

    @MainActor @Test func theNextTryKeepsWhatHasArrived() async throws {
        let desk = Desk(), data = bytes(600_000), mac = StandInMac(faults: [.fine] + Array(repeating: .gone, count: 4))
        defer { desk.clear() }
        let file = desk.given.keep(try desk.write("Contract.pdf", data))
        await #expect(throws: GivenFiles.Problem(words: Copy.Given.notSent("Contract.pdf"), isForGood: false)) {
            try await desk.given.arrived([file], through: mac)
        }
        // Without a connection it is no fault of the document.
        #expect(desk.given.states[file.id] == nil)
        // Another start of the app knows how far it was.
        let later = GivenFiles(folder: desk.folder.appendingPathComponent("kept"))
        let id = try #require(try await later.arrived([file], through: mac).first?.id)
        #expect(await mac.kept[id]?.data == data)
        #expect(await mac.kept.count == 1)
        #expect(await mac.parts.reduce(0, +) == data.count)
    }

    @MainActor @Test func theMacSaysWhyItDoesNotTakeIt() async throws {
        let desk = Desk(), mac = StandInMac(faults: [.says(413, "Contract.pdf needs 9 GB, this Mac has 2 GB free")])
        defer { desk.clear() }
        let file = desk.given.keep(try desk.write("Contract.pdf", bytes(100)))
        let why = "Contract.pdf needs 9 GB, this Mac has 2 GB free"
        await #expect(throws: GivenFiles.Problem(words: why)) { try await desk.given.arrived([file], through: mac) }
        #expect(desk.given.states[file.id] == .failed(why))
        #expect(desk.given.problem(of: [file]) == why)
        #expect(await mac.calls == ["begin"])
        // There is room by now.
        #expect(try await desk.given.arrived([file], through: mac).count == 1)
        #expect(desk.given.problem(of: [file]) == nil)
    }

    @MainActor @Test func beginsAnewWhenTheMacForgotIt() async throws {
        let desk = Desk(), mac = StandInMac()
        defer { desk.clear() }
        let file = desk.given.keep(try desk.write("Notes.txt", Data("words".utf8)))
        _ = try await desk.given.arrived([file], through: mac)
        await mac.forget()
        let id = try #require(try await desk.given.arrived([file], through: mac).first?.id)
        #expect(await mac.kept[id]?.data == Data("words".utf8))
    }

    @MainActor @Test func anotherMacGetsItToo() async throws {
        let desk = Desk(), first = StandInMac("one"), second = StandInMac("two")
        defer { desk.clear() }
        let file = desk.given.keep(try desk.write("Notes.txt", Data("words".utf8)))
        _ = try await desk.given.arrived([file], through: first)
        _ = try await desk.given.arrived([file], through: second)
        #expect(await second.kept.values.map(\.data) == [Data("words".utf8)])
    }

    @MainActor @Test func takenOffTheMessageItLeavesTheMac() async throws {
        let desk = Desk(), mac = StandInMac()
        defer { desk.clear() }
        let file = desk.given.keep(try desk.write("Notes.txt", Data("words".utf8)))
        let id = try #require(try await desk.given.arrived([file], through: mac).first?.id)
        desk.given.remove(file)
        #expect(desk.given.states[file.id] == nil)
        for _ in 0..<200 where await mac.dropped.isEmpty { try await Task.sleep(for: .milliseconds(5)) }
        #expect(await mac.dropped == [id])
        await #expect(throws: GivenFiles.Problem.self) { try await desk.given.arrived([file], through: mac) }
    }

    @MainActor @Test func aMessageThatWasTakenBackHasItsDocumentsAgain() async throws {
        let desk = Desk(), mac = StandInMac()
        defer { desk.clear() }
        let file = desk.given.keep(try desk.write("Notes.txt", Data("words".utf8)))
        let sent = try #require(try await desk.given.arrived([file], through: mac).first)
        desk.given.sent([file])
        let back = try #require(desk.given.again(sent, on: "mac"))
        #expect(back.name == "Notes.txt" && back.size == 5)
        let parts = await mac.parts.count
        #expect(try await desk.given.arrived([back], through: mac).first?.id == sent.id)
        #expect(await mac.parts.count == parts)
        #expect(desk.given.again(MessageAttachment(title: "Window"), on: "mac") == nil)
    }

    @MainActor @Test func aFileThatIsGoneSaysSo() async throws {
        let desk = Desk(), mac = StandInMac()
        defer { desk.clear() }
        let file = desk.given.keep(desk.folder.appendingPathComponent("Nothing.pdf"))
        let words = Copy.Given.cantRead("Nothing.pdf")
        await #expect(throws: GivenFiles.Problem(words: words)) { try await desk.given.arrived([file], through: mac) }
        #expect(desk.given.states[file.id] == .failed(words))
        #expect(await mac.calls.isEmpty)
    }

    @MainActor @Test func keysInItAreSaid() async throws {
        let desk = Desk(), mac = StandInMac()
        defer { desk.clear() }
        let file = desk.given.keep(try desk.write("secret.txt", Data("words".utf8)))
        _ = try await desk.given.arrived([file], through: mac)
        #expect(desk.given.states[file.id] == .arrived(hidesValues: true))
    }

    @MainActor @Test func anEmptyFileArrivesToo() async throws {
        let desk = Desk(), mac = StandInMac()
        defer { desk.clear() }
        let file = desk.given.keep(try desk.write("Empty.txt", Data()))
        #expect(try await desk.given.arrived([file], through: mac).count == 1)
        #expect(await mac.parts.isEmpty)
    }
}
