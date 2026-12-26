import Foundation

/// User-facing strings for widgets, StandBy, Lock Screen, Shortcuts, and links.
///
/// Standalone with `Foundation` only so the notification and widget extensions compile this file
/// without pulling in `Copy.swift`.
enum GlanceCopy {
    // Titles
    static let statusTitle = "Hypergravity" // words: draft
    static let limitsTitle = "Limits" // words: draft
    static let customTitle = "Agent widgets" // words: draft

    // Freshness and limits
    static func updated(_ time: String) -> String {
        "Updated \(time)" // words: draft
    }

    static func asOf(_ time: String) -> String {
        "As of \(time)" // words: draft
    }

    static func refreshFailed(_ time: String) -> String {
        "As of \(time), couldn’t refresh" // words: draft
    }

    static let refreshFailedNoTime = "Couldn’t refresh" // words: draft

    static func outOfDate(_ time: String) -> String {
        "Out of date, updated \(time)" // words: draft
    }

    static func readAt(_ time: String) -> String {
        "Read \(time)" // words: draft
    }

    static func leftPercent(_ pct: Int) -> String {
        "\(max(0, min(100, pct)))% left" // words: draft
    }

    static func resets(_ when: String) -> String {
        "Resets \(when)" // words: draft
    }

    static let paceSaving = "Saving" // words: draft
    static let pacePlenty = "Plenty" // words: draft
    static let paceTight = "Tight" // words: draft
    static let paceUsedUp = "Used up" // words: draft

    // Counts
    static func needsYou(_ count: Int) -> String {
        count == 1 ? "1 needs you" : "\(number(count)) need you" // words: draft
    }

    static func working(_ count: Int) -> String {
        "\(number(count)) working" // words: draft
    }

    static func ready(_ count: Int) -> String {
        "\(number(count)) ready" // words: draft
    }

    static func countsSummary(needsYou: Int, working: Int, ready: Int) -> String {
        var parts: [String] = []
        if needsYou > 0 { parts.append(self.needsYou(needsYou)) }
        if working > 0 { parts.append(self.working(working)) }
        if ready > 0 { parts.append(self.ready(ready)) }
        return parts.isEmpty ? noSessions : parts.joined(separator: ", ")
    }

    // Empty, loading, and locked states
    static let noSessions = "No sessions waiting" // words: draft
    static let noLimits = "No limits reported yet" // words: draft
    static let noCustom = "No agent widget configured" // words: draft
    static let lockedCustomNoTime = "Agent widget" // words: draft

    static func lockedCustom(_ time: String) -> String {
        "Agent widget, \(time)" // words: draft
    }

    static let pairFirst = "Pair your Mac in Hypergravity" // words: draft
    static let starting = "Starting Hypergravity" // words: draft

    // Widget buttons
    static let laterButton = "Later" // words: draft
    static let bringBackButton = "Bring back" // words: draft
    static let pinButton = "Pin" // words: draft
    static let unpinButton = "Unpin" // words: draft
    static let refreshButton = "Refresh" // words: draft
    static let saving = "Saving" // words: draft
    static let openApp = "Open Hypergravity" // words: draft

    // Agent widget status labels
    static let widgetStatusWaiting = "Waiting" // words: draft
    static let widgetStatusReady = "Ready" // words: draft
    static let widgetStatusWorking = "Working" // words: draft
    static let widgetStatusDone = "Done" // words: draft
    static let widgetStatusFailed = "Failed" // words: draft

    // Settings
    static let privacyHeading = "Widgets and Lock Screen" // words: draft
    static let privacyToggle = "Show titles and file names on Lock Screen" // words: draft
    static let privacyNote = "Hides code, commands, file names, and titles on locked screens." // words: draft
    static let noCustomSaved = "No agent widgets saved." // words: draft
    static let removeButton = "Remove" // words: draft
    static let removeFailed = "Couldn’t remove widget." // words: draft

    static func updatedBy(_ by: String, _ time: String) -> String {
        "Updated by \(by), \(time)" // words: draft
    }

    static func customCount(_ count: Int) -> String {
        "\(number(count)) of 6 used" // words: draft
    }

    static func removeWidgetAsk(_ slot: String) -> String {
        "Remove \(slot)?" // words: draft
    }

    // Links and prepared prompts
    static func linkSource(_ from: String) -> String {
        "Draft filled from link. Source not verified: \(from). Review before sending." // words: draft
    }

    static let linkSourceUnknown = "Draft filled from an external link. Source not verified. Review before sending." // words: draft

    static func linkUnknownProject(_ name: String) -> String {
        "Couldn’t find project “\(name)”. Using your current folder instead." // words: draft
    }

    static let linkReplaceDraftTitle = "Replace your current draft?" // words: draft
    static let linkReplaceDraft = "Replace" // words: draft
    static let linkKeepDraft = "Keep draft" // words: draft
    static let linkSessionGone = "That session is no longer available." // words: draft
    static let linkInvalid = "Couldn’t open that link." // words: draft
    static let linkClear = "Clear" // words: draft
    static let linkMacUnreachable = "Can’t reach your Mac right now. Open this link again once connected." // words: draft

    // Shortcuts and Siri
    static let intentAlreadyAnswered = "Already answered. Nothing changed." // words: draft
    static let intentNoAgent = "No ready agent on this Mac." // words: draft
    static let intentNotPaired = "Not paired with a Mac yet." // words: draft
    static let intentNeedsScreen = "Review this action in Hypergravity before allowing it." // words: draft
    static let intentRequestFailed = "Couldn’t reach your Mac." // words: draft

    static func intentCreateOnly(_ id: String) -> String {
        "Created session, couldn’t send message." // words: draft
    }

    static func intentStarted(_ title: String, _ project: String) -> String {
        "Started “\(title)” in \(project)" // words: draft
    }

    static func intentAllowed(_ cmd: String, _ title: String) -> String {
        "Allowed `\(cmd)` in \(title)" // words: draft
    }

    static let siriStatus = "Ask Hypergravity how things stand" // words: draft
    static let siriStart = "Start a session in Hypergravity" // words: draft
    static let siriAnswer = "Answer Hypergravity" // words: draft
    static let siriOpen = "Open a session in Hypergravity" // words: draft

    private static let english = Locale(identifier: "en_US")

    private static func number(_ count: Int) -> String {
        max(0, count).formatted(.number.locale(english))
    }
}
