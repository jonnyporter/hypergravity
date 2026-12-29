import Foundation

/// User-facing strings for notifications and the Lock Screen.
///
/// Standalone with `Foundation` only so the notification and widget extensions compile this file
/// without pulling in `Copy.swift`.
enum NotificationCopy {
    static var appName: String { tr("NotificationCopy.appName", "Hypergravity") } // words: draft

    // Headings and choices
    static var title: String { tr("NotificationCopy.title", "Notifications") } // words: draft
    static var alertMe: String { tr("NotificationCopy.alertMe", "Alert me") } // words: draft
    static var needsYou: String { tr("NotificationCopy.needsYou", "Needs you") } // words: draft
    static var alsoReady: String { tr("NotificationCopy.alsoReady", "Also finished") } // words: draft
    static var off: String { tr("NotificationCopy.off", "Off") } // words: draft

    // Notes under the three-stop choice
    static var needsYouNote: String { tr("NotificationCopy.needsYouNote", "Alerts only when a session is waiting for your decision or hits a problem.") } // words: draft
    static var alsoReadyNote: String { tr("NotificationCopy.alsoReadyNote", "Alerts when a session needs you or is ready for review.") } // words: draft
    static var offNote: String { tr("NotificationCopy.offNote", "No alerts or badges on this device.") } // words: draft

    // Closed-app status
    static var closedHeading: String { tr("NotificationCopy.closedHeading", "While the app is closed") } // words: draft
    static var readyRelay: String { tr("NotificationCopy.readyRelay", "Ready through the relay, encrypted end to end.") } // words: draft
    static var checking: String { tr("NotificationCopy.checking", "Checking notification status") } // words: draft
    static var relayOff: String { tr("NotificationCopy.relayOff", "Turn on “Reach this computer from anywhere” on your computer for alerts while the app is closed.") } // words: draft
    static var relayNoKey: String { tr("NotificationCopy.relayNoKey", "Push notifications aren’t set up on the relay yet.") } // words: draft
    static var oldMac: String { tr("NotificationCopy.oldMac", "Update Hypergravity on your computer to get notifications while the app is closed.") } // words: draft

    // System permission
    static var osOff: String { tr("NotificationCopy.osOff", "Notifications are off in Settings.") } // words: draft
    static var openSettings: String { tr("NotificationCopy.openSettings", "Open Settings") } // words: draft
    static var enable: String { tr("NotificationCopy.enable", "Allow notifications") } // words: draft

    // Lock Screen
    static var lockHeading: String { tr("NotificationCopy.lockHeading", "Lock Screen") } // words: draft
    static var lockNote: String { tr("NotificationCopy.lockNote", "Live Activity shows your sessions while they’re working or waiting for you.") } // words: draft
    static var liveStale: String { tr("NotificationCopy.liveStale", "Can’t reach your computer") } // words: draft

    // Banner actions
    static var allow: String { tr("NotificationCopy.allow", "Allow") } // words: draft
    static var deny: String { tr("NotificationCopy.deny", "Deny") } // words: draft
    static var alwaysHere: String { tr("NotificationCopy.alwaysHere", "Always here") } // words: draft
    static var review: String { tr("NotificationCopy.review", "Review") } // words: draft
    static var answer: String { tr("NotificationCopy.answer", "Answer") } // words: draft

    // Errors and prompts
    static var fallbackBody: String { tr("NotificationCopy.fallbackBody", "Open Hypergravity to view the update.") } // words: draft
    static var actionFailed: String { tr("NotificationCopy.actionFailed", "Couldn’t reach your computer. Open Hypergravity to try again.") } // words: draft
    static var faceReason: String { tr("NotificationCopy.faceReason", "Confirm this approval") } // words: draft
    static var noPasscode: String { tr("NotificationCopy.noPasscode", "Set a passcode on this iPhone to approve this action.") } // words: draft

    static func liveNeedsYou(_ count: Int) -> String {
        trPlural("NotificationCopy.liveNeedsYou", count, "{1} needs you", "{1} need you", "\(number(count))") // words: draft
    }

    static func liveWorking(_ count: Int) -> String {
        tr("NotificationCopy.liveWorking", "{1} working", "\(number(count))") // words: draft
    }

    static func liveReady(_ count: Int) -> String {
        tr("NotificationCopy.liveReady", "{1} ready", "\(number(count))") // words: draft
    }

    static func manyNeedYou(_ count: Int) -> String {
        trPlural("NotificationCopy.manyNeedYou", count, "{1} more session needs you", "{1} more sessions need you", "\(number(count))") // words: draft
    }

    static func manyReady(_ count: Int) -> String {
        trPlural("NotificationCopy.manyReady", count, "{1} session ready", "{1} sessions ready", "\(number(count))") // words: draft
    }

    private static func number(_ count: Int) -> String {
        max(0, count).formatted(.number.locale(AppLanguage.locale))
    }
}

extension NotificationCopy {
    static var pushKeychain: String { tr("NotificationCopy.pushKeychain", "Couldn’t access this device’s Keychain for push notifications.") }
    static func pushSaveError(_ value: String) -> String { tr("NotificationCopy.pushSaveError", "Couldn’t save push notification keys on this device (Keychain error {1}).", "\(value)") }
    static var widgetCredentials: String { tr("NotificationCopy.widgetCredentials", "Couldn’t prepare widget connection details.") }
    static var widgetKeychain: String { tr("NotificationCopy.widgetKeychain", "Couldn’t access this device’s Keychain for widgets.") }
    static func widgetSaveError(_ value: String) -> String { tr("NotificationCopy.widgetSaveError", "Couldn’t save widget connection details on this device (Keychain error {1}).", "\(value)") }
}
