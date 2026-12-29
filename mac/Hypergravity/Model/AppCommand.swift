import SwiftUI

/// Everything that has a key. The menus and the page that lists the keys are made from this,
/// so they cannot disagree.
enum AppCommand: String, CaseIterable, Identifiable {
    case newSession, openFolder, ownWindow
    case send, steerNow, stop, approve, reject
    case rename, delete, pin, later, archive, copyDiff, showInFinder, openTerminal
    case findFile, findWords, goToLine, save
    case dictate, readAloud, copyLastAnswer, decisions, rules, search, nextWaiting, previousSession, nextSession, project, thisMac
    case sidebar, listOrder, changes, checks, preview, files, env, plan, agreed, request, agents, terminal
    case pair, keyboard

    var id: String { rawValue }

    enum Group: String, CaseIterable, Identifiable {
        case sessions = "Sessions"
        case message = "Message"
        case files = "Files"
        case window = "Window"
        case more = "This Mac"

        var id: String { rawValue }

        var title: String {
            switch self {
            case .sessions: return Copy.Screen.labelSessions
            case .message: return Copy.Screen.labelMessage
            case .files: return Copy.Screen.labelFiles
            case .window: return Copy.Screen.labelWindow
            case .more: return Copy.Screen.labelThisMac
            }
        }

        var commands: [AppCommand] {
            switch self {
            case .sessions: return [.newSession, .openFolder, .ownWindow, .search, .decisions, .nextWaiting, .previousSession, .nextSession, .pin, .later, .archive, .rename, .delete]
            case .message: return [.dictate, .readAloud, .copyLastAnswer, .send, .steerNow, .stop, .approve, .reject]
            case .files: return [.findFile, .findWords, .goToLine, .save]
            case .window: return [.sidebar, .listOrder, .changes, .checks, .preview, .files, .env, .plan, .agreed, .request, .agents, .terminal, .copyDiff]
            case .more: return [.showInFinder, .openTerminal, .project, .rules, .thisMac, .pair, .keyboard]
            }
        }
    }

    var title: String {
        switch self {
        case .newSession: return Copy.Screen.labelNewSession
        case .openFolder: return Copy.Screen.labelNewSessionInFolder
        case .ownWindow: return Copy.Screen.labelOpenInSeparateWindow
        case .send: return Copy.Screen.labelSend
        case .steerNow: return Copy.Screen.labelSteerNow
        case .stop: return Copy.Screen.labelStop
        case .approve: return Copy.Screen.labelAllow
        case .reject: return Copy.Screen.labelDeny
        case .rename: return Copy.Screen.labelRename
        case .delete: return Copy.Screen.labelDelete3
        case .pin: return Copy.List.pin
        case .later: return Copy.List.later + "…"
        case .archive: return Copy.List.archive
        case .copyDiff: return Copy.Screen.labelCopyAllChanges
        case .showInFinder: return Copy.Screen.labelShowFolderInFinder
        case .preview: return Copy.Preview.title
        case .terminal: return Copy.Terminal.title
        case .openTerminal: return Copy.Screen.labelOpenTerminalInFolder
        case .findFile: return Copy.Files.goToFile + "…"
        case .findWords: return Copy.Files.findWords + "…"
        case .goToLine: return Copy.Files.goToLine + "…"
        case .save: return Copy.Files.save
        case .search: return Copy.Screen.labelGoToSession
        case .dictate: return Copy.Speaking.dictate
        case .readAloud: return Copy.Speaking.readAloud
        case .copyLastAnswer: return Copy.Helpers.copyLastAnswer
        case .decisions: return Copy.Decisions.title
        case .rules: return Copy.Rules.title
        case .nextWaiting: return Copy.Screen.labelNextWaitingSession
        case .previousSession: return Copy.Screen.labelPreviousSession // words: draft
        case .nextSession: return Copy.Screen.labelNextSession // words: draft
        case .project: return Copy.Project.openProject
        case .thisMac: return Copy.Screen.labelModelsAndMemory
        case .sidebar: return Copy.Screen.labelSessionsList
        case .listOrder: return Copy.Screen.labelSwitchListOrder // words: draft
        case .changes: return Copy.Screen.labelChanges
        case .checks: return Copy.Checks.name
        case .plan: return Copy.Screen.labelPlan
        case .agreed: return Copy.Agreed.label
        case .request: return Copy.PullRequest.fallbackTab
        case .agents: return Copy.Agents.name
        case .files: return Copy.Screen.labelFiles
        case .env: return Copy.Env.title
        case .pair: return Copy.Screen.labelPairAPhone2
        case .keyboard: return Copy.Screen.labelKeyboardShortcuts
        }
    }

    /// The explanation adds nothing when every word of the name is already in it, and it only
    /// says which thing is meant ("Next session", "Next session in list").
    static func restates(_ explanation: String, _ title: String) -> Bool {
        func words(_ text: String) -> Set<String> {
            Set(text.lowercased().split { !$0.isLetter && !$0.isNumber }.map(String.init))
        }
        return words(title).isSubset(of: words(explanation))
    }

    /// For the page that lists the keys, in sentence case.
    var explanation: String {
        switch self {
        case .newSession: return Copy.Screen.labelNewSession
        case .openFolder: return Copy.Screen.labelNewSessionInAChosenFolder
        case .ownWindow: return Copy.Screen.labelOpenSessionInASeparateWindow
        case .send: return Copy.Screen.labelSendMessage
        case .steerNow: return Copy.Screen.labelSteerAgentWhileWorking
        case .stop: return Copy.Screen.labelStop
        case .approve: return Copy.Screen.labelAllow
        case .reject: return Copy.Screen.labelDeny
        case .rename: return Copy.Screen.labelRenameSession
        case .delete: return Copy.Screen.labelDeleteSession
        case .pin: return Copy.Screen.labelPinOrUnpinSession // words: draft
        case .later: return Copy.Screen.labelPutSessionAside // words: draft
        case .archive: return Copy.Screen.labelArchiveOrUnarchiveSession // words: draft
        case .copyDiff: return Copy.Screen.labelCopyAllChanges
        case .showInFinder: return Copy.Screen.labelShowFolderInFinder
        case .preview: return Copy.Preview.title
        case .terminal: return Copy.Terminal.title
        case .openTerminal: return Copy.Screen.labelOpenTerminalInFolder
        case .findFile: return Copy.Files.goToFile
        case .findWords: return Copy.Files.findWords
        case .goToLine: return Copy.Files.goToLine
        case .save: return Copy.Files.saveNow
        case .search: return Copy.Screen.labelSearchAndOpenASession
        case .dictate: return Copy.Speaking.dictate
        case .readAloud: return Copy.Speaking.readAloud
        case .copyLastAnswer: return Copy.Helpers.copyLastAnswer
        case .decisions: return Copy.Decisions.title
        case .rules: return Copy.Rules.title
        case .nextWaiting: return Copy.Screen.labelNextSessionWaitingForYou
        case .previousSession: return Copy.Screen.labelPreviousSessionInList // words: draft
        case .nextSession: return Copy.Screen.labelNextSessionInList // words: draft
        case .project: return Copy.Project.openProject
        case .thisMac: return Copy.Screen.labelModelsAndMemory
        case .sidebar: return Copy.Screen.labelShowOrHideSessions
        case .listOrder: return Copy.Screen.labelSwitchBetweenByStateAndByProject // words: draft
        case .changes: return Copy.Screen.labelShowOrHideChanges
        case .checks: return Copy.Checks.key
        case .plan: return Copy.Screen.labelShowOrHidePlan
        case .agreed: return Copy.Agreed.opensDetails
        case .request: return Copy.PullRequest.fallbackTab
        case .agents: return Copy.Agents.name
        case .files: return Copy.Screen.labelShowOrHideFiles
        case .env: return Copy.Env.command
        case .pair: return Copy.Screen.labelPairAPhone
        case .keyboard: return Copy.Screen.labelThisPage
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
        case .copyLastAnswer: return .init("c", modifiers: [.command, .control])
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
        case .agreed: return .init("6", modifiers: [.command, .option])
        case .preview: return .init("7", modifiers: [.command, .option])
        case .agents: return .init("a", modifiers: [.command, .control])
        case .request: return .init("b", modifiers: [.command, .control])
        case .checks: return .init("4", modifiers: [.command, .option])
        case .pair: return .init("p", modifiers: [.command, .shift])
        case .keyboard: return .init("/")
        }
    }

    var defaultContext: KeyContext {
        switch self {
        case .send: return .composer
        default: return .everywhere
        }
    }

    var defaultKeyBinding: KeyBinding {
        KeyBinding(
            command: rawValue,
            key: Self.normalizedKey(for: shortcut.key),
            modifiers: Self.keyModifiers(from: shortcut.modifiers),
            when: defaultContext
        )
    }

    static var defaultBindings: [KeyBinding] {
        allCases.map(\.defaultKeyBinding)
    }

    var keys: String { Self.text(shortcut) }

    /// Actions armed without a fixed global shortcut (per `docs/plan/terminal.md` section 4).
    struct UnboundAction: Equatable, Identifiable, Sendable {
        let id: String
        let title: String
        let explanation: String
        let keys: String
    }

    static var windowCapture: UnboundAction {
        UnboundAction(
            id: "windowCapture",
            title: Copy.Docs.captureWindow,
            explanation: Copy.Docs.captureWindow,
            keys: Copy.Docs.captureShortcutHint
        )
    }

    static let agreedKeys = AppCommand.agreed.keys

    static func normalizedKey(for key: KeyEquivalent) -> String {
        switch key {
        case .return: return "return"
        case .delete: return "delete"
        case .upArrow: return "up"
        case .downArrow: return "down"
        case .leftArrow: return "left"
        case .rightArrow: return "right"
        case .escape: return "escape"
        case .tab: return "tab"
        case .space: return "space"
        default:
            let raw = String(key.character)
            return KeyCombo.normalizeKey(raw) ?? raw.lowercased()
        }
    }

    static func keyModifiers(from modifiers: EventModifiers) -> [KeyModifier] {
        var result: [KeyModifier] = []
        if modifiers.contains(.command) { result.append(.command) }
        if modifiers.contains(.option) { result.append(.option) }
        if modifiers.contains(.control) { result.append(.control) }
        if modifiers.contains(.shift) { result.append(.shift) }
        return KeyModifier.canonical(result)
    }

    static func text(_ binding: KeyBinding) -> String {
        binding.displayText ?? ""
    }

    static func text(_ shortcut: KeyboardShortcut) -> String {
        var text = ""
        if shortcut.modifiers.contains(.control) { text += "⌃" }
        if shortcut.modifiers.contains(.option) { text += "⌥" }
        if shortcut.modifiers.contains(.shift) { text += "⇧" }
        if shortcut.modifiers.contains(.command) { text += "⌘" }
        switch shortcut.key {
        case .return: return text + Copy.Screen.labelReturn
        case .delete: return text + Copy.Screen.labelDelete2
        case .upArrow: return text + "↑"
        case .downArrow: return text + "↓"
        default: return text + String(shortcut.key.character).uppercased()
        }
    }
}
