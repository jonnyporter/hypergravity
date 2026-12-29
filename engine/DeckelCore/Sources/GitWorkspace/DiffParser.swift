import CryptoKit
import Foundation
import DeckelModel

public enum DiffParser {
    private static let lockfileNames: Set<String> = [
        "Package.resolved",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "Cargo.lock",
        "Podfile.lock",
        "Gemfile.lock",
        "poetry.lock",
        "uv.lock",
    ]

    public static func isLockfile(path: String) -> Bool {
        let name = (path as NSString).lastPathComponent
        return lockfileNames.contains(name)
    }

    public static func parseUnifiedDiff(
        _ rawText: String,
        layer: DiffLayer,
        worktreeID: String,
        approvals: Set<String>
    ) -> [DiffFile] {
        parseUnifiedDiff(Data(rawText.utf8), layer: layer, worktreeID: worktreeID, approvals: approvals)
    }

    /// Works on bytes, because Swift treats CR LF as one character and a combining accent as part of
    /// the "+" before it, and because old text files are not always UTF-8.
    public static func parseUnifiedDiff(
        _ rawData: Data,
        layer: DiffLayer,
        worktreeID: String,
        approvals: Set<String>
    ) -> [DiffFile] {
        guard !rawData.isEmpty else { return [] }
        let byteLines = splitLines(rawData)
        let lines = byteLines.map { String(decoding: $0, as: UTF8.self) }
        var files: [DiffFile] = []

        var i = 0
        while i < lines.count {
            let line = lines[i]
            guard line.hasPrefix("diff --git ") else {
                i += 1
                continue
            }

            var headerLines: [String] = [line]
            var oldPath: String?
            var newPath: String?
            var oldBlob = "0000000000000000000000000000000000000000"
            var newBlob = "0000000000000000000000000000000000000000"
            var status: DiffFileStatus = .modified
            var isBinary = false

            if let parsedPair = parseDiffGitPaths(line) {
                oldPath = parsedPair.0
                newPath = parsedPair.1
            }

            i += 1
            // Parse extended headers until first @@ or next diff --git
            while i < lines.count {
                let current = lines[i]
                if current.hasPrefix("diff --git ") || current.hasPrefix("@@ ") {
                    break
                }
                headerLines.append(current)
                if current.hasPrefix("new file mode") {
                    status = .added
                } else if current.hasPrefix("deleted file mode") {
                    status = .deleted
                } else if current.hasPrefix("rename from ") {
                    status = .renamed
                    oldPath = unquoteGitPath(String(current.dropFirst("rename from ".count)))
                } else if current.hasPrefix("rename to ") {
                    status = .renamed
                    newPath = unquoteGitPath(String(current.dropFirst("rename to ".count)))
                } else if current.hasPrefix("index ") {
                    let body = current.dropFirst("index ".count)
                    let token = body.split(separator: " ").first.map(String.init) ?? ""
                    let parts = token.components(separatedBy: "..")
                    if parts.count == 2 {
                        oldBlob = parts[0]
                        newBlob = parts[1]
                    }
                } else if current.hasPrefix("Binary files ") || current == "GIT binary patch" {
                    isBinary = true
                    status = .binary
                } else if current.hasPrefix("--- ") {
                    let raw = pathField(current)
                    if raw != "/dev/null" {
                        oldPath = stripABPrefix(unquoteGitPath(raw))
                    }
                } else if current.hasPrefix("+++ ") {
                    let raw = pathField(current)
                    if raw != "/dev/null" {
                        newPath = stripABPrefix(unquoteGitPath(raw))
                    }
                }
                i += 1
            }

            let resolvedPath = newPath ?? oldPath ?? "unknown"
            var hunks: [DiffHunk] = []
            var hunkIndex = 0

            while i < lines.count && !lines[i].hasPrefix("diff --git ") {
                if lines[i].hasPrefix("@@ ") {
                    let hunkHeader = lines[i]
                    let (oldStart, oldCount, newStart, newCount) = parseHunkHeader(hunkHeader)
                    var oldLine = oldStart
                    var newLine = newStart
                    var diffLines: [DiffLine] = []
                    let firstLine = i
                    i += 1

                    var lineSeq = 0
                    while i < lines.count {
                        let candidate = lines[i]
                        if candidate.hasPrefix("diff --git ") || candidate.hasPrefix("@@ ") {
                            break
                        }
                        let marker = byteLines[i].first
                        let content = self.text(byteLines[i].dropFirst())
                        if marker == UInt8(ascii: "+") {
                            diffLines.append(DiffLine(
                                id: "\(resolvedPath)-\(hunkIndex)-\(lineSeq)",
                                kind: .addition,
                                oldLineNumber: nil,
                                newLineNumber: newLine,
                                text: content
                            ))
                            newLine += 1
                        } else if marker == UInt8(ascii: "-") {
                            diffLines.append(DiffLine(
                                id: "\(resolvedPath)-\(hunkIndex)-\(lineSeq)",
                                kind: .deletion,
                                oldLineNumber: oldLine,
                                newLineNumber: nil,
                                text: content
                            ))
                            oldLine += 1
                        } else if marker == UInt8(ascii: "\\") {
                            diffLines.append(DiffLine(
                                id: "\(resolvedPath)-\(hunkIndex)-\(lineSeq)",
                                kind: .noNewline,
                                oldLineNumber: nil,
                                newLineNumber: nil,
                                text: candidate
                            ))
                        } else {
                            diffLines.append(DiffLine(
                                id: "\(resolvedPath)-\(hunkIndex)-\(lineSeq)",
                                kind: .context,
                                oldLineNumber: oldLine,
                                newLineNumber: newLine,
                                text: content
                            ))
                            oldLine += 1
                            newLine += 1
                        }
                        lineSeq += 1
                        i += 1
                    }

                    let rawBytes = Data(byteLines[firstLine..<i].joined(separator: CollectionOfOne(UInt8(ascii: "\n"))) + [UInt8(ascii: "\n")])
                    let rawHunk = String(decoding: rawBytes, as: UTF8.self)
                    let hashInput = "\(resolvedPath)\n\(oldBlob)\n\(newBlob)\n\(rawHunk)"
                    let hunkHash = sha256Hex(hashInput)
                    let approvalID = Approval.makeID(
                        worktreeID: worktreeID,
                        path: resolvedPath,
                        layer: layer,
                        oldBlobOID: oldBlob,
                        newBlobOID: newBlob,
                        hunkHash: hunkHash
                    )

                    hunks.append(DiffHunk(
                        id: "\(layer.rawValue):\(resolvedPath):\(hunkIndex):\(hunkHash.prefix(10))",
                        filePath: resolvedPath,
                        layer: layer,
                        header: hunkHeader,
                        oldStart: oldStart,
                        oldCount: oldCount,
                        newStart: newStart,
                        newCount: newCount,
                        lines: diffLines,
                        hunkHash: hunkHash,
                        oldBlobOID: oldBlob,
                        newBlobOID: newBlob,
                        rawHunkText: rawHunk,
                        rawHunkBytes: rawHunk.utf8.elementsEqual(rawBytes) ? nil : rawBytes,
                        isApproved: approvals.contains(approvalID)
                    ))
                    hunkIndex += 1
                } else {
                    i += 1
                }
            }

            let totalLines = hunks.reduce(0) { $0 + $1.lines.count }
            let file = DiffFile(
                id: "\(layer.rawValue):\(resolvedPath)",
                path: resolvedPath,
                oldPath: (oldPath != resolvedPath) ? oldPath : nil,
                layer: layer,
                status: status,
                oldBlobOID: oldBlob,
                newBlobOID: newBlob,
                isBinary: isBinary,
                isLarge: totalLines > 1200,
                isLockfile: isLockfile(path: resolvedPath),
                headerLines: headerLines,
                hunks: hunks
            )
            files.append(file)
        }

        return files
    }

    /// Old text files are not always UTF-8. One letter for each byte loses nothing then, and two different lines stay different.
    public static func text(_ line: some Collection<UInt8>) -> String {
        if line.allSatisfy({ $0 < 0x80 }) {
            return String(decoding: line, as: UTF8.self)
        }
        var iterator = line.makeIterator()
        var decoder = UTF8()
        var scalars = String.UnicodeScalarView()
        scalars.reserveCapacity(line.count)
        while true {
            switch decoder.decode(&iterator) {
            case .scalarValue(let scalar):
                scalars.append(scalar)
            case .emptyInput:
                return String(scalars)
            case .error:
                var fallback = String.UnicodeScalarView()
                fallback.reserveCapacity(line.count)
                for byte in line { fallback.append(Unicode.Scalar(byte)) }
                return String(fallback)
            }
        }
    }

    /// Builds a valid single-hunk unified diff patch suitable for `git apply --cached` or `git apply -R`.
    /// The patch changes content only: a rename or a new permission in the same diff is left alone, because
    /// it belongs to the file and not to this hunk.
    public static func buildSingleHunkPatch(file: DiffFile, hunk: DiffHunk) -> Data {
        func header(_ prefix: String) -> String? { file.headerLines.first { $0.hasPrefix(prefix) } }
        // Git wrote these, so names with quotes or spaces are already in the form it reads back.
        let after = header("+++ ").map(pathField).flatMap { $0 == "/dev/null" ? nil : $0 }
        let before = header("--- ").map(pathField).flatMap { $0 == "/dev/null" ? nil : $0 }
        func renamed(_ field: String, to side: String) -> String {
            field.hasPrefix("\"") ? "\"\(side)/" + field.dropFirst(3) : "\(side)/" + field.dropFirst(2)
        }
        let source = after ?? before ?? "b/\(file.path)"
        let old = renamed(source, to: "a")
        let new = renamed(source, to: "b")

        var patchLines = ["diff --git \(old) \(new)"]
        let creates = header("new file mode ")
        let deletes = header("deleted file mode ")
        if let mode = creates ?? deletes { patchLines.append(mode) }
        // The tab ends a name that contains spaces.
        patchLines.append(creates != nil ? "--- /dev/null" : "--- \(old)\t")
        patchLines.append(deletes != nil ? "+++ /dev/null" : "+++ \(new)\t")
        let headerString = patchLines.joined(separator: "\n") + "\n"
        return Data(headerString.utf8) + (hunk.rawHunkBytes ?? Data(hunk.rawHunkText.utf8))
    }

    public static func makeUntrackedDiffFile(
        relativePath: String,
        fileURL: URL,
        worktreeID: String,
        approvals: Set<String>
    ) -> DiffFile {
        let fm = FileManager.default
        let attrs = try? fm.attributesOfItem(atPath: fileURL.path)
        let size = (attrs?[.size] as? NSNumber)?.intValue ?? 0

        if size > 512 * 1024 {
            return DiffFile(
                id: "\(DiffLayer.untracked.rawValue):\(relativePath)",
                path: relativePath,
                layer: .untracked,
                status: .untracked,
                oldBlobOID: "0000000000000000000000000000000000000000",
                newBlobOID: "large-\(size)",
                isBinary: false,
                isLarge: true,
                isLockfile: isLockfile(path: relativePath),
                headerLines: [],
                hunks: []
            )
        }

        guard let data = try? Data(contentsOf: fileURL) else {
            return DiffFile(
                id: "\(DiffLayer.untracked.rawValue):\(relativePath)",
                path: relativePath,
                layer: .untracked,
                status: .untracked,
                oldBlobOID: "0000000000000000000000000000000000000000",
                newBlobOID: "unreadable",
                isBinary: true,
                isLockfile: isLockfile(path: relativePath)
            )
        }

        let isBinary = data.prefix(8192).contains(0)
        let newBlob = sha256Hex(data)
        if isBinary {
            return DiffFile(
                id: "\(DiffLayer.untracked.rawValue):\(relativePath)",
                path: relativePath,
                layer: .untracked,
                status: .binary,
                oldBlobOID: "0000000000000000000000000000000000000000",
                newBlobOID: newBlob,
                isBinary: true,
                isLockfile: isLockfile(path: relativePath)
            )
        }

        let (rawPrefix, hasMoreLines) = splitLines(data, limit: 400)
        let cappedLines = rawPrefix.map { String(decoding: $0, as: UTF8.self) }
        let diffLines = cappedLines.enumerated().map { idx, line in
            DiffLine(
                id: "untracked-\(relativePath)-\(idx)",
                kind: .addition,
                oldLineNumber: nil,
                newLineNumber: idx + 1,
                text: line
            )
        }
        let header = "@@ -0,0 +1,\(cappedLines.count) @@ (untracked file)"
        let rawHunk = ([header] + cappedLines.map { "+\($0)" }).joined(separator: "\n") + "\n"
        let oldBlob = "0000000000000000000000000000000000000000"
        let hunkHash = sha256Hex("\(relativePath)\n\(oldBlob)\n\(newBlob)\n\(rawHunk)")
        let approvalID = Approval.makeID(
            worktreeID: worktreeID,
            path: relativePath,
            layer: .untracked,
            oldBlobOID: oldBlob,
            newBlobOID: newBlob,
            hunkHash: hunkHash
        )

        let hunk = DiffHunk(
            id: "\(DiffLayer.untracked.rawValue):\(relativePath):0:\(hunkHash.prefix(10))",
            filePath: relativePath,
            layer: .untracked,
            header: header,
            oldStart: 0,
            oldCount: 0,
            newStart: 1,
            newCount: cappedLines.count,
            lines: diffLines,
            hunkHash: hunkHash,
            oldBlobOID: oldBlob,
            newBlobOID: newBlob,
            rawHunkText: rawHunk,
            isApproved: approvals.contains(approvalID)
        )

        return DiffFile(
            id: "\(DiffLayer.untracked.rawValue):\(relativePath)",
            path: relativePath,
            layer: .untracked,
            status: .untracked,
            oldBlobOID: oldBlob,
            newBlobOID: newBlob,
            isBinary: false,
            isLarge: hasMoreLines,
            isLockfile: isLockfile(path: relativePath),
            headerLines: [
                "diff --git a/\(relativePath) b/\(relativePath)",
                "new file mode 100644",
                "--- /dev/null",
                "+++ b/\(relativePath)",
            ],
            hunks: [hunk]
        )
    }

    // MARK: - Helpers

    /// Lines without their line feed. A carriage return stays part of the line.
    private static func splitLines(_ data: Data) -> [Data] {
        var lines = data.split(separator: UInt8(ascii: "\n"), omittingEmptySubsequences: false)
        if lines.last?.isEmpty == true { lines.removeLast() }
        return lines
    }

    private static func splitLines(_ data: Data, limit: Int) -> (lines: [Data], hasMore: Bool) {
        var lines: [Data] = []
        lines.reserveCapacity(min(limit, 64))
        var start = data.startIndex
        while start < data.endIndex {
            if lines.count == limit {
                return (lines, true)
            }
            if let newline = data[start...].firstIndex(of: UInt8(ascii: "\n")) {
                lines.append(data[start..<newline])
                start = data.index(after: newline)
            } else {
                lines.append(data[start..<data.endIndex])
                return (lines, false)
            }
        }
        return (lines, false)
    }

    /// The name in a `---` or `+++` line. Git ends a name that contains spaces with a tab.
    private static func pathField(_ line: String) -> String {
        let field = line.dropFirst(4)
        return String(field.hasSuffix("\t") ? field.dropLast() : field)
    }

    private static func parseDiffGitPaths(_ line: String) -> (String, String)? {
        let rest = Array(line.dropFirst("diff --git ".count).utf8)
        let quote = UInt8(ascii: "\"")
        func text(_ bytes: ArraySlice<UInt8>) -> String { String(decoding: bytes, as: UTF8.self) }

        if rest.first == quote {
            var end = 1
            while end < rest.count, rest[end] != quote { end += rest[end] == UInt8(ascii: "\\") ? 2 : 1 }
            guard end + 2 < rest.count else { return nil }
            return (stripABPrefix(unquoteGitPath(text(rest[0...end]))), stripABPrefix(unquoteGitPath(text(rest[(end + 2)...]))))
        }
        // Without a rename both names are the same, which also settles names that contain " b/".
        let middle = rest.count / 2
        if rest.count % 2 == 1, rest.count > 4, rest[middle] == UInt8(ascii: " "),
           rest[2..<middle].elementsEqual(rest[(middle + 3)...]) {
            let name = text(rest[2..<middle])
            return (name, name)
        }
        let whole = text(rest[...])
        guard let range = whole.range(of: " b/") ?? whole.range(of: " \"b/") else { return nil }
        let second = String(whole[whole.index(after: range.lowerBound)...])
        return (stripABPrefix(String(whole[..<range.lowerBound])), stripABPrefix(unquoteGitPath(second)))
    }

    private static func stripABPrefix(_ path: String) -> String {
        if path.hasPrefix("a/") || path.hasPrefix("b/") {
            return String(path.dropFirst(2))
        }
        return path
    }

    /// Undoes the C-style quoting Git uses for names with quotes, backslashes or control characters.
    private static func unquoteGitPath(_ raw: String) -> String {
        let bytes = Array(raw.utf8)
        guard bytes.count >= 2, bytes.first == UInt8(ascii: "\""), bytes.last == UInt8(ascii: "\"") else { return raw }
        let escapes: [UInt8: UInt8] = [
            UInt8(ascii: "a"): 7, UInt8(ascii: "b"): 8, UInt8(ascii: "t"): 9, UInt8(ascii: "n"): 10,
            UInt8(ascii: "v"): 11, UInt8(ascii: "f"): 12, UInt8(ascii: "r"): 13,
        ]
        var result: [UInt8] = []
        var position = 1
        while position < bytes.count - 1 {
            guard bytes[position] == UInt8(ascii: "\\"), position + 1 < bytes.count - 1 else {
                result.append(bytes[position])
                position += 1
                continue
            }
            let next = bytes[position + 1]
            if (UInt8(ascii: "0")...UInt8(ascii: "3")).contains(next), position + 3 < bytes.count - 1,
               let value = UInt8(String(decoding: bytes[(position + 1)...(position + 3)], as: UTF8.self), radix: 8) {
                result.append(value)
                position += 4
            } else {
                result.append(escapes[next] ?? next)
                position += 2
            }
        }
        return String(decoding: result, as: UTF8.self)
    }

    private static func parseHunkHeader(_ header: String) -> (Int, Int, Int, Int) {
        // Format: @@ -oldStart[,oldCount] +newStart[,newCount] @@ ...
        let parts = header.split(separator: " ")
        guard parts.count >= 3 else { return (1, 0, 1, 0) }
        let oldRange = parseRangeToken(String(parts[1].dropFirst())) // drop '-'
        let newRange = parseRangeToken(String(parts[2].dropFirst())) // drop '+'
        return (oldRange.0, oldRange.1, newRange.0, newRange.1)
    }

    private static func parseRangeToken(_ token: String) -> (Int, Int) {
        let pieces = token.split(separator: ",")
        let start = Int(pieces.first ?? "1") ?? 1
        let count = pieces.count > 1 ? (Int(pieces[1]) ?? 1) : 1
        return (start, count)
    }

    public static func sha256Hex(_ text: String) -> String {
        sha256Hex(Data(text.utf8))
    }

    public static func sha256Hex(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }
}
