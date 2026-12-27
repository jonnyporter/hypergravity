import Darwin
import Foundation
import SQLite3

/// The helper takes this same lock before opening SQLite. A trial that fails
/// restores its own snapshot. Choosing an older app never loads an old snapshot.
struct UpdateCopies {
    private struct Copy: Codable {
        let id: UUID
        let database: Bool
        let settings: Bool
        let seal: BundleSeal?
    }

    let support: UpdateFolder
    let copies: UpdateFolder
    private let db = "hypergravity.db"
    private let settings = "config.json"

    init(_ storage: UpdateStorage) throws {
        support = try UpdateFolder(storage.directory.deletingLastPathComponent(), privateFolder: false)
        copies = try storage.folder.child("copies")
    }

    private func snapshot(_ from: URL, to: URL) throws {
        var read: OpaquePointer?, write: OpaquePointer?
        defer { sqlite3_close(write); sqlite3_close(read) }
        guard sqlite3_open_v2(from.path, &read, SQLITE_OPEN_READONLY | SQLITE_OPEN_NOFOLLOW, nil) == SQLITE_OK,
              sqlite3_open_v2(to.path, &write, SQLITE_OPEN_READWRITE | SQLITE_OPEN_NOFOLLOW, nil) == SQLITE_OK,
              let operation = sqlite3_backup_init(write, "main", read, "main") else { throw UpdateFault.access }
        let result = sqlite3_backup_step(operation, -1)
        let finished = sqlite3_backup_finish(operation)
        try checkUpdate(result == SQLITE_DONE && finished == SQLITE_OK)
        try checkUpdate(sqlite3_exec(write, "PRAGMA journal_mode=DELETE", nil, nil, nil) == SQLITE_OK)
    }

    private func copy(_ name: String, from: UpdateFolder, into: UpdateFolder) throws -> Bool {
        guard try from.identity(name) != nil else { return false }
        let input = try from.file(name, strict: from.id != support.id)
        if name == db {
            for suffix in ["-wal", "-shm", "-journal"] where try from.identity(name + suffix) != nil {
                try from.file(name + suffix, strict: false).close()
            }
        }
        let temp = UUID().uuidString
        let file = try into.file(temp, O_RDWR | O_CREAT | O_EXCL)
        defer { unlinkat(into.fd, temp, 0) }
        if name == db && from.id == support.id {
            try from.check()
            try into.check()
            try snapshot(from.url.appending(path: name), to: into.url.appending(path: temp))
            // SQLite may leave its temporary shared-memory index behind
            // after converting a WAL database to a standalone snapshot.
            try into.discard(temp + "-shm")
            try checkUpdate(try into.identity(temp + "-wal") == nil && into.identity(temp + "-journal") == nil)
        } else {
            while let bytes = try input.read(upToCount: 65536), !bytes.isEmpty {
                try file.write(contentsOf: bytes)
            }
        }
        try file.synchronize()
        try checkUpdate(renameat(into.fd, temp, into.fd, name) == 0)
        try into.sync()
        return true
    }

    private static let margin: Int64 = 16 << 20

    func checkSpace() throws {
        var volume = statfs()
        try checkUpdate(fstatfs(copies.fd, &volume) == 0)
        let free = Int64(volume.f_bavail) * Int64(volume.f_bsize)
        try checkUpdate(free >= Self.margin)
        var budget = (free - Self.margin) / 2
        for name in [db, db + "-wal", settings] where try support.identity(name) != nil {
            let file = try support.file(name, strict: false)
            var info = stat()
            try checkUpdate(fstat(file.fileDescriptor, &info) == 0 && info.st_size <= budget)
            budget -= info.st_size
        }
    }

    // APFS needs free blocks even to exchange two existing directories.
    func reserve(_ bytes: Int64, in folder: UpdateFolder) throws {
        let file = try folder.file("reserve", O_WRONLY | O_CREAT | O_EXCL)
        do {
            var remaining = bytes + Self.margin
            var block = Data(count: 1 << 20)
            while remaining > 0 {
                block.withUnsafeMutableBytes { arc4random_buf($0.baseAddress!, $0.count) }
                let count = min(block.count, Int(remaining))
                try file.write(contentsOf: block.prefix(count))
                remaining -= Int64(count)
            }
            try checkUpdate(fcntl(file.fileDescriptor, F_FULLFSYNC) == 0)
            try file.close()
            try folder.sync()
        } catch {
            try? folder.releaseReserve()
            throw UpdateFault.access
        }
    }

    @discardableResult
    func save(_ id: UUID) throws -> Int64 {
        let lock = try support.lock(db + ".lock")
        defer { try? lock.close() }
        let folder = try copies.child(id.uuidString)
        let hasDB = try copy(db, from: support, into: folder)
        let hasSettings = try copy(settings, from: support, into: folder)
        let item = try Copy(id: id, database: hasDB, settings: hasSettings,
                            seal: hasDB || hasSettings ? BundleSeal(folder) : nil)
        let last = try copies.read([Copy].self, "index") ?? []
        let keep = [item] + last.prefix(1)
        try copies.store(keep, "index")
        let names = try FileManager.default.contentsOfDirectory(atPath: copies.url.path)
        for name in names where UUID(uuidString: name) != nil && !keep.contains(where: { $0.id.uuidString == name }) {
            try copies.discard(name)
        }
        return item.seal?.bytes ?? 0
    }

    func restore(_ id: UUID) throws {
        let lock = try support.lock(db + ".lock")
        defer { try? lock.close() }
        guard let item = try copies.read([Copy].self, "index")?.first, item.id == id else { throw UpdateFault.changed }
        let folder = try copies.child(id.uuidString, create: false)
        let temp = UUID().uuidString
        let stage = try copies.child(temp)
        defer { try? copies.discard(temp) }
        try checkUpdate(try copy(db, from: folder, into: stage) == item.database, .changed)
        try checkUpdate(try copy(settings, from: folder, into: stage) == item.settings, .changed)
        if item.database || item.settings {
            try checkUpdate(try BundleSeal(stage) == item.seal, .changed)
        }
        try publish(stage)
    }

    /// Nothing live moves until the complete snapshot is checked. Keep the
    /// displaced files, including the WAL, until every rename has succeeded.
    private func publish(_ stage: UpdateFolder) throws {
        let names = [settings, db + "-wal", db + "-shm", db + "-journal", db]
        let changes = try names.map { name in
            let live = try support.identity(name) != nil
            if live { try support.file(name, strict: false).close() }
            return (name, live, try stage.identity(name) != nil)
        }
        var undo = [() -> Void]()
        do {
            for (name, live, saved) in changes {
                if live && saved {
                    let swap = { renameatx_np(stage.fd, name, support.fd, name, UInt32(RENAME_SWAP)) }
                    try checkUpdate(swap() == 0)
                    undo.append { _ = swap() }
                } else if live || saved {
                    let (from, to) = live ? (support, stage) : (stage, support)
                    try checkUpdate(renameatx_np(from.fd, name, to.fd, name, UInt32(RENAME_EXCL)) == 0)
                    undo.append { _ = renameatx_np(to.fd, name, from.fd, name, UInt32(RENAME_EXCL)) }
                }
            }
            try support.sync()
        } catch {
            for revert in undo.reversed() { revert() }
            throw error
        }
    }
}

extension UpdateFolder {
    func releaseReserve() throws {
        if unlinkat(fd, "reserve", 0) != 0 && errno != ENOENT { throw UpdateFault.access }
    }
}

extension UpdateSession {
    public func beforeFirstUse() throws {
        guard !startingUpdate else { return }
        let state = try storage.state()
        if state.lastBuild != source.running.build {
            try UpdateCopies(storage).save(UUID())
        } else if state.highest >= source.number {
            return
        }
        try storage.change {
            $0.lastBuild = source.running.build
            $0.highest = max($0.highest, source.number)
        }
    }
}
