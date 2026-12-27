import Foundation

/// Metadata returned in `doc_meta` on `GET /api/files/open` for document, table, media, and archive files.
struct DocumentMeta: Codable, Equatable, Hashable, Sendable {
    var pages: Int?
    var rows: Int?
    var cols: Int?
    var sheets: [String]
    var durationSeconds: Double?
    var entryCount: Int?
    var format: String?
    var canEditAsText: Bool
    var canPreviewTable: Bool
    var canExtractText: Bool

    enum CodingKeys: String, CodingKey {
        case pages, rows, cols, sheets, format
        case durationSeconds = "duration_seconds"
        case entryCount = "entry_count"
        case canEditAsText = "can_edit_as_text"
        case canPreviewTable = "can_preview_table"
        case canExtractText = "can_extract_text"
    }

    init(
        pages: Int? = nil,
        rows: Int? = nil,
        cols: Int? = nil,
        sheets: [String] = [],
        durationSeconds: Double? = nil,
        entryCount: Int? = nil,
        format: String? = nil,
        canEditAsText: Bool = false,
        canPreviewTable: Bool = false,
        canExtractText: Bool = false
    ) {
        self.pages = pages
        self.rows = rows
        self.cols = cols
        self.sheets = sheets
        self.durationSeconds = durationSeconds
        self.entryCount = entryCount
        self.format = format
        self.canEditAsText = canEditAsText
        self.canPreviewTable = canPreviewTable
        self.canExtractText = canExtractText
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        pages = (c.kindly(.pages) as Int?).flatMap { $0 >= 0 ? $0 : nil }
        rows = (c.kindly(.rows) as Int?).flatMap { $0 >= 0 ? $0 : nil }
        cols = (c.kindly(.cols) as Int?).flatMap { $0 >= 0 ? $0 : nil }
        sheets = (c.kindly(all: .sheets) as [String]).filter { !$0.isEmpty }
        durationSeconds = (c.kindly(.durationSeconds) as Double?).flatMap { $0.isFinite && $0 >= 0 ? $0 : nil }
        entryCount = (c.kindly(.entryCount) as Int?).flatMap { $0 >= 0 ? $0 : nil }
        let rawFormat: String? = c.kindly(.format)
        format = (rawFormat?.isEmpty == false) ? rawFormat : nil
        canEditAsText = c.kindly(.canEditAsText) ?? false
        canPreviewTable = c.kindly(.canPreviewTable) ?? false
        canExtractText = c.kindly(.canExtractText) ?? false
    }
}

/// One paged slice of a CSV, TSV, or spreadsheet returned by `GET /api/files/table`.
struct TablePage: Codable, Equatable, Hashable, Sendable {
    var sheet: String
    var sheets: [String]
    var headers: [String]
    var rows: [[String]]
    var totalRows: Int
    var totalCols: Int
    var offset: Int
    var isComplete: Bool
    var truncatedCells: Int

    enum CodingKeys: String, CodingKey {
        case sheet, sheets, headers, rows, offset
        case totalRows = "total_rows"
        case totalCols = "total_cols"
        case isComplete = "is_complete"
        case truncatedCells = "truncated_cells"
    }

    init(
        sheet: String = "",
        sheets: [String] = [],
        headers: [String] = [],
        rows: [[String]] = [],
        totalRows: Int = 0,
        totalCols: Int = 0,
        offset: Int = 0,
        isComplete: Bool = true,
        truncatedCells: Int = 0
    ) {
        self.sheet = sheet
        self.sheets = sheets
        self.headers = headers
        self.rows = rows
        self.totalRows = totalRows
        self.totalCols = totalCols
        self.offset = offset
        self.isComplete = isComplete
        self.truncatedCells = truncatedCells
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        sheet = c.kindly(.sheet) ?? ""
        sheets = (c.kindly(all: .sheets) as [String]).filter { !$0.isEmpty }
        headers = (c.kindly(all: .headers) as [KindlyCell]).map(\.value)
        rows = (c.kindly(all: .rows) as [KindlyRow]).map(\.cells)
        offset = max(0, c.kindly(.offset) ?? 0)
        let fallbackRows = rows.isEmpty ? 0 : saturatingAdd(offset, rows.count)
        let decodedTotalRows = (c.kindly(.totalRows) as Int?).flatMap { $0 >= 0 ? $0 : nil }
        totalRows = decodedTotalRows ?? fallbackRows
        let fallbackCols = max(headers.count, rows.map(\.count).max() ?? 0)
        let decodedTotalCols = (c.kindly(.totalCols) as Int?).flatMap { $0 >= 0 ? $0 : nil }
        totalCols = decodedTotalCols ?? fallbackCols
        isComplete = c.kindly(.isComplete) ?? true
        truncatedCells = max(0, c.kindly(.truncatedCells) ?? 0)
    }

    var isEmpty: Bool { rows.isEmpty && totalRows == 0 }
    var showsSheetSwitcher: Bool { sheets.count > 1 }
}

private func saturatingAdd(_ lhs: Int, _ rhs: Int) -> Int {
    let (sum, overflow) = lhs.addingReportingOverflow(rhs)
    if overflow {
        return rhs >= 0 ? .max : .min
    }
    return sum
}

/// Replaces malformed cell values with empty strings so column positions stay aligned.
private struct KindlyCell: Decodable {
    let value: String

    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        value = (try? container.decode(String.self)) ?? ""
    }
}

private struct KindlyRow: Decodable {
    let cells: [String]

    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        cells = try container.decode([KindlyCell].self).map(\.value)
    }
}

/// One member inside a zip or tar listing from `GET /api/files/archive`.
struct ArchiveEntry: Codable, Equatable, Hashable, Identifiable, Sendable {
    let path: String
    var size: Int64
    var compressedSize: Int64?
    var modifiedAt: String?
    var isDir: Bool
    /// Defaults to false so missing safety flags fail closed.
    var isSafe: Bool
    var unsafeReason: String?
    /// Assigned by `ArchivePage` (never encoded) so duplicate member paths keep unique IDs.
    var rowIndex: Int?

    var id: String {
        if let rowIndex { return "\(rowIndex):\(path)" }
        return path
    }

    enum CodingKeys: String, CodingKey {
        case path, size
        case compressedSize = "compressed_size"
        case modifiedAt = "modified_at"
        case isDir = "is_dir"
        case isSafe = "is_safe"
        case unsafeReason = "unsafe_reason"
    }

    init(
        path: String,
        size: Int64 = 0,
        compressedSize: Int64? = nil,
        modifiedAt: String? = nil,
        isDir: Bool = false,
        isSafe: Bool = false,
        unsafeReason: String? = nil,
        rowIndex: Int? = nil
    ) {
        self.path = path
        self.size = size
        self.compressedSize = compressedSize
        self.modifiedAt = modifiedAt
        self.isDir = isDir
        self.isSafe = isSafe
        self.unsafeReason = unsafeReason
        self.rowIndex = rowIndex
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawPath = try c.decode(String.self, forKey: .path)
        guard !rawPath.isEmpty else {
            throw DecodingError.dataCorruptedError(
                forKey: .path,
                in: c,
                debugDescription: "Empty archive entry path."
            )
        }
        path = rawPath
        size = max(0, c.kindly(.size) ?? 0)
        compressedSize = (c.kindly(.compressedSize) as Int64?).flatMap { $0 >= 0 ? $0 : nil }
        let rawModified: String? = c.kindly(.modifiedAt)
        modifiedAt = (rawModified?.isEmpty == false) ? rawModified : nil
        isDir = c.kindly(.isDir) ?? false
        isSafe = c.kindly(.isSafe) ?? false
        let rawReason: String? = c.kindly(.unsafeReason)
        unsafeReason = (rawReason?.isEmpty == false) ? rawReason : nil
        rowIndex = nil
    }
}

/// One paged archive listing returned by `GET /api/files/archive`.
struct ArchivePage: Codable, Equatable, Hashable, Sendable {
    var format: String
    var entries: [ArchiveEntry]
    var totalEntries: Int
    var offset: Int
    var isComplete: Bool

    enum CodingKeys: String, CodingKey {
        case format, entries, offset
        case totalEntries = "total_entries"
        case isComplete = "is_complete"
    }

    init(
        format: String = "",
        entries: [ArchiveEntry] = [],
        totalEntries: Int = 0,
        offset: Int = 0,
        isComplete: Bool = true
    ) {
        let safeOffset = max(0, offset)
        self.format = format
        self.entries = entries.enumerated().map { index, entry in
            var copy = entry
            copy.rowIndex = saturatingAdd(safeOffset, index)
            return copy
        }
        self.totalEntries = totalEntries
        self.offset = safeOffset
        self.isComplete = isComplete
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        format = c.kindly(.format) ?? ""
        let safeOffset: Int = max(0, c.kindly(.offset) ?? 0)
        offset = safeOffset
        let decodedEntries: [ArchiveEntry] = c.kindly(all: .entries)
        entries = decodedEntries.enumerated().map { index, entry in
            var copy = entry
            copy.rowIndex = saturatingAdd(safeOffset, index)
            return copy
        }
        let fallbackTotal = entries.isEmpty ? 0 : saturatingAdd(safeOffset, entries.count)
        totalEntries = max(0, c.kindly(.totalEntries) ?? fallbackTotal)
        isComplete = c.kindly(.isComplete) ?? true
    }

    var isEmpty: Bool { entries.isEmpty && totalEntries == 0 }
}

/// Read-only preview text of a single safe archive member from `GET /api/files/archive/entry`.
struct ArchiveEntryContent: Codable, Equatable, Hashable, Sendable {
    var path: String
    var member: String
    var content: String
    var size: Int64
    var isTruncated: Bool
    var isSecretMasked: Bool

    enum CodingKeys: String, CodingKey {
        case path, member, content, size
        case isTruncated = "is_truncated"
        case isSecretMasked = "is_secret_masked"
    }

    init(
        path: String = "",
        member: String = "",
        content: String = "",
        size: Int64 = 0,
        isTruncated: Bool = false,
        isSecretMasked: Bool = false
    ) {
        self.path = path
        self.member = member
        self.content = content
        self.size = size
        self.isTruncated = isTruncated
        self.isSecretMasked = isSecretMasked
    }

    private enum EntryKeys: String, CodingKey {
        case text
        case isRedacted = "is_redacted"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let entry = try decoder.container(keyedBy: EntryKeys.self)
        path = c.kindly(.path) ?? ""
        member = c.kindly(.member) ?? path
        content = c.kindly(.content) ?? entry.kindly(.text) ?? ""
        size = max(0, c.kindly(.size) ?? 0)
        isTruncated = c.kindly(.isTruncated) ?? false
        isSecretMasked = c.kindly(.isSecretMasked) == true || entry.kindly(.isRedacted) == true
    }
}

/// Verified MCP App UI descriptor returned by `GET /api/tools/mcp-app`.
struct MCPAppDescriptor: Codable, Equatable, Hashable, Sendable {
    var html: String
    var csp: String?
    var title: String
    var serverID: String
    var allowedTools: [String]

    enum CodingKeys: String, CodingKey {
        case html, csp, title
        case serverID = "server_id"
        case allowedTools = "allowed_tools"
    }

    init(
        html: String = "",
        csp: String? = nil,
        title: String = "",
        serverID: String = "",
        allowedTools: [String] = []
    ) {
        self.html = html
        self.csp = csp
        self.title = title
        self.serverID = serverID
        self.allowedTools = allowedTools
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        html = c.kindly(.html) ?? ""
        let rawCSP: String? = c.kindly(.csp)
        csp = (rawCSP?.isEmpty == false) ? rawCSP : nil
        title = c.kindly(.title) ?? ""
        serverID = (c.kindly(.serverID) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        allowedTools = (c.kindly(all: .allowedTools) as [String])
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
    }

    func allows(serverID candidateServer: String, toolName: String) -> Bool {
        guard !serverID.isEmpty, !candidateServer.isEmpty, !toolName.isEmpty, serverID == candidateServer else {
            return false
        }
        return allowedTools.contains(toolName)
    }
}

/// Structured attachment sent with a message or queued steer: a captured window, or a document.
struct MessageAttachment: Codable, Equatable, Hashable, Sendable {
    static let maxCount = 4
    static let maxTextBytes = 16 * 1024

    enum Kind: String, Codable, Equatable, Hashable, Sendable {
        case window, file
    }

    /// Raw wire string so unrecognized kinds survive round-trips unchanged.
    var kind: String
    var title: String
    var source: String
    var text: String
    /// Of a document: what the helper knows it by until the message has it, and its bytes.
    var id: String?
    var size: Int?

    var knownKind: Kind? { Kind(rawValue: kind) }

    enum CodingKeys: String, CodingKey {
        case kind, title, source, text, id, size
    }

    init(given id: String, name: String, size: Int) {
        self.init(kind: .file, title: name)
        (self.id, self.size) = (id, size)
    }

    init(kind: Kind = .window, title: String = "", source: String = "", text: String = "") {
        self.kind = kind.rawValue
        self.title = title
        self.source = source
        self.text = Self.clampedText(text)
    }

    init(rawKind: String, title: String = "", source: String = "", text: String = "") {
        self.kind = rawKind
        self.title = title
        self.source = source
        self.text = Self.clampedText(text)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawKind = (c.kindly(.kind) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard !rawKind.isEmpty else {
            throw DecodingError.dataCorruptedError(
                forKey: .kind,
                in: c,
                debugDescription: "Empty attachment kind."
            )
        }
        kind = rawKind
        title = c.kindly(.title) ?? ""
        source = c.kindly(.source) ?? ""
        text = Self.clampedText(c.kindly(.text) ?? "")
        id = c.kindly(.id)
        size = c.kindly(.size)
    }

    /// Cuts at grapheme boundaries so multi-byte characters are never split.
    static func clampedText(_ value: String, maxBytes: Int = maxTextBytes) -> String {
        guard maxBytes > 0 else { return "" }
        guard value.utf8.count > maxBytes else { return value }
        var result = ""
        var used = 0
        for character in value {
            let size = character.utf8.count
            guard used + size <= maxBytes else { break }
            result.append(character)
            used += size
        }
        return result
    }

    static func capped(_ attachments: [MessageAttachment]) -> [MessageAttachment] {
        var files = 0, others = 0
        return attachments.filter {
            if $0.knownKind == .file { files += 1 } else { others += 1 }
            return $0.knownKind == .file ? files <= GivenFile.most : others <= maxCount
        }.map { attachment in
            var attachment = attachment
            attachment.text = clampedText(attachment.text)
            return attachment
        }
    }
}
