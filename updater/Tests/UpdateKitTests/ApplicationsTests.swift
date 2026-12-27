import Foundation
import XCTest
import Security
@testable import UpdateKit

final class ApplicationsTests: XCTestCase {
    private let files = FileManager.default
    private let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    private var system: URL { root.appending(path: "Applications") }
    private var personal: URL { root.appending(path: "Home/Applications") }
    private var source: URL { root.appending(path: "Disk/Hypergravity.app") }

    override func setUpWithError() throws {
        try files.createDirectory(at: personal.deletingLastPathComponent(), withIntermediateDirectories: true)
        let contents = source.appending(path: "Contents")
        try files.createDirectory(at: contents.appending(path: "MacOS"), withIntermediateDirectories: true)
        let info: [String: Any] = ["LSBackgroundOnly": true, "CFBundleIdentifier": "net.example.move",
                                   "CFBundleExecutable": "sample", "CFBundleShortVersionString": "2.1.0",
                                   "CFBundleVersion": "42", "CFBundlePackageType": "APPL"]
        try PropertyListSerialization.data(fromPropertyList: info, format: .xml, options: 0)
            .write(to: contents.appending(path: "Info.plist"))
        try files.copyItem(atPath: "/usr/bin/true", toPath: contents.appending(path: "MacOS/sample").path)
        try run("/usr/bin/codesign", ["--force", "--options", "runtime", "--sign", "-", source.path])
        var fixed: SecStaticCode?
        XCTAssertEqual(SecStaticCodeCreateWithPath(source as CFURL, [], &fixed), errSecSuccess)
        let requirement = try UpdateRequirement.text(team: "", bundleID: "net.example.move", mode: .adHoc)
        identity = try InstallIdentity(code: XCTUnwrap(fixed), requirement: requirement)
        try verify(source)
    }

    override func tearDownWithError() throws {
        try files.removeItem(at: root)
    }

    private func run(_ path: String, _ arguments: [String]) throws {
        let job = Process()
        job.executableURL = URL(filePath: path)
        job.arguments = arguments
        try job.run()
        job.waitUntilExit()
        guard job.terminationStatus == 0 else { throw Applications.Problem.changed }
    }

    private var identity: InstallIdentity!

    private func verify(_ app: URL) throws {
        try identity.verify(app)
    }

    func testQuarantineStaysOnSourceOnly() throws {
        let attribute = "com.apple.quarantine"
        let plan = try XCTUnwrap(Applications(source: source, system: system, personal: personal))
        let paths = ["", "Contents/MacOS/sample"]
        for part in paths {
            try run("/usr/bin/xattr", ["-w", attribute, "0081;00000000;Test;", source.appending(path: part).path])
        }
        let installed = try plan.install(verify: verify)
        for part in paths {
            XCTAssertGreaterThan(getxattr(source.appending(path: part).path, attribute, nil, 0, 0, 0), 0)
            let size = getxattr(installed.appending(path: part).path, attribute, nil, 0, 0, 0)
            let error = errno
            XCTAssertEqual(size, -1)
            XCTAssertEqual(error, ENOATTR)
        }
    }

    func testCheckBeforeOffering() throws {
        let plan = try XCTUnwrap(Applications(source: source, system: system, personal: personal))
        func status(_ build: String) -> Applications.Status {
            plan.status(running: build, verifiedBuild: identity.verifiedBuild)
        }
        XCTAssertEqual(status("42"), .available)
        let installed = try plan.install(verify: verify)
        XCTAssertEqual(status("42"), .installed)
        XCTAssertEqual(status("9"), .installed)
        XCTAssertEqual(status("100"), .older)
        try Data().write(to: installed.appending(path: "Contents/MacOS/sample"))
        XCTAssertEqual(status("42"), .occupied)
        XCTAssertEqual(try Data(contentsOf: installed.appending(path: "Contents/MacOS/sample")), Data())
    }

    func testSystemCopyAndLaunch() throws {
        try files.createDirectory(at: system, withIntermediateDirectories: false)
        let plan = try XCTUnwrap(Applications(source: source, system: system, personal: personal))
        var checked: [URL] = []
        let installed = try plan.install { checked.append($0); try verify($0) }
        XCTAssertEqual(checked.count, 3)
        XCTAssertEqual(checked.first, source)
        XCTAssertEqual(checked.last, installed)
        XCTAssertEqual(installed.path, system.appending(path: "Hypergravity.app").path)
        XCTAssertNil(Applications(source: installed, system: system, personal: personal))
        try run(installed.appending(path: "Contents/MacOS/sample").path, [])
        try verify(source)
    }

    func testFallbackAndCollision() throws {
        let plan = try XCTUnwrap(Applications(source: source, system: system, personal: personal))
        XCTAssertEqual(plan.folder, personal)
        XCTAssertThrowsError(try plan.install { url in
            try verify(url)
            if url != source { try Data("mine".utf8).write(to: URL(filePath: plan.destination.path)) }
        })
        XCTAssertEqual(try Data(contentsOf: URL(filePath: plan.destination.path)), Data("mine".utf8))
        XCTAssertEqual(try files.contentsOfDirectory(atPath: personal.path), ["Hypergravity.app"])
        XCTAssertThrowsError(try plan.install(verify: verify))
        try verify(source)
    }

    func testDifferentSignedCopyCannotTakeItsPlace() throws {
        let plan = try XCTUnwrap(Applications(source: source, system: system, personal: personal))
        XCTAssertThrowsError(try plan.install { url in
            if url != source {
                let resources = url.appending(path: "Contents/Resources")
                try files.createDirectory(at: resources, withIntermediateDirectories: true)
                try Data("different".utf8).write(to: resources.appending(path: "news"))
                try run("/usr/bin/codesign", ["--force", "--sign", "-", url.path])
            }
            try verify(url)
        })
        XCTAssertFalse(files.fileExists(atPath: plan.destination.path))
        try verify(source)
    }

    func testBadCopy() throws {
        let plan = try XCTUnwrap(Applications(source: source, system: system, personal: personal))
        XCTAssertThrowsError(try plan.install { url in
            if url != source { try Data().write(to: url.appending(path: "Contents/MacOS/sample")) }
            try verify(url)
        })
        XCTAssertEqual(try files.contentsOfDirectory(atPath: personal.path), [])
        try verify(source)
    }

    func testLinkedFolder() throws {
        let unrelated = root.appending(path: "Elsewhere")
        try files.createDirectory(at: unrelated, withIntermediateDirectories: false)
        try files.createSymbolicLink(at: personal, withDestinationURL: unrelated)
        let plan = try XCTUnwrap(Applications(source: source, system: system, personal: personal))
        XCTAssertThrowsError(try plan.install(verify: verify))
        XCTAssertFalse(files.fileExists(atPath: plan.destination.path))
    }
}
