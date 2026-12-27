import CryptoKit
import Foundation

/// The release uses ditto -c -k --norsrc --keepParent. Reject alternate paths,
/// special files and links before the first byte is extracted.
package enum UpdateArchive {
    package static func verify(_ archive: URL, release: UpdateRelease, into folder: URL,
                               team: String, mode: UpdateRequirement.Mode) throws {
        let rule = try UpdateRequirement.text(team: team, bundleID: UpdateSource.identifier, mode: mode)
        let file = try FileHandle(forReadingFrom: archive)
        defer { try? file.close() }
        try checkUpdate(mkdir(folder.path, 0o700) == 0)
        let app = try unpack(file, release: release, into: UpdateFolder(folder))
        _ = try AppPolicy(requirement: rule).check(app, expected: UpdateVersion(release.version, release.build))
    }

    static func unpack(_ input: FileHandle, release: UpdateRelease, into folder: UpdateFolder) throws -> URL {
        try checkUpdate(try input.seekToEnd() == release.size, .invalidArchive)
        try input.seek(toOffset: 0)
        var hash = SHA256()
        while let bytes = try input.read(upToCount: 1024 * 1024), !bytes.isEmpty { hash.update(data: bytes) }
        try checkUpdate(hash.finalize().map { String(format: "%02x", $0) }.joined() == release.sha256, .invalidArchive)
        try inspect(input, size: release.size)
        try folder.check()
        try input.seek(toOffset: 0)
        try ditto(["-x", "-k", "--norsrc", "--noqtn", "--noacl", "-", folder.url.path], input: input)
        try folder.check()
        try checkUpdate(try FileManager.default.contentsOfDirectory(atPath: folder.url.path) == ["Hypergravity.app"],
                        .invalidArchive)
        return try folder.child("Hypergravity.app", create: false, strict: false).url
    }

    static func ditto(_ arguments: [String], input: FileHandle = .nullDevice) throws {
        let task = Process()
        task.executableURL = URL(filePath: "/usr/bin/ditto")
        task.arguments = arguments
        task.environment = [:]
        task.standardInput = input
        task.standardOutput = FileHandle.nullDevice
        task.standardError = FileHandle.nullDevice
        try task.run()
        task.waitUntilExit()
        try checkUpdate(task.terminationStatus == 0, .access)
    }

    static func inspect(_ file: FileHandle, size: Int) throws {
        func read(_ at: Int, _ count: Int) throws -> [UInt8] {
            guard at >= 0, at + count <= size else { throw UpdateFault.invalidArchive }
            if count == 0 { return [] }
            try file.seek(toOffset: UInt64(at))
            guard let data = try file.read(upToCount: count), data.count == count else { throw UpdateFault.invalidArchive }
            return Array(data)
        }
        func word(_ b: [UInt8], _ i: Int) -> Int { Int(b[i]) + (Int(b[i + 1]) << 8) }
        func long(_ b: [UInt8], _ i: Int) -> Int { word(b, i) + (word(b, i + 2) << 16) }
        func extras(_ at: Int, _ count: Int) throws {
            let bytes = try read(at, count)
            var i = 0
            while i < count {
                guard i + 4 <= count, [0x5855, 0x5455, 0x7875].contains(word(bytes, i)) else {
                    throw UpdateFault.invalidArchive
                }
                i += 4 + word(bytes, i + 2)
            }
            try checkUpdate(i == count, .invalidArchive)
        }

        let end = try read(size - 22, 22)
        let count = word(end, 10), start = long(end, 16)
        guard long(end, 0) == 0x06054b50, long(end, 4) == 0, count > 0, count == word(end, 8),
              start + long(end, 12) == size - 22, word(end, 20) == 0 else { throw UpdateFault.invalidArchive }
        var local = 0, central = start, total = 0, names = Set<String>()
        for _ in 0..<count {
            let c = try read(central, 46), h = try read(local, 30)
            let n = word(c, 28), flags = word(c, 8), mode = word(c, 40)
            let length = long(c, 24), compressed = long(c, 20)
            let raw = try read(central + 46, n)
            guard long(c, 0) == 0x02014b50, long(h, 0) == 0x04034b50, long(c, 42) == local,
                  (1...1024).contains(n), word(h, 26) == n, try read(local + 30, n) == raw,
                  word(c, 34) == 0, flags & ~0x80e == 0, flags == word(h, 6),
                  [0, 8].contains(word(c, 10)), word(c, 10) == word(h, 8),
                  let name = String(bytes: raw, encoding: .utf8), name.hasPrefix("Hypergravity.app/"),
                  name.rangeOfCharacter(from: .controlCharacters.union(CharacterSet(charactersIn: ":\\"))) == nil
            else { throw UpdateFault.invalidArchive }
            let directory = name.hasSuffix("/")
            let key = directory ? String(name.dropLast()) : name
            guard !key.split(separator: "/", omittingEmptySubsequences: false).contains(where: { $0 == "." || $0 == ".." || $0.isEmpty }),
                  names.insert(key.lowercased()).inserted, mode & 0o7000 == 0,
                  mode & 0o170000 == (directory ? 0o040000 : 0o100000),
                  !directory || length == 0 else { throw UpdateFault.invalidArchive }
            try extras(local + 30 + n, word(h, 28))
            try extras(central + 46 + n, word(c, 30))
            central += 46 + n + word(c, 30) + word(c, 32)
            local += 30 + n + word(h, 28) + compressed
            if flags & 8 != 0 {
                let trailer = try read(local, 16)
                guard long(trailer, 0) == 0x08074b50, trailer[4..<16] == c[16..<28],
                      long(h, 18) == 0, long(h, 22) == 0 else { throw UpdateFault.invalidArchive }
                local += 16
            } else {
                try checkUpdate(h[14..<26] == c[16..<28], .invalidArchive)
            }
            total += length
            try checkUpdate(total <= 16 * 1024 * 1024 * 1024 && local <= start, .invalidArchive)
        }
        try checkUpdate(central == size - 22 && local == start, .invalidArchive)
    }
}
