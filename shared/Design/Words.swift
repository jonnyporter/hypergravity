import Foundation

// MARK: - Memory

/// Memory in the unit the Mac names its own in, without needless decimals.
enum MemoryWords {
    static func number(_ gigabytes: Double) -> String {
        let value = max(0, gigabytes)
        if value >= 0.05, value < 0.95 { return value.formatted(.number.precision(.fractionLength(1))) }
        return value.formatted(.number.precision(.fractionLength(0)))
    }

    static func gigabytes(_ gigabytes: Double) -> String { "\(number(gigabytes)) GB" }

    /// What the ring can't show: that the model is loaded and yet mostly on the disk, or that
    /// the whole Mac is short of memory.
    static func note(status: ServerStatus?, share: MemoryShare?) -> String? {
        if let share, share.isModelMostlyOnDisk {
            return "The model is loaded, but \(number(share.modelOnDisk)) of its \(gigabytes(share.model + share.modelOnDisk)) "
                + "were moved to the disk while nobody used it. The first answer takes longer."
        }
        guard let swap = status?.swapUsedGB, swap >= 1 else { return nil }
        return "Memory is short. \(gigabytes(swap)) of it is on the disk."
    }
}

extension ModelInfo {
    /// In the same unit as the Mac's memory, so the two can be compared.
    var sizeGB: Double { Double(sizeBytes) / 1_073_741_824 }

    var sizeText: String { sizeBytes > 0 ? MemoryWords.gigabytes(sizeGB) : "" }

    /// One line on whether it can be used here.
    var fitText: String {
        // Without a size nobody can tell.
        if sizeBytes <= 0 { return isVision ? "Size unknown, can see pictures" : "Size unknown" }
        if !fitsInMemory { return "Too large for this Mac" }
        return isVision ? "Fits, can see pictures" : "Fits"
    }
}

// MARK: - Choices

/// Choices that are named the same on the Mac and on the phone.
enum ChoiceWords {
    static let approvesEdits = "Approve file edits"
    static let approvesEditsNote = "It changes files without asking. Before commands it still asks, except in Auto."
    static let ownCopy = "Work in a copy of its own"
    static let ownCopyNote = "A second folder with its own Git branch. Your files stay as they are until you merge."
}

/// Choices for a session that the Mac has not confirmed yet.
struct SessionChanges: Equatable, Sendable {
    var mode: AgentMode?
    var effort: ReasoningEffort?
    var sandbox: SandboxPolicy?
    var context: Int?
    var approvesEverything: Bool?
    /// Who works in it from now on.
    var worker: Worker?
    var folder: String?
    var title: String?

    func applied(to session: SessionSummary) -> SessionSummary {
        var session = session
        if let mode { session.agentMode = mode }
        if let effort { session.reasoningEffort = effort }
        if let sandbox { session.sandboxPolicy = sandbox }
        if let context { session.contextLength = context }
        if let approvesEverything { session.autoApprove = approvesEverything }
        if let worker { session.worker = worker }
        if let folder { session.workspacePath = folder }
        if let title { session.title = title }
        return session
    }
}

/// Shows a choice the moment it is made. What the Mac last said stays underneath and comes back
/// if it refuses.
struct PendingChanges: Sendable {
    private var changes: [(id: Int, change: SessionChanges)] = []
    private var lastID = 0

    var isEmpty: Bool { changes.isEmpty }

    mutating func add(_ change: SessionChanges) -> Int {
        lastID += 1
        changes.append((lastID, change))
        return lastID
    }

    mutating func remove(_ id: Int) {
        changes.removeAll { $0.id == id }
    }

    func applied(to session: SessionSummary) -> SessionSummary {
        changes.reduce(session) { $1.change.applied(to: $0) }
    }
}

extension AgentMode {
    /// What it does on its own and what it asks for first.
    ///
    /// - Parameter asksForFiles: off when changes to files need no answer.
    func explanation(asksForFiles: Bool = true) -> String {
        switch self {
        case .ask: return Copy.Freely.ask
        case .plan: return Copy.Freely.plan
        case .agent: return asksForFiles ? Copy.Freely.agent : Copy.Freely.agentWithFiles
        case .auto: return Copy.Freely.auto
        }
    }
}

extension SandboxPolicy {
    var title: String {
        switch self {
        case .workspace: return "Inside the folder"
        case .readOnly: return "Nowhere"
        case .unrestricted: return "Anywhere on the Mac"
        }
    }

    var note: String {
        switch self {
        case .workspace: return "And the usual build caches"
        case .readOnly: return "Commands can look, not write"
        case .unrestricted: return "Needed for Xcode, Docker and Homebrew"
        }
    }

    /// For a line that sums up several choices.
    var summary: String {
        switch self {
        case .workspace: return "Shell inside the folder"
        case .readOnly: return "Shell can only look"
        case .unrestricted: return "Shell anywhere on the Mac"
        }
    }

    /// What still holds when it works without asking.
    var autoNotice: String {
        let start = "In Auto it edits files and runs commands on your Mac without asking you first. "
        switch self {
        case .workspace: return start + "Shell commands can only write inside this folder, temporary folders and build caches:"
        case .readOnly: return start + "Shell commands still can't write anywhere. It works in this folder:"
        case .unrestricted: return start + "Shell commands can write anywhere on the Mac, not only in this folder:"
        }
    }
}

extension ReasoningEffort {
    var word: String {
        switch self {
        case .low: return "Low"
        case .medium: return "Medium"
        case .high: return "High"
        case .xhigh: return "Highest"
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
    static let opensAtStart = "Open when the Mac starts"
    /// Before someone has logged in, macOS opens nothing.
    static let opensAtStartNote = "Ready for your phone once you have logged in."
    static let staysInMenuBar = "Stay in the menu bar"
    static let staysInMenuBarNote = "Close the window and it keeps working there while you use your phone."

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
        case .lan: return "On Wi-Fi"
        case .tailscale: return "Over Tailscale"
        case .wormhole: return "Through the relay"
        }
    }
}

// MARK: - Counting

enum CountWords {
    static func files(_ count: Int) -> String { count == 1 ? "1 file" : "\(count) files" }
    static func lines(_ count: Int) -> String { count == 1 ? "1 line" : "\(count) lines" }

    /// "9 lines added and 3 removed", leaving out what is zero.
    static func changes(added: Int, removed: Int) -> String {
        switch (added, removed) {
        case (0, 0): return "No lines changed"
        case (_, 0): return "\(lines(added)) added"
        case (0, _): return "\(lines(removed)) removed"
        default: return "\(lines(added)) added and \(removed) removed"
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

    /// The time for today, the day for anything older.
    static func short(_ raw: String, now: Date = Date()) -> String {
        parse(raw).map { short($0, now: now) } ?? ""
    }

    static func short(_ date: Date, now: Date = Date(), calendar: Calendar = .current) -> String {
        if calendar.isDate(date, inSameDayAs: now) {
            return date.formatted(date: .omitted, time: .shortened)
        }
        if calendar.isDate(date, equalTo: now, toGranularity: .year) {
            return date.formatted(.dateTime.day().month(.abbreviated))
        }
        return date.formatted(.dateTime.day().month(.abbreviated).year())
    }
}

enum DurationFormatter {
    /// "4 s", "2 min 10 s".
    static func short(seconds: Double) -> String {
        let total = Int(max(0, seconds).rounded())
        if total < 60 { return "\(max(total, 1)) s" }
        let rest = total % 60
        return rest == 0 ? "\(total / 60) min" : "\(total / 60) min \(rest) s"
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
        Duration.seconds(Int(max(0, seconds))).formatted(.units(allowed: [.hours, .minutes, .seconds], width: .wide))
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
