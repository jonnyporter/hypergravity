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
}

extension ModelInfo {
    /// In the same unit as the Mac's memory, so the two can be compared.
    var sizeGB: Double { Double(sizeBytes) / 1_073_741_824 }

    var sizeText: String { sizeBytes > 0 ? MemoryWords.gigabytes(sizeGB) : "" }

    /// One line on whether it can be used here.
    var fitText: String {
        if !fitsInMemory { return "Too large for this Mac" }
        return isVision ? "Fits, can see pictures" : "Fits"
    }
}

// MARK: - Choices

extension AgentMode {
    /// What it does on its own and what it asks for first.
    var explanation: String {
        switch self {
        case .ask: return "It reads your files and answers. It changes nothing."
        case .plan: return "It reads your files and writes a plan. It changes nothing."
        case .agent: return "It reads on its own. It asks before it changes a file or runs a command."
        case .auto: return "It changes files and runs commands without asking you first."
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
