import Darwin
import Foundation

/// Single parser for all `hypergravity://` links (and legacy `museremote://pair`).
///
/// Kept `Foundation`-only (plus `Darwin` for symlink resolution) so apps and extensions can share
/// the same validation rules. Named `GlanceDeepLink` because `shared/Networking/PushCalls.swift`
/// still declares the older `DeepLink` enum used by `DeepLinkRouter` in
/// `ios/Hypergravity/App/HypergravityApp.swift`.
enum GlanceDeepLink: Equatable, Sendable, CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable {
    static let scheme = "hypergravity"
    static let legacyPairScheme = "museremote"
    static let maxProjectLength = 4_096
    static let maxPromptLength = 8_000
    static let maxFromLength = 40
    static let guestKeyByteCount = 32
    private static let maxSymlinkHops = 40

    static let droppedNewKeys: Set<String> = [
        "mode", "auto", "auto_approve", "sandbox",
        "agent", "model", "effort", "own_copy",
    ]

    struct GuestLink: Equatable, Sendable, CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable {
        let roomID: String
        let guestProof: String
        let macPublicKey: String
        let guestID: String
        let noisePSK: String

        // Redact secrets so logging or dumping never exposes link credentials.
        var description: String { "GuestLink(roomID: \(roomID), guestID: \(guestID))" }
        var debugDescription: String { description }
        var customMirror: Mirror {
            Mirror(
                self,
                children: [
                    "roomID": roomID,
                    "guestID": guestID,
                    "guestProof": "redacted",
                    "macPublicKey": "redacted",
                    "noisePSK": "redacted",
                ],
                displayStyle: .struct
            )
        }
    }

    enum FileTarget: Equatable, Sendable {
        case file(path: String, line: Int?)
        case secret(path: String)
    }

    case pair(URL)
    case project(path: String)
    case sessionList
    case session(id: String, messageID: String? = nil, file: FileTarget? = nil)
    case newPrompt(project: String?, prompt: String, from: String?)
    case decisions
    case guest(GuestLink)

    var description: String {
        switch self {
        case .pair:
            return "pair(redacted)"
        case let .project(path):
            return "project(path: \(path))"
        case .sessionList:
            return "sessionList"
        case let .session(id, messageID, file):
            let fileText = file.map { String(describing: $0) } ?? "nil"
            return "session(id: \(id), messageID: \(messageID ?? "nil"), file: \(fileText))"
        case let .newPrompt(project, prompt, from):
            return "newPrompt(project: \(project ?? "nil"), promptLength: \(prompt.count), from: \(from ?? "nil"))"
        case .decisions:
            return "decisions"
        case let .guest(link):
            return link.description
        }
    }

    var debugDescription: String { description }

    var customMirror: Mirror {
        switch self {
        case .pair:
            return Mirror(self, children: ["url": "redacted"], displayStyle: .enum)
        case let .guest(link):
            return Mirror(self, children: ["guest": link], displayStyle: .enum)
        case let .newPrompt(project, prompt, from):
            return Mirror(
                self,
                children: [
                    "project": project ?? "nil",
                    "prompt": "redacted(\(prompt.count))",
                    "from": from ?? "nil",
                ],
                displayStyle: .enum
            )
        default:
            return Mirror(self, children: ["value": description], displayStyle: .enum)
        }
    }

    static func parse(_ raw: String) -> GlanceDeepLink? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              !hasMalformedPercentEscape(in: trimmed),
              let components = URLComponents(string: trimmed) else {
            return nil
        }
        return parse(components: components, originalURL: components.url)
    }

    /// Parses an already-constructed `URL`. Callers with raw link text should prefer
    /// `parse(_ raw: String)` (or `URL(string:encodingInvalidCharacters: false)`), because
    /// default `URL(string:)` rewrites invalid `%` escapes to `%25` before this method sees them.
    static func parse(_ url: URL) -> GlanceDeepLink? {
        guard !hasMalformedPercentEscape(in: url.absoluteString),
              let components = URLComponents(url: url, resolvingAgainstBaseURL: false) else {
            return nil
        }
        return parse(components: components, originalURL: url)
    }

    /// Resolves a workspace-relative file link and verifies canonical symlink containment,
    /// including dangling leaf symlinks whose targets do not exist yet.
    static func resolveFileTarget(
        _ relativePath: String,
        line: Int? = nil,
        in workspacePath: String
    ) -> FileTarget? {
        guard !workspacePath.isEmpty,
              workspacePath.hasPrefix("/"),
              !workspacePath.contains("\\"),
              !containsControlOrBidi(workspacePath),
              isSafeDecodedRelativePath(relativePath),
              let rootPath = resolveCanonicalPath(initialParts: [], pending: splitPath(workspacePath)),
              rootPath != "/" else {
            return nil
        }

        let rootParts = splitPath(rootPath)
        guard let candidatePath = resolveCanonicalPath(
            initialParts: rootParts,
            pending: splitPath(relativePath)
        ) else {
            return nil
        }
        let rootPrefix = rootPath.hasSuffix("/") ? rootPath : rootPath + "/"
        guard candidatePath.hasPrefix(rootPrefix) else {
            return nil
        }

        let resolvedRelative = String(candidatePath.dropFirst(rootPrefix.count))
        guard isSafeDecodedRelativePath(resolvedRelative) else {
            return nil
        }
        if SecretPath.isSecret(resolvedRelative) {
            return .secret(path: resolvedRelative)
        }
        if SecretPath.isSecret(relativePath) {
            return .secret(path: relativePath)
        }
        let validLine = line.flatMap { $0 > 0 ? $0 : nil }
        return .file(path: resolvedRelative, line: validLine)
    }

    private static func parse(components: URLComponents, originalURL: URL?) -> GlanceDeepLink? {
        guard let rawScheme = components.scheme?.lowercased(),
              let host = components.host?.lowercased(),
              !host.isEmpty,
              components.user == nil,
              components.password == nil,
              components.port == nil else {
            return nil
        }

        if rawScheme == legacyPairScheme {
            guard host == "pair" else { return nil }
            return parsePair(components: components, originalURL: originalURL)
        }
        guard rawScheme == scheme else { return nil }

        switch host {
        case "pair":
            return parsePair(components: components, originalURL: originalURL)
        case "project":
            return parseProject(components: components)
        case "session":
            return parseSession(components: components)
        case "new":
            return parseNew(components: components)
        case "decisions":
            return parseDecisions(components: components)
        case "guest":
            return parseGuest(components: components)
        default:
            return nil
        }
    }

    private static func parsePair(components: URLComponents, originalURL: URL?) -> GlanceDeepLink? {
        guard let url = originalURL,
              isEmptyOrRootPath(components.percentEncodedPath),
              components.percentEncodedFragment == nil,
              let query = parseQueryItems(components.percentEncodedQuery),
              !query.isEmpty else {
            return nil
        }
        for rawValue in query.values {
            guard let decoded = decodePercentOnce(rawValue), !containsControlOrBidi(decoded) else {
                return nil
            }
        }
        return .pair(url)
    }

    private static func parseProject(components: URLComponents) -> GlanceDeepLink? {
        guard isEmptyOrRootPath(components.percentEncodedPath),
              components.percentEncodedFragment == nil,
              let query = parseQueryItems(components.percentEncodedQuery),
              let rawPath = query["path"],
              let path = decodePercentOnce(rawPath),
              isSafeAbsoluteProjectPath(path) else {
            return nil
        }
        for rawValue in query.values where decodePercentOnce(rawValue) == nil {
            return nil
        }
        return .project(path: path)
    }

    private static func parseSession(components: URLComponents) -> GlanceDeepLink? {
        guard components.percentEncodedFragment == nil else { return nil }
        let rawPath = components.percentEncodedPath
        if isEmptyOrRootPath(rawPath) {
            return components.percentEncodedQuery == nil ? .sessionList : nil
        }

        guard rawPath.hasPrefix("/") else { return nil }
        let rawID = String(rawPath.dropFirst())
        guard !rawID.contains("/"),
              let sessionID = decodePercentOnce(rawID),
              isSafeIdentifierSegment(sessionID) else {
            return nil
        }

        guard let encodedQuery = components.percentEncodedQuery else {
            return .session(id: sessionID)
        }
        guard !encodedQuery.isEmpty, let query = parseQueryItems(encodedQuery) else {
            return nil
        }
        let allowedKeys: Set<String> = ["message", "file", "line"]
        guard query.keys.allSatisfy(allowedKeys.contains) else {
            return nil
        }

        if let rawMessage = query["message"] {
            guard query["file"] == nil,
                  query["line"] == nil,
                  let messageID = decodePercentOnce(rawMessage),
                  isSafeIdentifierSegment(messageID) else {
                return nil
            }
            return .session(id: sessionID, messageID: messageID)
        }

        if let rawFile = query["file"] {
            guard let decodedFile = decodePercentOnce(rawFile),
                  !hasPercentEncodedSequence(decodedFile),
                  isSafeDecodedRelativePath(decodedFile) else {
                return nil
            }
            var parsedLine: Int?
            if let rawLine = query["line"] {
                guard let decodedLine = decodePercentOnce(rawLine),
                      let line = parsePositiveLine(decodedLine) else {
                    return nil
                }
                parsedLine = line
            }
            let target: FileTarget = SecretPath.isSecret(decodedFile)
                ? .secret(path: decodedFile)
                : .file(path: decodedFile, line: parsedLine)
            return .session(id: sessionID, file: target)
        }

        // Reject standalone `line` without `file`.
        return nil
    }

    private static func parseNew(components: URLComponents) -> GlanceDeepLink? {
        guard isEmptyOrRootPath(components.percentEncodedPath),
              components.percentEncodedFragment == nil else {
            return nil
        }
        let query: [String: String]
        if let encodedQuery = components.percentEncodedQuery, !encodedQuery.isEmpty {
            guard let parsed = parseQueryItems(encodedQuery) else { return nil }
            query = parsed
        } else {
            query = [:]
        }

        // Rights keys and unknown keys are ignored after duplicate-key and UTF-8 validation.
        for rawValue in query.values where decodePercentOnce(rawValue) == nil {
            return nil
        }

        let project: String?
        if let rawProject = query["project"] {
            guard let decoded = decodePercentOnce(rawProject) else { return nil }
            project = sanitizeSingleLine(decoded, maxLength: maxProjectLength)
        } else {
            project = nil
        }

        let prompt: String
        if let rawPrompt = query["prompt"] {
            guard let decoded = decodePercentOnce(rawPrompt) else { return nil }
            prompt = sanitizePrompt(decoded)
        } else {
            prompt = ""
        }

        let from: String?
        if let rawFrom = query["from"] {
            guard let decoded = decodePercentOnce(rawFrom) else { return nil }
            from = sanitizeSingleLine(decoded, maxLength: maxFromLength)
        } else {
            from = nil
        }

        return .newPrompt(project: project, prompt: prompt, from: from)
    }

    private static func parseDecisions(components: URLComponents) -> GlanceDeepLink? {
        guard isEmptyOrRootPath(components.percentEncodedPath),
              components.percentEncodedQuery == nil,
              components.percentEncodedFragment == nil else {
            return nil
        }
        return .decisions
    }

    private static func parseGuest(components: URLComponents) -> GlanceDeepLink? {
        guard isEmptyOrRootPath(components.percentEncodedPath),
              components.percentEncodedQuery == nil,
              let fragment = components.percentEncodedFragment,
              !fragment.isEmpty else {
            return nil
        }
        let parts = fragment.split(separator: ".", omittingEmptySubsequences: false).map(String.init)
        guard parts.count == 5 else { return nil }
        let roomID = parts[0]
        let guestProof = parts[1]
        let macPublicKey = parts[2]
        let guestID = parts[3]
        let noisePSK = parts[4]
        guard isValidRoomID(roomID),
              isValidBase64URLKey(guestProof, byteCount: guestKeyByteCount),
              isValidBase64URLKey(macPublicKey, byteCount: guestKeyByteCount),
              isValidGuestID(guestID),
              isValidBase64URLKey(noisePSK, byteCount: guestKeyByteCount) else {
            return nil
        }
        return .guest(GuestLink(
            roomID: roomID,
            guestProof: guestProof,
            macPublicKey: macPublicKey,
            guestID: guestID,
            noisePSK: noisePSK
        ))
    }

    // MARK: - Query and path helpers

    private static func isEmptyOrRootPath(_ path: String) -> Bool {
        path.isEmpty || path == "/"
    }

    private static func parseQueryItems(_ percentEncodedQuery: String?) -> [String: String]? {
        guard let percentEncodedQuery else { return [:] }
        if percentEncodedQuery.isEmpty { return [:] }
        var result: [String: String] = [:]
        for pair in percentEncodedQuery.split(separator: "&", omittingEmptySubsequences: false) {
            guard !pair.isEmpty else { return nil }
            let rawKey: String
            let rawValue: String
            if let equals = pair.firstIndex(of: "=") {
                rawKey = String(pair[..<equals])
                rawValue = String(pair[pair.index(after: equals)...])
            } else {
                rawKey = String(pair)
                rawValue = ""
            }
            guard let decodedKey = decodePercentOnce(rawKey),
                  !decodedKey.isEmpty,
                  !containsControlOrBidi(decodedKey) else {
                return nil
            }
            let key = decodedKey.lowercased()
            guard result.updateValue(rawValue, forKey: key) == nil else {
                return nil
            }
        }
        return result
    }

    private static func isSafeIdentifierSegment(_ value: String) -> Bool {
        !value.isEmpty &&
            !hasPercentEncodedSequence(value) &&
            !value.contains("/") &&
            !value.contains("\\") &&
            value != "." &&
            value != ".." &&
            value.lowercased() != ".git" &&
            !containsControlOrBidi(value) &&
            !containsWhitespace(value)
    }

    private static func isSafeAbsoluteProjectPath(_ path: String) -> Bool {
        guard !path.isEmpty,
              path.hasPrefix("/"),
              !path.contains("\\"),
              !containsControlOrBidi(path) else {
            return false
        }
        for segment in path.split(separator: "/", omittingEmptySubsequences: true) {
            guard segment != ".",
                  segment != "..",
                  segment.lowercased() != ".git" else {
                return false
            }
        }
        return true
    }

    private static func resolveCanonicalPath(initialParts: [String], pending: [String]) -> String? {
        var resolvedParts = initialParts
        var stack = Array(pending.reversed())
        var hops = 0
        var buffer = [CChar](repeating: 0, count: Int(PATH_MAX) + 1)

        // Walk each component via lstat/readlink because URL.resolvingSymlinksInPath skips dangling leaves.
        while let part = stack.popLast() {
            if part.isEmpty || part == "." {
                continue
            }
            if part == ".." {
                if !resolvedParts.isEmpty {
                    resolvedParts.removeLast()
                }
                continue
            }

            let nextPath = resolvedParts.isEmpty
                ? "/\(part)"
                : "/" + resolvedParts.joined(separator: "/") + "/\(part)"
            var info = stat()
            if lstat(nextPath, &info) != 0 {
                let err = errno
                guard err == ENOENT else {
                    return nil
                }
                resolvedParts.append(part)
                continue
            }

            if (info.st_mode & S_IFMT) == S_IFLNK {
                hops += 1
                guard hops <= maxSymlinkHops else {
                    return nil
                }
                let length = readlink(nextPath, &buffer, buffer.count)
                guard length > 0, length < buffer.count else {
                    return nil
                }
                let bytes = buffer[..<length].map { UInt8(bitPattern: $0) }
                guard let target = String(bytes: bytes, encoding: .utf8),
                      !target.isEmpty,
                      !target.contains("\\"),
                      !containsControlOrBidi(target) else {
                    return nil
                }
                if target.hasPrefix("/") {
                    resolvedParts.removeAll(keepingCapacity: true)
                }
                stack.append(contentsOf: splitPath(target).reversed())
            } else {
                resolvedParts.append(part)
            }
        }
        return resolvedParts.isEmpty ? "/" : "/" + resolvedParts.joined(separator: "/")
    }

    private static func splitPath(_ path: String) -> [String] {
        path.split(separator: "/", omittingEmptySubsequences: true).map(String.init)
    }

    private static func isSafeDecodedRelativePath(_ path: String) -> Bool {
        guard !path.isEmpty,
              !path.hasPrefix("/"),
              !path.contains("\\"),
              !containsControlOrBidi(path),
              !path.trimmingCharacters(in: .whitespaces).isEmpty else {
            return false
        }
        for segment in path.split(separator: "/", omittingEmptySubsequences: false) {
            guard !segment.isEmpty,
                  segment != ".",
                  segment != "..",
                  segment.lowercased() != ".git" else {
                return false
            }
        }
        return true
    }

    private static func parsePositiveLine(_ raw: String) -> Int? {
        guard !raw.isEmpty,
              raw.utf8.allSatisfy({ (UInt8(ascii: "0")...UInt8(ascii: "9")).contains($0) }),
              let value = Int(raw),
              value >= 1 else {
            return nil
        }
        return value
    }

    private static func sanitizePrompt(_ raw: String) -> String {
        let normalized = raw
            .replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\r", with: "\n")
        var scalars = String.UnicodeScalarView()
        scalars.reserveCapacity(normalized.unicodeScalars.count)
        for scalar in normalized.unicodeScalars {
            if scalar == "\n" || scalar == "\t" || !isControlOrBidi(scalar) {
                scalars.append(scalar)
            }
        }
        return String(String(scalars).prefix(maxPromptLength))
    }

    private static func sanitizeSingleLine(_ raw: String, maxLength: Int? = nil) -> String? {
        var scalars = String.UnicodeScalarView()
        scalars.reserveCapacity(raw.unicodeScalars.count)
        for scalar in raw.unicodeScalars where !isControlOrBidi(scalar) {
            scalars.append(scalar)
        }
        var cleaned = String(scalars).trimmingCharacters(in: .whitespacesAndNewlines)
        if let maxLength {
            cleaned = String(cleaned.prefix(maxLength)).trimmingCharacters(in: .whitespacesAndNewlines)
        }
        return cleaned.isEmpty ? nil : cleaned
    }

    private static func containsControlOrBidi(_ text: String) -> Bool {
        text.unicodeScalars.contains(where: isControlOrBidi)
    }

    private static func isControlOrBidi(_ scalar: Unicode.Scalar) -> Bool {
        // Matches conversation.py: Cc, Cf, Zl, Zp, Cs, Co, Cn.
        switch scalar.properties.generalCategory {
        case .control,
             .format,
             .lineSeparator,
             .paragraphSeparator,
             .surrogate,
             .privateUse,
             .unassigned:
            return true
        default:
            return false
        }
    }

    private static func containsWhitespace(_ text: String) -> Bool {
        text.unicodeScalars.contains(where: { CharacterSet.whitespacesAndNewlines.contains($0) })
    }

    private static func decodePercentOnce(_ raw: String) -> String? {
        let utf8 = Array(raw.utf8)
        var bytes: [UInt8] = []
        bytes.reserveCapacity(utf8.count)
        var index = 0
        while index < utf8.count {
            let byte = utf8[index]
            if byte == UInt8(ascii: "%") {
                guard index + 2 < utf8.count,
                      let high = hexValue(utf8[index + 1]),
                      let low = hexValue(utf8[index + 2]) else {
                    return nil
                }
                bytes.append((high << 4) | low)
                index += 3
            } else {
                bytes.append(byte)
                index += 1
            }
        }
        return String(bytes: bytes, encoding: .utf8)
    }

    // Check before URLComponents(string:) because newer Foundation rewrites invalid '%' to '%25'.
    private static func hasMalformedPercentEscape(in raw: String) -> Bool {
        let utf8 = Array(raw.utf8)
        var index = 0
        while index < utf8.count {
            if utf8[index] == UInt8(ascii: "%") {
                guard index + 2 < utf8.count,
                      hexValue(utf8[index + 1]) != nil,
                      hexValue(utf8[index + 2]) != nil else {
                    return true
                }
                index += 3
            } else {
                index += 1
            }
        }
        return false
    }

    private static func hasPercentEncodedSequence(_ text: String) -> Bool {
        let utf8 = Array(text.utf8)
        guard utf8.count >= 3 else { return false }
        for index in 0...(utf8.count - 3) {
            if utf8[index] == UInt8(ascii: "%"),
               hexValue(utf8[index + 1]) != nil,
               hexValue(utf8[index + 2]) != nil {
                return true
            }
        }
        return false
    }

    private static func hexValue(_ byte: UInt8) -> UInt8? {
        switch byte {
        case UInt8(ascii: "0")...UInt8(ascii: "9"): return byte - UInt8(ascii: "0")
        case UInt8(ascii: "a")...UInt8(ascii: "f"): return byte - UInt8(ascii: "a") + 10
        case UInt8(ascii: "A")...UInt8(ascii: "F"): return byte - UInt8(ascii: "A") + 10
        default: return nil
        }
    }

    private static func isValidRoomID(_ raw: String) -> Bool {
        (16...64).contains(raw.utf8.count) && raw.utf8.allSatisfy(isTokenByte)
    }

    private static func isValidGuestID(_ raw: String) -> Bool {
        (1...64).contains(raw.utf8.count) && raw.utf8.allSatisfy(isTokenByte)
    }

    private static func isValidBase64URLKey(_ raw: String, byteCount: Int) -> Bool {
        guard !raw.isEmpty, raw.utf8.allSatisfy(isTokenByte) else {
            return false
        }
        let remainder = raw.utf8.count % 4
        guard remainder != 1 else { return false }
        let padding = String(repeating: "=", count: (4 - remainder) % 4)
        let standard = raw
            .replacingOccurrences(of: "-", with: "+")
            .replacingOccurrences(of: "_", with: "/") + padding
        guard let decoded = Data(base64Encoded: standard), decoded.count == byteCount else {
            return false
        }
        let canonical = decoded.base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
        return canonical == raw
    }

    private static func isTokenByte(_ byte: UInt8) -> Bool {
        (byte >= UInt8(ascii: "A") && byte <= UInt8(ascii: "Z")) ||
        (byte >= UInt8(ascii: "a") && byte <= UInt8(ascii: "z")) ||
        (byte >= UInt8(ascii: "0") && byte <= UInt8(ascii: "9")) ||
        byte == UInt8(ascii: "-") ||
        byte == UInt8(ascii: "_")
    }
}
