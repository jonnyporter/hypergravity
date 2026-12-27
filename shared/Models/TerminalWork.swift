import Foundation

// MARK: - Tabs

/// One live shell tab or persisted terminal log from `/api/terminals`.
struct TerminalTab: Codable, Equatable, Hashable, Identifiable, Sendable {
    enum Status: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
        case running
        case exited
        case ended
        case closed
        case history
        case unknown

        init(from decoder: Decoder) throws {
            let raw = (try? decoder.singleValueContainer().decode(String.self)) ?? ""
            self = Status(rawValue: raw.lowercased()) ?? .unknown
        }
    }

    static let maxTitleLength = 18

    let id: String
    var sessionID: String?
    var title: String
    var cwd: String
    var status: Status
    var exitCode: Int?
    var port: Int?
    var isHistory: Bool
    var cols: Int
    var rows: Int
    var createdAt: String?
    var updatedAt: String?

    enum CodingKeys: String, CodingKey {
        case id, title, cwd, status, port, cols, rows
        case sessionID = "session_id"
        case exitCode = "exit_code"
        case isHistory = "is_history"
        case createdAt = "created_at"
        case updatedAt = "updated_at"
    }

    init(
        id: String,
        sessionID: String? = nil,
        title: String = "",
        cwd: String = "",
        status: Status = .running,
        exitCode: Int? = nil,
        port: Int? = nil,
        isHistory: Bool = false,
        cols: Int = 80,
        rows: Int = 24,
        createdAt: String? = nil,
        updatedAt: String? = nil
    ) {
        self.id = id
        self.sessionID = sessionID
        self.title = title
        self.cwd = cwd
        self.status = status
        self.exitCode = exitCode
        self.port = port
        self.isHistory = isHistory
        self.cols = max(1, cols)
        self.rows = max(1, rows)
        self.createdAt = createdAt
        self.updatedAt = updatedAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        sessionID = c.kindly(.sessionID)
        title = c.kindly(.title) ?? ""
        cwd = c.kindly(.cwd) ?? ""
        isHistory = c.kindly(.isHistory) ?? false
        if let decodedStatus: Status = c.kindly(.status) {
            status = decodedStatus
        } else {
            status = isHistory ? .history : .unknown
        }
        exitCode = c.kindly(.exitCode)
        port = c.kindly(.port)
        cols = max(1, c.kindly(.cols) ?? 80)
        rows = max(1, c.kindly(.rows) ?? 24)
        createdAt = c.kindly(.createdAt)
        updatedAt = c.kindly(.updatedAt)
    }

    var isLive: Bool {
        !isHistory && status == .running
    }

    var isEnded: Bool {
        isHistory || status == .exited || status == .ended || status == .closed || status == .history
    }

    static func truncateTitle(_ raw: String, limit: Int = maxTitleLength) -> String {
        guard limit > 0 else { return "" }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.count > limit else { return trimmed }
        if limit == 1 { return "…" }
        return String(trimmed.prefix(limit - 1)) + "…"
    }

    func displayTitle(limit: Int = maxTitleLength) -> String {
        var base = title.trimmingCharacters(in: .whitespacesAndNewlines)
        // An id as a title tells nobody anything; the folder does.
        if base.isEmpty || (base.count >= 8 && id.hasPrefix(base)) {
            base = cwd.split(separator: "/").last.map(String.init) ?? "shell"
        }
        return Self.truncateTitle(base, limit: limit)
    }

    func tabLabel(index: Int? = nil, limit: Int = maxTitleLength) -> String {
        var parts: [String] = []
        if let index { parts.append(String(index)) }
        var label = displayTitle(limit: limit)
        if isLive, let port, (1...65535).contains(port) {
            label += " (\(port))"
        }
        parts.append(label)
        return parts.joined(separator: " ")
    }
}

/// Answer from `GET /api/terminals?session=`.
struct TerminalListResponse: Decodable, Equatable, Sendable {
    var terminals: [TerminalTab]

    enum CodingKeys: CodingKey { case terminals }

    init(terminals: [TerminalTab] = []) {
        self.terminals = terminals
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        terminals = c.kindly(all: .terminals)
    }
}

/// Result of listing terminals while distinguishing an older helper (404) from an empty session.
struct TerminalListResult: Equatable, Sendable {
    var terminals: [TerminalTab]
    var isSupported: Bool
}

/// Body sent to `POST /api/terminals`.
struct TerminalCreateRequest: Encodable, Equatable, Sendable {
    var sessionID: String
    var title: String?
    var cols: Int
    var rows: Int

    enum CodingKeys: String, CodingKey {
        case title, cols, rows
        case sessionID = "session_id"
    }

    init(sessionID: String, title: String? = nil, cols: Int = 80, rows: Int = 24) {
        self.sessionID = sessionID
        self.title = title
        self.cols = max(1, cols)
        self.rows = max(1, rows)
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(sessionID, forKey: .sessionID)
        try c.encodeIfPresent(title, forKey: .title)
        try c.encode(max(1, cols), forKey: .cols)
        try c.encode(max(1, rows), forKey: .rows)
    }
}

/// Scrubbed scrollback response from `GET /api/terminals/{id}/log`.
struct TerminalLogResponse: BinaryResponse, Equatable, Sendable {
    var dataBase64: String?
    var text: String?
    var isHistory: Bool

    enum CodingKeys: String, CodingKey {
        case text
        case dataBase64 = "data"
        case isHistory = "is_history"
    }

    init(bytes: Data) {
        self.init(dataBase64: bytes.base64EncodedString())
    }

    init(dataBase64: String? = nil, text: String? = nil, isHistory: Bool = true) {
        self.dataBase64 = dataBase64
        self.text = text
        self.isHistory = isHistory
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        dataBase64 = c.kindly(.dataBase64)
        text = c.kindly(.text)
        isHistory = c.kindly(.isHistory) ?? true
    }

    var decodedData: Data {
        if let dataBase64, let raw = Data(base64Encoded: dataBase64) {
            return raw
        }
        return Data((text ?? "").utf8)
    }

    var decodedText: String {
        if let text { return text }
        if let dataBase64, let raw = Data(base64Encoded: dataBase64) {
            return String(decoding: raw, as: UTF8.self)
        }
        return ""
    }
}

/// Tracks open shell tabs and closed persisted logs for one session.
struct TerminalTabs: Equatable, Sendable {
    static let maxActivePTYs = 12
    static let foldThreshold = 8

    var tabs: [TerminalTab] = []
    var selectedID: String?

    init(tabs: [TerminalTab] = [], selectedID: String? = nil) {
        self.tabs = tabs
        if let selectedID, tabs.contains(where: { $0.id == selectedID }) {
            self.selectedID = selectedID
        } else {
            self.selectedID = Self.defaultSelection(in: tabs)
        }
    }

    var activeTabs: [TerminalTab] {
        tabs.filter(\.isLive)
    }

    var activeCount: Int {
        activeTabs.count
    }

    var canOpenNewTab: Bool {
        activeCount < Self.maxActivePTYs
    }

    var selectedTab: TerminalTab? {
        guard let selectedID else { return nil }
        return tabs.first { $0.id == selectedID }
    }

    /// Shows all live tabs and folds older closed logs once the total exceeds `foldThreshold`.
    func visibleTabs(showAllHistory: Bool = false) -> [TerminalTab] {
        guard !showAllHistory, tabs.count > Self.foldThreshold else { return tabs }
        let liveIDs = Set(tabs.filter(\.isLive).map(\.id))
        let historyBudget = max(0, Self.foldThreshold - liveIDs.count)
        let keptHistoryIDs = Set(
            tabs.filter { !liveIDs.contains($0.id) }.suffix(historyBudget).map(\.id)
        )
        return tabs.filter { liveIDs.contains($0.id) || keptHistoryIDs.contains($0.id) }
    }

    func hiddenHistoryCount(showAllHistory: Bool = false) -> Int {
        max(0, tabs.count - visibleTabs(showAllHistory: showAllHistory).count)
    }

    func needsCloseConfirmation(id: String) -> Bool {
        tabs.first(where: { $0.id == id })?.isLive == true
    }

    mutating func replace(with newTabs: [TerminalTab]) {
        tabs = newTabs
        if let selectedID, tabs.contains(where: { $0.id == selectedID }) {
            return
        }
        selectedID = Self.defaultSelection(in: tabs)
    }

    mutating func add(_ tab: TerminalTab, select: Bool = true) {
        if let index = tabs.firstIndex(where: { $0.id == tab.id }) {
            tabs[index] = tab
        } else {
            tabs.append(tab)
        }
        if select || selectedID == nil {
            selectedID = tab.id
        }
    }

    mutating func select(id: String) {
        guard tabs.contains(where: { $0.id == id }) else { return }
        selectedID = id
    }

    mutating func remove(id: String) {
        guard let index = tabs.firstIndex(where: { $0.id == id }) else { return }
        tabs.remove(at: index)
        if selectedID == id {
            if let live = tabs.last(where: \.isLive) {
                selectedID = live.id
            } else if !tabs.isEmpty {
                selectedID = tabs[min(index, tabs.count - 1)].id
            } else {
                selectedID = nil
            }
        }
    }

    mutating func markExited(id: String, code: Int?) {
        guard let index = tabs.firstIndex(where: { $0.id == id }) else { return }
        tabs[index].status = .exited
        tabs[index].exitCode = code
    }

    private static func defaultSelection(in tabs: [TerminalTab]) -> String? {
        tabs.last(where: \.isLive)?.id ?? tabs.last?.id
    }
}

// MARK: - WebSocket frames

/// JSON text frame sent from the app to `WS /ws/terminal/{id}`.
enum TerminalClientFrame: Codable, Equatable, Sendable {
    case input(Data)
    case resize(cols: Int, rows: Int)

    private enum CodingKeys: String, CodingKey {
        case type, data, cols, rows
    }

    static func input(_ text: String) -> TerminalClientFrame {
        .input(Data(text.utf8))
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let type = try c.decode(String.self, forKey: .type)
        switch type {
        case "input":
            let encoded = try c.decode(String.self, forKey: .data)
            guard let bytes = Data(base64Encoded: encoded) else {
                throw DecodingError.dataCorruptedError(
                    forKey: .data,
                    in: c,
                    debugDescription: "Terminal input frame contains invalid base64."
                )
            }
            self = .input(bytes)
        case "resize":
            let cols = max(1, try c.decode(Int.self, forKey: .cols))
            let rows = max(1, try c.decode(Int.self, forKey: .rows))
            self = .resize(cols: cols, rows: rows)
        default:
            throw DecodingError.dataCorruptedError(
                forKey: .type,
                in: c,
                debugDescription: "Unknown client terminal frame type: \(type)."
            )
        }
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        switch self {
        case let .input(data):
            try c.encode("input", forKey: .type)
            try c.encode(data.base64EncodedString(), forKey: .data)
        case let .resize(cols, rows):
            try c.encode("resize", forKey: .type)
            try c.encode(max(1, cols), forKey: .cols)
            try c.encode(max(1, rows), forKey: .rows)
        }
    }

    func encodeData() throws -> Data {
        try JSONEncoder().encode(self)
    }

    static func decode(_ data: Data) throws -> TerminalClientFrame {
        try JSONDecoder().decode(TerminalClientFrame.self, from: data)
    }
}

/// JSON text frame sent from the helper over `WS /ws/terminal/{id}`.
enum TerminalServerFrame: Codable, Equatable, Sendable {
    case output(Data)
    case ready(isHistory: Bool)
    case exit(code: Int?)
    case unknown(type: String)

    private enum CodingKeys: String, CodingKey {
        case type, data, code
        case isHistory = "is_history"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let type = try c.decode(String.self, forKey: .type)
        switch type {
        case "output":
            let encoded = try c.decode(String.self, forKey: .data)
            guard let bytes = Data(base64Encoded: encoded) else {
                throw DecodingError.dataCorruptedError(
                    forKey: .data,
                    in: c,
                    debugDescription: "Terminal output frame contains invalid base64."
                )
            }
            self = .output(bytes)
        case "ready":
            self = .ready(isHistory: c.kindly(.isHistory) ?? false)
        case "exit":
            self = .exit(code: c.kindly(.code))
        default:
            self = .unknown(type: type)
        }
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        switch self {
        case let .output(data):
            try c.encode("output", forKey: .type)
            try c.encode(data.base64EncodedString(), forKey: .data)
        case let .ready(isHistory):
            try c.encode("ready", forKey: .type)
            try c.encode(isHistory, forKey: .isHistory)
        case let .exit(code):
            try c.encode("exit", forKey: .type)
            try c.encode(code, forKey: .code)
        case let .unknown(type):
            try c.encode(type, forKey: .type)
        }
    }

    func encodeData() throws -> Data {
        try JSONEncoder().encode(self)
    }

    static func decode(_ data: Data) -> TerminalServerFrame? {
        try? JSONDecoder().decode(TerminalServerFrame.self, from: data)
    }
}

// MARK: - Ask about this excerpts

/// Request body sent to `POST /api/terminals/{id}/excerpt`.
struct TerminalExcerptRequest: Encodable, Equatable, Sendable {
    var text: String?
    var lines: Int

    init(text: String? = nil, lines: Int = TerminalExcerpt.defaultLines) {
        self.text = text
        self.lines = max(1, lines)
    }

    enum CodingKeys: String, CodingKey {
        case text, lines
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encodeIfPresent(text, forKey: .text)
        try c.encode(max(1, lines), forKey: .lines)
    }
}

/// Response body returned by `POST /api/terminals/{id}/excerpt`.
struct TerminalExcerptResponse: Decodable, Equatable, Sendable {
    var text: String

    enum CodingKeys: CodingKey { case text }

    init(text: String = "") {
        self.text = text
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        text = c.kindly(.text) ?? ""
    }
}

/// Prepares capped excerpts for server-side scrubbing and inserts results into the message draft.
enum TerminalExcerpt {
    static let defaultLines = 40
    static let maxCharacters = 16_384

    static func lastLines(from scrollback: String, count: Int = defaultLines) -> String {
        guard count > 0, !scrollback.isEmpty else { return "" }
        let normalized = scrollback.replacingOccurrences(of: "\r\n", with: "\n")
        var lines = normalized.split(separator: "\n", omittingEmptySubsequences: false)
        if lines.last == "" { lines.removeLast() }
        guard !lines.isEmpty else { return "" }
        return lines.suffix(count).joined(separator: "\n")
    }

    /// Prepares a local preview excerpt using explicit selection (keeping the prefix if oversized)
    /// or the last `lines` of scrollback (keeping the suffix if oversized), capped to `maxChars`.
    /// Do not use this before server-side scrubbing; use `requestBody` so secrets are never sliced first.
    static func prepare(
        selection: String?,
        scrollback: String,
        lines: Int = defaultLines,
        maxChars: Int = maxCharacters
    ) -> String {
        guard maxChars > 0 else { return "" }
        if let selection, !selection.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return selection.count <= maxChars ? selection : String(selection.prefix(maxChars))
        }
        let tail = lastLines(from: scrollback, count: lines)
        return tail.count <= maxChars ? tail : String(tail.suffix(maxChars))
    }

    /// Passes the full selection or last `lines` so the helper scrubs secrets and neutralizes
    /// closing tags before applying its `16_384`-character cap.
    static func requestBody(
        selection: String?,
        scrollback: String,
        lines: Int = defaultLines
    ) -> TerminalExcerptRequest {
        let source: String
        if let selection, !selection.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            source = selection
        } else {
            source = lastLines(from: scrollback, count: lines)
        }
        return TerminalExcerptRequest(text: source.isEmpty ? nil : source, lines: lines)
    }

    /// Appends a scrubbed excerpt to a draft without sending it.
    static func insertIntoDraft(existing: String, excerpt: String) -> String {
        guard !excerpt.isEmpty else { return existing }
        if existing.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return excerpt
        }
        if existing.hasSuffix("\n\n") {
            return existing + excerpt
        }
        if existing.hasSuffix("\n") {
            return existing + "\n" + excerpt
        }
        return existing + "\n\n" + excerpt
    }
}

// MARK: - Copy setup strip

/// Latest copy setup run from `GET /api/sessions/{id}/setup`.
struct SetupStatus: Codable, Equatable, Sendable {
    enum State: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
        case idle
        case running
        case ready
        case failed
        case unknown

        init(from decoder: Decoder) throws {
            guard let raw = try? decoder.singleValueContainer().decode(String.self) else {
                self = .unknown
                return
            }
            switch raw.lowercased() {
            case "", "idle", "none":
                self = .idle
            case "running", "pending", "working":
                self = .running
            case "ready", "ok", "done", "succeeded", "passed":
                self = .ready
            case "failed", "error":
                self = .failed
            default:
                self = .unknown
            }
        }
    }

    var state: State
    var step: String?
    var line: String
    var missing: [String]
    var terminalID: String?
    struct Pending: Codable, Equatable, Sendable {
        var command: String
        var trustHash: String
        var previewURL: String?

        enum CodingKeys: String, CodingKey {
            case command
            case trustHash = "trust_hash"
            case previewURL = "preview_url"
        }
    }

    var pending: [Pending]?
    var copyPath: String?
    var trustHashes: [String]
    var updatedAt: String?

    enum CodingKeys: String, CodingKey {
        case state, step, line, missing
        case pending = "pending_commands"
        case copyPath = "copy_path"
        case terminalID = "terminal_id"
        case trustHashes = "trust_hashes"
        case updatedAt = "updated_at"
    }

    init(
        state: State = .idle,
        step: String? = nil,
        line: String = "",
        missing: [String] = [],
        terminalID: String? = nil,
        trustHashes: [String] = [],
        updatedAt: String? = nil
    ) {
        self.state = state
        self.step = step
        self.line = line
        self.missing = missing
        self.terminalID = terminalID
        self.trustHashes = trustHashes
        self.updatedAt = updatedAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        state = c.kindly(.state) ?? .unknown
        step = c.kindly(.step)
        line = c.kindly(.line) ?? ""
        missing = c.kindly(all: .missing)
        terminalID = c.kindly(.terminalID)
        pending = c.kindly(.pending)
        copyPath = c.kindly(.copyPath)
        trustHashes = c.kindly(all: .trustHashes)
        updatedAt = c.kindly(.updatedAt)
    }

    var dismissalKey: String {
        [
            state.rawValue,
            step ?? "",
            line,
            missing.joined(separator: ","),
            updatedAt ?? "",
        ].joined(separator: "|")
    }
}

/// Result of fetching setup state while handling older helpers (404).
struct SetupStatusResult: Equatable, Sendable {
    var status: SetupStatus?
    var isSupported: Bool
}

/// Body sent to `POST /api/sessions/{id}/setup/retry`.
struct SetupRetryRequest: Encodable, Equatable, Sendable {
    var trustHashes: [String]?

    enum CodingKeys: String, CodingKey {
        case trustHashes = "trust_hashes"
    }

    init(trustHashes: [String]? = nil) {
        self.trustHashes = trustHashes
    }
}

/// Visibility and actions for the setup strip shown above the transcript.
struct SetupStripState: Equatable, Sendable {
    var status: SetupStatus?
    var isSupported = true
    var dismissedKey: String?

    init(status: SetupStatus? = nil, isSupported: Bool = true, dismissedKey: String? = nil) {
        self.status = status
        self.isSupported = isSupported
        self.dismissedKey = dismissedKey
    }

    var isVisible: Bool {
        guard isSupported, let status else { return false }
        guard status.state == .running || status.state == .failed || (status.state == .ready && !status.line.isEmpty) else { return false }
        return dismissedKey != status.dismissalKey
    }

    var message: String {
        guard let status else { return "" }
        switch status.state {
        case .running:
            return status.line.isEmpty ? Copy.Setup.running(status.step ?? "setup") : status.line
        case .failed:
            return status.line.isEmpty
                ? Copy.Setup.failed(status.missing.first ?? status.step ?? "setup")
                : status.line
        case .ready:
            return status.line
        case .idle, .unknown:
            return ""
        }
    }

    var canOpenOutput: Bool {
        guard let terminalID = status?.terminalID else { return false }
        return !terminalID.isEmpty
    }

    var canRetry: Bool {
        status?.state == .failed
    }

    mutating func update(_ newStatus: SetupStatus?) {
        status = newStatus
        isSupported = true
        if newStatus == nil || (newStatus?.state == .ready && newStatus?.line == "") || newStatus?.state == .idle {
            dismissedKey = nil
        }
    }

    mutating func dismiss() {
        dismissedKey = status?.dismissalKey
    }

    mutating func markUnsupported() {
        isSupported = false
        status = nil
    }
}

// MARK: - iPhone missing-keys bar

/// Keys shown on the two-row iPhone terminal key bar.
enum TerminalKey: String, Equatable, Hashable, CaseIterable, Sendable {
    case escape, tab, ctrl, alt, ctrlC, ctrlD, left, right
    case pipe, tilde, slash, dash, ctrlZ, up, down, keyboard

    static let firstRow: [TerminalKey] = [.escape, .tab, .ctrl, .alt, .ctrlC, .ctrlD, .left, .right]
    static let secondRow: [TerminalKey] = [.pipe, .tilde, .slash, .dash, .ctrlZ, .up, .down, .keyboard]

    var label: String {
        switch self {
        case .escape: return Copy.Screen.labelEsc
        case .tab: return Copy.Screen.labelTab
        case .ctrl: return Copy.Screen.labelCtrl
        case .alt: return Copy.Screen.labelAlt
        case .ctrlC: return "^C"
        case .ctrlD: return "^D"
        case .left: return "←"
        case .right: return "→"
        case .pipe: return "|"
        case .tilde: return "~"
        case .slash: return "/"
        case .dash: return "-"
        case .ctrlZ: return "^Z"
        case .up: return "↑"
        case .down: return "↓"
        case .keyboard: return Copy.Screen.labelKb2
        }
    }

    var spokenLabel: String {
        switch self {
        case .escape: return Copy.Screen.labelEscape
        case .tab: return Copy.Screen.labelTab
        case .ctrl: return Copy.Screen.labelControl
        case .alt: return Copy.Screen.labelOption
        case .ctrlC: return Copy.Screen.labelControlC
        case .ctrlD: return Copy.Screen.labelControlD
        case .left: return Copy.Screen.labelLeftArrow
        case .right: return Copy.Screen.labelRightArrow
        case .pipe: return Copy.Screen.labelPipe
        case .tilde: return Copy.Screen.labelTilde
        case .slash: return Copy.Screen.labelSlash
        case .dash: return Copy.Screen.labelDash
        case .ctrlZ: return Copy.Screen.labelControlZ
        case .up: return Copy.Screen.labelUpArrow
        case .down: return Copy.Screen.labelDownArrow
        case .keyboard: return Copy.Screen.labelKeyboard
        }
    }
}

/// Sticky `Ctrl`/`Alt` modifier state and byte encoding for the iPhone terminal key bar.
struct TerminalKeyBarModel: Equatable, Sendable {
    enum Action: Equatable, Sendable {
        case send(Data)
        case toggleKeyboard
        case none
    }

    var ctrlArmed = false
    var altArmed = false

    mutating func press(_ key: TerminalKey) -> Action {
        switch key {
        case .ctrl:
            ctrlArmed.toggle()
            return .none
        case .alt:
            altArmed.toggle()
            return .none
        case .keyboard:
            return .toggleKeyboard
        case .escape:
            return consumeSpecial(Data([0x1b]), allowAltPrefix: false)
        case .tab:
            return consumeSpecial(Data([0x09]), allowAltPrefix: true)
        case .ctrlC:
            return consumeSpecial(Data([0x03]), allowAltPrefix: true)
        case .ctrlD:
            return consumeSpecial(Data([0x04]), allowAltPrefix: true)
        case .ctrlZ:
            return consumeSpecial(Data([0x1a]), allowAltPrefix: true)
        case .left:
            return consumeSpecial(Data("\u{1b}[D".utf8), allowAltPrefix: false)
        case .right:
            return consumeSpecial(Data("\u{1b}[C".utf8), allowAltPrefix: false)
        case .up:
            return consumeSpecial(Data("\u{1b}[A".utf8), allowAltPrefix: false)
        case .down:
            return consumeSpecial(Data("\u{1b}[B".utf8), allowAltPrefix: false)
        case .pipe:
            return .send(applyModifiers(to: "|"))
        case .tilde:
            return .send(applyModifiers(to: "~"))
        case .slash:
            return .send(applyModifiers(to: "/"))
        case .dash:
            return .send(applyModifiers(to: "-"))
        }
    }

    /// Applies armed sticky `Ctrl`/`Alt` modifiers to the first character, then resets both.
    mutating func applyModifiers(to text: String) -> Data {
        guard !text.isEmpty else { return Data() }
        guard ctrlArmed || altArmed else { return Data(text.utf8) }
        defer {
            ctrlArmed = false
            altArmed = false
        }
        let first = text[text.startIndex]
        let rest = Data(text[text.index(after: text.startIndex)...].utf8)
        var head = Data(String(first).utf8)
        if ctrlArmed, let control = Self.controlByte(for: first) {
            head = Data([control])
        }
        if altArmed {
            var out = Data([0x1b])
            out.append(head)
            out.append(rest)
            return out
        }
        head.append(rest)
        return head
    }

    mutating func resetModifiers() {
        ctrlArmed = false
        altArmed = false
    }

    private mutating func consumeSpecial(_ bytes: Data, allowAltPrefix: Bool) -> Action {
        let shouldPrefixAlt = altArmed && allowAltPrefix
        ctrlArmed = false
        altArmed = false
        if shouldPrefixAlt {
            var out = Data([0x1b])
            out.append(bytes)
            return .send(out)
        }
        return .send(bytes)
    }

    private static func controlByte(for character: Character) -> UInt8? {
        guard let ascii = character.asciiValue else { return nil }
        switch ascii {
        case UInt8(ascii: "a")...UInt8(ascii: "z"), UInt8(ascii: "A")...UInt8(ascii: "Z"):
            return ascii & 0x1f
        case UInt8(ascii: "@"), UInt8(ascii: " "):
            return 0x00
        case UInt8(ascii: "["):
            return 0x1b
        case UInt8(ascii: "\\"):
            return 0x1c
        case UInt8(ascii: "]"):
            return 0x1d
        case UInt8(ascii: "^"):
            return 0x1e
        case UInt8(ascii: "_"), UInt8(ascii: "/"):
            return 0x1f
        case UInt8(ascii: "?"):
            return 0x7f
        default:
            return nil
        }
    }
}
