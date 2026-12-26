import Foundation
import Testing
@testable import Shared

private struct SecretPathVector: Decodable {
    let path: String
    let isEnv: Bool
    let isSecret: Bool

    enum CodingKeys: String, CodingKey {
        case path
        case isEnv = "is_env"
        case isSecret = "is_secret"
    }
}

private func loadSecretPathVectors() throws -> [SecretPathVector] {
    let url = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent()
        .appendingPathComponent("secret_paths.json")
    return try JSONDecoder().decode([SecretPathVector].self, from: Data(contentsOf: url))
}

private func makeBase64URLKey(_ byte: UInt8) -> String {
    Data(repeating: byte, count: 32)
        .base64EncodedString()
        .replacingOccurrences(of: "+", with: "-")
        .replacingOccurrences(of: "/", with: "_")
        .replacingOccurrences(of: "=", with: "")
}

struct GlanceLinkParserTests {
    @Test func secretPathMatchesSharedVectors() throws {
        let vectors = try loadSecretPathVectors()
        #expect(vectors.count >= 80)
        for vector in vectors {
            #expect(SecretPath.looksLikeEnv(vector.path) == vector.isEnv, "env mismatch for \(vector.path)")
            #expect(SecretPath.isSecret(vector.path) == vector.isSecret, "secret mismatch for \(vector.path)")
        }
    }

    @Test func parsesPairLinksAndRejectsMalformedOnes() {
        let modern = "hypergravity://pair?lan=http%3A%2F%2F127.0.0.1%3A8765&mac=abc&invite=def"
        let legacyScheme = "museremote://pair?lan=http://127.0.0.1:8765&mac=abc&invite=def"
        let oldMac = "hypergravity://pair?lan=http://127.0.0.1:8765&token=legacy"
        for raw in [modern, legacyScheme, oldMac, "HYPERGRAVITY://PAIR/?mac=abc&invite=def"] {
            guard case let .pair(url)? = GlanceDeepLink.parse(raw) else {
                Issue.record("Expected pair link for \(raw)")
                continue
            }
            #expect(url.host?.lowercased() == "pair")
        }

        let rejected = [
            "hypergravity://pair",
            "hypergravity://pair?",
            "hypergravity://pair/extra?mac=abc",
            "hypergravity://pair?mac=abc&MAC=def",
            "hypergravity://pair?mac=abc&%6dac=def",
            "hypergravity://pair?mac=abc#frag",
            "hypergravity://user@pair?mac=abc",
            "hypergravity://pair:8080?mac=abc",
            "hypergravity://pair?mac=abc%00",
            "hypergravity://pair?mac=abc%E2%80%AE",
            "museremote://session/s1",
            "museremote://project?path=%2FUsers%2Fsam%2Fapp",
            "museremote://new?prompt=hi",
            "museremote://decisions",
        ]
        for raw in rejected {
            #expect(GlanceDeepLink.parse(raw) == nil, "Expected nil for \(raw)")
        }
    }

    @Test func parsesProjectLinksAndRejectsUnsafeOnes() {
        let cases: [(String, String)] = [
            ("hypergravity://project?path=%2FUsers%2Fsam%2Fharbor-api", "/Users/sam/harbor-api"),
            ("HYPERGRAVITY://PROJECT/?PATH=%2FUsers%2Fsam%2Fc%2B%2B&source=hyg", "/Users/sam/c++"),
            ("hypergravity://project?path=%2FUsers%2Fsam%2Fencoded%2F%252Fliteral", "/Users/sam/encoded/%2Fliteral"),
        ]
        for (raw, expected) in cases {
            #expect(GlanceDeepLink.parse(raw) == .project(path: expected))
        }

        let rejected = [
            "hypergravity://project",
            "hypergravity://project?path=",
            "hypergravity://project?path=relative/app",
            "hypergravity://project?path=%2Fa&path=%2Fb",
            "hypergravity://project?path=%2Fa&PATH=%2Fb",
            "hypergravity://project?path=%2FUsers%2Fsam%2F..%2Fetc",
            "hypergravity://project?path=%2FUsers%2Fsam%2F.%2Fapp",
            "hypergravity://project?path=%2FUsers%2Fsam%2F.GIT",
            "hypergravity://project?path=%2FUsers%2Fsam%5Cfoo",
            "hypergravity://project?path=%2Fa&source=%C0%AF",
            "hypergravity://project/extra?path=%2Fa",
            "hypergravity://project?path=%2Fa#frag",
            "hypergravity://project?path=%2Fa%0A",
            "hypergravity://project?path=%2Fa%00",
            "hypergravity://project?path=%2Fa%E2%80%AE",
            "hypergravity://project?path=%2Fa%E2%80%8B",
            "hypergravity://user@project?path=%2Fa",
            "hypergravity://project:99?path=%2Fa",
            "https://example.com/project?path=%2Fa",
        ]
        #expect(GlanceDeepLink.parse("hypergravity://project?path=%2F") == .project(path: "/"))
        #expect(GlanceDeepLink.parse("hypergravity://project?path=%2FUsers%2Fsam%2Fapp%2F") == .project(path: "/Users/sam/app/"))
        for raw in rejected {
            #expect(GlanceDeepLink.parse(raw) == nil, "Expected nil for \(raw)")
        }
    }

    @Test func parsesSessionMessageFileAndSecretLinks() {
        #expect(GlanceDeepLink.parse("hypergravity://session") == .sessionList)
        #expect(GlanceDeepLink.parse("hypergravity://session/") == .sessionList)
        #expect(GlanceDeepLink.parse("hypergravity://session/550e8400-e29b-41d4-a716-446655440000") == .session(id: "550e8400-e29b-41d4-a716-446655440000"))
        #expect(GlanceDeepLink.parse("hypergravity://session/s1?message=msg_42") == .session(id: "s1", messageID: "msg_42"))
        #expect(GlanceDeepLink.parse("hypergravity://session/s1?file=src/app.swift&line=42") == .session(id: "s1", file: .file(path: "src/app.swift", line: 42)))
        #expect(GlanceDeepLink.parse("hypergravity://session/s1?file=src%2Ffoo%20bar.swift") == .session(id: "s1", file: .file(path: "src/foo bar.swift", line: nil)))
        #expect(GlanceDeepLink.parse("hypergravity://session/s1?file=.env.example&line=2") == .session(id: "s1", file: .file(path: ".env.example", line: 2)))
        #expect(GlanceDeepLink.parse("hypergravity://session/s1?file=src/github.swift") == .session(id: "s1", file: .file(path: "src/github.swift", line: nil)))
        #expect(GlanceDeepLink.parse("hypergravity://session/s1?file=.gitignore") == .session(id: "s1", file: .file(path: ".gitignore", line: nil)))

        // Secret paths always route to `.secret` without a line number.
        #expect(GlanceDeepLink.parse("hypergravity://session/s1?file=web/.env&line=3") == .session(id: "s1", file: .secret(path: "web/.env")))
        #expect(GlanceDeepLink.parse("hypergravity://session/s1?file=.ENV") == .session(id: "s1", file: .secret(path: ".ENV")))
        #expect(GlanceDeepLink.parse("hypergravity://session/s1?file=%2Eenv.production") == .session(id: "s1", file: .secret(path: ".env.production")))
        #expect(GlanceDeepLink.parse("hypergravity://session/s1?file=config%2Fid_ed25519") == .session(id: "s1", file: .secret(path: "config/id_ed25519")))
        #expect(GlanceDeepLink.parse("hypergravity://session/s1?file=certs/server.pem") == .session(id: "s1", file: .secret(path: "certs/server.pem")))

        let rejected = [
            "hypergravity://session?foo=bar",
            "hypergravity://session/s1?",
            "hypergravity://session/s1/",
            "hypergravity://session/s1/extra",
            "hypergravity://session/..",
            "hypergravity://session/%2e%2e",
            "hypergravity://session/%252e%252e",
            "hypergravity://session/.GIT",
            "hypergravity://session/s1?file=a.swift&FILE=b.swift",
            "hypergravity://session/s1?file=a.swift&%66ile=b.swift",
            "hypergravity://session/s1?message=m1&MESSAGE=m2",
            "hypergravity://session/s1?file=a.swift&line=1&LINE=2",
            "hypergravity://session/s1?message=m1&file=a.swift",
            "hypergravity://session/s1?message=m1&line=1",
            "hypergravity://session/s1?message=..",
            "hypergravity://session/s1?message=.",
            "hypergravity://session/s1?message=.GIT",
            "hypergravity://session/s1?message=a%2Fb",
            "hypergravity://session/s1?message=a%5Cb",
            "hypergravity://session/s1?message=%252e%252e",
            "hypergravity://session/s1?line=1",
            "hypergravity://session/s1?file=",
            "hypergravity://session/s1?message=",
            "hypergravity://session/s1?file=a.swift&unknown=1",
            "hypergravity://session/s1?file=a.swift&line=0",
            "hypergravity://session/s1?file=a.swift&line=-3",
            "hypergravity://session/s1?file=a.swift&line=+3",
            "hypergravity://session/s1?file=a.swift&line=abc",
            "hypergravity://session/s1?file=a.swift&line=",
            "hypergravity://session/s1?file=%252e%252e%252fetc%252fpasswd",
            "hypergravity://session/s1?file=%252e%252e/secret",
            "hypergravity://session/s1?file=src%252Fapp.swift",
            "hypergravity://session/s1?file=%255capp.swift",
            "hypergravity://session/s1?file=%25%32%65",
            "hypergravity://session/s1?file=%2525",
            "hypergravity://session/s1?file=%2e%2e/secret",
            "hypergravity://session/s1?file=%2e%2e%2fsecret",
            "hypergravity://session/s1?file=src%2f..%2fsecret",
            "hypergravity://session/s1?file=%2fetc%2fpasswd",
            "hypergravity://session/s1?file=/etc/passwd",
            "hypergravity://session/s1?file=src\\app.swift",
            "hypergravity://session/s1?file=src%5Capp.swift",
            "hypergravity://session/s1?file=..%5Csecret",
            "hypergravity://session/s1?file=.",
            "hypergravity://session/s1?file=..",
            "hypergravity://session/s1?file=./a.swift",
            "hypergravity://session/s1?file=a/./b.swift",
            "hypergravity://session/s1?file=a/../b.swift",
            "hypergravity://session/s1?file=a//b.swift",
            "hypergravity://session/s1?file=a/b/",
            "hypergravity://session/s1?file=.git",
            "hypergravity://session/s1?file=.git/config",
            "hypergravity://session/s1?file=.GIT/config",
            "hypergravity://session/s1?file=sub/.Git/HEAD",
            "hypergravity://session/s1?file=src%2F.GIT%2Fconfig",
            "hypergravity://session/s1?file=a%2",
            "hypergravity://session/s1?file=a%ZZb",
            "hypergravity://session/s1?file=%C0%AFetc%C0%AFpasswd",
            "hypergravity://session/s1?file=a%00.swift",
            "hypergravity://session/s1?file=a%0Ab.swift",
            "hypergravity://session/s1?file=a%0Db.swift",
            "hypergravity://session/s1?file=a%09b.swift",
            "hypergravity://session/s1?file=a%1Bb.swift",
            "hypergravity://session/s1?file=a%E2%80%AEb.swift",
            "hypergravity://session/s1?file=a%E2%80%8Bb.swift",
            "hypergravity://session/s1?file=a%EF%BB%BFb.swift",
            "hypergravity://session/s1?file=a%E2%81%A6b.swift",
            "hypergravity://session/s1?file=a%D8%9Cb.swift",
            "hypergravity://session/s1?file=a.swift#frag",
            "hypergravity://user@session/s1",
            "hypergravity://session:123/s1",
        ]
        for raw in rejected {
            #expect(GlanceDeepLink.parse(raw) == nil, "Expected nil for \(raw)")
        }
    }

    @Test func resolveFileTargetChecksCanonicalContainmentAndSymlinks() throws {
        let fm = FileManager.default
        let base = fm.temporaryDirectory.appendingPathComponent("hg-deeplink-\(UUID().uuidString)", isDirectory: true)
        let workspace = base.appendingPathComponent("ws", isDirectory: true)
        let sibling = base.appendingPathComponent("ws2", isDirectory: true)
        defer { try? fm.removeItem(at: base) }

        try fm.createDirectory(at: workspace.appendingPathComponent("src", isDirectory: true), withIntermediateDirectories: true)
        try fm.createDirectory(at: workspace.appendingPathComponent(".git", isDirectory: true), withIntermediateDirectories: true)
        try fm.createDirectory(at: sibling, withIntermediateDirectories: true)

        try Data("let x = 1\n".utf8).write(to: workspace.appendingPathComponent("src/app.swift"))
        try Data("KEY=secret\n".utf8).write(to: workspace.appendingPathComponent(".env"))
        try Data("[core]\n".utf8).write(to: workspace.appendingPathComponent(".git/config"))
        try Data("outside\n".utf8).write(to: sibling.appendingPathComponent("secret.txt"))

        try fm.createSymbolicLink(
            atPath: workspace.appendingPathComponent("escape.txt").path,
            withDestinationPath: sibling.appendingPathComponent("secret.txt").path
        )
        try fm.createSymbolicLink(
            atPath: workspace.appendingPathComponent("notes.md").path,
            withDestinationPath: ".env"
        )
        try fm.createSymbolicLink(
            atPath: workspace.appendingPathComponent("gitlink").path,
            withDestinationPath: ".git/config"
        )
        try fm.createSymbolicLink(
            atPath: workspace.appendingPathComponent("alias.swift").path,
            withDestinationPath: "src/app.swift"
        )
        try fm.createSymbolicLink(
            atPath: workspace.appendingPathComponent("dangling-escape.txt").path,
            withDestinationPath: sibling.appendingPathComponent("new.txt").path
        )
        try fm.createSymbolicLink(
            atPath: workspace.appendingPathComponent("dangling-env.md").path,
            withDestinationPath: "missing.env"
        )
        try fm.createSymbolicLink(
            atPath: workspace.appendingPathComponent("dangling-git").path,
            withDestinationPath: ".git/hook"
        )
        try fm.createSymbolicLink(
            atPath: workspace.appendingPathComponent("loop-a").path,
            withDestinationPath: "loop-b"
        )
        try fm.createSymbolicLink(
            atPath: workspace.appendingPathComponent("loop-b").path,
            withDestinationPath: "loop-a"
        )

        #expect(GlanceDeepLink.resolveFileTarget("src/app.swift", line: 1, in: workspace.path) == .file(path: "src/app.swift", line: 1))
        #expect(GlanceDeepLink.resolveFileTarget("alias.swift", line: 4, in: workspace.path) == .file(path: "src/app.swift", line: 4))
        #expect(GlanceDeepLink.resolveFileTarget(".env", line: 1, in: workspace.path) == .secret(path: ".env"))
        #expect(GlanceDeepLink.resolveFileTarget("notes.md", line: 1, in: workspace.path) == .secret(path: ".env"))
        #expect(GlanceDeepLink.resolveFileTarget("dangling-env.md", line: 1, in: workspace.path) == .secret(path: "missing.env"))
        #expect(GlanceDeepLink.resolveFileTarget("escape.txt", line: 1, in: workspace.path) == nil)
        #expect(GlanceDeepLink.resolveFileTarget("dangling-escape.txt", line: 1, in: workspace.path) == nil)
        #expect(GlanceDeepLink.resolveFileTarget("gitlink", line: 1, in: workspace.path) == nil)
        #expect(GlanceDeepLink.resolveFileTarget("dangling-git", line: 1, in: workspace.path) == nil)
        #expect(GlanceDeepLink.resolveFileTarget("loop-a", line: 1, in: workspace.path) == nil)
        #expect(GlanceDeepLink.resolveFileTarget("../ws2/secret.txt", line: 1, in: workspace.path) == nil)
        #expect(GlanceDeepLink.resolveFileTarget(".GIT/config", line: 1, in: workspace.path) == nil)
        #expect(GlanceDeepLink.resolveFileTarget("src/app.swift", line: 1, in: "relative/ws") == nil)
        #expect(GlanceDeepLink.resolveFileTarget("etc/passwd", line: 1, in: "/") == nil)
    }

    @Test func parsesNewPromptStripsRightsAndCapsFields() {
        let droppedQuery = GlanceDeepLink.droppedNewKeys.sorted()
            .map { "\($0)=auto" }
            .joined(separator: "&")
        let stripped = "hypergravity://new?project=harbor-api&prompt=Check%20retry&from=example.com&\(droppedQuery)&extra=value"
        #expect(GlanceDeepLink.parse(stripped) == .newPrompt(project: "harbor-api", prompt: "Check retry", from: "example.com"))

        // Strips control, format (Cf), and bidi characters before capping, keeping newlines and tabs in prompt.
        let longPrompt = String(repeating: "a", count: 8_050)
        let longFrom = "\u{202E}\u{200B}" + String(repeating: "f", count: 50)
        var components = URLComponents()
        components.scheme = "hypergravity"
        components.host = "new"
        components.queryItems = [
            URLQueryItem(name: "project", value: "  \u{0000}\u{202E}\u{200B}  "),
            URLQueryItem(name: "prompt", value: "Line 1\r\nLine\t2\u{202E}\u{200B}\u{200D}\u{2060}\u{FEFF}\u{00AD}\u{0000}\u{001B}" + longPrompt),
            URLQueryItem(name: "from", value: longFrom),
        ]
        guard case let .newPrompt(project, prompt, from)? = GlanceDeepLink.parse(components.url!) else {
            Issue.record("Expected newPrompt")
            return
        }
        #expect(project == nil)
        #expect(prompt.count == GlanceDeepLink.maxPromptLength)
        #expect(prompt.hasPrefix("Line 1\nLine\t2"))
        #expect(!prompt.contains("\r"))
        #expect(!prompt.contains("\u{202E}"))
        #expect(!prompt.contains("\u{200B}"))
        #expect(!prompt.contains("\u{200D}"))
        #expect(!prompt.contains("\u{2060}"))
        #expect(!prompt.contains("\u{FEFF}"))
        #expect(!prompt.contains("\u{00AD}"))
        #expect(!prompt.contains("\u{0000}"))
        #expect(!prompt.contains("\u{001B}"))
        #expect(from == String(repeating: "f", count: GlanceDeepLink.maxFromLength))

        #expect(GlanceDeepLink.parse("hypergravity://new?prompt=Delete%20files&from=%E2%80%8B")
            == .newPrompt(project: nil, prompt: "Delete files", from: nil))
        #expect(GlanceDeepLink.parse("hypergravity://new?prompt=Hi&from=apple%E2%80%8B.com&project=%EF%BB%BF")
            == .newPrompt(project: nil, prompt: "Hi", from: "apple.com"))

        let hugeProject = String(repeating: "p", count: 5_000)
        #expect(GlanceDeepLink.parse("hypergravity://new?project=\(hugeProject)")
            == .newPrompt(project: String(repeating: "p", count: GlanceDeepLink.maxProjectLength), prompt: "", from: nil))

        #expect(GlanceDeepLink.parse("hypergravity://new") == .newPrompt(project: nil, prompt: "", from: nil))

        var rejected = [
            "hypergravity://new?prompt=a&PROMPT=b",
            "hypergravity://new?prompt=hi&x=%C0%AF",
            "hypergravity://new?prompt=hi#frag",
            "hypergravity://new/extra?prompt=hi",
            "hypergravity://user@new?prompt=hi",
            "hypergravity://new:80?prompt=hi",
        ]
        for key in GlanceDeepLink.droppedNewKeys.sorted() {
            rejected.append("hypergravity://new?prompt=hi&\(key)=auto&\(key.uppercased())=ask")
        }
        for raw in rejected {
            #expect(GlanceDeepLink.parse(raw) == nil, "Expected nil for \(raw)")
        }
    }

    @Test func parsesURLOverloadAndRejectsUnrewrittenMalformedEscapes() throws {
        let room = "room_1234567890_abcdef"
        let proof = makeBase64URLKey(0x11)
        let macPub = makeBase64URLKey(0x22)
        let guestID = "guest-0123456789"
        let psk = makeBase64URLKey(0x33)

        guard case .pair? = GlanceDeepLink.parse(try #require(URL(string: "hypergravity://pair?invite=secret-inv&proof=secret-prf"))) else {
            Issue.record("Expected pair URL")
            return
        }
        #expect(GlanceDeepLink.parse(try #require(URL(string: "hypergravity://project?path=%2FUsers%2Fsam%2Fapp"))) == .project(path: "/Users/sam/app"))
        #expect(GlanceDeepLink.parse(try #require(URL(string: "hypergravity://session/s1?file=src/app.swift&line=7"))) == .session(id: "s1", file: .file(path: "src/app.swift", line: 7)))
        #expect(GlanceDeepLink.parse(try #require(URL(string: "hypergravity://new?prompt=Hello"))) == .newPrompt(project: nil, prompt: "Hello", from: nil))
        #expect(GlanceDeepLink.parse(try #require(URL(string: "hypergravity://decisions"))) == .decisions)
        guard case .guest? = GlanceDeepLink.parse(try #require(URL(string: "hypergravity://guest#\(room).\(proof).\(macPub).\(guestID).\(psk)"))) else {
            Issue.record("Expected guest URL")
            return
        }

        let malformedRaw = [
            "hypergravity://new?prompt=hi&x=a%2",
            "hypergravity://project?path=%2Fa&source=%ZZ",
            "hypergravity://session/s1?file=a%2",
            "hypergravity://session/s1?file=a%ZZb",
            "hypergravity://pair?mac=abc%ZZ",
        ]
        for raw in malformedRaw {
            if let unrewritten = URL(string: raw, encodingInvalidCharacters: false) {
                #expect(GlanceDeepLink.parse(unrewritten) == nil, "Expected nil for \(raw)")
            }
            #expect(GlanceDeepLink.parse(raw) == nil, "Expected nil for raw \(raw)")
        }
    }

    @Test func redactsPairAndGuestCredentialsInDescriptionsAndDump() throws {
        let pairLink = try #require(GlanceDeepLink.parse("hypergravity://pair?lan=http%3A%2F%2F127.0.0.1%3A8765&invite=secret-invite-99&proof=secret-proof-88"))
        var pairDump = ""
        dump(pairLink, to: &pairDump)
        for text in ["\(pairLink)", String(describing: pairLink), String(reflecting: pairLink), pairDump] {
            #expect(!text.contains("secret-invite-99"))
            #expect(!text.contains("secret-proof-88"))
        }

        let room = "room_1234567890_abcdef"
        let proof = makeBase64URLKey(0x11)
        let macPub = makeBase64URLKey(0x22)
        let guestID = "guest-0123456789"
        let psk = makeBase64URLKey(0x33)
        guard case let .guest(guestLink)? = GlanceDeepLink.parse("hypergravity://guest#\(room).\(proof).\(macPub).\(guestID).\(psk)") else {
            Issue.record("Expected guest link")
            return
        }
        let enumLink = GlanceDeepLink.guest(guestLink)
        var guestDump = ""
        dump(guestLink, to: &guestDump)
        var enumDump = ""
        dump(enumLink, to: &enumDump)
        for text in [
            "\(enumLink)", String(describing: enumLink), String(reflecting: enumLink),
            guestDump, enumDump,
        ] {
            #expect(!text.contains(proof))
            #expect(!text.contains(macPub))
            #expect(!text.contains(psk))
        }
    }

    @Test func parsesDecisionsLink() {
        #expect(GlanceDeepLink.parse("hypergravity://decisions") == .decisions)
        #expect(GlanceDeepLink.parse("HYPERGRAVITY://DECISIONS/") == .decisions)

        let rejected = [
            "hypergravity://decisions?",
            "hypergravity://decisions?filter=all",
            "hypergravity://decisions/extra",
            "hypergravity://decisions#frag",
            "hypergravity://user@decisions",
            "hypergravity://decisions:443",
        ]
        for raw in rejected {
            #expect(GlanceDeepLink.parse(raw) == nil, "Expected nil for \(raw)")
        }
    }

    @Test func parsesGuestFragmentAndRejectsQuerySecrets() {
        let room = "room_1234567890_abcdef"
        let proof = makeBase64URLKey(0x11)
        let macPub = makeBase64URLKey(0x22)
        let guestID = "guest-0123456789"
        let psk = makeBase64URLKey(0x33)
        let valid = "hypergravity://guest#\(room).\(proof).\(macPub).\(guestID).\(psk)"

        guard case let .guest(link)? = GlanceDeepLink.parse(valid) else {
            Issue.record("Expected valid guest link")
            return
        }
        #expect(link.roomID == room)
        #expect(link.guestProof == proof)
        #expect(link.macPublicKey == macPub)
        #expect(link.guestID == guestID)
        #expect(link.noisePSK == psk)
        #expect(!link.description.contains(proof))
        #expect(!link.description.contains(macPub))
        #expect(!link.description.contains(psk))
        #expect(!link.debugDescription.contains(psk))

        // Non-canonical trailing bits on a 32-byte zero key ("...B" vs "...A").
        var nonCanonical = makeBase64URLKey(0x00)
        nonCanonical.removeLast()
        nonCanonical.append("B")

        let rejected = [
            "hypergravity://guest",
            "hypergravity://guest#",
            "hypergravity://guest?room=\(room)#\(room).\(proof).\(macPub).\(guestID).\(psk)",
            "hypergravity://guest?#\(room).\(proof).\(macPub).\(guestID).\(psk)",
            "hypergravity://guest#\(room).\(proof).\(macPub).\(guestID)",
            "hypergravity://guest#\(room).\(proof).\(macPub).\(guestID).\(psk).extra",
            "hypergravity://guest#short.\(proof).\(macPub).\(guestID).\(psk)",
            "hypergravity://guest#\(String(repeating: "r", count: 65)).\(proof).\(macPub).\(guestID).\(psk)",
            "hypergravity://guest#\(room).short.\(macPub).\(guestID).\(psk)",
            "hypergravity://guest#\(room).\(proof)=.\(macPub).\(guestID).\(psk)",
            "hypergravity://guest#\(room).\(nonCanonical).\(macPub).\(guestID).\(psk)",
            "hypergravity://guest#\(room).\(proof).\(macPub).. \(psk)",
            "hypergravity://guest#\(room).\(proof).\(macPub).\(guestID).%41",
            "hypergravity://guest/extra#\(room).\(proof).\(macPub).\(guestID).\(psk)",
            "hypergravity://user@guest#\(room).\(proof).\(macPub).\(guestID).\(psk)",
            "https://relay.example.com/guest#\(room).\(proof).\(macPub).\(guestID).\(psk)",
        ]
        for raw in rejected {
            #expect(GlanceDeepLink.parse(raw) == nil, "Expected nil for \(raw)")
        }
    }

    @Test func intentPolicyOmitsAutoForbidsAlwaysAllowAndEnforcesAllowCustom() {
        #expect(IntentPolicy.StartMode.allCases == [.ask, .plan, .agent])
        #expect(IntentPolicy.startMode(from: "ask") == .ask)
        #expect(IntentPolicy.startMode(from: " PLAN ") == .plan)
        #expect(IntentPolicy.startMode(from: "Agent") == .agent)
        #expect(IntentPolicy.startMode(from: "auto") == nil)
        #expect(IntentPolicy.startMode(from: " AUTO ") == nil)
        #expect(IntentPolicy.startMode(from: "unknown") == nil)

        #expect(IntentPolicy.validateStart(project: " harbor-api ", prompt: " Fix retry ", mode: "agent")
            == .success(.init(project: "harbor-api", prompt: "Fix retry", mode: .agent)))
        #expect(IntentPolicy.validateStart(project: "   ", prompt: "Fix", mode: "ask") == .failure(.missingProject))
        #expect(IntentPolicy.validateStart(project: "harbor-api", prompt: "\n", mode: "ask") == .failure(.missingPrompt))
        #expect(IntentPolicy.validateStart(project: "harbor-api", prompt: "Fix", mode: "auto") == .failure(.disallowedMode("auto")))

        #expect(!IntentPolicy.isAllowedAction("always_allow"))
        #expect(!IntentPolicy.isAllowedAction(" ALWAYS_ALLOW "))
        #expect(!IntentPolicy.isAllowedAction("approve_always"))
        #expect(!IntentPolicy.isAllowedAction("approve_hook"))
        #expect(!IntentPolicy.isAllowedAction(" APPROVE_HOOK "))
        #expect(!IntentPolicy.isAllowedAction(""))
        #expect(IntentPolicy.isAllowedAction("allow"))
        #expect(IntentPolicy.isAllowedAction("refuse"))
        #expect(IntentPolicy.allowedActions(["allow", "always_allow", "approve_always", "approve_hook", "refuse"]) == ["allow", "refuse"])

        #expect(IntentPolicy.checkAction("always_allow", canDecide: true) == .forbiddenAlwaysAllow)
        #expect(IntentPolicy.checkAction("approve_always", canDecide: true) == .forbiddenAlwaysAllow)
        #expect(IntentPolicy.checkAction("approve_hook", canDecide: true) == .forbiddenAlwaysAllow)
        #expect(IntentPolicy.checkAction("allow", canDecide: false) == .needsAppReview)
        #expect(IntentPolicy.checkAction("allow", canDecide: true) == .proceed(action: "allow"))
        #expect(IntentPolicy.checkAction("refuse", canDecide: true) == .proceed(action: "refuse"))
        #expect(IntentPolicy.checkAction(" ", canDecide: true) == .needsAppReview)

        let options = ["ISO 8601", "Day first"]
        #expect(IntentPolicy.validateQuestionAnswer(" ISO 8601 ", options: options, allowCustom: false) == .accepted("ISO 8601"))
        #expect(IntentPolicy.validateQuestionAnswer("iso 8601", options: options, allowCustom: false) == .customNotAllowed)
        #expect(IntentPolicy.validateQuestionAnswer("Year first", options: options, allowCustom: false) == .customNotAllowed)
        #expect(IntentPolicy.validateQuestionAnswer("Year first", options: [], allowCustom: false) == .customNotAllowed)
        #expect(IntentPolicy.validateQuestionAnswer("Year first", options: options, allowCustom: true) == .accepted("Year first"))
        #expect(IntentPolicy.validateQuestionAnswer("   ", options: options, allowCustom: true) == .missingAnswer)
    }
}
