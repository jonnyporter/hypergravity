import CryptoKit
import Foundation
import XCTest
@testable import UpdateKit

/// No app is opened. Each bundle has a nested program and a sealed resource.
final class UpdateTrial {
    let root: URL, installed: URL, other: URL
    let store: UpdateStorage
    let key = Curve25519.Signing.PrivateKey()
    let policy: AppPolicy
    let files = FileManager.default

    static func temporary() throws -> URL {
        let temp = open(FileManager.default.temporaryDirectory.path, O_DIRECTORY | O_RDONLY)
        defer { close(temp) }
        var path = [CChar](repeating: 0, count: Int(MAXPATHLEN))
        try checkUpdate(fcntl(temp, F_GETPATH, &path) == 0)
        return URL(filePath: String(decoding: path.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self))
            .appending(path: "Test \(UUID()) Ä")
    }

    init(on volume: URL? = nil) throws {
        root = try volume?.appending(path: UUID().uuidString) ?? Self.temporary()
        installed = root.appending(path: "My renamed copy.app")
        other = root.appending(path: "Hypergravity.app")
        try files.createDirectory(at: root, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        store = try UpdateStorage(folder: UpdateFolder(root).child("private"))
        policy = AppPolicy(requirement: try UpdateRequirement.text(team: "", bundleID: UpdateSource.identifier, mode: .adHoc))
        try make(installed, build: "1")
        try make(other, build: "2")
    }

    deinit { try? files.removeItem(at: root) }

    func command(_ program: String, _ args: [String]) throws {
        let task = Process()
        task.executableURL = URL(filePath: "/usr/bin/" + program)
        task.currentDirectoryURL = root
        task.arguments = args
        task.standardInput = FileHandle.nullDevice
        try task.run()
        task.waitUntilExit()
        try checkUpdate(task.terminationStatus == 0)
    }

    func make(_ app: URL, build: String, id: String = UpdateSource.identifier) throws {
        let contents = app.appending(path: "Contents")
        for dir in ["MacOS", "Helpers", "Resources"] {
            try files.createDirectory(at: contents.appending(path: dir), withIntermediateDirectories: true)
        }
        let info: [String: Any] = ["LSBackgroundOnly": true, "CFBundleIdentifier": id, "CFBundleExecutable": "Hypergravity", "CFBundleVersion": build,
                    "CFBundleShortVersionString": "1.0", "CFBundlePackageType": "APPL"]
        let data = try PropertyListSerialization.data(fromPropertyList: info, format: .xml, options: 0)
        try data.write(to: contents.appending(path: "Info.plist"))
        try Data("hello".utf8).write(to: contents.appending(path: "Resources/Notes.txt"))
        for file in ["MacOS/Hypergravity", "Helpers/inside"] {
            try files.copyItem(at: URL(filePath: "/usr/bin/true"), to: contents.appending(path: file))
        }
        let sign = ["--force", "--sign", "-", "--timestamp=none"]
        try command("codesign", sign + ["--identifier", "net.example.inside", contents.appending(path: "Helpers/inside").path])
        try command("codesign", sign + [app.path])
    }

    func source(_ build: String = "1", number: Int = 1) -> UpdateSource {
        UpdateSource(url: URL(string: "https://example.invalid/list")!, keys: ["active": key.publicKey.rawRepresentation],
                     running: UpdateVersion("1.0", build), number: number, codeHash: nil, policy: policy, location: installed)
    }

    func list(data: Data, number: Int = 1, build: String = "2", url: String = "https://example.invalid/a.zip") throws -> Data {
        let release = UpdateRelease(version: "1.0", build: build, macos: "14", arch: ["arm64", "x86_64"],
                                    url: url, size: data.count, sha256: hexDigest(data),
                                    notes: ["en": ["Notes"]], important: false)
        return try UpdateList(number: number, release: release).signed(by: ["active": key])
    }

    func archive() throws -> Data {
        let url = root.appending(path: "input.zip")
        try command("ditto", ["-c", "-k", "--norsrc", "--keepParent", other.path, url.path])
        return try Data(contentsOf: url)
    }

    func stage(_ archive: Data? = nil) throws -> PreparedUpdate {
        let data = try archive ?? self.archive()
        let file = try store.folder.file("partial", O_CREAT | O_EXCL | O_WRONLY)
        try file.write(contentsOf: data)
        try file.close()
        let offer = try store.receive(list(data: data), source: source())
        return try store.prepare(offer.release, from: source())
    }
}

final class ExchangeTests: XCTestCase {
    func testForwardBackAndForwardAgain() throws {
        let t = try UpdateTrial()
        let step = try t.stage()
        try Exchange(t.store, t.source()).run(step.change, start: { true })
        XCTAssertEqual(try t.store.state().previous?.version.build, "1")
        XCTAssertThrowsError(try Exchange(t.store, t.source("2")).prepare(nil, now: .distantFuture))
        for build in ["2", "1"] {
            let app = t.source(build)
            let back = try t.store.prepare(nil, from: app)
            try Exchange(t.store, app).run(back.change, start: { true })
            XCTAssertEqual(try t.store.state().previous?.version.build, build)
            _ = try t.policy.check(t.installed, expected: back.version)
        }
        try Exchange(t.store, t.source("2")).clean(now: .distantFuture)
        XCTAssertNil(try t.store.state().previous)
    }

    func testSignedNumberRejectsOlderListsOnFirstUseAndFromCache() throws {
        let t = try UpdateTrial()
        let old = try t.list(data: Data([1]), number: 7)
        let source = t.source(number: 8)
        XCTAssertThrowsError(try t.store.receive(old, source: source)) {
            XCTAssertEqual($0 as? ListError, .replay)
        }
        _ = try t.store.receive(old, source: t.source())
        XCTAssertThrowsError(try t.store.offered(source)) { XCTAssertEqual($0 as? ListError, .replay) }
        _ = try t.store.receive(t.list(data: Data([1]), number: 8), source: source)
        XCTAssertEqual(try t.store.offered(source)?.build, "2")
    }

    func testRunningInstalledCopyStopsTheOfferAndLaunch() throws {
        let t = try UpdateTrial()
        let plan = Applications(t.source(), parent: t.root)
        let exe = t.other.appending(path: "Contents/MacOS/Hypergravity")
        try t.files.removeItem(at: exe)
        try t.files.copyItem(at: URL(filePath: "/bin/sleep"), to: exe)
        try t.command("codesign", ["--force", "--sign", "-", "--timestamp=none", t.other.path])
        let copy = try plan.prepare(.open(t.source("2").running))
        let process = Process()
        process.executableURL = exe
        process.arguments = ["30"]
        try process.run()
        defer { process.terminate(); process.waitUntilExit() }
        XCTAssertThrowsError(try plan.offer()) { XCTAssertEqual($0 as? UpdateFault, .bundleBusy) }
        let session = try UpdateSession(t.source(), storage: t.store)
        XCTAssertThrowsError(try session.checkForLaunch(copy)) { XCTAssertEqual($0 as? UpdateFault, .bundleBusy) }
    }

    func testInstallInApplicationsUsesAnEmptyPlaceOnly() throws {
        let t = try UpdateTrial()
        let folder = try UpdateFolder(t.root).child("Applications")
        let apps = Applications(t.source(), parent: folder.url)
        let app = folder.url.appending(path: "Hypergravity.app")
        let attr = "com.apple.quarantine"
        let tag = "0081;12345678;Test;"
        XCTAssertEqual(setxattr(t.installed.path, attr, tag, tag.utf8.count, 0, XATTR_NOFOLLOW), 0)
        XCTAssertEqual(try apps.offer(), .install)
        _ = try apps.prepare(.install)
        XCTAssertEqual(getxattr(t.installed.path, attr, nil, 0, 0, XATTR_NOFOLLOW), tag.utf8.count)
        XCTAssertEqual(getxattr(app.path, attr, nil, 0, 0, XATTR_NOFOLLOW), -1)
        XCTAssertEqual(errno, ENOATTR)
        _ = try t.policy.check(app, expected: t.source().running)
        XCTAssertThrowsError(try apps.prepare(.install))
        XCTAssertEqual(try apps.offer(), .open(t.source().running))
        _ = try apps.prepare(.open(t.source().running))
        _ = try t.policy.check(app, expected: t.source().running)
        _ = try t.policy.check(t.installed, expected: t.source().running)
    }

    func testFailedMoveKeepsTheInstanceLock() throws {
        let t = try UpdateTrial()
        let session = try UpdateSession(t.source(), storage: t.store)
        XCTAssertThrowsError(try session.relaunch(t.other) { _ in
            try t.store.folder.lock("instance").close()
            throw UpdateFault.startup
        }) { XCTAssertEqual($0 as? UpdateFault, .startup) }
        try withExtendedLifetime(session) {
            XCTAssertThrowsError(try t.store.folder.lock("instance"))
        }
    }

    func testExistingCopiesAreNeverReplaced() throws {
        let t = try UpdateTrial()
        let apps = Applications(t.source(), parent: t.root)
        let next = t.source("2").running
        XCTAssertEqual(try apps.offer(), .open(next))
        _ = try apps.prepare(.open(next))
        let new = Applications(t.source("3"), parent: t.root)
        XCTAssertEqual(try new.offer(), .older)
        XCTAssertThrowsError(try new.prepare(.install))
        XCTAssertThrowsError(try new.prepare(.older))
        _ = try t.policy.check(t.other, expected: next)
        try Data("foreign".utf8).write(to: t.other.appending(path: "Contents/Resources/Notes.txt"))
        XCTAssertEqual(try apps.offer(), .foreign)
        XCTAssertThrowsError(try apps.prepare(.open(next)))
        XCTAssertThrowsError(try apps.prepare(.foreign))
        XCTAssertThrowsError(try apps.prepare(.install))
        try t.files.removeItem(at: t.other)
        try t.files.createSymbolicLink(at: t.other, withDestinationURL: t.installed)
        XCTAssertEqual(try apps.offer(), .foreign)
        XCTAssertThrowsError(try apps.prepare(.install))
        _ = try t.policy.check(t.installed, expected: t.source().running)
    }

    func testCodeAndListDisagree() throws {
        let t = try UpdateTrial()
        let current = UpdateVersion("1.0", "2")
        _ = try t.policy.check(t.other, expected: current)
        XCTAssertThrowsError(try t.policy.check(t.other, expected: UpdateVersion("1.0", "3")))
        XCTAssertThrowsError(try t.policy.check(t.other, expected: UpdateVersion("2.0", "2")))
        for team in ["AAAAAAAAAA", "BBBBBBBBBB"] {
            let rule = try UpdateRequirement.text(team: team, bundleID: UpdateSource.identifier)
            XCTAssertThrowsError(try AppPolicy(requirement: rule).check(t.other, expected: current))
        }
        let wrong = t.root.appending(path: "Other.app")
        try t.make(wrong, build: "2", id: "net.example.other")
        XCTAssertThrowsError(try t.policy.check(wrong, expected: current))
    }

    func testHashAndSizeAreCheckedBeforeExtraction() throws {
        let t = try UpdateTrial()
        let archive = try t.archive()
        for incorrect in [Data(repeating: 0, count: archive.count), archive + Data([1])] {
            let list = try t.store.receive(t.list(data: incorrect), source: t.source())
            let file = try t.store.folder.file("partial", O_CREAT | O_EXCL | O_WRONLY)
            try file.write(contentsOf: archive)
            try file.close()
            XCTAssertThrowsError(try t.store.prepare(list.release, from: t.source())) {
                XCTAssertEqual($0 as? UpdateFault, .invalidArchive)
            }
            XCTAssertNil(try t.store.folder.identity("partial"))
            XCTAssertNil(try t.store.folder.identity("unpack"))
        }
    }

    func testCorrectHashWrongApplication() throws {
        for item in ["Contents/Helpers/inside", "Contents/Resources/Notes.txt", "Contents/Resources/extra", "link"] {
            let t = try UpdateTrial()
            let target = t.other.appending(path: item)
            if item == "link" {
                try t.files.createSymbolicLink(atPath: target.path, withDestinationPath: "../elsewhere")
            } else if item.hasSuffix("extra") {
                try Data([1]).write(to: target)
            } else {
                var bytes = try Data(contentsOf: target)
                bytes[0] ^= 1
                try bytes.write(to: target)
            }
            let archive = try t.archive()
            XCTAssertThrowsError(try t.stage(archive), item)
            XCTAssertNil(try t.store.folder.identity("partial"))
            _ = try t.policy.check(t.installed, expected: t.source().running)
        }
    }

    func testChangesAfterExtraction() throws {
        for replaceFolder in [false, true] {
            let t = try UpdateTrial()
            let step = try t.stage()
            let swap = try Exchange(t.store, t.source())
            let peer = swap.shelf.url.appending(path: step.change.slot.rawValue)
            if replaceFolder {
                let moved = t.root.appending(path: "different")
                try t.files.moveItem(at: swap.shelf.url, to: moved)
                try t.files.createSymbolicLink(at: swap.shelf.url, withDestinationURL: moved)
            } else {
                try Data([1]).write(to: peer.appending(path: "Contents/Resources/Notes.txt"))
            }
            XCTAssertThrowsError(try swap.run(step.change, start: { XCTFail(); return true }))
            if let pending = try t.store.state().pending { try swap.recover(pending) }
            XCTAssertNil(try t.store.state().pending)
            _ = try t.policy.check(t.installed, expected: t.source().running)
        }
    }

    func testPowerLossAtEachBoundary() throws {
        for point in Exchange.Point.allCases {
            let t = try UpdateTrial()
            let step = try t.stage()
            let swap = try Exchange(t.store, t.source())
            XCTAssertThrowsError(try swap.run(step.change, start: { point != .reverted }) {
                if $0 == point { throw POSIXError(.ENOSPC) }
            })
            if let pending = try t.store.state().pending { try swap.recover(pending) }
            let good = point == .committed
            _ = try t.policy.check(t.installed, expected: good ? step.version : t.source().running)
            XCTAssertNil(try t.store.state().pending)
            if !good {
                XCTAssertEqual(try t.store.state().failed, "2")
                XCTAssertNil(try t.store.offered(t.source()))
            }
        }
    }

    func testPIDReuseAndBusyInstance() throws {
        let t = try UpdateTrial()
        let first = try UpdateSession(t.source(), storage: t.store)
        defer { withExtendedLifetime(first) {} }
        XCTAssertThrowsError(try UpdateSession(t.source(), storage: t.store))
        let me = try XCTUnwrap(ProcessStamp.read(getpid()))
        XCTAssertThrowsError(try ProcessStamp.wait([me], seconds: 0))
        try ProcessStamp.wait([me], seconds: 0, read: { ProcessStamp(pid: $0, seconds: 10, micros: 20) })
    }

    func testReadOnlyAndChangedVolume() throws {
        let t = try UpdateTrial()
        try checkUpdate(chmod(t.root.path, 0o500) == 0)
        defer { chmod(t.root.path, 0o700) }
        XCTAssertThrowsError(try Exchange(t.store, t.source()))
        try checkUpdate(chmod(t.root.path, 0o700) == 0)
        let step = try t.stage().change
        var metadata = stat()
        try checkUpdate(stat(t.root.path, &metadata) == 0)
        metadata.st_dev &+= 1
        XCTAssertNotEqual(step.old.volume, metadata.st_dev)
        XCTAssertThrowsError(try Exchange.checkVolume(parent: step.parent, old: step.old, new: FileID(metadata)))
        _ = try t.policy.check(t.installed, expected: t.source().running)
    }

    func testUnhealthyLaunches() throws {
        for failure in ["crash", "silent", "wrong"] {
            let t = try UpdateTrial()
            let step = try t.stage().change
            let exchange = try Exchange(t.store, t.source())
            let lock = try t.store.folder.lock("exchange")
            defer { try? lock.close() }
            let child = Process()
            child.executableURL = URL(filePath: "/bin/sleep")
            child.arguments = ["20"]
            let launch = TrialLaunch()
            defer { if child.isRunning { child.terminate(); child.waitUntilExit() } }
            XCTAssertThrowsError(try exchange.run(step) {
                XCTAssertThrowsError(try UpdateSession(t.source("2"), storage: t.store))
                try child.run()
                let stamp = try XCTUnwrap(ProcessStamp.read(child.processIdentifier))
                if failure == "crash" {
                    kill(child.processIdentifier, SIGKILL)
                    child.waitUntilExit()
                }
                if failure == "wrong" {
                    let health = UpdateHealth(transaction: step.id, app: stamp, helper: stamp, build: "3")
                    XCTAssertFalse(health.matches(step, child: stamp))
                    try t.store.folder.store(health, "healthy")
                }
                return try launch.wait(child.processIdentifier, change: step, folder: t.store.folder,
                                       until: .now.advanced(by: .milliseconds(300)))
            }) { XCTAssertEqual($0 as? UpdateFault, .startup) }
            XCTAssertFalse(child.isRunning)
            XCTAssertEqual(try t.store.state().failed, "2")
            XCTAssertNil(try t.store.offered(t.source()))
            _ = try t.policy.check(t.installed, expected: t.source().running)
        }
    }

    func testRejectedOfferDropsPartialDataButKeepsTheHighestNumber() throws {
        let t = try UpdateTrial()
        let list = try t.list(data: Data([1]), number: 9)
        _ = try t.store.receive(list, source: t.source())
        try t.store.folder.store(1, "partial")
        try t.store.folder.store(2, "resume")
        try t.store.forgetOffer()
        XCTAssertNil(try t.store.offered(t.source()))
        XCTAssertEqual(try t.store.state().highest, 9)
        XCTAssertNil(try t.store.folder.identity("partial"))
        XCTAssertNil(try t.store.folder.identity("resume"))
    }

    func testWithdrawalIsPersistedEvenWhenNotOffered() throws {
        let t = try UpdateTrial()
        let old = try t.list(data: Data([1]))
        let newer = try t.list(data: Data([2]), number: 2, build: "1")
        _ = try t.store.receive(newer, source: t.source())
        XCTAssertNil(try t.store.offered(t.source()))
        XCTAssertThrowsError(try t.store.receive(old, source: t.source()))
    }
}
