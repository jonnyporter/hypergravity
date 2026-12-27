import Foundation
import SQLite3
import XCTest
@testable import UpdateKit

final class BackupTests: XCTestCase {
    private func sql(_ root: URL, _ query: String) throws -> Int32 {
        var db: OpaquePointer?, statement: OpaquePointer?
        defer { sqlite3_finalize(statement); sqlite3_close(db) }
        let path = root.appending(path: "hypergravity.db").path
        try checkUpdate(sqlite3_open(path, &db) == SQLITE_OK)
        try checkUpdate(sqlite3_exec(db, query, nil, nil, nil) == SQLITE_OK)
        try checkUpdate(sqlite3_prepare_v2(db, "select value from example", -1, &statement, nil) == SQLITE_OK)
        try checkUpdate(sqlite3_step(statement) == SQLITE_ROW)
        return sqlite3_column_int(statement, 0)
    }

    func testReserveSurvivesUntilThePendingExchangeIsCleared() throws {
        let t = try UpdateTrial()
        let folder = t.store.folder
        let exchange = try Exchange(t.store, t.source())
        let step = try t.stage().change
        XCTAssertThrowsError(try exchange.run(step, start: { true }) { point in
            if point == .recorded { throw UpdateFault.startup }
        }) { XCTAssertEqual($0 as? UpdateFault, .startup) }
        let saved = try XCTUnwrap(folder.identity("reserve"))
        try exchange.clean()
        XCTAssertThrowsError(try exchange.run(step, start: { true })) {
            XCTAssertEqual($0 as? UpdateFault, .busy)
        }
        XCTAssertEqual(try folder.identity("reserve"), saved)
        try Exchange.clear(step, storage: t.store, source: t.source())
        XCTAssertNil(try folder.identity("reserve"))
        try folder.file("reserve", O_CREAT | O_EXCL | O_WRONLY).close()
        try exchange.clean()
        XCTAssertNil(try folder.identity("reserve"))
    }

    func testReserveOnAFullAPFSImage() throws {
        let image = try UpdateTrial.temporary().appendingPathExtension("dmg")
        let mount = try UpdateTrial.temporary()
        let files = FileManager.default
        try files.createDirectory(at: mount, withIntermediateDirectories: false)
        defer { rmdir(mount.path); unlink(image.path) }

        func disk(_ args: [String]) throws -> Bool {
            let task = Process()
            task.executableURL = URL(filePath: "/usr/bin/hdiutil")
            task.arguments = args
            task.standardInput = FileHandle.nullDevice
            try task.run()
            task.waitUntilExit()
            return task.terminationStatus == 0
        }
        do {
            guard try disk(["create", "-size", "96m", "-fs", "APFS", "-volname", "Trial", image.path]),
                  try disk(["attach", image.path, "-nobrowse", "-owners", "on", "-mountpoint", mount.path]) else {
                throw XCTSkip("Cannot create or mount an APFS image here.")
            }
        } catch let error as CocoaError where error.code == .fileReadNoPermission {
            throw XCTSkip("Cannot run hdiutil here.")
        }
        defer { XCTAssertTrue(try disk(["detach", mount.path, "-force"])) }
        try failedStart(on: mount)
    }

    private func failedStart(on mount: URL) throws {
        let t = try UpdateTrial(on: mount)
        let host = try UpdateFolder(mount.deletingLastPathComponent(), privateFolder: false)
        let folder = t.store.folder
        try checkUpdate(folder.id.volume != host.id.volume)
        let settings = t.root.appending(path: "config.json")
        try Data([3]).write(to: settings)
        _ = try sql(t.root, "create table example(value); insert into example values(11)")
        let exchange = try Exchange(t.store, t.source())
        let step = try t.stage().change
        XCTAssertThrowsError(try exchange.run(step) {
            _ = try self.sql(t.root, "update example set value = 12")
            try Data([4]).write(to: settings)
            try self.fillImage(folder)
            return false
        }) { XCTAssertEqual($0 as? UpdateFault, .startup) }
        XCTAssertEqual(try t.policy.check(t.installed, expected: step.previous), step.oldSeal)
        let original = Process()
        original.executableURL = t.installed.appending(path: "Contents/MacOS/Hypergravity")
        try original.run()
        original.waitUntilExit()
        XCTAssertEqual(original.terminationStatus, 0)
        XCTAssertEqual(try sql(t.root, ""), 11)
        XCTAssertEqual(try Data(contentsOf: settings), Data([3]))
        XCTAssertEqual(try t.store.state().notice, "failed")
        XCTAssertNil(try t.store.state().pending)
        XCTAssertNil(try folder.identity("reserve"))
    }

    private func fillImage(_ folder: UpdateFolder) throws {
        let file = try folder.file("filler", O_CREAT | O_EXCL | O_WRONLY)
        defer { try? file.close() }
        var total = 0
        for size in [1 << 20, 4096] {
            var block = [UInt8](repeating: 0, count: size)
            while total < 96 << 20 {
                arc4random_buf(&block, size)
                let count = write(file.fileDescriptor, &block, size)
                if count < 0 || fsync(file.fileDescriptor) != 0 {
                    try checkUpdate(errno == ENOSPC)
                    break
                }
                try checkUpdate(count > 0)
                total += count
            }
        }
        try checkUpdate(total < 96 << 20)
    }

    func testFailedTrialRestoresItsOwnBackupAndGoingBackKeepsTheData() throws {
        let t = try UpdateTrial()
        let settings = t.root.appending(path: "config.json")
        let start = "pragma journal_mode=wal; create table example(value); insert into example values(11)"
        XCTAssertEqual(try sql(t.root, start), 11)
        try Data([3]).write(to: settings)
        let swap = try Exchange(t.store, t.source())
        let step = try t.stage().change
        XCTAssertThrowsError(try swap.run(step) {
            let reserve = try t.store.folder.file("reserve")
            var info = stat()
            XCTAssertEqual(fstat(reserve.fileDescriptor, &info), 0)
            let saved = try UpdateCopies(t.store).copies.child(step.id.uuidString, create: false)
            XCTAssertEqual(info.st_size, try BundleSeal(saved).bytes + (16 << 20))
            XCTAssertGreaterThanOrEqual(info.st_blocks * 512, info.st_size)
            try reserve.close()
            XCTAssertEqual(try self.sql(t.root, "update example set value = 12"), 12)
            try Data([4]).write(to: settings)
            return false
        }) { XCTAssertEqual($0 as? UpdateFault, .startup) }
        XCTAssertEqual(try sql(t.root, ""), 11)
        XCTAssertEqual(try Data(contentsOf: settings), Data([3]))
        XCTAssertNil(try t.store.folder.identity("reserve"))
        try swap.run(try t.stage().change, start: { true })
        XCTAssertNil(try t.store.folder.identity("reserve"))
        XCTAssertEqual(try sql(t.root, "update example set value = 13"), 13)
        let back = try t.store.prepare(nil, from: t.source("2"))
        try Exchange(t.store, t.source("2")).run(back.change, start: { true })
        XCTAssertEqual(try sql(t.root, ""), 13)
        let copies = try UpdateCopies(t.store).copies
        let names = try t.files.contentsOfDirectory(atPath: copies.url.path).filter { UUID(uuidString: $0) != nil }
        XCTAssertEqual(names.count, 2)
        for name in names {
            let folder = try copies.child(name, create: false)
            try folder.file("hypergravity.db").close()
            try folder.file("config.json").close()
        }
    }

    func testDamagedBackupKeepsBothLiveFilesAndRestoresTheOldApp() throws {
        for bad in ["hypergravity.db", "config.json", "index"] {
            let t = try UpdateTrial()
            let settings = t.root.appending(path: "config.json")
            XCTAssertEqual(try sql(t.root, "create table example(value); insert into example values(11)"), 11)
            try Data([3]).write(to: settings)
            let exchange = try Exchange(t.store, t.source())
            let step = try t.stage().change
            XCTAssertThrowsError(try exchange.run(step) {
                XCTAssertEqual(try self.sql(t.root, "update example set value = 12"), 12)
                try Data([4]).write(to: settings)
                let copies = try UpdateCopies(t.store).copies
                let folder = try bad == "index" ? copies : copies.child(step.id.uuidString, create: false)
                let file = try folder.file(bad, O_WRONLY)
                try file.write(contentsOf: Data([0]))
                try file.close()
                return false
            }) { XCTAssertEqual($0 as? UpdateFault, .startup) }
            _ = try t.policy.check(t.installed, expected: step.previous)
            XCTAssertEqual(try sql(t.root, ""), 12)
            XCTAssertEqual(try Data(contentsOf: settings), Data([4]))
            let state = try t.store.state()
            XCTAssertEqual(state.failed, step.next.build)
            XCTAssertNil(state.pending)
            XCTAssertEqual(state.notice, "restoreFailed")
            XCTAssertNil(try t.store.offered(t.source()))
        }
    }

    func testNoRoomToRestoreAndCrashAfterSwappingBack() throws {
        let t = try UpdateTrial()
        let exchange = try Exchange(t.store, t.source())
        let step = try t.stage().change
        let settings = t.root.appending(path: "config.json")
        try Data([1]).write(to: settings)
        XCTAssertThrowsError(try exchange.run(step, start: {
            try Data([2]).write(to: settings)
            throw POSIXError(.ENOSPC)
        }))
        let prepared = try XCTUnwrap(try t.store.folder.identity("keep-data"))
        XCTAssertThrowsError(try exchange.recover(step, observe: { point in
            if point == .reverted { throw POSIXError(.ENOSPC) }
        }, restore: { _, _ in throw POSIXError(.ENOSPC) }))
        _ = try t.policy.check(t.installed, expected: step.previous)
        XCTAssertNotNil(try t.store.state().pending)
        let session = try UpdateSession(t.source(), storage: t.store)
        XCTAssertFalse(session.startingUpdate)
        XCTAssertEqual(try t.store.folder.identity("state"), prepared)
        XCTAssertEqual(try Data(contentsOf: settings), Data([2]))
        XCTAssertNil(try t.store.state().pending)
        XCTAssertEqual(try t.store.state().notice, "restoreFailed")
    }

    func testInterruptedAfterDecidingToKeepTheLiveData() throws {
        let t = try UpdateTrial()
        let exchange = try Exchange(t.store, t.source())
        let step = try t.stage().change
        let settings = t.root.appending(path: "config.json")
        try Data([1]).write(to: settings)
        XCTAssertThrowsError(try exchange.run(step, start: {
            try Data([2]).write(to: settings)
            throw UpdateFault.startup
        }))
        // Recorded the restore failure, but the candidate is still in place.
        try t.store.folder.discard("rollback")
        _ = try t.policy.check(t.installed, expected: step.next)
        try exchange.recover(step)
        _ = try t.policy.check(t.installed, expected: step.previous)
        XCTAssertEqual(try Data(contentsOf: settings), Data([2]))
        XCTAssertEqual(try t.store.state().notice, "restoreFailed")
    }

    func testJournalWriteFailureAllowsOnlyTheOriginalToReopen() throws {
        let t = try UpdateTrial()
        let exchange = try Exchange(t.store, t.source())
        let step = try t.stage().change
        XCTAssertThrowsError(try exchange.run(step, start: { throw POSIXError(.ENOSPC) }))
        let folder = t.store.folder
        let writing = folder.url.appending(path: "writing")
        try folder.discard("writing")
        try t.files.createSymbolicLink(at: writing, withDestinationURL: t.root)
        try UpdateProgram.recoverForLaunch(step, in: exchange)
        _ = try t.policy.check(t.installed, expected: step.previous)
        XCTAssertNotNil(try t.store.state().pending)
        try t.files.removeItem(at: writing)
        try exchange.recover(step)
        XCTAssertNil(try t.store.state().pending)
        let moved = t.root.appending(path: "Different.app")
        try t.files.moveItem(at: t.installed, to: moved)
        XCTAssertThrowsError(try UpdateProgram.recoverForLaunch(step, in: exchange))
    }

    func testUnsafeJournalLeavesLiveSettingsAlone() throws {
        let t = try UpdateTrial()
        let settings = t.root.appending(path: "config.json")
        try Data([1]).write(to: settings)
        let id = UUID()
        let backups = try UpdateCopies(t.store)
        try backups.save(id)
        try Data([2]).write(to: settings)
        let journal = t.root.appending(path: "hypergravity.db-journal")
        try t.files.createSymbolicLink(at: journal, withDestinationURL: settings)
        XCTAssertThrowsError(try backups.restore(id))
        XCTAssertEqual(try Data(contentsOf: settings), Data([2]))
        XCTAssertEqual(try t.files.destinationOfSymbolicLink(atPath: journal.path), settings.path)
    }

    func testFirstUseOnceAndBusyHelper() throws {
        let t = try UpdateTrial()
        let session = try UpdateSession(t.source(number: 7), storage: t.store)
        let lock = try UpdateFolder(t.root).lock("hypergravity.db.lock")
        XCTAssertThrowsError(try session.beforeFirstUse())
        XCTAssertNil(try t.store.state().lastBuild)
        try lock.close()
        try session.beforeFirstUse()
        try session.beforeFirstUse()
        XCTAssertEqual(try t.store.state().lastBuild, "1")
        XCTAssertEqual(try t.store.state().highest, 7)
        let copies = try UpdateCopies(t.store).copies
        XCTAssertEqual(try t.files.contentsOfDirectory(atPath: copies.url.path).count, 2)
        let link = t.root.appending(path: "hypergravity.db")
        try t.files.createSymbolicLink(at: link, withDestinationURL: t.installed)
        XCTAssertThrowsError(try UpdateCopies(t.store).save(UUID()))
    }
}
