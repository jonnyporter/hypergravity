import CryptoKit
import Foundation

public enum ListError: Error {
    case invalid, signature, manual, replay
}

public struct Build: Comparable, Sendable {
    private let parts: [UInt64]

    public init(_ text: String) throws {
        let fields = text.split(separator: ".", omittingEmptySubsequences: false)
        guard (1...3).contains(fields.count), text.utf8.count <= 40 else { throw ListError.invalid }
        var values = try fields.map { field in
            guard field.utf8.allSatisfy({ (48...57).contains($0) }), let value = UInt64(field) else {
                throw ListError.invalid
            }
            return value
        }
        while values.last == 0 { values.removeLast() }
        guard !values.isEmpty else { throw ListError.invalid }
        parts = values
    }

    public static func < (lhs: Build, rhs: Build) -> Bool {
        lhs.parts.lexicographicallyPrecedes(rhs.parts)
    }
}

public enum UpdateRequirement {
    public enum Mode: Sendable { case release, development, adHoc }

    public static func text(team: String, bundleID: String, mode: Mode = .release) throws -> String {
        guard bundleID.wholeMatch(of: /[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+/) != nil else { throw ListError.invalid }
        let id = "identifier \"\(bundleID)\""
        if mode == .adHoc, team.isEmpty { return id }
        guard team.wholeMatch(of: /[A-Z0-9]{10}/) != nil else { throw ListError.invalid }
        let identity = id + " and anchor apple generic and certificate leaf[subject.OU] = \"\(team)\""
        guard mode != .adHoc else { throw ListError.invalid }
        if mode == .development { return identity }
        return identity + " and certificate 1[field.1.2.840.113635.100.6.2.6] exists"
            + " and certificate leaf[field.1.2.840.113635.100.6.1.13] exists and notarized"
    }
}

public struct UpdateRelease: Codable, Equatable, Sendable {
    public let version, build, macos: String
    public let arch: [String]
    public let url: String
    public let size: Int
    public let sha256: String
    public let notes: [String: [String]]
    public let important: Bool

    public init(version: String, build: String, macos: String, arch: [String], url: String,
                size: Int, sha256: String, notes: [String: [String]], important: Bool) {
        self.version = version
        self.build = build
        self.macos = macos
        self.arch = arch
        self.url = url
        self.size = size
        self.sha256 = sha256
        self.notes = notes
        self.important = important
    }

    public static func secureURL(_ text: String) -> URL? {
        guard let u = URLComponents(string: text, encodingInvalidCharacters: false),
              u.scheme?.lowercased() == "https", let host = u.host, !host.isEmpty,
              u.user == nil, u.password == nil, u.fragment == nil, u.port == nil || u.port == 443,
              let encodedHost = u.percentEncodedHost else { return nil }
        let authority = text.dropFirst(8).prefix(while: { $0 != "/" && $0 != "?" })
        guard authority == encodedHost || authority == encodedHost + ":443" else { return nil }
        return u.url
    }

    func validate() throws {
        _ = try Build(version)
        _ = try Build(build)
        _ = try Build(macos)
        guard !arch.isEmpty, arch.allSatisfy({ ["arm64", "x86_64"].contains($0) }),
              Self.secureURL(url) != nil, (1...4_294_967_296).contains(size),
              sha256.wholeMatch(of: /[0-9a-f]{64}/) != nil else { throw ListError.invalid }
        for (language, lines) in notes {
            guard language.wholeMatch(of: /[A-Za-z0-9-]{1,35}/) != nil, lines.count <= 12 else { throw ListError.invalid }
            for line in lines {
                guard line.unicodeScalars.count <= 200,
                      line.rangeOfCharacter(from: .controlCharacters.union(.newlines)) == nil else {
                    throw ListError.invalid
                }
            }
        }
    }
}

public struct UpdateList: Codable, Sendable {
    public static let limit = 256 * 1024
    private static let domain = Data("net.oovra.hypergravity.updates.v1\n".utf8)
    private static let identifier = "net.oovra.hypergravity.mac.updates"
    public let kind: String
    public let format, number: Int
    public let made: String
    public let release: UpdateRelease

    public init(number: Int, made: Date = Date(), release: UpdateRelease) {
        self.kind = Self.identifier
        self.format = 1
        self.number = number
        self.made = ISO8601DateFormatter().string(from: made)
        self.release = release
    }

    private struct Signature: Codable {
        let key: String
        let signature: String
    }

    private struct Envelope: Codable {
        let list: String
        let signatures: [Signature]
    }

    private struct Header: Decodable {
        let kind: String
        let format: Int
    }

    private func validate(now: Date) throws {
        let clock = ISO8601DateFormatter()
        guard kind == Self.identifier, format == 1, number > 0,
              let date = clock.date(from: made), clock.string(from: date) == made,
              date.timeIntervalSince(now) <= 2 * 24 * 3600 else { throw ListError.invalid }
        try release.validate()
    }

    public func signed(by keys: [String: Curve25519.Signing.PrivateKey]) throws -> Data {
        try validate(now: Date())
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        let bytes = try encoder.encode(self)
        let signatures = try keys.sorted { $0.key < $1.key }.map { id, key in
            guard !id.isEmpty else { throw ListError.invalid }
            return Signature(key: id, signature: try key.signature(for: Self.domain + bytes).base64EncodedString())
        }
        let result = try encoder.encode(Envelope(list: bytes.base64EncodedString(), signatures: signatures))
        guard (1...8).contains(keys.count), result.count <= Self.limit else { throw ListError.invalid }
        return result
    }

    public static func verify(_ data: Data, keys: [String: Data], highest: Int = 0, now: Date = Date()) throws -> Self {
        let wrapper = try StrictJSON.read(Envelope.self, from: data)
        guard let bytes = Data(base64Encoded: wrapper.list), bytes.base64EncodedString() == wrapper.list,
              (1...8).contains(wrapper.signatures.count) else { throw ListError.invalid }
        let message = domain + bytes
        var valid = false
        var seen = Set<String>()
        for item in wrapper.signatures {
            guard !item.key.isEmpty, seen.insert(item.key).inserted,
                  let sig = Data(base64Encoded: item.signature), sig.count == 64,
                  sig.base64EncodedString() == item.signature else { throw ListError.invalid }
            if let raw = keys[item.key] {
                let key = try Curve25519.Signing.PublicKey(rawRepresentation: raw)
                // An older installation may know a different key under the active name.
                if key.isValidSignature(sig, for: message) { valid = true }
            }
        }
        guard valid else { throw ListError.signature }
        let header = try StrictJSON.read(Header.self, from: bytes)
        guard header.kind == identifier else { throw ListError.invalid }
        guard header.format == 1 else { throw ListError.manual }
        let list = try JSONDecoder().decode(Self.self, from: bytes)
        try list.validate(now: now)
        guard list.number >= highest else { throw ListError.replay }
        return list
    }

    public enum Offer: Sendable { case update, current, incompatible }

    /// Save the verified number before deciding whether to show this release.
    public func offer(running: String, macOS: String, arch: String) throws -> Offer {
        guard try Build(release.build) > Build(running) else { return .current }
        guard try Build(release.macos) <= Build(macOS), release.arch.contains(arch) else { return .incompatible }
        return .update
    }
}
