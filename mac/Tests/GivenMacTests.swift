import AppKit
import XCTest

/// What becomes of a file that is dropped on the box, or chosen with the paper clip.
@MainActor final class GivenMacTests: XCTestCase {
    private var folder = URL.temporaryDirectory

    override func setUp() async throws {
        folder = URL.temporaryDirectory.appendingPathComponent("given-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: folder.appendingPathComponent("Harbor"), withIntermediateDirectories: true)
    }

    override func tearDown() async throws { try? FileManager.default.removeItem(at: folder) }

    private func file(_ name: String, _ bytes: Int = 10) throws -> URL {
        let url = folder.appendingPathComponent(name)
        try Data(count: bytes).write(to: url)
        return url
    }

    private func way(_ url: URL, takesFiles: Bool = true) -> DroppedFiles.Way {
        DroppedFiles.way(of: url, in: folder.appendingPathComponent("Harbor").path, takesFiles: takesFiles)
    }

    func testDocumentsGoAlongAndPicturesStayPictures() throws {
        XCTAssertEqual(way(try file("Contract.pdf")), .document)
        XCTAssertEqual(way(try file("Costs.xlsx")), .document)
        XCTAssertEqual(way(try file("no ending")), .document)
        XCTAssertEqual(way(try file("Photo.jpg")), .picture)
        // A model reads the drawing, it can't look at it.
        XCTAssertEqual(way(try file("Plan.svg")), .document)
        // One that is too large to look at goes along as a file.
        XCTAssertEqual(way(try file("Scan.tiff", AudioPayload.maxFrameBytes)), .document)
    }

    /// The agent has it already, and what it changes in there is meant to be this one.
    func testWhatLiesWhereTheAgentWorksIsOnlyNamed() throws {
        XCTAssertEqual(way(try file("Harbor/Notes.md")), .name)
        XCTAssertEqual(way(folder.appendingPathComponent("Harbor")), .inPlace)
        // Another folder with the same beginning is another folder.
        try FileManager.default.createDirectory(at: folder.appendingPathComponent("Harbor Old"), withIntermediateDirectories: true)
        XCTAssertEqual(way(try file("Harbor Old/Notes.md")), .document)
        XCTAssertEqual(way(folder.appendingPathComponent("Harbor Old")), .inPlace)
    }

    /// An agent that works in a copy of the project has the file there, unless it was changed or is new.
    func testAFileOfTheProjectIsTheOneInTheCopy() throws {
        let copy = folder.appendingPathComponent("Copy").path, project = folder.appendingPathComponent("Harbor").path
        try FileManager.default.createDirectory(atPath: copy, withIntermediateDirectories: true)
        for name in ["Harbor/Same.md", "Copy/Same.md", "Harbor/New.md", "Copy/Changed.md"] { _ = try file(name) }
        let changed = try file("Harbor/Changed.md", 12)
        func same(_ name: String) -> String {
            DroppedFiles.same(URL(fileURLWithPath: project + "/" + name), in: copy, copyOf: project).path
        }
        XCTAssertEqual(same("Same.md"), copy + "/Same.md")
        XCTAssertEqual(same("New.md"), project + "/New.md")
        XCTAssertEqual(same("Changed.md"), changed.path)
        XCTAssertEqual(DroppedFiles.way(of: changed, in: copy, takesFiles: true), .document)
        let elsewhere = try file("Letter.md")
        XCTAssertEqual(DroppedFiles.same(elsewhere, in: copy, copyOf: project), elsewhere)
        XCTAssertEqual(DroppedFiles.same(elsewhere, in: copy, copyOf: nil), elsewhere)
    }

    func testSomeDocumentsAreFoldersOnlyInside() throws {
        let letter = folder.appendingPathComponent("Letter.rtfd")
        try FileManager.default.createDirectory(at: letter, withIntermediateDirectories: true)
        XCTAssertFalse(DroppedFiles.isFolder(letter))
        XCTAssertEqual(way(letter), .document)
        XCTAssertTrue(DroppedFiles.isFolder(folder))
    }

    func testAnOlderHelperGetsTheName() throws {
        XCTAssertEqual(way(try file("Contract.pdf"), takesFiles: false), .name)
        XCTAssertEqual(way(try file("Large.pdf", AudioPayload.maxFrameBytes), takesFiles: false), .inPlace)
        XCTAssertEqual(way(try file("Photo.jpg"), takesFiles: false), .picture)
    }

    /// A document that is a folder arrives as one file, with everything in it.
    func testADocumentThatIsAFolderArrivesAsOneFile() async throws {
        let letter = folder.appendingPathComponent("Letter.rtfd")
        try FileManager.default.createDirectory(at: letter, withIntermediateDirectories: true)
        try Data("Dear neighbours".utf8).write(to: letter.appendingPathComponent("TXT.rtf"))
        let given = GivenFiles(folder: folder.appendingPathComponent("kept")), mac = MadeUpMac()
        let file = given.keep(letter)
        XCTAssertEqual(file.name, "Letter.rtfd.zip")
        let named = try await given.arrived([file], through: mac)
        XCTAssertEqual(named.map(\.title), ["Letter.rtfd.zip"])
        let arrived = await mac.data
        XCTAssertEqual(arrived.prefix(2), Data("PK".utf8))
    }
}

/// Keeps what arrives. Told so, it stops halfway, or has no room.
actor MadeUpMac: GivenService {
    enum Way { case all, half, none(String) }

    private(set) var data = Data()
    private let way: Way
    private var size = 0
    init(_ way: Way = .all) { self.way = way }

    private var answer: GivenAnswer { GivenAnswer(id: "a", size: size, has: data.count) }
    func givenServer() -> String { "made-up" }
    func given(_ id: String) -> GivenAnswer { answer }
    func dropGiven(_ id: String) {}

    func beginGiven(name: String, size: Int) throws -> GivenAnswer {
        if case let .none(words) = way { throw APIError.serverError(statusCode: 413, message: words) }
        self.size = size
        return answer
    }

    func addGiven(_ id: String, at: Int, _ part: Data) async throws -> GivenAnswer {
        if case .half = way, !data.isEmpty { try await Task.sleep(for: .seconds(3600)) }
        data.append(part)
        return answer
    }
}
