import Darwin
import Foundation

/// Install beside other apps without replacing an existing copy or following a destination link.
public struct Applications: Sendable {
    public enum Problem: Error { case unavailable, occupied, changed }

    public enum Status: Sendable { case available, installed, older, occupied }

    public let source: URL
    public let folder: URL
    public var destination: URL { folder.appending(path: "Hypergravity.app", directoryHint: .isDirectory) }

    public init?(source: URL, system: URL, personal: URL) {
        let path = source.resolvingSymlinksInPath().standardizedFileURL.path
        for location in [system, personal] {
            let root = location.resolvingSymlinksInPath().standardizedFileURL.path
            if path.hasPrefix(root + "/") { return nil }
        }
        self.source = source
        let preferred = FileManager.default.isWritableFile(atPath: system.path) && Self.directory(system) ? system : personal
        let other = preferred == system ? personal : system
        self.folder = Self.vacant(preferred) && !Self.vacant(other) ? other : preferred
    }

    private static func vacant(_ folder: URL) -> Bool {
        var info = stat()
        return lstat(folder.appending(path: "Hypergravity.app").path, &info) != 0 && errno == ENOENT
    }

    public func status(running: String, verifiedBuild: (URL) throws -> String) -> Status {
        guard !Self.vacant(folder) else { return .available }
        guard Self.directory(folder), Self.directory(destination) else { return .occupied }
        do {
            return try Build(verifiedBuild(destination)) < Build(running) ? .older : .installed
        } catch {
            return .occupied
        }
    }

    private static func directory(_ url: URL) -> Bool {
        var info = stat()
        return lstat(url.path, &info) == 0 && info.st_mode & S_IFMT == S_IFDIR
    }

    public func install(verify: (URL) throws -> Void) throws -> URL {
        try verify(source)
        let manager = FileManager.default
        if mkdir(folder.path, 0o755) != 0 && errno != EEXIST { throw Problem.unavailable }
        let parent = open(folder.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        guard parent >= 0 else { throw Problem.unavailable }
        defer { close(parent) }
        var info = stat()
        guard fstatat(parent, destination.lastPathComponent, &info, AT_SYMLINK_NOFOLLOW) != 0,
              errno == ENOENT else { throw Problem.occupied }
        let name = ".hypergravity-\(UUID().uuidString)"
        guard mkdirat(parent, name, 0o700) == 0 else { throw Problem.unavailable }
        let temp = folder.appending(path: name, directoryHint: .isDirectory)
        let copy = temp.appending(path: destination.lastPathComponent, directoryHint: .isDirectory)
        let staging = openat(parent, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        guard staging >= 0 else { throw Problem.changed }
        defer {
            if Self.same(staging, temp) { try? manager.removeItem(at: temp) }
            close(staging)
        }
        guard Self.same(staging, temp) else { throw Problem.changed }
        try manager.copyItem(at: source, to: copy)
        try verify(copy)
        try Self.clearQuarantine(copy)
        guard Self.same(parent, folder), Self.same(staging, temp) else { throw Problem.changed }
        let app = destination.lastPathComponent
        guard renameatx_np(staging, app, parent, app, UInt32(RENAME_EXCL)) == 0 else {
            throw errno == EEXIST ? Problem.occupied : Problem.unavailable
        }
        try verify(destination)
        return destination
    }

    // Only the private, verified copy of the already running app.
    private static func clearQuarantine(_ copy: URL) throws {
        func clear(_ url: URL) throws {
            guard removexattr(url.path, "com.apple.quarantine", XATTR_NOFOLLOW) == 0 || errno == ENOATTR else {
                throw Problem.changed
            }
        }
        try clear(copy)
        var failed = false
        guard let files = FileManager.default.enumerator(at: copy, includingPropertiesForKeys: [],
                                                         errorHandler: { _, _ in failed = true; return false }) else {
            throw Problem.changed
        }
        for case let url as URL in files { try clear(url) }
        if failed { throw Problem.changed }
    }

    private static func same(_ fd: Int32, _ url: URL) -> Bool {
        var a = stat(), b = stat()
        return fstat(fd, &a) == 0 && lstat(url.path, &b) == 0 && a.st_dev == b.st_dev && a.st_ino == b.st_ino
    }
}
