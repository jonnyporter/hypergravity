import Foundation
import XCTest
@testable import UpdateKit

final class ApplicationsTests: XCTestCase {
    private let files = FileManager.default
    private var root: URL!
    private var system: URL { root.appending(path: "Applications") }
    private var personal: URL { root.appending(path: "Home/Applications") }
    private var source: URL { root.appending(path: "Disk/Hypergravity.app") }

    override func setUpWithError() throws {
        root = try UpdateTrial.temporary()
        try files.createDirectory(at: personal.deletingLastPathComponent(), withIntermediateDirectories: true)
        let contents = source.appending(path: "Contents")
        try files.createDirectory(at: contents.appending(path: "MacOS"), withIntermediateDirectories: true)
        let info: [String: Any] = ["LSBackgroundOnly": true, "CFBundleIdentifier": UpdateSource.identifier,
                                   "CFBundleExecutable": "Hypergravity", "CFBundleShortVersionString": "2.1.0",
                                   "CFBundleVersion": "42", "CFBundlePackageType": "APPL"]
        try PropertyListSerialization.data(fromPropertyList: info, format: .xml, options: 0)
            .write(to: contents.appending(path: "Info.plist"))
        try files.copyItem(atPath: "/usr/bin/true", toPath: contents.appending(path: "MacOS/Hypergravity").path)
        try run("/usr/bin/codesign", ["--force", "--options", "runtime", "--sign", "-", source.path])
        policy = try AppPolicy(requirement: UpdateRequirement.text(team: "", bundleID: UpdateSource.identifier, mode: .adHoc))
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
        guard job.terminationStatus == 0 else { throw UpdateFault.changed }
    }

    private var policy: AppPolicy!

    private func release(_ build: String = "42", at app: URL? = nil, hash: Data? = nil) -> UpdateSource {
        UpdateSource(url: URL(string: "https://example.invalid/list")!, keys: [:],
                     running: UpdateVersion("2.1.0", build), number: 1, codeHash: hash, policy: policy, location: app ?? source)
    }

    private func verify(_ app: URL) throws {
        _ = try policy.check(app, expected: release().running)
    }

    func testSourceMustStillMatchTheRunningCode() throws {
        let different = release(hash: Data(repeating: 0, count: 20))
        let plan = try XCTUnwrap(Applications(source: different, system: system, personal: personal))
        XCTAssertThrowsError(try plan.prepare(.install)) { XCTAssertEqual($0 as? UpdateFault, .signature) }
        XCTAssertFalse(files.fileExists(atPath: plan.destination.path))
        try verify(source)
    }

    func testQuarantineStaysOnSourceOnly() throws {
        let attribute = "com.apple.quarantine"
        let plan = try XCTUnwrap(Applications(source: release(), system: system, personal: personal))
        let paths = ["", "Contents/MacOS/Hypergravity"]
        for part in paths {
            try run("/usr/bin/xattr", ["-w", attribute, "0081;00000000;Test;", source.appending(path: part).path])
        }
        let installed = try plan.install().path
        for part in paths {
            XCTAssertGreaterThan(getxattr(source.appending(path: part).path, attribute, nil, 0, 0, 0), 0)
            let size = getxattr(installed.appending(path: part).path, attribute, nil, 0, 0, 0)
            let error = errno
            XCTAssertEqual(size, -1)
            XCTAssertEqual(error, ENOATTR)
        }
    }

    func testCheckBeforeOffering() throws {
        let plan = try XCTUnwrap(Applications(source: release(), system: system, personal: personal))
        XCTAssertEqual(try plan.offer(), .install)
        let installed = try plan.install().path
        XCTAssertEqual(try plan.offer(), .open(release().running))
        XCTAssertEqual(try Applications(release("9"), parent: personal).offer(), .open(release().running))
        XCTAssertEqual(try Applications(release("100"), parent: personal).offer(), .older)
        try files.createDirectory(at: system, withIntermediateDirectories: false)
        XCTAssertEqual(Applications(source: release(), system: system, personal: personal)?.folder, personal)
        try Data().write(to: installed.appending(path: "Contents/MacOS/Hypergravity"))
        XCTAssertEqual(try plan.offer(), .foreign)
        XCTAssertEqual(try Data(contentsOf: installed.appending(path: "Contents/MacOS/Hypergravity")), Data())
    }

    func testSystemCopyAndLaunch() throws {
        try files.createDirectory(at: system, withIntermediateDirectories: false)
        let plan = try XCTUnwrap(Applications(source: release(), system: system, personal: personal))
        var checked: [URL] = []
        let installed = try plan.install { checked.append($0) }.path
        XCTAssertEqual(checked.count, 3)
        XCTAssertEqual(checked.first, source)
        XCTAssertEqual(checked.last, installed)
        XCTAssertEqual(installed.path, system.appending(path: "Hypergravity.app").path)
        XCTAssertNil(Applications(source: release(at: installed), system: system, personal: personal))
        try run(installed.appending(path: "Contents/MacOS/Hypergravity").path, [])
        try verify(source)
    }

    func testFallbackAndCollision() throws {
        let plan = try XCTUnwrap(Applications(source: release(), system: system, personal: personal))
        XCTAssertEqual(plan.folder, personal)
        XCTAssertThrowsError(try plan.install { url in
            if url != source { try Data("mine".utf8).write(to: URL(filePath: plan.destination.path)) }
        })
        XCTAssertEqual(try Data(contentsOf: URL(filePath: plan.destination.path)), Data("mine".utf8))
        XCTAssertEqual(try files.contentsOfDirectory(atPath: personal.path), ["Hypergravity.app"])
        XCTAssertThrowsError(try plan.install())
        try verify(source)
    }

    func testDifferentSignedCopyCannotTakeItsPlace() throws {
        let plan = try XCTUnwrap(Applications(source: release(), system: system, personal: personal))
        XCTAssertThrowsError(try plan.install { url in
            if url != source {
                let resources = url.appending(path: "Contents/Resources")
                try files.createDirectory(at: resources, withIntermediateDirectories: true)
                try Data("different".utf8).write(to: resources.appending(path: "news"))
                try run("/usr/bin/codesign", ["--force", "--sign", "-", url.path])
            }
        })
        XCTAssertFalse(files.fileExists(atPath: plan.destination.path))
        try verify(source)
    }

    func testBadCopy() throws {
        let plan = try XCTUnwrap(Applications(source: release(), system: system, personal: personal))
        XCTAssertThrowsError(try plan.install { url in
            if url != source { try Data().write(to: url.appending(path: "Contents/MacOS/Hypergravity")) }
        })
        XCTAssertEqual(try files.contentsOfDirectory(atPath: personal.path), [])
        try verify(source)
    }

    func testLinkedFolder() throws {
        let unrelated = root.appending(path: "Elsewhere")
        try files.createDirectory(at: unrelated, withIntermediateDirectories: false)
        try files.createSymbolicLink(at: personal, withDestinationURL: unrelated)
        let plan = try XCTUnwrap(Applications(source: release(), system: system, personal: personal))
        XCTAssertThrowsError(try plan.install())
        XCTAssertFalse(files.fileExists(atPath: plan.destination.path))
    }
}
