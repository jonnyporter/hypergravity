import Foundation

/// Files that Git does not know, in the thousands or very large: what a build, a download or an installation left in a
/// folder that Git was not told to ignore. Nobody wrote them by hand, and reading them after every change takes seconds.
/// So they are counted, and not read.
public struct FileHeaps: Sendable, Equatable {
    /// Below the root of the worktree, each with the number of files in it.
    public private(set) var folders: [String: Int] = [:]
    /// Very large files, and the ones beyond the limit that are in no folder.
    public private(set) var files: Set<String> = []

    /// Up to this many new files, and this much in them, everything is read.
    public static let mostFiles = 500
    public static let mostBytes: Int64 = 100_000_000

    /// Folders that tools fill. Their names only matter once there is too much.
    private static let filledByTools: Set<Substring> = [
        ".build", ".cache", ".dart_tool", ".gradle", ".mypy_cache", ".next", ".nuxt", ".pytest_cache", ".ruff_cache", ".svelte-kit", ".terraform", ".tox",
        ".turbo", ".venv", "DerivedData", "Pods", "__pycache__", "bower_components", "build", "coverage", "dist", "node_modules", "out", "target", "vendor",
        "venv",
    ]

    public init() {}

    public init(among untracked: some Sequence<String>, below root: String) {
        var left = untracked.filter { !$0.hasSuffix("/") }.sorted()
        if left.count > Self.mostFiles {
            left.removeAll { path in
                let parts = path.split(separator: "/")
                guard let index = parts.dropLast().firstIndex(where: Self.filledByTools.contains) else { return false }
                folders[parts[...index].joined(separator: "/"), default: 0] += 1
                return true
            }
            while left.count > Self.mostFiles, let folder = Self.largest(in: left) {
                let count = left.count
                left.removeAll { $0.hasPrefix(folder + "/") }
                folders[folder] = count - left.count
            }
            files.formUnion(left.dropFirst(Self.mostFiles))
            left = Array(left.prefix(Self.mostFiles))
        }
        var sizes: [(path: String, bytes: Int64)] = left.compactMap { path in
            var info = stat()
            return lstat("\(root)/\(path)", &info) == 0 ? (path, Int64(info.st_size)) : nil
        }
        var total = sizes.reduce(0) { $0 + $1.bytes }
        guard total > Self.mostBytes else { return }
        sizes.sort { ($0.bytes, $1.path) > ($1.bytes, $0.path) }
        for size in sizes where total > Self.mostBytes {
            total -= size.bytes
            files.insert(size.path)
        }
    }

    public var isEmpty: Bool { folders.isEmpty && files.isEmpty }
    public var count: Int { files.count + folders.values.reduce(0, +) }

    public func contains(_ path: String) -> Bool {
        if files.contains(path) { return true }
        guard !folders.isEmpty else { return false }
        var folder = path[...]
        while let slash = folder.lastIndex(of: "/") {
            folder = folder[..<slash]
            if folders[String(folder)] != nil { return true }
        }
        return false
    }

    /// The folder with the most files, as deep down as nearly all of them are still in it.
    private static func largest(in paths: [String]) -> String? {
        var perFolder: [Substring: Int] = [:]
        for path in paths {
            var folder = path[...]
            while let slash = folder.lastIndex(of: "/") {
                folder = folder[..<slash]
                perFolder[folder, default: 0] += 1
            }
        }
        let outer = perFolder.filter { !$0.key.contains("/") }.max { ($0.value, $1.key) < ($1.value, $0.key) }
        guard var (folder, count) = outer.map({ ($0.key, $0.value) }) else { return nil }
        let inside = perFolder.filter { $0.key.hasPrefix(folder + "/") && $0.value * 10 >= count * 9 }.sorted { $0.key.utf8.count < $1.key.utf8.count }
        for (inner, files) in inside where inner.hasPrefix(folder + "/") && files * 10 >= count * 9 { (folder, count) = (inner, files) }
        return String(folder)
    }
}
