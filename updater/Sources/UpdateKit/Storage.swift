import CryptoKit
import Darwin
import Foundation
#if compiler(<6.4)
import Removal
#endif

public enum UpdateFault: Error, Equatable, Sendable {
    case recovering, exchanging, bundleBusy
    case manual, access, changed, invalidArchive, signature, interrupted, network, cost, busy, startup, expired
}

package func checkUpdate(_ ok: Bool, _ failure: UpdateFault = .access) throws {
    if !ok { throw failure }
}

func hexDigest(_ data: Data) -> String {
    SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
}

package struct FileID: Codable, Equatable, Sendable {
    let volume: dev_t
    let inode: ino_t

    init(_ info: stat) {
        volume = info.st_dev
        inode = info.st_ino
    }
}

/// Directory operations stay relative to a held descriptor even when an ancestor is renamed.
package final class UpdateFolder: Sendable {
    let url: URL
    let fd: Int32
    let id: FileID

    init(_ url: URL, privateFolder: Bool = true) throws {
        let dir = open(url.path, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW_ANY)
        var info = stat()
        guard dir >= 0, fstat(dir, &info) == 0,
              !privateFolder || (info.st_uid == getuid() && info.st_mode & 0o077 == 0) else {
            if dir >= 0 { close(dir) }
            throw UpdateFault.access
        }
        (self.url, fd, id) = (url, dir, FileID(info))
    }

    deinit { close(fd) }

    package func check() throws {
        try checkUpdate(try UpdateFolder(url, privateFolder: false).id == id, .changed)
    }

    private func name(_ value: String) throws -> String {
        try checkUpdate(!value.isEmpty && value != "." && value != ".." && !value.contains("/") && !value.utf8.contains(0))
        return value
    }

    func child(_ entry: String, create: Bool = true, strict: Bool = true) throws -> UpdateFolder {
        let item = try name(entry)
        if create, mkdirat(fd, item, 0o700) != 0, errno != EEXIST { throw UpdateFault.access }
        let folder = try UpdateFolder(url.appending(path: item), privateFolder: strict)
        try checkUpdate(try identity(item) == folder.id, .changed)
        return folder
    }

    package func identity(_ entry: String) throws -> FileID? {
        var s = stat()
        if fstatat(fd, try name(entry), &s, AT_SYMLINK_NOFOLLOW) != 0 {
            if errno == ENOENT { return nil }
            throw UpdateFault.access
        }
        try checkUpdate(s.st_mode & S_IFMT != S_IFLNK, .changed)
        return FileID(s)
    }

    package func file(_ entry: String, _ flags: Int32 = O_RDONLY, strict: Bool = true) throws -> FileHandle {
        let file = openat(fd, try name(entry), flags | O_CLOEXEC | O_NOFOLLOW_ANY | O_NONBLOCK, 0o600)
        var s = stat()
        guard file >= 0, fstat(file, &s) == 0, s.st_mode & S_IFMT == S_IFREG,
              s.st_uid == getuid(), s.st_nlink == 1, !strict || s.st_mode & 0o077 == 0 else {
            if file >= 0 { close(file) }
            throw UpdateFault.access
        }
        return FileHandle(fileDescriptor: file, closeOnDealloc: true)
    }

    package func lock(_ entry: String, wait: Duration = .zero) throws -> FileHandle {
        let value = try file(entry, O_RDWR | O_CREAT)
        let end = SuspendingClock.now.advanced(by: wait)
        while flock(value.fileDescriptor, LOCK_EX | LOCK_NB) != 0 {
            try checkUpdate(errno == EWOULDBLOCK && SuspendingClock.now < end, .busy)
            Thread.sleep(forTimeInterval: 0.025)
        }
        return value
    }

    package func read<T: Decodable>(_ type: T.Type, _ entry: String) throws -> T? {
        guard try identity(entry) != nil else { return nil }
        let handle = try file(entry)
        guard let data = try handle.read(upToCount: 1_048_577), data.count <= 1_048_576 else { throw UpdateFault.changed }
        return try JSONDecoder().decode(type, from: data)
    }

    package func store<T: Encodable>(_ value: T, _ entry: String) throws {
        let data = try JSONEncoder().encode(value)
        try checkUpdate(data.count <= 1_048_576)
        let tmp = UUID().uuidString
        let handle = try file(tmp, O_WRONLY | O_EXCL | O_CREAT)
        defer { unlinkat(fd, tmp, 0) }
        try handle.write(contentsOf: data)
        try handle.synchronize()
        try checkUpdate(renameat(fd, tmp, fd, try name(entry)) == 0)
        try sync()
    }

    func sync() throws {
        try checkUpdate(fsync(fd) == 0)
        _ = fcntl(fd, F_FULLFSYNC)
    }

    package func discard(_ entry: String) throws {
        try check()
        guard try identity(entry) != nil else { return }
        try checkUpdate(removefileat(fd, entry, nil, UInt32(REMOVEFILE_RECURSIVE)) == 0)
    }
}

public struct UpdateVersion: Codable, Equatable, Sendable {
    public let version, build: String
    public init(_ version: String, _ build: String) {
        self.version = version
        self.build = build
    }
}

public struct PreviousApp: Codable, Equatable, Sendable {
    public let version: UpdateVersion
    public let until: Date
    public let bytes: Int64
    let slot: UpdateSlot
    let seal: BundleSeal
}

enum UpdateSlot: String, Codable { case first = "First", second = "Second" }

public struct UpdateState: Codable, Equatable, Sendable {
    public var automatic = true
    public var lastCheck: Date?
    public var lastAttempt: Date?
    public var skipped: String?
    public var declinedMove = false
    public internal(set) var failed: String?
    public internal(set) var highest = 0
    public internal(set) var previous: PreviousApp?
    public internal(set) var installed: UpdateRelease?
    public var notice: String?
    var lastBuild: String?
    var envelope: Data?
    var path: String?
    var pending: PendingUpdate?
    public init() {}
}

public final class UpdateStorage: Sendable {
    package let folder: UpdateFolder
    public var directory: URL { folder.url }

    public convenience init() throws {
        guard let home = getpwuid(getuid())?.pointee.pw_dir else { throw UpdateFault.access }
        let parent = try UpdateFolder(URL(filePath: String(cString: home)), privateFolder: false)
        let support = try parent.child(".hypergravity", strict: false)
        try self.init(folder: support.child("updates"))
    }

    init(folder: UpdateFolder) { self.folder = folder }

    public func state() throws -> UpdateState {
        try folder.check()
        return try folder.read(UpdateState.self, "state") ?? UpdateState()
    }

    @discardableResult
    public func change(_ edit: (inout UpdateState) throws -> Void) throws -> UpdateState {
        let lock = try folder.lock("writing", wait: .seconds(5))
        defer { try? lock.close() }
        var current = try state()
        try edit(&current)
        try folder.store(current, "state")
        return current
    }

    public func receive(_ envelope: Data, source: UpdateSource, now: Date = Date()) throws -> UpdateList {
        let list = try UpdateList.verify(envelope, keys: source.keys, highest: source.number, now: now)
        try change {
            try checkUpdate($0.pending == nil, .busy)
            guard list.number >= $0.highest else { throw ListError.replay }
            $0.highest = list.number
            $0.lastCheck = now
            $0.envelope = envelope
        }
        return list
    }

    package func forgetOffer() throws {
        try change {
            try checkUpdate($0.pending == nil, .busy)
            $0.envelope = nil
        }
        let lock = try folder.lock("receiving")
        defer { try? lock.close() }
        for name in ["partial", "resume"] { try folder.discard(name) }
    }

    public func offered(_ release: UpdateSource, manual: Bool = false) throws -> UpdateRelease? {
        let saved = try state()
        guard let data = saved.envelope else { return nil }
        let list = try UpdateList.verify(data, keys: release.keys, highest: max(saved.highest, release.number))
        let build = list.release.build
        guard manual || (saved.skipped != build && saved.failed != build) else { return nil }
        switch try list.offer(running: release.running.build, macOS: release.system, arch: release.arch) {
        case .update: return list.release
        case .current: return nil
        case .incompatible: throw UpdateFault.manual
        }
    }
}
