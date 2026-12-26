import Foundation

/// A canonical server hunk returned by the helper. Its `id` stays stable across line offsets and
/// `ignore_space` toggles.
struct FilePart: Codable, Equatable, Hashable, Identifiable, Sendable {
    let id: String
    var header: String
    var oldStart: Int
    var oldCount: Int
    var newStart: Int
    var newCount: Int
    var excluded: Bool

    var isIncluded: Bool { !excluded }

    enum CodingKeys: String, CodingKey {
        case id, header, excluded
        case oldStart = "old_start"
        case oldCount = "old_count"
        case newStart = "new_start"
        case newCount = "new_count"
    }

    init(
        id: String,
        header: String = "",
        oldStart: Int = 0,
        oldCount: Int = 0,
        newStart: Int = 0,
        newCount: Int = 0,
        excluded: Bool = false
    ) {
        self.id = id
        self.header = header
        self.oldStart = oldStart
        self.oldCount = oldCount
        self.newStart = newStart
        self.newCount = newCount
        self.excluded = excluded
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        header = c.kindly(.header) ?? ""
        oldStart = c.kindly(.oldStart) ?? 0
        oldCount = c.kindly(.oldCount) ?? 0
        newStart = c.kindly(.newStart) ?? 0
        newCount = c.kindly(.newCount) ?? 0
        excluded = c.kindly(.excluded) ?? false
    }
}

/// Binds part actions strictly to a server-issued `FilePart.id` on that file, never to
/// client-split `FileDiff.stops`.
struct PartActionTarget: Equatable, Hashable, Sendable {
    let path: String
    let partID: String
    let contentHash: String?

    init?(file: ChangedFileItem, part: FilePart) {
        guard !part.id.isEmpty, file.parts.contains(where: { $0.id == part.id }) else { return nil }
        path = file.path
        partID = part.id
        contentHash = file.contentHash
    }

    var canUndo: Bool {
        guard let contentHash else { return false }
        return !partID.isEmpty && !contentHash.isEmpty
    }
}

struct PartUndoResponse: Decodable, Equatable, Sendable {
    var work: Work?
    var files: [ChangedFileItem]
    var undoRef: String?

    enum CodingKeys: String, CodingKey {
        case work, files
        case undoRef = "undo_ref"
    }

    init(work: Work? = nil, files: [ChangedFileItem] = [], undoRef: String? = nil) {
        self.work = work
        self.files = files
        self.undoRef = undoRef
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        work = c.kindly(.work)
        files = c.kindly(all: .files)
        undoRef = c.kindly(.undoRef)
    }
}

struct PartIncludeResponse: Decodable, Equatable, Sendable {
    var excludedParts: [String: [String]]

    enum CodingKeys: String, CodingKey {
        case excludedParts = "excluded_parts"
    }

    init(excludedParts: [String: [String]] = [:]) {
        self.excludedParts = excludedParts
    }

    private struct AnyKey: CodingKey {
        let stringValue: String
        var intValue: Int? { nil }
        init?(stringValue: String) { self.stringValue = stringValue }
        init?(intValue: Int) { nil }
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        guard let map = try? c.nestedContainer(keyedBy: AnyKey.self, forKey: .excludedParts) else {
            excludedParts = [:]
            return
        }
        var parsed: [String: [String]] = [:]
        for key in map.allKeys {
            let ids: [String] = map.kindly(all: key)
            if !ids.isEmpty { parsed[key.stringValue] = ids }
        }
        excludedParts = parsed
    }
}

struct FineMarkResponse: Decodable, Equatable, Sendable {
    let path: String
    var isFine: Bool
    var contentHash: String?

    enum CodingKeys: String, CodingKey {
        case path
        case isFine = "is_fine"
        case contentHash = "content_hash"
    }

    init(path: String, isFine: Bool = false, contentHash: String? = nil) {
        self.path = path
        self.isFine = isFine
        self.contentHash = contentHash
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        path = try c.decode(String.self, forKey: .path)
        isFine = c.kindly(.isFine) ?? false
        contentHash = c.kindly(.contentHash)
    }
}
