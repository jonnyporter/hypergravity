import Foundation

// MARK: - Memory

/// Memory in the unit the Mac names its own in: "17.4", "36" and "128".
enum MemoryWords {
    static func number(_ gigabytes: Double) -> String {
        let value = max(0, gigabytes)
        return value.formatted(.number.precision(.fractionLength(value < 99.95 ? 0...1 : 0...0)).locale(CountWords.english))
    }

    static func gigabytes(_ gigabytes: Double) -> String { "\(number(gigabytes)) GB" }

    /// What the ring can't show: that the model is loaded and yet mostly on the disk, or that
    /// the whole Mac is short of memory.
    static func note(status: ServerStatus?, share: MemoryShare?) -> String? {
        if let share, share.isModelMostlyOnDisk {
            return "The model is loaded, but macOS moved \(number(share.modelOnDisk)) of its \(gigabytes(share.model + share.modelOnDisk)) "
                + "to disk while unused. The first reply takes longer."
        }
        guard let swap = status?.swapUsedGB, swap >= 1 else { return nil }
        return "Low memory. macOS moved \(gigabytes(swap)) to disk."
    }
}

extension ModelInfo {
    /// In the same unit as the Mac's memory, so the two can be compared.
    var sizeGB: Double { Double(sizeBytes) / 1_073_741_824 }

    var sizeText: String { sizeBytes > 0 ? MemoryWords.gigabytes(sizeGB) : "" }

    /// One line on whether it can be used here.
    var fitText: String {
        // Without a size nobody can tell.
        if sizeBytes <= 0 { return isVision ? "Size unknown, supports images" : "Size unknown" }
        if !fitsInMemory { return "Too large for your Mac" }
        return isVision ? "Fits, supports images" : "Fits"
    }
}

// MARK: - Choices

/// Choices that are named the same on the Mac and on the phone.
enum ChoiceWords {
    static let ownCopy = "Work in a separate copy"
    static let ownCopyNote = "Uses a separate folder and Git branch. Your files stay untouched until you merge."

    static let askAgent = "Ask agent"
    static let aboutChanges = "About these changes: "
    static func aboutLost(_ branch: String) -> String { "About the lines missing from \(branch): " }

    /// In the empty message box. While the agent waits for a yes or an answer, that is given above
    /// the box, so the box does not speak of its work then.
    static func prompt(isWorking: Bool, isWaiting: Bool) -> String {
        isWorking && !isWaiting ? "Queue or steer while working" : "Message the agent"
    }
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
    var pinned: Bool?
    /// `"off"`, `"needs_you"`, or an ISO-8601 UTC timestamp.
    var later: String?
    var archived: Bool?

    func applied(to session: SessionSummary, archivedAt: String? = nil) -> SessionSummary {
        var session = session
        if let mode { session.agentMode = mode }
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
        case .workspace: return "This folder only"
        case .readOnly: return "Nowhere"
        case .unrestricted: return "Anywhere on your Mac"
        }
    }

    var note: String {
        switch self {
        case .workspace: return "Plus standard build caches"
        case .readOnly: return "Commands can read, not write"
        case .unrestricted: return "Needed for Xcode, Docker, and Homebrew"
        }
    }

    /// For a line that sums up several choices.
    var summary: String {
        switch self {
        case .workspace: return "Shell in this folder"
        case .readOnly: return "Shell can only read"
        case .unrestricted: return "Shell anywhere on your Mac"
        }
    }

    /// What still holds when it works without asking.
    var autoNotice: String {
        let start = "In Auto mode, the agent edits files and runs commands on your Mac without asking. "
        switch self {
        case .workspace: return start + "Shell commands can only write in this folder, temporary folders, and build caches:"
        case .readOnly: return start + "Shell commands still can’t write anywhere. The agent works in this folder:"
        case .unrestricted: return start + "Shell commands can write anywhere on your Mac, not just in this folder:"
        }
    }
}

extension ReasoningEffort {
    var word: String {
        switch self {
        case .none: return "Off"
        case .on: return "On"
        case .minimal: return "Minimal"
        case .low: return "Low"
        case .medium: return "Medium"
        case .high: return "High"
        case .xhigh: return "Extra high"
        case .max: return "Max"
        case .ultra: return "Ultra"
        case .persistent: return "Persistent"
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
    static let opensAtStart = "Open at login"
    /// Before someone has logged in, macOS opens nothing.
    static let opensAtStartNote = "Ready for your phone once you log in."
    static let staysInMenuBar = "Stay in menu bar"
    static let staysInMenuBarNote = "Keeps working in the menu bar for your phone when the window closes."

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

/// Sentences one after the other. Some of them are short lines without a period of their own.
enum SentenceWords {
    static func joined(_ parts: [String?]) -> String {
        parts.compactMap { $0 }.filter { !$0.isEmpty }.map { part in
            [".", "?", "!", "…", ":"].contains(where: part.hasSuffix) ? part : part + "."
        }.joined(separator: " ")
    }
}

enum CountWords {
    /// The texts are English and so are those of the Mac, so the numbers in them do not follow the
    /// region either.
    static let english = Locale(identifier: "en_US")

    /// "1,200"
    static func number(_ count: Int) -> String { count.formatted(.number.locale(english)) }
    /// "1 commit" or "1,200 commits"
    static func number(_ count: Int, _ one: String, _ many: String) -> String { "\(number(count)) \(count == 1 ? one : many)" }

    static func files(_ count: Int) -> String { number(count, "file", "files") }
    static func lines(_ count: Int) -> String { number(count, "line", "lines") }
    static func commits(_ count: Int) -> String { number(count, "commit", "commits") }
    /// Below a list that is cut.
    static func more(_ count: Int) -> String { "and \(number(count)) more" }

    /// "9 lines added and 3 removed", leaving out what is zero.
    static func changes(added: Int, removed: Int) -> String {
        switch (added, removed) {
        case (0, 0): return "No lines changed"
        case (_, 0): return "\(lines(added)) added"
        case (0, _): return "\(lines(removed)) removed"
        default: return "\(lines(added)) added and \(number(removed)) removed"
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
