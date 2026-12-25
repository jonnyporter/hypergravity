import Foundation
import XCTest

final class TerminalToolTests: XCTestCase {
    private var root = URL(fileURLWithPath: "/")
    private var files: FileManager { .default }

    override func setUpWithError() throws {
        root = files.temporaryDirectory.appending(path: "hyg-\(UUID().uuidString)")
        for folder in ["one", "two", "New.app/Contents/Resources/bin", "Old.app/Contents/Resources/bin"] {
            try files.createDirectory(at: root.appending(path: folder), withIntermediateDirectories: true)
        }
    }

    override func tearDownWithError() throws { try files.removeItem(at: root) }

    private func path(_ name: String) -> String { root.appending(path: name).path }
    private func source(_ app: String) -> String { path("\(app).app/Contents/Resources/bin/hyg") }
    private var tool: TerminalTool { TerminalTool(source: source("New"), places: [path("missing"), path("one"), path("two")]) }

    func testInstallsWhereItMayAndGoesAgain() throws {
        XCTAssertEqual(tool.state, .missing)
        XCTAssertEqual(tool.place, path("one"))
        try tool.install()
        XCTAssertEqual(tool.state, .installed(path("one")))
        tool.remove()
        XCTAssertEqual(tool.state, .missing)
        XCTAssertEqual(try files.contentsOfDirectory(atPath: path("one")), [])
    }

    func testTheLinkOfAnOlderAppIsReplaced() throws {
        try files.createSymbolicLink(atPath: path("two/hyg"), withDestinationPath: source("Old"))
        XCTAssertEqual(tool.state, .missing)
        try tool.install()
        XCTAssertEqual(tool.state, .installed(path("one")))
        XCTAssertFalse(files.fileExists(atPath: path("two/hyg")))
    }

    func testAnotherProgramStays() throws {
        try Data("mine".utf8).write(to: URL(fileURLWithPath: path("two/hyg")))
        XCTAssertEqual(tool.state, .taken(path("two/hyg")))
        try tool.install()
        tool.remove()
        XCTAssertEqual(try String(contentsOfFile: path("two/hyg"), encoding: .utf8), "mine")
        XCTAssertEqual(try files.contentsOfDirectory(atPath: path("one")), [])
    }
}
