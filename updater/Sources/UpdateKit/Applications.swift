import Darwin
import Foundation

extension UpdateSource {
    private var home: URL {
        URL(filePath: String(cString: getpwuid(getuid()).pointee.pw_dir))
    }

    public var supportFolder: URL { home.appending(path: ".hypergravity") }

    public var installed: Bool { applications() == nil }

    public var writable: Bool {
        guard let folder = try? UpdateFolder(location.deletingLastPathComponent(), privateFolder: false) else {
            return false
        }
        return faccessat(folder.fd, ".", W_OK, 0) == 0
    }

    public func applications() -> Applications? {
        Applications(source: self, system: URL(filePath: "/Applications"), personal: home.appending(path: "Applications"))
    }
}

/// A plan holds the exact destination shown to the person.
public struct Applications: Sendable {
    public enum Offer: Sendable, Equatable {
        case install, open(UpdateVersion), older, foreign
    }

    fileprivate let source: UpdateSource
    let folder: URL
    private let name = "Hypergravity.app"
    public var destination: URL { folder.appending(path: name, directoryHint: .isDirectory) }

    init(_ source: UpdateSource, parent: URL) {
        self.source = source
        folder = parent
    }

    init?(source: UpdateSource, system: URL, personal: URL) {
        let path = source.location.resolvingSymlinksInPath().standardizedFileURL.path
        for location in [system, personal] {
            let root = location.resolvingSymlinksInPath().standardizedFileURL.path
            if path.hasPrefix(root + "/") { return nil }
        }
        let preferred = FileManager.default.isWritableFile(atPath: system.path) && Self.directory(system) ? system : personal
        let other = preferred == system ? personal : system
        self.init(source, parent: Self.vacant(preferred) && !Self.vacant(other) ? other : preferred)
    }

    private static func vacant(_ folder: URL) -> Bool {
        var info = stat()
        return lstat(folder.appending(path: "Hypergravity.app").path, &info) != 0 && errno == ENOENT
    }

    private static func directory(_ url: URL) -> Bool {
        var info = stat()
        return lstat(url.path, &info) == 0 && info.st_mode & S_IFMT == S_IFDIR
    }

    public func offer() throws -> Offer {
        if Self.vacant(folder) { return .install }
        guard let parent = try? UpdateFolder(folder, privateFolder: false),
              (try? parent.identity(name)) != nil,
              (try? UpdateFolder(destination, privateFolder: false)) != nil else { return .foreign }
        try ProcessStamp.ensureFree(destination, except: [])
        guard let version = try? source.policy.version(source.policy.info(destination)),
              (try? source.policy.check(destination, expected: version)) != nil else { return .foreign }
        return try Build(version.build) < Build(source.running.build) ? .older : .open(version)
    }

    func prepare(_ choice: Offer) throws -> InstalledCopy {
        switch choice {
        case .open(let version):
            try checkUpdate(try Build(version.build) >= Build(source.running.build), .changed)
            try ProcessStamp.ensureFree(destination, except: [])
            let seal = try source.policy.check(destination, expected: version)
            return InstalledCopy(path: destination, version: version, seal: seal)
        case .install:
            try checkUpdate(Self.vacant(folder), .changed)
            return try install()
        case .older, .foreign: throw UpdateFault.changed
        }
    }

    @discardableResult
    func install(beforeCheck: (URL) throws -> Void = { _ in }) throws -> InstalledCopy {
        try beforeCheck(source.location)
        let seal = try source.policy.check(source.location, expected: source.running, hash: source.codeHash)
        func verify(_ path: URL) throws {
            try beforeCheck(path)
            try checkUpdate(try source.policy.check(path, expected: source.running) == seal, .changed)
        }
        let parent = try UpdateFolder(folder.deletingLastPathComponent(), privateFolder: false)
            .child(folder.lastPathComponent, strict: false)
        try checkUpdate(try parent.identity(name) == nil, .changed)
        let temp = ".hypergravity-update-\(getuid())-\(UUID())"
        let shelf = try parent.child(temp)
        defer { try? parent.discard(temp) }
        let input = shelf.url.appending(path: name)
        try UpdateArchive.ditto(["--clone", source.location.path, input.path])
        let copy = try UpdateFolder(input, privateFolder: false)
        try verify(input)
        try copy.check()
        try Self.clearQuarantine(input)
        try copy.check()
        try shelf.check()
        try parent.check()
        try checkUpdate(renameatx_np(shelf.fd, name, parent.fd, name, UInt32(RENAME_EXCL)) == 0)
        try parent.sync()
        try verify(destination)
        return InstalledCopy(path: destination, version: source.running, seal: seal)
    }

    // Only the private, verified copy of the already running app.
    private static func clearQuarantine(_ copy: URL) throws {
        func clear(_ url: URL) throws {
            let fd = open(url.path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW_ANY | O_NONBLOCK)
            try checkUpdate(fd >= 0)
            defer { close(fd) }
            var info = stat()
            try checkUpdate(fstat(fd, &info) == 0 && (info.st_mode & S_IFMT == S_IFDIR ||
                            (info.st_mode & S_IFMT == S_IFREG && info.st_nlink == 1)), .changed)
            try checkUpdate(fremovexattr(fd, "com.apple.quarantine", 0) == 0 || errno == ENOATTR)
        }
        try clear(copy)
        var failed = false
        guard let files = FileManager.default.enumerator(at: copy, includingPropertiesForKeys: [],
                                                         errorHandler: { _, _ in failed = true; return false }) else {
            throw UpdateFault.changed
        }
        for case let url as URL in files { try clear(url) }
        if failed { throw UpdateFault.changed }
    }
}

public struct InstalledCopy: Sendable {
    let path: URL
    fileprivate let version: UpdateVersion
    fileprivate let seal: BundleSeal
}

extension UpdateSession {
    public func installInApplications(_ plan: Applications, choice: Applications.Offer) throws -> InstalledCopy {
        let lock = try storage.folder.lock("exchange")
        defer { try? lock.close() }
        try checkUpdate(plan.source.location == source.location, .changed)
        return try plan.prepare(choice)
    }

    func checkForLaunch(_ copy: InstalledCopy) throws {
        try checkUpdate(try source.policy.check(copy.path, expected: copy.version) == copy.seal, .changed)
        try ProcessStamp.ensureFree(copy.path, except: [])
    }

    public func open(_ copy: InstalledCopy) throws {
        try checkForLaunch(copy)
        try relaunch(copy.path)
    }
}
