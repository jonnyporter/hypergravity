import Foundation

/// Shared ISO-8601 and Unix epoch timestamp helpers for `Glance` models.
enum GlanceTimestamp {
    static func decode<K: CodingKey>(
        _ container: KeyedDecodingContainer<K>,
        forKey key: K
    ) -> TimeInterval? {
        if let seconds = try? container.decodeIfPresent(Double.self, forKey: key) {
            return seconds.isFinite ? seconds : nil
        }
        if let intSeconds = try? container.decodeIfPresent(Int.self, forKey: key) {
            return Double(intSeconds)
        }
        if let raw = try? container.decodeIfPresent(String.self, forKey: key) {
            return parseISO8601(raw)?.timeIntervalSince1970
        }
        return nil
    }

    static func parseISO8601(_ raw: String) -> Date? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        let fractional = ISO8601DateFormatter()
        fractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = fractional.date(from: trimmed) {
            return date
        }
        let plain = ISO8601DateFormatter()
        plain.formatOptions = [.withInternetDateTime]
        return plain.date(from: trimmed)
    }

    static func formatISO8601(_ date: Date) -> String {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.string(from: date)
    }

    static func cappedText(_ raw: String, limit: Int) -> String {
        let normalized = raw
            .split(whereSeparator: { $0.isWhitespace || $0.isNewline })
            .joined(separator: " ")
        guard limit > 0 else { return "" }
        guard normalized.count > limit else { return normalized }
        if limit == 1 { return "…" }
        return String(normalized.prefix(limit - 1))
            .trimmingCharacters(in: .whitespacesAndNewlines) + "…"
    }

    static func optionalCappedText(_ raw: String?, limit: Int) -> String? {
        guard let raw else { return nil }
        let cleaned = cappedText(raw, limit: limit)
        return cleaned.isEmpty ? nil : cleaned
    }
}

/// The four fixed native forms allowed for data-driven agent widgets.
enum AgentWidgetForm: String, Codable, CaseIterable, Hashable, Sendable {
    case metric
    case progress
    case list
    case status
}

/// State dot values for the `status` agent widget form.
enum AgentWidgetStatus: String, Codable, CaseIterable, Hashable, Sendable {
    case waiting
    case ready
    case working
    case done
    case failed

    var label: String {
        switch self {
        case .waiting: return GlanceCopy.widgetStatusWaiting
        case .ready: return GlanceCopy.widgetStatusReady
        case .working: return GlanceCopy.widgetStatusWorking
        case .done: return GlanceCopy.widgetStatusDone
        case .failed: return GlanceCopy.widgetStatusFailed
        }
    }
}

/// One label/value row inside a `list` agent widget (capped at 4 rows).
struct AgentWidgetItem: Codable, Equatable, Hashable, Sendable {
    var label: String
    var value: String

    enum CodingKeys: String, CodingKey {
        case label
        case value
    }

    init(label: String, value: String) {
        self.label = GlanceTimestamp.cappedText(label, limit: AgentWidget.maxItemLabelLength)
        self.value = GlanceTimestamp.cappedText(value, limit: AgentWidget.maxItemValueLength)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawLabel = try c.decode(String.self, forKey: .label)
        let rawValue = (try? c.decodeIfPresent(String.self, forKey: .value)) ?? ""
        self.init(label: rawLabel, value: rawValue)
    }
}

/// Validated JSON payload for one agent-updated widget slot in the four fixed native forms.
struct AgentWidget: Codable, Equatable, Hashable, Identifiable, Sendable {
    static let maxSlots = 6
    static let maxSerializedBytes = 16 * 1024
    static let minUpdateInterval: TimeInterval = 15
    static let defaultExpirySeconds: TimeInterval = 6 * 3600

    static let maxTitleLength = 40
    static let maxByLength = 32
    static let maxMetricValueLength = 16
    static let maxProgressValueLength = 20
    static let maxNoteLength = 60
    static let maxItems = 4
    static let maxItemLabelLength = 32
    static let maxItemValueLength = 16

    static let reservedByLabels: Set<String> = ["hypergravity", "system", "verified", "mac"]

    var id: String { slot }
    var slot: String
    var form: AgentWidgetForm
    var title: String
    var value: String?
    /// Clamped to `0.0...1.0` for `progress` widgets.
    var progress: Double?
    var note: String?
    var status: AgentWidgetStatus?
    var items: [AgentWidgetItem]
    var by: String?
    var updatedAt: TimeInterval
    var expiresAt: TimeInterval?

    enum CodingKeys: String, CodingKey {
        case slot
        case form
        case title
        case value
        case progress
        case note
        case status
        case items
        case by
        case updatedAt = "updated_at"
        case expiresAt = "expires_at"
    }

    init(
        slot: String,
        form: AgentWidgetForm,
        title: String,
        value: String? = nil,
        progress: Double? = nil,
        note: String? = nil,
        status: AgentWidgetStatus? = nil,
        items: [AgentWidgetItem] = [],
        by: String? = nil,
        updatedAt: TimeInterval = 0,
        expiresAt: TimeInterval? = nil
    ) {
        let valueLimit = form == .metric ? Self.maxMetricValueLength : Self.maxProgressValueLength
        self.slot = slot.trimmingCharacters(in: .whitespacesAndNewlines)
        self.form = form
        self.title = GlanceTimestamp.cappedText(title, limit: Self.maxTitleLength)
        self.value = GlanceTimestamp.optionalCappedText(value, limit: valueLimit)
        if let progress, progress.isFinite {
            self.progress = min(max(progress, 0.0), 1.0)
        } else {
            self.progress = nil
        }
        self.note = GlanceTimestamp.optionalCappedText(note, limit: Self.maxNoteLength)
        self.status = status
        self.items = Array(items.prefix(Self.maxItems))
        self.by = GlanceTimestamp.optionalCappedText(by, limit: Self.maxByLength)
        self.updatedAt = updatedAt.isFinite ? max(0, updatedAt) : 0
        self.expiresAt = expiresAt.flatMap { $0.isFinite && $0 > 0 ? $0 : nil }
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawSlot = try c.decode(String.self, forKey: .slot).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !rawSlot.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .slot, in: c, debugDescription: "Empty widget slot.")
        }
        let form = try c.decode(AgentWidgetForm.self, forKey: .form)
        let title = (try? c.decodeIfPresent(String.self, forKey: .title)) ?? ""
        let value = try? c.decodeIfPresent(String.self, forKey: .value)
        let progress = try? c.decodeIfPresent(Double.self, forKey: .progress)
        let note = try? c.decodeIfPresent(String.self, forKey: .note)
        let rawStatus = try? c.decodeIfPresent(String.self, forKey: .status)
        let status = rawStatus.flatMap(AgentWidgetStatus.init(rawValue:))
        let rawItems = (try? c.decodeIfPresent([LossyItem].self, forKey: .items)) ?? []
        let items = rawItems.compactMap(\.value)
        let by = try? c.decodeIfPresent(String.self, forKey: .by)
        let updatedAt = GlanceTimestamp.decode(c, forKey: .updatedAt) ?? 0
        let expiresAt = GlanceTimestamp.decode(c, forKey: .expiresAt)

        self.init(
            slot: rawSlot,
            form: form,
            title: title,
            value: value,
            progress: progress,
            note: note,
            status: status,
            items: items,
            by: by,
            updatedAt: updatedAt,
            expiresAt: expiresAt
        )
    }

    var updatedDate: Date? { updatedAt > 0 ? Date(timeIntervalSince1970: updatedAt) : nil }
    var expiresDate: Date? { expiresAt.flatMap { $0 > 0 ? Date(timeIntervalSince1970: $0) : nil } }

    func isExpired(now: Date = Date()) -> Bool {
        guard let expiresAt, expiresAt > 0 else { return false }
        return now.timeIntervalSince1970 >= expiresAt
    }

    /// Strips all agent-supplied text, items, values, progress, status, and author for locked screens.
    var redactedForLockedScreen: AgentWidget {
        AgentWidget(
            slot: slot,
            form: form,
            title: "",
            value: nil,
            progress: nil,
            note: nil,
            status: nil,
            items: [],
            by: nil,
            updatedAt: updatedAt,
            expiresAt: expiresAt
        )
    }

    /// One-line summary for Settings rows.
    var previewLine: String {
        switch form {
        case .metric:
            return [value, note].compactMap { $0 }.joined(separator: ", ")
        case .progress:
            if let value { return value }
            if let progress { return "\(Int((progress * 100).rounded()))%" }
            return note ?? ""
        case .list:
            guard let first = items.first else { return note ?? "" }
            return first.value.isEmpty ? first.label : "\(first.label): \(first.value)"
        case .status:
            return [status?.label, note].compactMap { $0 }.joined(separator: ", ")
        }
    }

    /// Matches `^[a-z0-9][a-z0-9_-]{0,31}$` (ASCII only).
    static func isValidSlotID(_ raw: String) -> Bool {
        let bytes = Array(raw.utf8)
        guard (1...32).contains(bytes.count), let first = bytes.first else { return false }
        func isLowerAlnum(_ b: UInt8) -> Bool {
            (b >= UInt8(ascii: "a") && b <= UInt8(ascii: "z")) ||
            (b >= UInt8(ascii: "0") && b <= UInt8(ascii: "9"))
        }
        guard isLowerAlnum(first) else { return false }
        return bytes.dropFirst().allSatisfy { b in
            isLowerAlnum(b) || b == UInt8(ascii: "-") || b == UInt8(ascii: "_")
        }
    }

    static func isReservedBy(_ raw: String) -> Bool {
        let normalized = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return reservedByLabels.contains(normalized)
    }
}

private struct LossyItem: Decodable {
    let value: AgentWidgetItem?
    init(from decoder: Decoder) throws {
        value = try? AgentWidgetItem(from: decoder)
    }
}

/// Response wrapper for `GET /api/widgets`.
struct AgentWidgetsResponse: Codable, Equatable, Sendable {
    var widgets: [AgentWidget]

    enum CodingKeys: String, CodingKey {
        case widgets
    }

    init(widgets: [AgentWidget] = []) {
        self.widgets = Array(widgets.prefix(AgentWidget.maxSlots))
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let raw = (try? c.decodeIfPresent([LossyAgentWidget].self, forKey: .widgets)) ?? []
        widgets = Array(raw.compactMap(\.value).prefix(AgentWidget.maxSlots))
    }
}

struct LossyAgentWidget: Decodable {
    let value: AgentWidget?
    init(from decoder: Decoder) throws {
        value = try? AgentWidget(from: decoder)
    }
}
