import Foundation

// MARK: - Memory

/// Memory in the unit the Mac names its own in: "17.4", "36" and "128".
enum MemoryWords {
    static func number(_ gigabytes: Double) -> String {
        let value = max(0, gigabytes)
        return value.formatted(.number.precision(.fractionLength(value < 99.95 ? 0...1 : 0...0)).locale(AppLanguage.locale))
    }

    static func gigabytes(_ gigabytes: Double) -> String { unit(number(gigabytes)) }

    /// Never wider than "7.8", so that a row of them keeps its place while the numbers change.
    static func short(_ gigabytes: Double) -> String {
        let value = max(0, gigabytes)
        return unit(value.formatted(.number.precision(.fractionLength(0...(value < 9.95 ? 1 : 0))).locale(AppLanguage.locale)))
    }

    private static func unit(_ number: String) -> String { tr("MemoryWords.gigabytes", "{1} GB", number) }

    /// What the ring can't show: that the model is loaded and yet mostly on the disk, or that
    /// the whole Mac is short of memory.
    static func note(status: ServerStatus?, share: MemoryShare?) -> String? {
        if let share, share.isModelMostlyOnDisk {
            return tr("MemoryWords.note", "The model is loaded, but macOS moved {1} of its {2} to disk while unused. The first reply takes longer.", "\(number(share.modelOnDisk))", "\(gigabytes(share.model + share.modelOnDisk))")
        }
        guard let swap = status?.swapUsedGB, swap >= 1 else { return nil }
        return tr("MemoryWords.note.2", "Low memory. macOS moved {1} to disk.", "\(gigabytes(swap))")
    }
}

extension ModelInfo {
    /// In the same unit as the Mac's memory, so the two can be compared.
    var sizeGB: Double { Double(sizeBytes) / 1_073_741_824 }

    var sizeText: String { sizeBytes > 0 ? MemoryWords.gigabytes(sizeGB) : "" }

    /// One line on whether it can be used here.
    var fitText: String {
        // Without a size nobody can tell.
        if sizeBytes <= 0 { return isVision ? tr("ModelInfo.fitText", "Size unknown, supports images") : tr("ModelInfo.fitText.2", "Size unknown") }
        if !fitsInMemory { return tr("ModelInfo.fitText.3", "Too large for your Mac") }
        return isVision ? tr("ModelInfo.fitText.4", "Fits, supports images") : tr("ModelInfo.fitText.5", "Fits")
    }
}

// MARK: - Choices

/// Choices that are named the same on the Mac and on the phone.
enum ChoiceWords {
    static var ownCopy: String { tr("ChoiceWords.ownCopy", "Work in a separate copy") }
    static var ownCopyNote: String { tr("ChoiceWords.ownCopyNote", "Uses a separate folder and Git branch. Your files stay untouched until you merge.") }

    static var askAgent: String { tr("ChoiceWords.askAgent", "Ask agent") }
    static var aboutChanges: String { "About these changes: " }
    static func aboutLost(_ branch: String) -> String { "About the lines missing from \(branch): " }

    /// In the empty message box. While the agent waits for a yes or an answer, that is given above
    /// the box, so the box does not speak of its work then.
    static func prompt(isWorking: Bool, isWaiting: Bool) -> String {
        isWorking && !isWaiting ? tr("ChoiceWords.prompt", "Queue or steer while working") : tr("ChoiceWords.prompt.2", "Message the agent")
    }
}

/// Choices for a session that the Mac has not confirmed yet.
struct SessionChanges: Equatable, Sendable {
    var mode: AgentMode?
    var fast: Bool?
    var effort: ReasoningEffort?
    var sandbox: SandboxPolicy?
    var context: Int?
    var approvesEverything: Bool?
    /// Who works in it from now on.
    var worker: Worker?
    var folder: String?
    var title: String?
    var pinned: Bool?
    /// `"off"`, `"needs_you"`, or an ISO-8601 UTC timestamp.
    var later: String?
    var archived: Bool?

    func applied(to session: SessionSummary, archivedAt: String? = nil) -> SessionSummary {
        var session = session
        // Bypass shows only once the helper has it, and its warning stays until the helper says it is off.
        if let mode, mode != .bypass, session.agentMode != .bypass { session.agentMode = mode }
        if let fast { session.fast = fast }
        if worker != nil { session.fast = false }
        if let effort { session.reasoningEffort = effort }
        if let sandbox { session.sandboxPolicy = sandbox }
        if let context { session.contextLength = context }
        if let approvesEverything { session.autoApprove = approvesEverything }
        if let worker { session.worker = worker }
        if let folder { session.workspacePath = folder }
        if let title { session.title = title }
        if let pinned { session.pinned = pinned }
        if let later {
            if later == "off" {
                session.laterUntil = nil
            } else if !later.isEmpty {
                session.laterUntil = later
            }
        }
        if let archived {
            session.archivedAt = archived ? (session.archivedAt ?? archivedAt ?? TimestampFormatter.iso()) : nil
        }
        return session
    }
}

/// Shows a choice the moment it is made. What the Mac last said stays underneath and comes back
/// if it refuses.
struct PendingChanges: Sendable {
    private var changes: [(id: Int, change: SessionChanges, archivedAt: String?)] = []
    private var lastID = 0

    var isEmpty: Bool { changes.isEmpty }

    mutating func add(_ change: SessionChanges, at now: Date = Date()) -> Int {
        lastID += 1
        // Capture once so repeated polls produce the same optimistic archive timestamp.
        let archivedAt = change.archived == true ? TimestampFormatter.iso(now) : nil
        changes.append((lastID, change, archivedAt))
        return lastID
    }

    mutating func remove(_ id: Int) {
        changes.removeAll { $0.id == id }
    }

    func applied(to session: SessionSummary) -> SessionSummary {
        changes.reduce(session) { $1.change.applied(to: $0, archivedAt: $1.archivedAt) }
    }
}

extension AgentMode {
    static func lastChoice(in defaults: UserDefaults) -> Self {
        guard let raw = defaults.string(forKey: "LastMode"), let mode = Self(rawValue: raw) else { return .auto }
        return mode.wire
    }

    func starting(on status: ServerStatus?, approved: String?) -> Self {
        guard let approved, !approved.isEmpty, status?.bypassModes == true,
              status?.serverID == approved else { return wire }
        return .bypass
    }

    func remembered(after choice: Self?, in folder: String) -> Self {
        guard let choice, choice != .bypass, !ConversationDisplay.isQuestionFolder(folder) else { return self }
        return choice
    }

    func showsSandbox(for agent: AgentInfo?) -> Bool {
        self == .agent || (self == .auto && (agent == nil || agent?.id == Worker.local || agent?.kind == .api))
    }

    func reviewNote(for agent: AgentInfo?) -> String? {
        guard let agent else { return nil }
        if agent.id == "pi" || agent.parentID == "pi" { return Copy.Freely.pi }
        guard self == .auto, !showsSandbox(for: agent) else { return nil }
        return Copy.Freely.review(agent.name)
    }

    /// What it does on its own and what it asks for first.
    ///
    /// - Parameter asksForFiles: off when changes to files need no answer.
    func explanation(asksForFiles: Bool = true) -> String {
        switch self {
        case .ask: return Copy.Freely.ask
        case .plan: return Copy.Freely.plan
        case .agent: return asksForFiles ? Copy.Freely.agent : Copy.Freely.agentWithFiles
        case .auto: return Copy.Freely.auto
        case .bypass: return Copy.Freely.bypass
        }
    }
}

extension SandboxPolicy {
    var title: String {
        switch self {
        case .workspace: return tr("SandboxPolicy.title", "This folder only")
        case .readOnly: return tr("SandboxPolicy.title.2", "Nowhere")
        case .unrestricted: return tr("SandboxPolicy.title.3", "Anywhere on your Mac")
        }
    }

    var note: String {
        switch self {
        case .workspace: return tr("SandboxPolicy.note", "Plus standard build caches")
        case .readOnly: return tr("SandboxPolicy.note.2", "Commands can read, not write")
        case .unrestricted: return tr("SandboxPolicy.note.3", "Needed for Xcode, Docker, and Homebrew")
        }
    }

    /// For a line that sums up several choices.
    var summary: String {
        switch self {
        case .workspace: return tr("SandboxPolicy.summary", "Shell in this folder")
        case .readOnly: return tr("SandboxPolicy.summary.2", "Shell can only read")
        case .unrestricted: return tr("SandboxPolicy.summary.3", "Shell anywhere on your Mac")
        }
    }
}

extension ReasoningEffort {
    var word: String {
        switch self {
        case .none: return tr("ReasoningEffort.word", "Off")
        case .on: return tr("ReasoningEffort.word.2", "On")
        case .minimal: return tr("ReasoningEffort.word.3", "Minimal")
        case .low: return tr("ReasoningEffort.word.4", "Low")
        case .medium: return tr("ReasoningEffort.word.5", "Medium")
        case .high: return tr("ReasoningEffort.word.6", "High")
        case .xhigh: return tr("ReasoningEffort.word.7", "Extra high")
        case .max: return tr("ReasoningEffort.word.8", "Max")
        case .ultra: return tr("ReasoningEffort.word.9", "Ultra")
        case .persistent: return tr("ReasoningEffort.word.10", "Persistent")
        default:
            guard let first = rawValue.first else { return rawValue }
            return first.uppercased() + rawValue.dropFirst()
        }
    }
}

// MARK: - Paths

enum PathWords {
    /// `~` for the home folder.
    static func short(_ path: String) -> String {
        let parts = path.split(separator: "/", omittingEmptySubsequences: true)
        guard path.hasPrefix("/Users/"), parts.count >= 2, parts[1] != "Shared" else { return path }
        return (["~"] + parts.dropFirst(2).map(String.init)).joined(separator: "/")
    }

    static func name(_ path: String) -> String {
        let name = (path as NSString).lastPathComponent
        return name.isEmpty ? path : name
    }
}

// MARK: - The Mac

enum MacWords {
    /// The switch in the Mac app, named the same on the phone.
    static var opensAtStart: String { tr("MacWords.opensAtStart", "Open at login") }
    /// Before someone has logged in, macOS opens nothing.
    static var opensAtStartNote: String { tr("MacWords.opensAtStartNote", "Ready for your phone once you log in.") }
    static var staysInMenuBar: String { tr("MacWords.staysInMenuBar", "Stay in menu bar") }
    static var staysInMenuBarNote: String { tr("MacWords.staysInMenuBarNote", "Keeps working in the menu bar for your phone when the window closes.") }

    /// What sort of Mac it is, from its name on the network. The name itself is often long and
    /// may carry a person's name.
    static func kind(_ name: String) -> String {
        let plain = name.lowercased().filter(\.isLetter)
        for (part, kind) in [
            ("macbook", "MacBook"), ("macmini", "Mac mini"), ("macstudio", "Mac Studio"),
            ("macpro", "Mac Pro"), ("imac", "iMac"),
        ] where plain.contains(part) {
            return kind
        }
        return "Mac"
    }
}

extension ActiveRoute {
    /// Where the connection runs now.
    var place: String {
        switch self {
        case .lan: return tr("ActiveRoute.place", "On Wi-Fi")
        case .tailscale: return tr("ActiveRoute.place.2", "Over Tailscale")
        case .wormhole: return tr("ActiveRoute.place.3", "Through the relay")
        }
    }
}

// MARK: - Counting

/// Sentences one after the other. Some of them are short lines without a period of their own.
enum SentenceWords {
    static func joined(_ parts: [String?]) -> String {
        parts.compactMap { $0 }.filter { !$0.isEmpty }.map { part in
            [".", "?", "!", "…", ":"].contains(where: part.hasSuffix) ? part : part + "."
        }.joined(separator: " ")
    }
}

enum CountWords {
    /// Fixed locale for machine-readable decimal strings.
    static let english = Locale(identifier: "en_US")

    /// "1,200"
    static func number(_ count: Int) -> String { count.formatted(.number.locale(AppLanguage.locale)) }

    static func files(_ count: Int) -> String { trPlural("CountWords.file", count, "{1} file", "{1} files", CountWords.number(count)) }
    static func lines(_ count: Int) -> String { trPlural("CountWords.line", count, "{1} line", "{1} lines", CountWords.number(count)) }
    static func commits(_ count: Int) -> String { trPlural("CountWords.commit", count, "{1} commit", "{1} commits", CountWords.number(count)) }
    /// Below a list that is cut.
    static func more(_ count: Int) -> String { trPlural("CountWords.more", count, "and {1} more", "and {1} more", "\(number(count))") }

    /// "9 lines added and 3 removed", leaving out what is zero.
    static func changes(added: Int, removed: Int) -> String {
        switch (added, removed) {
        case (0, 0): return tr("CountWords.changes", "No lines changed")
        case (_, 0): return trPlural("CountWords.changes.2", added, "{1} line added", "{1} lines added", "\(CountWords.number(added))")
        case (0, _): return trPlural("CountWords.changes.3", removed, "{1} line removed", "{1} lines removed", "\(CountWords.number(removed))")
        default: return tr("CountWords.changes.4", "{1} added and {2} removed", "\(lines(added))", "\(number(removed))")
        }
    }
}

// MARK: - Time

enum TimestampFormatter {
    private static let isoWithFractional: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f
    }()

    private static let isoStandard: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()

    static func parse(_ raw: String) -> Date? {
        isoWithFractional.date(from: raw) ?? isoStandard.date(from: raw)
    }

    static func iso(_ date: Date = Date()) -> String {
        isoStandard.string(from: date)
    }

    /// The time for today, the day for anything older.
    static func short(_ raw: String, now: Date = Date()) -> String {
        parse(raw).map { short($0, now: now) } ?? ""
    }

    static func short(_ date: Date, now: Date = Date(), calendar: Calendar = .current) -> String {
        if calendar.isDate(date, inSameDayAs: now) {
            return date.formatted(Date.FormatStyle(date: .omitted, time: .shortened).locale(AppLanguage.locale))
        }
        if calendar.isDate(date, equalTo: now, toGranularity: .year) {
            return date.formatted(.dateTime.day().month(.abbreviated).locale(AppLanguage.locale))
        }
        return date.formatted(.dateTime.day().month(.abbreviated).year().locale(AppLanguage.locale))
    }
}

enum DurationFormatter {
    /// "4 s", "2 min 10 s".
    static func short(seconds: Double) -> String {
        let total = Int(max(0, seconds).rounded())
        if total < 60 { return tr("DurationFormatter.short", "{1} s", "\(max(total, 1))") }
        let rest = total % 60
        return rest == 0 ? tr("DurationFormatter.short.2", "{1} min", "\(total / 60)") : tr("DurationFormatter.short.3", "{1} min {2} s", "\(total / 60)", "\(rest)")
    }

    /// A running clock: "0:48", "1:02:10".
    static func clock(seconds: Double) -> String {
        let total = Int(max(0, seconds))
        let (hours, minutes, rest) = (total / 3600, total / 60 % 60, total % 60)
        return hours > 0
            ? String(format: "%d:%02d:%02d", hours, minutes, rest)
            : String(format: "%d:%02d", minutes, rest)
    }

    static func clock(since start: Date, now: Date) -> String {
        clock(seconds: now.timeIntervalSince(start))
    }

    /// For VoiceOver, which would read a clock as a time of day.
    static func spoken(seconds: Double) -> String {
        Duration.seconds(Int(max(0, seconds))).formatted(.units(allowed: [.hours, .minutes, .seconds], width: .wide).locale(AppLanguage.locale))
    }
}

extension String {
    /// As much of a name as fits beside other words. It ends after a word wherever that leaves
    /// at least half of it.
    func cut(to limit: Int) -> String {
        guard count > limit else { return self }
        var start = prefix(limit)
        if self[start.endIndex].isLetter || self[start.endIndex].isNumber, let space = start.lastIndex(of: " "),
           start.distance(from: start.startIndex, to: space) * 2 >= limit {
            start = start[..<space]
        }
        return start.trimmingCharacters(in: .whitespaces.union(.punctuationCharacters)) + "…"
    }
}

extension AppLanguage {
    /// Native names stay recognizable even after selecting an unfamiliar language.
    static func name(_ tag: String) -> String {
        switch tag {
        case "de": "Deutsch"
        case "es": "Español"
        case "fr": "Français"
        case "ja": "日本語"
        case "ko": "한국어"
        case "pl": "Polski"
        case "pt-BR": "Português (Brasil)"
        case "ru": "Русский"
        case "sv": "Svenska"
        case "zh": "简体中文"
        default: "English"
        }
    }

    var automaticName: String { Copy.Language.automatic(Self.name(system)) }
    var selectionName: String { choice.map(Self.name) ?? automaticName }
}
