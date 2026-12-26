import Foundation

/// User-facing strings for notifications and the Lock Screen.
///
/// Standalone with `Foundation` only so the notification and widget extensions compile this file
/// without pulling in `Copy.swift`.
enum NotificationCopy {
    static let appName = "Hypergravity" // words: draft

    // Headings and choices
    static let title = "Notifications" // words: draft
    static let alertMe = "Alert me" // words: draft
    static let needsYou = "Needs you" // words: draft
    static let alsoReady = "Also ready" // words: draft
    static let off = "Off" // words: draft

    // Notes under the three-stop choice
    static let needsYouNote = "Alerts only when a session waits for your decision or hits a problem." // words: draft
    static let alsoReadyNote = "Alerts when a session needs you or finishes ready for review." // words: draft
    static let offNote = "No alerts or badges on this device." // words: draft

    // Closed-app status
    static let closedHeading = "While app is closed" // words: draft
    static let readyRelay = "Ready through the relay, encrypted end to end." // words: draft
    static let checking = "Checking notification status." // words: draft
    static let relayOff = "Turn on “Reach this Mac from anywhere” on your Mac for alerts away from home." // words: draft
    static let relayNoKey = "Push notifications aren’t active on the relay yet." // words: draft
    static let oldMac = "Update Hypergravity on your Mac for notifications while closed." // words: draft

    // System permission
    static let osOff = "Notifications are off in Settings." // words: draft
    static let openSettings = "Open Settings" // words: draft
    static let enable = "Allow notifications" // words: draft

    // Lock Screen
    static let lockHeading = "Lock Screen" // words: draft
    static let lockNote = "Live Activity shows active work while sessions run or wait for you." // words: draft
    static let liveStale = "Can’t reach your Mac" // words: draft

    // Banner actions
    static let allow = "Allow" // words: draft
    static let deny = "Deny" // words: draft
    static let alwaysHere = "Always here" // words: draft
    static let review = "Review" // words: draft
    static let answer = "Answer" // words: draft

    // Errors and prompts
    static let fallbackBody = "Open Hypergravity to view update." // words: draft
    static let actionFailed = "Couldn’t reach your Mac. Open Hypergravity to try again." // words: draft
    static let faceReason = "Confirm this approval" // words: draft
    static let noPasscode = "Set a passcode on this iPhone to approve this action." // words: draft

    static func liveNeedsYou(_ count: Int) -> String {
        count == 1 ? "1 needs you" : "\(number(count)) need you" // words: draft
    }

    static func liveWorking(_ count: Int) -> String {
        "\(number(count)) working" // words: draft
    }

    static func liveReady(_ count: Int) -> String {
        "\(number(count)) ready" // words: draft
    }

    static func manyNeedYou(_ count: Int) -> String {
        count == 1 ? "1 more session needs you" : "\(number(count)) more sessions need you" // words: draft
    }

    static func manyReady(_ count: Int) -> String {
        count == 1 ? "1 session ready" : "\(number(count)) sessions ready" // words: draft
    }

    private static let english = Locale(identifier: "en_US")

    private static func number(_ count: Int) -> String {
        max(0, count).formatted(.number.locale(english))
    }
}
