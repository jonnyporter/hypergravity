import CryptoKit
import Darwin
import Foundation
import Security

public struct UpdateSource: Sendable {
    public static let identifier = "net.oovra.hypergravity.mac"
    public let url: URL
    public let keys: [String: Data]
    public let running: UpdateVersion
    let number: Int
    let codeHash: Data?
    let policy: AppPolicy
    let location: URL

    var system: String {
        let v = ProcessInfo.processInfo.operatingSystemVersion
        return "\(v.majorVersion).\(v.minorVersion).\(v.patchVersion)"
    }

    var arch: String {
        #if arch(arm64)
        "arm64"
        #else
        "x86_64"
        #endif
    }

    /// Read only the signed dictionary. No preferences, launch arguments or environment.
    public static func current() -> Self? {
        guard Bundle.main.object(forInfoDictionaryKey: "HGUpdateKeys") != nil else { return nil }
        return try? attached(to: Bundle.main.bundleURL, pid: getpid())
    }

    static func attached(to app: URL, pid: pid_t) throws -> Self {
        let team = try AppPolicy.team(of: pid)
        let policy = AppPolicy(requirement: try UpdateRequirement.text(team: team, bundleID: identifier))
        try checkUpdate(ProcessStamp.path(pid) == app.appending(path: "Contents/MacOS/Hypergravity").path, .signature)
        var live: SecCode?, rule: SecRequirement?
        guard SecRequirementCreateWithString(policy.requirement as CFString, [], &rule) == errSecSuccess, let rule,
              SecCodeCopyGuestWithAttributes(nil, [kSecGuestAttributePid: pid] as CFDictionary, [], &live) == errSecSuccess,
              let live, SecCodeCheckValidity(live, .noNetworkAccess, rule) == errSecSuccess else { throw UpdateFault.signature }
        var file: SecStaticCode?, facts: CFDictionary?
        guard SecCodeCopyStaticCode(live, [], &file) == errSecSuccess, let file,
              SecCodeCopySigningInformation(file, SecCSFlags(rawValue: kSecCSSigningInformation), &facts) == errSecSuccess,
              let signed = facts as? [String: Any],
              let hash = signed[kSecCodeInfoUnique as String] as? Data, !hash.isEmpty,
              let info = signed[kSecCodeInfoPList as String] as? [String: Any]
        else { throw UpdateFault.signature }
        let version = try policy.version(info)
        guard let address = info["HGUpdateURL"] as? String, let url = UpdateRelease.secureURL(address),
              let number = info["HGUpdateNumber"] as? Int, number > 0,
              let entries = info["HGUpdateKeys"] as? [String: String],
              Set(entries.keys) == ["active", "spare"] else { throw UpdateFault.manual }
        let keys = try entries.mapValues { text -> Data in
            guard let key = Data(base64Encoded: text), key.count == 32,
                  key.base64EncodedString() == text, key.contains(where: { $0 != 0 }) else { throw UpdateFault.manual }
            return key
        }
        try checkUpdate(keys["active"] != keys["spare"], .manual)
        return Self(url: url, keys: keys, running: version, number: number, codeHash: hash, policy: policy, location: app)
    }
}

struct AppPolicy: Sendable {
    let requirement: String

    /// The installed copy was already approved. Keep the exact seal, Developer ID
    /// and Apple chain, even if its notarization ticket is no longer available.
    var restoration: Self {
        let ticket = " and notarized"
        guard requirement.hasSuffix(ticket) else { return self }
        return Self(requirement: String(requirement.dropLast(ticket.count)))
    }

    static func team(of pid: pid_t) throws -> String {
        var code: SecCode?, file: SecStaticCode?, facts: CFDictionary?
        let local = SecCSFlags.noNetworkAccess
        guard pid > 1,
              SecCodeCopyGuestWithAttributes(nil, [kSecGuestAttributePid: pid] as CFDictionary, [], &code) == errSecSuccess,
              let code, SecCodeCheckValidity(code, local, nil) == errSecSuccess,
              SecCodeCopyStaticCode(code, [], &file) == errSecSuccess, let file,
              SecCodeCopySigningInformation(file, SecCSFlags(rawValue: kSecCSSigningInformation), &facts) == errSecSuccess,
              let team = (facts as? [String: Any])?[kSecCodeInfoTeamIdentifier as String] as? String,
              !team.isEmpty else { throw UpdateFault.signature }
        return team
    }

    func info(_ app: URL, hash: Data? = nil) throws -> [String: Any] {
        var code: SecStaticCode?, rule: SecRequirement?, facts: CFDictionary?
        let options = kSecCSStrictValidate | kSecCSCheckNestedCode | kSecCSCheckAllArchitectures
            | SecCSFlags.noNetworkAccess.rawValue | kSecCSRestrictSymlinks | kSecCSRestrictSidebandData
        guard SecRequirementCreateWithString(requirement as CFString, [], &rule) == errSecSuccess, let rule,
              SecStaticCodeCreateWithPath(app as CFURL, [], &code) == errSecSuccess, let code,
              SecStaticCodeCheckValidity(code, SecCSFlags(rawValue: options), rule) == errSecSuccess,
              SecCodeCopySigningInformation(code, SecCSFlags(rawValue: kSecCSSigningInformation), &facts) == errSecSuccess,
              let signed = facts as? [String: Any],
              hash == nil || signed[kSecCodeInfoUnique as String] as? Data == hash,
              let info = signed[kSecCodeInfoPList as String] as? [String: Any]
        else { throw UpdateFault.signature }
        return info
    }

    func version(_ info: [String: Any]) throws -> UpdateVersion {
        guard info["CFBundleIdentifier"] as? String == UpdateSource.identifier,
              info["CFBundleExecutable"] as? String == "Hypergravity",
              let version = info["CFBundleShortVersionString"] as? String,
              let build = info["CFBundleVersion"] as? String else { throw UpdateFault.signature }
        _ = try Build(version)
        _ = try Build(build)
        return UpdateVersion(version, build)
    }

    func check(_ app: URL, expected: UpdateVersion, hash: Data? = nil) throws -> BundleSeal {
        let folder = try UpdateFolder(app, privateFolder: false)
        let tree = try BundleSeal(folder)
        try checkUpdate(try version(info(app, hash: hash)) == expected, .signature)
        try folder.check()
        return tree
    }
}

/// Also bind names, contents and modes that a resource envelope might omit.
struct BundleSeal: Codable, Equatable, Sendable {
    let digest: Data
    let bytes: Int64

    init(_ directory: UpdateFolder) throws {
        let root = directory.url
        var failure: Error?
        guard let walk = FileManager.default.enumerator(at: root, includingPropertiesForKeys: [],
                                                        errorHandler: { _, error in failure = error; return false })
        else { throw UpdateFault.access }
        let files = (walk.allObjects as? [URL]) ?? []
        if let failure { throw failure }
        try checkUpdate(!files.isEmpty && files.count <= 150_000, .signature)
        var hash = SHA256()
        var total: Int64 = 0
        for item in files.sorted(by: { $0.path.utf8.lexicographicallyPrecedes($1.path.utf8) }) {
            var s = stat()
            try checkUpdate(lstat(item.path, &s) == 0 && s.st_dev == directory.id.volume, .changed)
            let kind = s.st_mode & S_IFMT
            try checkUpdate(kind == S_IFDIR || (kind == S_IFREG && s.st_nlink == 1), .signature)
            let relative = item.path.utf8.dropFirst(root.path.utf8.count)
            hash.update(data: Data(relative))
            hash.update(data: Data("\0\(s.st_mode):\(kind == S_IFDIR ? 0 : s.st_size)\0".utf8))
            if kind == S_IFDIR { continue }
            let fd = open(item.path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW_ANY | O_NONBLOCK)
            try checkUpdate(fd >= 0)
            let file = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
            defer { try? file.close() }
            var after = stat()
            try checkUpdate(fstat(fd, &after) == 0 && FileID(s) == FileID(after), .changed)
            var count: Int64 = 0
            while let chunk = try file.read(upToCount: 1024 * 1024), !chunk.isEmpty {
                hash.update(data: chunk)
                count += Int64(chunk.count)
            }
            try checkUpdate(count == s.st_size, .changed)
            total += count
        }
        digest = Data(hash.finalize())
        bytes = total
    }
}
