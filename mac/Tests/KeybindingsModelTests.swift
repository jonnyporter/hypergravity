import AppKit
import SwiftUI
import XCTest

/// Tests for Mac AppCommand parity, KeymapStore persistence/clashes/export/import,
/// generalized MainMenu.menuKey, WindowModel.activeKeyContext dispatch, and SearchPanel commands.
@MainActor
final class KeybindingsModelTests: XCTestCase {
    func testShortcutGroupsListEveryCommandOnce() {
        let entries = AppCommand.Group.allCases.flatMap(\.commands)
        XCTAssertEqual(entries.count, AppCommand.allCases.count)
        XCTAssertEqual(Set(entries), Set(AppCommand.allCases))
        XCTAssertEqual(Set(KeymapStore.reservedManifestDefaults.map(\.command)), ["agreed", "whyLine"])
    }

    func testALineThatOnlyRepeatsTheNameIsLeftOut() {
        XCTAssertTrue(AppCommand.restates("Next session in list", "Next session"))
        XCTAssertTrue(AppCommand.restates("Open session in a separate window", "Open in separate window"))
        XCTAssertTrue(AppCommand.restates("New session in a chosen folder", "New session in folder…"))
        XCTAssertFalse(AppCommand.restates("Steer agent while working", "Steer now"))
        XCTAssertFalse(AppCommand.restates("Set session aside", "Later…"))
    }

    func testClosingAnOpenedSideKeepsTheConversation() {
        let window = WindowModel()
        window.show("delivery")
        for side in [WindowModel.Side.changes, .checks, .plan, .files] {
            window.open(side)
            XCTAssertTrue(window.hasSide)
            window.closeSide()
            XCTAssertFalse(window.hasSide)
            XCTAssertEqual(window.sessionID, "delivery")
        }
    }

    private final class MessageTextView: NSTextView {}
    private final class CodeTextView: NSTextView {}

    private func makeTempDir() throws -> URL {
        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent("hypergravity-keys-tests-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    private func makeDesk() throws -> (Desk, AppModel, UserDefaults, String) {
        let name = "hypergravity.keys.tests.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: name))
        let keeper = LoginItem.Keeper(read: { .off }, add: {}, remove: {}, openSettings: {})
        let app = AppModel(preferences: Preferences(defaults: defaults), login: LoginItem(keeper: keeper))
        let desk = Desk(app: app)
        return (desk, app, defaults, name)
    }

    private func session(
        _ id: String,
        title: String? = nil,
        workState: String = "ready",
        isActive: Bool = false
    ) -> SessionSummary {
        let json: [String: Any] = [
            "id": id,
            "title": title ?? id,
            "workspace_path": "/Users/someone/work/harbor-api",
            "model_id": "coder-30b",
            "reasoning_effort": "medium",
            "agent_mode": "agent",
            "sandbox_policy": "workspace",
            "context_length": 32768,
            "auto_approve": false,
            "plan_steps": [],
            "created_at": "2026-12-25T12:00:00Z",
            "updated_at": "2026-12-25T12:00:00Z",
            "message_count": 1,
            "has_pending_approval": false,
            "has_pending_question": false,
            "is_active": isActive,
            "active_state": isActive ? "thinking" : "idle",
            "pinned": false,
            "work": ["state": workState, "why": "checked", "line": "Ready"],
        ]
        let data = try! JSONSerialization.data(withJSONObject: json)
        return try! JSONDecoder().decode(SessionSummary.self, from: data)
    }

    private func keyEvent(
        characters: String,
        keyCode: UInt16,
        modifiers: NSEvent.ModifierFlags = [],
        isARepeat: Bool = false
    ) throws -> NSEvent {
        try XCTUnwrap(
            NSEvent.keyEvent(
                with: .keyDown,
                location: .zero,
                modifierFlags: modifiers,
                timestamp: 0,
                windowNumber: 0,
                context: nil,
                characters: characters,
                charactersIgnoringModifiers: characters,
                isARepeat: isARepeat,
                keyCode: keyCode
            )
        )
    }

    private static func manifestURL() -> URL {
        // mac/Tests/KeybindingsModelTests.swift -> repo root (code/)
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("shared")
            .appendingPathComponent("Resources")
            .appendingPathComponent("default-keybindings.json")
    }

    // MARK: - Parity with default-keybindings.json

    func testAppCommandParityWithDefaultManifest() throws {
        let data = try Data(contentsOf: Self.manifestURL())
        let manifest = try JSONDecoder().decode(KeybindingsFile.self, from: data)
        XCTAssertEqual(manifest.version, 1)

        let manifestByID = Dictionary(uniqueKeysWithValues: manifest.bindings.map { ($0.command, $0) })
        XCTAssertEqual(manifestByID.count, manifest.bindings.count)

        for command in AppCommand.allCases {
            let expected = try XCTUnwrap(
                manifestByID[command.rawValue],
                "Missing \(command.rawValue) in default-keybindings.json"
            )
            XCTAssertEqual(command.defaultKeyBinding, expected, "Mismatch for \(command.rawValue)")
        }

        let combined = AppCommand.defaultBindings + KeymapStore.reservedManifestDefaults
        let combinedByID = Dictionary(uniqueKeysWithValues: combined.map { ($0.command, $0) })
        XCTAssertEqual(combined.count, manifest.bindings.count)
        XCTAssertEqual(combinedByID, manifestByID)

        XCTAssertEqual(AppCommand.send.defaultContext, .composer)
        XCTAssertTrue(KeymapValidator.validateAll(combined).isEmpty)
    }

    // MARK: - MainMenu.menuKey and live updates

    func testMenuKeyAndFlagsGeneralization() {
        let globalChanges = KeyBinding(command: "changes", key: "1", modifiers: [.command, .option], when: .everywhere)
        XCTAssertEqual(MainMenu.menuKey(for: globalChanges), "1")
        XCTAssertEqual(MainMenu.menuFlags(for: globalChanges), [.command, .option])

        let scopedChanges = KeyBinding(command: "changes", key: "d", modifiers: [.command, .option], when: .changes)
        XCTAssertEqual(MainMenu.menuKey(for: scopedChanges), "")
        XCTAssertEqual(MainMenu.menuFlags(for: scopedChanges), [])

        let defaultSend = AppCommand.send.defaultKeyBinding
        XCTAssertEqual(MainMenu.menuKey(for: defaultSend), "")
        XCTAssertEqual(MainMenu.menuFlags(for: defaultSend), [])
        XCTAssertEqual(AppCommand.send.menuKey, "")
        XCTAssertEqual(AppCommand.send.menuFlags, [])

        let scopedSend = KeyBinding(command: "send", key: "return", modifiers: [.control], when: .composer)
        XCTAssertEqual(MainMenu.menuKey(for: scopedSend), "")
        XCTAssertEqual(MainMenu.menuFlags(for: scopedSend), [])

        let globalSend = KeyBinding(command: "send", key: "return", modifiers: [.command, .option], when: .everywhere)
        XCTAssertEqual(MainMenu.menuKey(for: globalSend), "\r")
        XCTAssertEqual(MainMenu.menuFlags(for: globalSend), [.command, .option])

        for bare in [
            KeyBinding(command: "send", key: "return", modifiers: [], when: .list),
            KeyBinding(command: "delete", key: "delete", modifiers: [], when: .list),
            KeyBinding(command: "nextSession", key: "down", modifiers: [], when: .checks),
            KeyBinding(command: "changes", key: "a", modifiers: [.shift], when: .everywhere),
            KeyBinding(command: "changes", key: nil, modifiers: [], when: .everywhere),
        ] {
            XCTAssertEqual(MainMenu.menuKey(for: bare), "")
            XCTAssertEqual(MainMenu.menuFlags(for: bare), [])
        }

        let left = NSMenuItem(title: "Left", action: nil, keyEquivalent: "\u{F702}")
        left.keyEquivalentModifierMask = [.command, .option]
        XCTAssertEqual(MainMenu.shortcutText(for: left), "⌥⌘←")

        let right = NSMenuItem(title: "Right", action: nil, keyEquivalent: "\u{F703}")
        right.keyEquivalentModifierMask = [.command, .option]
        XCTAssertEqual(MainMenu.shortcutText(for: right), "⌥⌘→")

        let tab = NSMenuItem(title: "Tab", action: nil, keyEquivalent: "\t")
        tab.keyEquivalentModifierMask = [.control]
        XCTAssertEqual(MainMenu.shortcutText(for: tab), "⌃Tab")

        let space = NSMenuItem(title: "Space", action: nil, keyEquivalent: " ")
        space.keyEquivalentModifierMask = [.option]
        XCTAssertEqual(MainMenu.shortcutText(for: space), "⌥Space")
    }

    func testMainMenuUpdatesKeyEquivalentsWhenKeymapChanges() throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let fileURL = dir.appendingPathComponent("keybindings.json")
        let store = KeymapStore(fileURL: fileURL)
        let (desk, _, defaults, name) = try makeDesk()
        defer { defaults.removePersistentDomain(forName: name) }

        let menu = MainMenu(desk: desk, keymap: store)
        let bar = menu.buildMenu().bar
        let changesItem = try XCTUnwrap(bar.item(withTitle: "View")?.submenu?.item(withTitle: AppCommand.changes.title))
        let sendItem = try XCTUnwrap(bar.item(withTitle: "Session")?.submenu?.item(withTitle: AppCommand.send.title))

        XCTAssertEqual(changesItem.keyEquivalent, "1")
        XCTAssertEqual(changesItem.keyEquivalentModifierMask, [.command, .option])
        XCTAssertEqual(sendItem.keyEquivalent, "")

        XCTAssertEqual(
            store.attemptRebind(.changes, to: KeyCombo(key: "d", modifiers: [.command, .option]), in: .everywhere),
            .applied
        )
        XCTAssertEqual(changesItem.keyEquivalent, "d")
        XCTAssertEqual(changesItem.keyEquivalentModifierMask, [.command, .option])

        XCTAssertEqual(
            store.attemptRebind(.changes, to: KeyCombo(key: "d", modifiers: [.command, .option]), in: .changes),
            .applied
        )
        XCTAssertEqual(changesItem.keyEquivalent, "")
        XCTAssertEqual(changesItem.keyEquivalentModifierMask, [])

        XCTAssertEqual(store.attemptRebind(.changes, to: nil, in: .everywhere), .applied)
        XCTAssertEqual(changesItem.keyEquivalent, "")

        XCTAssertTrue(store.resetAll())
        XCTAssertEqual(changesItem.keyEquivalent, "1")
        XCTAssertEqual(changesItem.keyEquivalentModifierMask, [.command, .option])
    }

    // MARK: - WindowModel.activeKeyContext

    func testWindowModelActiveKeyContextAndResponderClassification() {
        let composer = MessageTextView()
        let fileEditor = CodeTextView()
        let editable = NSTextView()
        editable.isEditable = true
        let readOnly = NSTextView()
        readOnly.isEditable = false
        let plainView = NSView()

        XCTAssertEqual(WindowModel.responderKind(of: composer), .composerText)
        XCTAssertEqual(WindowModel.responderKind(of: fileEditor), .fileEditor)
        XCTAssertEqual(WindowModel.responderKind(of: editable), .otherText)
        XCTAssertEqual(WindowModel.responderKind(of: readOnly), .other)
        XCTAssertEqual(WindowModel.responderKind(of: plainView), .other)
        XCTAssertEqual(WindowModel.responderKind(of: nil), .none)

        let window = WindowModel()
        window.show("s1")
        XCTAssertEqual(window.activeKeyContext, .everywhere)

        window.open(.changes)
        XCTAssertEqual(window.activeKeyContext, .changes)
        XCTAssertEqual(window.activeKeyContext(for: .composerText), .composer)
        XCTAssertEqual(window.activeKeyContext(for: .otherText), .everywhere)

        window.open(.files)
        XCTAssertEqual(window.activeKeyContext, .files)

        window.open(.checks)
        XCTAssertEqual(window.activeKeyContext, .checks)

        window.focusedArea = .list
        XCTAssertEqual(window.activeKeyContext, .list)
        XCTAssertEqual(window.activeKeyContext(for: .otherText), .everywhere)

        window.isSearching = true
        XCTAssertEqual(window.activeKeyContext(for: .composerText), .everywhere)
        window.isSearching = false

        window.finding = .files
        XCTAssertEqual(window.activeKeyContext(for: .composerText), .everywhere)
        window.finding = nil

        window.ask = .delete("s1")
        XCTAssertEqual(window.activeKeyContext(for: .composerText), .everywhere)
        window.ask = nil

        // updateResponder keeps no-arg activeKeyContext synced with live responder changes.
        window.open(.checks)
        window.updateResponder(from: composer)
        XCTAssertEqual(window.activeKeyContext, .composer)
        window.updateResponder(from: fileEditor)
        XCTAssertEqual(window.activeKeyContext, .files)
        window.updateResponder(from: editable)
        XCTAssertEqual(window.activeKeyContext, .everywhere)
        window.updateResponder(from: plainView)
        XCTAssertEqual(window.activeKeyContext, .checks)

        window.focusedArea = .list
        XCTAssertEqual(window.activeKeyContext, .list)
        window.showsSidebar = false
        XCTAssertNil(window.focusedArea)
        window.showsSidebar = true

        window.focusedArea = .list
        window.show("s2")
        XCTAssertNil(window.focusedArea)
    }

    // MARK: - KeymapStore rebind, clash, replace, reset, permissions, export/import

    func testKeymapStoreRebindClashReplaceUnbindResetAndPermissions() throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let fileURL = dir.appendingPathComponent("keybindings.json")

        let customEnvURL = KeymapStore.defaultFileURL(environment: ["HYPERGRAVITY_CONFIG": "\(dir.path)/config.json"])
        XCTAssertEqual(customEnvURL.path, fileURL.path)

        let store = KeymapStore(fileURL: fileURL)
        XCTAssertTrue(store.overrides.isEmpty)

        // Reject reserved, escape, fixed menu, editing in everywhere/composer/files, and bare printing key.
        if case let .rejected(issue) = store.attemptRebind(.changes, to: KeyCombo(key: "q", modifiers: [.command]), in: .everywhere) {
            XCTAssertEqual(issue.code, .reserved)
        } else {
            XCTFail("Expected reserved rejection for Command-Q")
        }
        if case let .rejected(issue) = store.attemptRebind(.changes, to: KeyCombo(key: "escape", modifiers: []), in: .everywhere) {
            XCTAssertEqual(issue.code, .escape)
        } else {
            XCTFail("Expected escape rejection")
        }
        if case let .rejected(issue) = store.attemptRebind(.changes, to: KeyCombo(key: "f", modifiers: [.command]), in: .everywhere) {
            XCTAssertEqual(issue.code, .fixedMenu)
        } else {
            XCTFail("Expected fixed menu rejection for Command-F")
        }
        if case let .rejected(issue) = store.attemptRebind(.changes, to: KeyCombo(key: "c", modifiers: [.command]), in: .composer) {
            XCTAssertEqual(issue.code, .editing)
        } else {
            XCTFail("Expected editing key rejection in composer")
        }
        if case let .rejected(issue) = store.attemptRebind(.changes, to: KeyCombo(key: "x", modifiers: []), in: .list) {
            XCTAssertEqual(issue.code, .modifierRequired)
        } else {
            XCTFail("Expected modifier requirement for bare letter")
        }
        XCTAssertFalse(FileManager.default.fileExists(atPath: fileURL.path))

        // Editing keys are allowed outside everywhere/composer/files.
        XCTAssertEqual(
            store.attemptRebind(.copyDiff, to: KeyCombo(key: "c", modifiers: [.command]), in: .changes),
            .applied
        )
        let attrs = try FileManager.default.attributesOfItem(atPath: fileURL.path)
        let perms = (attrs[.posixPermissions] as? NSNumber)?.intValue
        XCTAssertEqual(perms, 0o600)

        // Non-overlapping scoped bindings share the same key cleanly.
        let combo = KeyCombo(key: "d", modifiers: [.command, .option])
        XCTAssertEqual(store.attemptRebind(.changes, to: combo, in: .changes), .applied)
        XCTAssertEqual(store.attemptRebind(.files, to: combo, in: .files), .applied)

        // Overlapping everywhere binding reports every clash and leaves existing bindings intact.
        if case let .clash(issues, conflicts) = store.attemptRebind(.checks, to: combo, in: .everywhere) {
            XCTAssertEqual(issues.map(\.code), [.clash, .clash])
            XCTAssertEqual(conflicts.map(\.command), [AppCommand.changes.rawValue, AppCommand.files.rawValue])
            let message = store.clashMessage(for: issues)
            XCTAssertTrue(message.contains("Changes (In Changes)"))
            XCTAssertTrue(message.contains("Files (In Files)"))
        } else {
            XCTFail("Expected clash when binding everywhere against scoped commands")
        }
        XCTAssertEqual(store.binding(for: .changes).combo, combo)
        XCTAssertEqual(store.binding(for: .files).combo, combo)

        // Replacing conflicts unbinds both colliding commands with explicit key: null on disk.
        XCTAssertEqual(store.attemptRebind(.checks, to: combo, in: .everywhere, replaceConflicts: true), .applied)
        XCTAssertTrue(store.binding(for: .changes).isUnbound)
        XCTAssertTrue(store.binding(for: .files).isUnbound)
        XCTAssertEqual(store.binding(for: .checks).combo, combo)

        let rawJSON = try String(contentsOf: fileURL, encoding: .utf8)
        XCTAssertTrue(rawJSON.contains("\"key\" : null"))

        let reloaded = KeymapStore(fileURL: fileURL)
        XCTAssertNil(reloaded.lastError)
        XCTAssertTrue(reloaded.binding(for: .changes).isUnbound)
        XCTAssertTrue(reloaded.binding(for: .files).isUnbound)
        XCTAssertEqual(reloaded.binding(for: .checks).combo, combo)

        // Resetting one row whose default is free restores it cleanly.
        XCTAssertEqual(reloaded.reset(.changes), .applied)
        XCTAssertFalse(reloaded.isCustom(.changes))

        // Corrupt JSON keeps previous shortcuts active and reports load error.
        try Data("{not json".utf8).write(to: fileURL)
        reloaded.load()
        XCTAssertEqual(reloaded.lastError, Copy.MovingIn.keybindingsLoadFailed)
        XCTAssertEqual(reloaded.binding(for: .checks).combo, combo)

        // Reset all writes an empty bindings array and clears the error.
        XCTAssertTrue(reloaded.resetAll())
        XCTAssertNil(reloaded.lastError)
        XCTAssertTrue(reloaded.overrides.isEmpty)
        XCTAssertEqual(reloaded.binding(for: .checks), AppCommand.checks.defaultKeyBinding)

        // Clashes against AppCommand defaults (such as terminal's Control-`) and reserved manifest defaults
        // (such as whyLine's Option-Command-Y) are caught before writing.
        let terminalCombo = KeyCombo(key: "`", modifiers: [.control])
        if case let .clash(issues, conflicts) = reloaded.attemptRebind(.changes, to: terminalCombo, in: .everywhere) {
            XCTAssertEqual(conflicts.map(\.command), ["terminal"])
            XCTAssertTrue(reloaded.clashMessage(for: issues).contains("Terminal (Everywhere)"))
        } else {
            XCTFail("Expected clash against terminal binding")
        }
        XCTAssertEqual(reloaded.attemptRebind(.changes, to: terminalCombo, in: .everywhere, replaceConflicts: true), .applied)
        let afterTerminalReplace = KeymapStore(fileURL: fileURL)
        XCTAssertNil(afterTerminalReplace.lastError)
        XCTAssertEqual(afterTerminalReplace.binding(for: .changes).combo, terminalCombo)
        XCTAssertTrue(afterTerminalReplace.overrides.contains { $0.command == "terminal" && $0.isUnbound })

        let whyLineCombo = KeyCombo(key: "y", modifiers: [.command, .option])
        if case let .clash(issues, conflicts) = afterTerminalReplace.attemptRebind(.files, to: whyLineCombo, in: .everywhere) {
            XCTAssertEqual(conflicts.map(\.command), ["whyLine"])
            XCTAssertTrue(afterTerminalReplace.clashMessage(for: issues).contains("\(Copy.WhyLine.menuItem) (Everywhere)"))
        } else {
            XCTFail("Expected clash against reserved manifest binding whyLine")
        }
        XCTAssertEqual(afterTerminalReplace.attemptRebind(.files, to: whyLineCombo, in: .everywhere, replaceConflicts: true), .applied)
        let afterWhyLineReplace = KeymapStore(fileURL: fileURL)
        XCTAssertNil(afterWhyLineReplace.lastError)
        XCTAssertEqual(afterWhyLineReplace.binding(for: .files).combo, whyLineCombo)
        XCTAssertTrue(afterWhyLineReplace.overrides.contains { $0.command == "whyLine" && $0.isUnbound })
    }

    func testKeymapStoreExportImportAndFutureCommands() throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let fileURL = dir.appendingPathComponent("keybindings.json")
        let exportURL = dir.appendingPathComponent("exported.json")

        let initialJSON = """
        {
          "version": 1,
          "bindings": [
            {"command": "futureCommand", "key": "d", "modifiers": ["command", "option"], "when": "everywhere"},
            {"command": "changes", "key": null, "modifiers": [], "when": "everywhere"}
          ]
        }
        """
        try Data(initialJSON.utf8).write(to: fileURL)

        let store = KeymapStore(fileURL: fileURL)
        XCTAssertNil(store.lastError)
        XCTAssertTrue(store.binding(for: .changes).isUnbound)

        // Unrelated edit preserves unknown future command override.
        XCTAssertEqual(
            store.attemptRebind(.files, to: KeyCombo(key: "b", modifiers: [.command, .option]), in: .everywhere),
            .applied
        )
        XCTAssertTrue(store.overrides.contains { $0.command == "futureCommand" })

        try store.exportTo(url: exportURL)
        let exportedData = try Data(contentsOf: exportURL)
        let exportedString = try XCTUnwrap(String(data: exportedData, encoding: .utf8))
        XCTAssertTrue(exportedString.contains("\"futureCommand\""))
        XCTAssertTrue(exportedString.contains("\"key\" : null"))

        // Reject invalid imports without modifying active state.
        let invalidPayloads = [
            #"{"version":2,"bindings":[]}"#,
            #"{"version":1,"bindings":[{"command":"changes","key":"q","modifiers":["command"],"when":"everywhere"}]}"#,
            #"{"version":1,"bindings":[{"command":"changes","key":"d","modifiers":["command","option"],"when":"everywhere"},{"command":"futureCommand","key":"d","modifiers":["command","option"],"when":"changes"}]}"#,
        ]
        for payload in invalidPayloads {
            if case .rejected = store.importData(Data(payload.utf8)) {
                // Expected.
            } else {
                XCTFail("Expected import rejection for payload: \(payload)")
            }
            XCTAssertTrue(store.binding(for: .changes).isUnbound)
        }

        // Valid export re-imports cleanly into a fresh store.
        let targetStore = KeymapStore(fileURL: dir.appendingPathComponent("target.json"))
        XCTAssertEqual(targetStore.importData(exportedData), .imported(count: 3))
        XCTAssertTrue(targetStore.binding(for: .changes).isUnbound)
        XCTAssertEqual(
            targetStore.binding(for: .files).combo,
            KeyCombo(key: "b", modifiers: [.command, .option])
        )
    }

    // MARK: - Scoped event dispatch

    func testScopedKeyEventDispatchRespectsContextAndRecordingState() throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = KeymapStore(fileURL: dir.appendingPathComponent("keybindings.json"))
        let (desk, app, defaults, name) = try makeDesk()
        defer { defaults.removePersistentDomain(forName: name) }

        app.setClientForTesting(APIClient(config: ConnectionConfig(
            macName: "Test",
            lanURL: "http://127.0.0.1:8765",
            token: "test-token"
        )))
        let s1 = session("s1", title: "Alpha")
        app.take([s1], PendingWork(), archivedCount: 0)

        let window = WindowModel()
        window.show("s1")
        desk.setCurrentForTesting(window)

        let menu = MainMenu(desk: desk, keymap: store)
        XCTAssertEqual(
            store.attemptRebind(.listOrder, to: KeyCombo(key: "g", modifiers: [.command, .option]), in: .changes),
            .applied
        )
        let toggleEvent = try keyEvent(characters: "g", keyCode: 5, modifiers: [.command, .option])

        // Outside .changes context, scoped shortcut passes through untouched.
        XCTAssertNotNil(menu.handleKeyEvent(toggleEvent, in: window, responder: NSView()))
        XCTAssertEqual(app.preferences.listOrder, .state)

        // Inside .changes context, scoped shortcut dispatches and consumes the event.
        window.open(.changes)
        XCTAssertNil(menu.handleKeyEvent(toggleEvent, in: window, responder: NSView()))
        XCTAssertEqual(app.preferences.listOrder, .project)

        // Editable text field blocks scoped dispatch.
        let textField = NSTextView()
        textField.isEditable = true
        XCTAssertNotNil(menu.handleKeyEvent(toggleEvent, in: window, responder: textField))
        XCTAssertEqual(app.preferences.listOrder, .project)

        // Recording mode blocks scoped dispatch.
        store.isRecordingShortcut = true
        XCTAssertNotNil(menu.handleKeyEvent(toggleEvent, in: window, responder: NSView()))
        store.isRecordingShortcut = false

        // Search overlay blocks scoped dispatch.
        window.isSearching = true
        XCTAssertNotNil(menu.handleKeyEvent(toggleEvent, in: window, responder: NSView()))
        window.isSearching = false

        // Bare Return in MessageTextView passes through so MessageField handles IME and sending.
        let bareReturn = try keyEvent(characters: "\r", keyCode: 36, modifiers: [])
        let composer = MessageTextView()
        XCTAssertNotNil(menu.handleKeyEvent(bareReturn, in: window, responder: composer))

        // Rebound Control-Return for Send is consumed even when the draft is empty so no newline is inserted.
        XCTAssertEqual(
            store.attemptRebind(.send, to: KeyCombo(key: "return", modifiers: [.control]), in: .composer),
            .applied
        )
        let ctrlReturn = try keyEvent(characters: "\r", keyCode: 36, modifiers: [.control])
        XCTAssertNil(menu.handleKeyEvent(ctrlReturn, in: window, responder: composer))

        // Global menu-equivalent shortcuts are excluded from scopedCommand lookup.
        XCTAssertNil(store.scopedCommand(for: KeyCombo(key: "k", modifiers: [.command]), in: .everywhere))
        XCTAssertEqual(
            store.scopedCommand(for: KeyCombo(key: "g", modifiers: [.command, .option]), in: .changes),
            .listOrder
        )
    }

    // MARK: - SearchPanel command hits

    func testSearchPanelCommandMatchingCapAndCanFromSearch() throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = KeymapStore(fileURL: dir.appendingPathComponent("keybindings.json"))
        let (desk, app, defaults, name) = try makeDesk()
        defer { defaults.removePersistentDomain(forName: name) }

        let emptyHits = SearchPanel.matchingCommands(query: "", keymap: store)
        XCTAssertEqual(emptyHits.count, SearchPanel.commandHitLimit)

        let manyHits = SearchPanel.matchingCommands(query: "session", keymap: store)
        XCTAssertEqual(manyHits.count, SearchPanel.commandHitLimit)

        XCTAssertEqual(
            store.attemptRebind(.changes, to: KeyCombo(key: "d", modifiers: [.command, .option]), in: .changes),
            .applied
        )
        let byShortcut = SearchPanel.matchingCommands(query: "⌥⌘D", keymap: store)
        XCTAssertTrue(byShortcut.contains(.changes))

        let byContext = SearchPanel.matchingCommands(query: "In Changes", keymap: store)
        XCTAssertTrue(byContext.contains(.changes))

        let byTitle = SearchPanel.matchingCommands(query: "keyboard", keymap: store)
        XCTAssertEqual(byTitle.first, .keyboard)

        // While SearchPanel is open, can(.send) stays false while canFromSearch(.send) reflects post-close state.
        app.setClientForTesting(APIClient(config: ConnectionConfig(
            macName: "Test",
            lanURL: "http://127.0.0.1:8765",
            token: "test-token"
        )))
        let s1 = session("s1", title: "Alpha", workState: "working", isActive: true)
        app.take([s1], PendingWork(), archivedCount: 0)
        let window = WindowModel()
        window.show("s1")
        let conversation = try XCTUnwrap(app.conversation("s1"))
        conversation.draft = "Check tests"
        window.isSearching = true
        desk.setCurrentForTesting(window)

        XCTAssertFalse(desk.can(.send))
        XCTAssertFalse(desk.can(.dictate))
        XCTAssertFalse(desk.can(.readAloud))
        XCTAssertTrue(desk.canFromSearch(.send))
        XCTAssertNil(desk.disabledReason(for: .send, fromSearch: true))
        XCTAssertNotNil(desk.disabledReason(for: .approve, fromSearch: true))
        XCTAssertEqual(desk.disabledReason(for: .readAloud, fromSearch: true), Copy.Speaking.nothingToRead)
    }

    func testKeymapStoreObservationTracksLookupAndSearchMatching() throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = KeymapStore(fileURL: dir.appendingPathComponent("keybindings.json"))

        var bindingChanged = false
        withObservationTracking {
            _ = store.binding(for: .changes)
        } onChange: {
            bindingChanged = true
        }
        XCTAssertEqual(
            store.attemptRebind(.changes, to: KeyCombo(key: "d", modifiers: [.command, .option]), in: .changes),
            .applied
        )
        XCTAssertTrue(bindingChanged)

        var searchChanged = false
        withObservationTracking {
            _ = SearchPanel.matchingCommands(query: "⌥⌘D", keymap: store)
        } onChange: {
            searchChanged = true
        }
        XCTAssertTrue(store.resetAll())
        XCTAssertTrue(searchChanged)
    }

    func testFileCommandsFromSearchAndDirectFileWorkDispatch() async throws {
        actor StubFilesService: FilesService {
            let fileToOpen: OpenedFile
            private(set) var lastSaved: String?

            init(fileToOpen: OpenedFile) {
                self.fileToOpen = fileToOpen
            }

            func open(_ file: FileKey, asText: Bool) async throws -> OpenedFile { fileToOpen }
            func save(_ file: FileKey, _ text: String, basedOn version: String, base: String?) async throws -> SaveAnswer {
                lastSaved = text
                return .saved(version: "v2", marks: [])
            }
            func make(_ file: FileKey, text: String, isFolder: Bool) async throws -> String { file.path }
            func rename(_ file: FileKey, to path: String) async throws -> String { path }
            func undo(_ id: String, in place: FilePlace) async throws -> String { "" }
            func delete(_ file: FileKey) async throws -> String { file.path }
            func dropped(in place: FilePlace) async throws -> [DroppedLines] { [] }
            func putBack(_ lines: DroppedLines, _ file: FileKey) async throws -> PutBackAnswer { .back }
            func letGo(_ lines: DroppedLines, _ file: FileKey) async {}
            func names(_ query: String, in place: FilePlace, limit: Int) async throws -> Found<FoundFile> {
                Found(items: [], hasMore: false)
            }
            func words(_ search: WordSearch, in place: FilePlace, limit: Int) async throws -> Found<FoundLine> {
                Found(items: [], hasMore: false)
            }
            func folder(_ file: FileKey) async throws -> [FolderFile] { [] }
            func watch(_ files: [FileKey: String]) async {}
            func news() async -> AsyncStream<FilesNews> { AsyncStream { $0.finish() } }
        }

        let key = FileKey(place: .session("s1"), path: "a.swift")
        let look: () -> CodeLook = { CodeLook.of(key.path, ColorStore.shared.palette) }
        let writableService = StubFilesService(fileToOpen: OpenedFile(path: "a.swift", kind: .text, text: "hello\n", version: "v1"))
        let writable = FileWork(key, service: writableService, look: look)
        writable.open()
        await writable.settled()

        XCTAssertTrue(Desk.canRunFileCommandFromSearch(.save, on: writable))
        XCTAssertTrue(Desk.canRunFileCommandFromSearch(.goToLine, on: writable))

        Desk.performFileCommand(.goToLine, on: writable)
        XCTAssertTrue(writable.asksForLine)

        let storage = try XCTUnwrap(writable.text?.storage)
        storage.beginEditing()
        storage.replaceCharacters(in: NSRange(location: 0, length: 0), with: "updated\n")
        storage.endEditing()
        writable.text?.didEdit(in: nil)
        Desk.performFileCommand(.save, on: writable)
        await writable.settled()
        let saved = await writableService.lastSaved
        XCTAssertEqual(saved, "updated\nhello\n")

        var readOnlyFile = OpenedFile(path: "a.swift", kind: .text, text: "hello\n", version: "v1")
        readOnlyFile.canWrite = false
        readOnlyFile.whyNot = .readOnly
        let readOnly = FileWork(key, service: StubFilesService(fileToOpen: readOnlyFile), look: look)
        readOnly.open()
        await readOnly.settled()
        XCTAssertFalse(Desk.canRunFileCommandFromSearch(.save, on: readOnly))
        XCTAssertTrue(Desk.canRunFileCommandFromSearch(.goToLine, on: readOnly))
    }
}
