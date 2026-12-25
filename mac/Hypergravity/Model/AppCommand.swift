import SwiftUI

/// Everything that has a key. The menus and the page that lists the keys are made from this,
/// so they cannot disagree.
enum AppCommand: String, CaseIterable, Identifiable {
    case newSession, openFolder, ownWindow
    case send, steerNow, stop, approve, reject
    case rename, delete, copyDiff, showInFinder, openTerminal
    case search, nextWaiting, thisMac
    case sidebar, changes, checks, files, plan
    case pair, keyboard

    var id: String { rawValue }

    enum Group: String, CaseIterable, Identifiable {
        case sessions = "Sessions"
        case message = "Message"
        case window = "Window"
        case more = "This Mac"

        var id: String { rawValue }

        var commands: [AppCommand] {
            switch self {
            case .sessions: return [.newSession, .openFolder, .ownWindow, .search, .nextWaiting, .rename, .delete]
            case .message: return [.send, .steerNow, .stop, .approve, .reject]
            case .window: return [.sidebar, .changes, .checks, .files, .plan, .copyDiff]
            case .more: return [.showInFinder, .openTerminal, .thisMac, .pair, .keyboard]
            }
        }
    }

    var title: String {
        switch self {
        case .newSession: return "New Session"
        case .openFolder: return "New Session in Folder…"
        case .ownWindow: return "Open in Its Own Window"
        case .send: return "Send"
        case .steerNow: return "Steer Now"
        case .stop: return "Stop"
        case .approve: return "Approve"
        case .reject: return "Reject"
        case .rename: return "Rename…"
        case .delete: return "Delete…"
        case .copyDiff: return "Copy All Changes"
        case .showInFinder: return "Show Folder in Finder"
        case .openTerminal: return "Open Terminal in Folder"
        case .search: return "Go to Session…"
        case .nextWaiting: return "Next Waiting Session"
        case .thisMac: return "Models and Memory"
        case .sidebar: return "Sessions List"
        case .changes: return "Changes"
        case .checks: return Copy.Checks.name
        case .plan: return "Plan"
        case .files: return "Files"
        case .pair: return "Pair a Phone…"
        case .keyboard: return "Keyboard Shortcuts"
        }
    }

    /// For the page that lists the keys, in sentence case.
    var explanation: String {
        switch self {
        case .newSession: return "New session"
        case .openFolder: return "New session in a folder you choose"
        case .ownWindow: return "Open the session in its own window"
        case .send: return "Send the message"
        case .steerNow: return "Steer now, while it works"
        case .stop: return "Stop"
        case .approve: return "Approve"
        case .reject: return "Reject"
        case .rename: return "Rename the session"
        case .delete: return "Delete the session"
        case .copyDiff: return "Copy all changes"
        case .showInFinder: return "Show the folder in Finder"
        case .openTerminal: return "Open Terminal in the folder"
        case .search: return "Search and go to a session"
        case .nextWaiting: return "Next session that waits for you"
        case .thisMac: return "Models and memory"
        case .sidebar: return "Show or hide the list"
        case .changes: return "Show or hide the changes"
        case .checks: return Copy.Checks.key
        case .plan: return "Show or hide the plan"
        case .files: return "Show or hide the files"
        case .pair: return "Pair a phone"
        case .keyboard: return "This page"
        }
    }

    var shortcut: KeyboardShortcut {
        switch self {
        case .newSession: return .init("n")
        case .openFolder: return .init("o")
        case .ownWindow: return .init("o", modifiers: [.command, .shift])
        case .send: return .init(.return, modifiers: [])
        case .steerNow: return .init(.return)
        case .stop: return .init(".")
        case .approve: return .init("a", modifiers: [.command, .shift])
        case .reject: return .init("r", modifiers: [.command, .shift])
        case .rename: return .init("r")
        case .delete: return .init(.delete)
        case .copyDiff: return .init("c", modifiers: [.command, .shift])
        case .showInFinder: return .init("f", modifiers: [.command, .shift])
        case .openTerminal: return .init("t", modifiers: [.command, .shift])
        case .search: return .init("k")
        case .nextWaiting: return .init("j")
        case .thisMac: return .init("0")
        case .sidebar: return .init("s", modifiers: [.command, .control])
        case .changes: return .init("1", modifiers: [.command, .option])
        case .plan: return .init("2", modifiers: [.command, .option])
        case .files: return .init("3", modifiers: [.command, .option])
        case .checks: return .init("4", modifiers: [.command, .option])
        case .pair: return .init("p", modifiers: [.command, .shift])
        case .keyboard: return .init("/")
        }
    }

    var keys: String { Self.text(shortcut) }

    static func text(_ shortcut: KeyboardShortcut) -> String {
        var text = ""
        if shortcut.modifiers.contains(.control) { text += "⌃" }
        if shortcut.modifiers.contains(.option) { text += "⌥" }
        if shortcut.modifiers.contains(.shift) { text += "⇧" }
        if shortcut.modifiers.contains(.command) { text += "⌘" }
        switch shortcut.key {
        case .return: return text + "Return"
        case .delete: return text + "Delete"
        default: return text + String(shortcut.key.character).uppercased()
        }
    }
}
