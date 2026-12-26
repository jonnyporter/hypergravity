import SwiftUI

/// Everything that has a key. The menus and the page that lists the keys are made from this,
/// so they cannot disagree.
enum AppCommand: String, CaseIterable, Identifiable {
    case newSession, openFolder, ownWindow
    case send, steerNow, stop, approve, reject
    case rename, delete, pin, later, archive, copyDiff, showInFinder, openTerminal
    case findFile, findWords, goToLine, save
    case dictate, readAloud, decisions, rules, search, nextWaiting, previousSession, nextSession, project, thisMac
    case sidebar, listOrder, changes, checks, preview, files, env, plan, terminal
    case pair, keyboard

    var id: String { rawValue }

    enum Group: String, CaseIterable, Identifiable {
        case sessions = "Sessions"
        case message = "Message"
        case files = "Files"
        case window = "Window"
        case more = "This Mac"

        var id: String { rawValue }

        var commands: [AppCommand] {
            switch self {
            case .sessions: return [.newSession, .openFolder, .ownWindow, .search, .decisions, .nextWaiting, .previousSession, .nextSession, .pin, .later, .archive, .rename, .delete]
            case .message: return [.dictate, .readAloud, .send, .steerNow, .stop, .approve, .reject]
            case .files: return [.findFile, .findWords, .goToLine, .save]
            case .window: return [.sidebar, .listOrder, .changes, .checks, .preview, .files, .env, .plan, .terminal, .copyDiff]
            case .more: return [.showInFinder, .openTerminal, .project, .rules, .thisMac, .pair, .keyboard]
            }
        }
    }

    var title: String {
        switch self {
        case .newSession: return "New session"
        case .openFolder: return "New session in folder…"
        case .ownWindow: return "Open in separate window"
        case .send: return "Send"
        case .steerNow: return "Steer now"
        case .stop: return "Stop"
        case .approve: return "Allow"
        case .reject: return "Deny"
        case .rename: return "Rename…"
        case .delete: return "Delete…"
        case .pin: return Copy.List.pin
        case .later: return Copy.List.later + "…"
        case .archive: return Copy.List.archive
        case .copyDiff: return "Copy all changes"
        case .showInFinder: return "Show folder in Finder"
        case .preview: return Copy.Preview.title
        case .terminal: return Copy.Terminal.title
        case .openTerminal: return "Open Terminal in folder"
        case .findFile: return Copy.Files.goToFile + "…"
        case .findWords: return Copy.Files.findWords + "…"
        case .goToLine: return Copy.Files.goToLine + "…"
        case .save: return Copy.Files.save
        case .search: return "Go to session…"
        case .dictate: return Copy.Speaking.dictate
        case .readAloud: return Copy.Speaking.readAloud
        case .decisions: return Copy.Decisions.title
        case .rules: return Copy.Rules.title
        case .nextWaiting: return "Next waiting session"
        case .previousSession: return "Previous session" // words: draft
        case .nextSession: return "Next session" // words: draft
        case .project: return Copy.Project.openProject
        case .thisMac: return "Models and memory"
        case .sidebar: return "Sessions list"
        case .listOrder: return "Switch list order" // words: draft
        case .changes: return "Changes"
        case .checks: return Copy.Checks.name
        case .plan: return "Plan"
        case .files: return "Files"
        case .env: return Copy.Env.title
        case .pair: return "Pair a phone…"
        case .keyboard: return "Keyboard shortcuts"
        }
    }

    /// For the page that lists the keys, in sentence case.
    var explanation: String {
        switch self {
        case .newSession: return "New session"
        case .openFolder: return "New session in a chosen folder"
        case .ownWindow: return "Open session in a separate window"
        case .send: return "Send message"
        case .steerNow: return "Steer agent while working"
        case .stop: return "Stop"
        case .approve: return "Allow"
        case .reject: return "Deny"
        case .rename: return "Rename session"
        case .delete: return "Delete session"
        case .pin: return "Pin or unpin session" // words: draft
        case .later: return "Put session aside" // words: draft
        case .archive: return "Archive or unarchive session" // words: draft
        case .copyDiff: return "Copy all changes"
        case .showInFinder: return "Show folder in Finder"
        case .preview: return Copy.Preview.title
        case .terminal: return Copy.Terminal.title
        case .openTerminal: return "Open Terminal in folder"
        case .findFile: return Copy.Files.goToFile
        case .findWords: return Copy.Files.findWords
        case .goToLine: return Copy.Files.goToLine
        case .save: return Copy.Files.saveNow
        case .search: return "Search and open a session"
        case .dictate: return Copy.Speaking.dictate
        case .readAloud: return Copy.Speaking.readAloud
        case .decisions: return Copy.Decisions.title
        case .rules: return Copy.Rules.title
        case .nextWaiting: return "Next session waiting for you"
        case .previousSession: return "Previous session in list" // words: draft
        case .nextSession: return "Next session in list" // words: draft
        case .project: return Copy.Project.openProject
        case .thisMac: return "Models and memory"
        case .sidebar: return "Show or hide sessions"
        case .listOrder: return "Switch between By state and By project" // words: draft
        case .changes: return "Show or hide changes"
        case .checks: return Copy.Checks.key
        case .plan: return "Show or hide plan"
        case .files: return "Show or hide files"
        case .env: return Copy.Env.command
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
        case .pin: return .init("p", modifiers: [.command, .control])
        case .later: return .init("l", modifiers: [.command, .shift])
        case .archive: return .init("e", modifiers: [.command, .shift])
        case .copyDiff: return .init("c", modifiers: [.command, .shift])
        case .showInFinder: return .init("r", modifiers: [.command, .option])
        case .findFile: return .init("p")
        case .findWords: return .init("f", modifiers: [.command, .shift])
        case .goToLine: return .init("l")
        case .save: return .init("s")
        case .terminal: return .init("`", modifiers: [.control])
        case .openTerminal: return .init("t", modifiers: [.command, .shift])
        case .search: return .init("k")
        case .dictate: return .init("m", modifiers: [.command, .option])
        case .readAloud: return .init("l", modifiers: [.command, .control])
        case .rules: return .init("r", modifiers: [.command, .control])
        case .decisions: return .init("j", modifiers: [.command, .option])
        case .nextWaiting: return .init("j")
        case .previousSession: return .init(.upArrow, modifiers: [.command, .option])
        case .nextSession: return .init(.downArrow, modifiers: [.command, .option])
        case .project: return .init("p", modifiers: [.command, .option])
        case .thisMac: return .init("0")
        case .sidebar: return .init("s", modifiers: [.command, .control])
        case .listOrder: return .init("g", modifiers: [.command, .option])
        case .changes: return .init("1", modifiers: [.command, .option])
        case .plan: return .init("2", modifiers: [.command, .option])
        case .files: return .init("3", modifiers: [.command, .option])
        case .env: return .init("5", modifiers: [.command, .option])
        case .preview: return .init("7", modifiers: [.command, .option])
        case .checks: return .init("4", modifiers: [.command, .option])
        case .pair: return .init("p", modifiers: [.command, .shift])
        case .keyboard: return .init("/")
        }
    }

    var keys: String { Self.text(shortcut) }

    /// Actions armed without a fixed global shortcut (per `docs/plan/terminal.md` section 4).
    struct UnboundAction: Equatable, Identifiable, Sendable {
        let id: String
        let title: String
        let explanation: String
        let keys: String
    }

    static let windowCapture = UnboundAction(
        id: "windowCapture",
        title: Copy.Docs.captureWindow,
        explanation: Copy.Docs.captureWindow,
        keys: Copy.Docs.captureShortcutHint
    )

    /// Wired in `ConversationView` until `s3-7b` connects the `MainMenu` View entry and `Desk` handler.
    static let agreedShortcut = KeyboardShortcut("6", modifiers: [.command, .option])
    static let agreedKeys = text(agreedShortcut)
    static let agreed = UnboundAction(
        id: "agreed",
        title: Copy.Agreed.label,
        explanation: Copy.Agreed.opensDetails,
        keys: agreedKeys
    )

    static func text(_ shortcut: KeyboardShortcut) -> String {
        var text = ""
        if shortcut.modifiers.contains(.control) { text += "⌃" }
        if shortcut.modifiers.contains(.option) { text += "⌥" }
        if shortcut.modifiers.contains(.shift) { text += "⇧" }
        if shortcut.modifiers.contains(.command) { text += "⌘" }
        switch shortcut.key {
        case .return: return text + "Return"
        case .delete: return text + "Delete"
        case .upArrow: return text + "↑"
        case .downArrow: return text + "↓"
        default: return text + String(shortcut.key.character).uppercased()
        }
    }
}
