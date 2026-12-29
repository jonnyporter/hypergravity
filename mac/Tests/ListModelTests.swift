import AppKit
import SwiftUI
import XCTest

/// Tests for Mac list state, archived session cache, shortcuts, and responder-chain undo.
@MainActor
final class ListModelTests: XCTestCase {
    private func makeDesk() throws -> (Desk, AppModel, UserDefaults) {
        let defaults = try TestDefaults.make(in: self)
        let keeper = LoginItem.Keeper(read: { .off }, add: {}, remove: {}, openSettings: {})
        let app = AppModel(preferences: Preferences(defaults: defaults), login: LoginItem(keeper: keeper))
        let desk = Desk(app: app)
        return (desk, app, defaults)
    }

    func testLaunchListIsPrivateAndForgetsRemovedRowsImmediately() throws {
        let folder = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: folder) }
        let store = LaunchListStore(folder: folder)
        let groups = SessionGroups([
            session("older", workState: "done"),
            session("urgent", workState: "working", why: "private command"),
        ])
        let list = LaunchList(serverID: "mac", groups: groups)
        store.save(list)
        let file = folder.appending(path: "launch-mac.json")
        let attributes = try FileManager.default.attributesOfItem(atPath: file.path)
        XCTAssertEqual(attributes[.posixPermissions] as? Int, 0o600)
        let contents = try String(contentsOf: file, encoding: .utf8)
        for secret in ["someone", "private command", "working", "coder-30b", "message_count"] {
            XCTAssertFalse(contents.contains(secret))
        }
        XCTAssertEqual(LaunchListStore(folder: folder).read(serverID: "mac")?.rows.map(\.id), ["urgent", "older"])
        store.forget("urgent")
        store.save(list)
        XCTAssertFalse(FileManager.default.fileExists(atPath: file.path))
        store.save(LaunchList(serverID: "mac", groups: SessionGroups([])))
        XCTAssertEqual(LaunchListStore(folder: folder).read(serverID: "mac")?.rows, [])
        store.save(list)
        // Reading another computer stays isolated and preserves the first computer's cached rows.
        XCTAssertNil(store.read(serverID: "another"))
        XCTAssertTrue(FileManager.default.fileExists(atPath: file.path))
        XCTAssertEqual(LaunchListStore(folder: folder).read(serverID: "mac")?.rows.map(\.id), ["urgent", "older"])
        store.save(list)
        try Data("broken".utf8).write(to: file)
        XCTAssertNil(store.read(serverID: "mac"))
        XCTAssertFalse(FileManager.default.fileExists(atPath: file.path))
    }

    private func session(
        _ id: String,
        title: String? = nil,
        updated: String = "2026-12-25T12:00:00Z",
        archivedAt: String? = nil,
        laterUntil: String? = nil,
        pinned: Bool = false,
        workState: String? = nil,
        why: String = "checked",
        isActive: Bool = false
    ) -> SessionSummary {
        var json: [String: Any] = [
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
            "created_at": updated,
            "updated_at": updated,
            "message_count": 1,
            "has_pending_approval": false,
            "has_pending_question": false,
            "is_active": isActive,
            "active_state": isActive ? "thinking" : "idle",
            "pinned": pinned,
        ]
        if let archivedAt { json["archived_at"] = archivedAt }
        if let laterUntil { json["later_until"] = laterUntil }
        if let workState {
            json["work"] = ["state": workState, "why": why, "line": "Status line"]
        }
        let data = try! JSONSerialization.data(withJSONObject: json)
        return try! JSONDecoder().decode(SessionSummary.self, from: data)
    }

    private func approval(_ id: String, session sessionID: String, command: String = "npm test") -> ApprovalRequest {
        let json: [String: Any] = [
            "id": id,
            "session_id": sessionID,
            "tool_call_id": "call-\(id)",
            "tool_name": "run_command",
            "summary": "",
            "arguments_json": "{}",
            "command": command,
            "sandboxed": true,
            "created_at": "2026-12-25T12:00:00Z",
        ]
        let data = try! JSONSerialization.data(withJSONObject: json)
        return try! JSONDecoder().decode(ApprovalRequest.self, from: data)
    }

    // MARK: - Shortcuts and Menu Normalization

    func testArrowShortcutsAndMenuNormalization() {
        XCTAssertEqual(AppCommand.text(KeyboardShortcut(.upArrow, modifiers: [.command, .option])), "⌥⌘↑")
        XCTAssertEqual(AppCommand.text(KeyboardShortcut(.downArrow, modifiers: [.command, .option])), "⌥⌘↓")
        XCTAssertEqual(AppCommand.previousSession.keys, "⌥⌘↑")
        XCTAssertEqual(AppCommand.nextSession.keys, "⌥⌘↓")
        XCTAssertEqual(AppCommand.listOrder.keys, "⌥⌘G")
        XCTAssertEqual(AppCommand.pin.keys, "⌃⌘P")
        XCTAssertEqual(AppCommand.later.keys, "⇧⌘L")
        XCTAssertEqual(AppCommand.archive.keys, "⇧⌘E")

        let redo = NSMenuItem(title: "Redo", action: nil, keyEquivalent: "Z")
        XCTAssertEqual(MainMenu.shortcutText(for: redo), "⇧⌘Z")

        let undo = NSMenuItem(title: "Undo", action: nil, keyEquivalent: "z")
        XCTAssertEqual(MainMenu.shortcutText(for: undo), "⌘Z")

        let up = NSMenuItem(title: "Previous", action: nil, keyEquivalent: "\u{F700}")
        up.keyEquivalentModifierMask = [.command, .option]
        XCTAssertEqual(MainMenu.shortcutText(for: up), "⌥⌘↑")

        let down = NSMenuItem(title: "Next", action: nil, keyEquivalent: "\u{F701}")
        down.keyEquivalentModifierMask = [.command, .option]
        XCTAssertEqual(MainMenu.shortcutText(for: down), "⌥⌘↓")
    }

    func testSteerNowIsDisabledWhileSearching() throws {
        let (desk, app, _) = try makeDesk()

        app.setClientForTesting(APIClient(config: ConnectionConfig(
            macName: "Test",
            lanURL: "http://127.0.0.1:8765",
            token: "test-token"
        )))
        let active = session("s1", title: "Rate limits", workState: "working", isActive: true)
        app.take([active], PendingWork(), archivedCount: 0)

        let window = WindowModel()
        window.show("s1")
        let conversation = try XCTUnwrap(app.conversation("s1"))
        conversation.draft = "Adjust the timeout"
        desk.setCurrentForTesting(window)

        XCTAssertTrue(desk.can(.steerNow))
        XCTAssertTrue(desk.can(.send))

        window.isSearching = true
        XCTAssertFalse(desk.can(.steerNow))
        XCTAssertFalse(desk.can(.send))
        XCTAssertFalse(desk.can(.stop))
        XCTAssertFalse(desk.can(.approve))
        XCTAssertFalse(desk.can(.reject))

        window.isSearching = false
        XCTAssertTrue(desk.can(.steerNow))
    }

    // MARK: - Archived Cache and Older Helpers

    func testArchivedSessionSurvivesRefreshWithArchiveActionEnabled() throws {
        let (desk, app, _) = try makeDesk()

        let active = session("active-1", title: "Active work", workState: "ready")
        let archived = session("arch-1", title: "Old draft", archivedAt: "2026-12-24T12:00:00Z", workState: "done")

        app.take([active], PendingWork(), archivedCount: 1)
        app.applyArchivedPage(SessionsResponse(sessions: [archived, active], archivedCount: 1, hasMore: false), reset: true)
        // Non-archived rows are excluded even if a response includes them.
        XCTAssertEqual(app.archivedSessions.map(\.id), ["arch-1"])
        XCTAssertEqual(app.archivedCount, 1)
        XCTAssertFalse(app.archivedHasMore)

        let window = WindowModel()
        window.show("arch-1")
        desk.setCurrentForTesting(window)

        // Refresh returns only active sessions, excluding archived rows.
        app.take([active], PendingWork(), archivedCount: 1)
        XCTAssertEqual(app.session("arch-1")?.id, "arch-1")
        XCTAssertTrue(app.keepsOpen("arch-1"))
        XCTAssertTrue(app.openableSessionIDs.contains("arch-1"))
        XCTAssertTrue(desk.can(.archive))
        XCTAssertEqual(desk.title(.archive), Copy.List.unarchive)
        XCTAssertFalse(desk.can(.later))
        app.setLater("arch-1", LaterPreset.oneHour.value())
        XCTAssertNil(app.session("arch-1")?.laterUntil)
        XCTAssertFalse(app.listUndo.isActive)

        // A session opened directly from search survives refreshes via cacheSession.
        let fromSearch = session("arch-2", title: "Search hit", archivedAt: "2026-12-20T12:00:00Z", workState: "done")
        app.cacheSession(fromSearch)
        app.take([active], PendingWork(), archivedCount: 2)
        XCTAssertEqual(app.session("arch-2")?.title, "Search hit")
        XCTAssertTrue(app.openableSessionIDs.contains("arch-2"))

        // Deleting an archived session removes it from openableSessionIDs.
        app.applyDeleteResponse(DeleteSessionResponse(deleted: true), for: "arch-2", snapshot: fromSearch)
        XCTAssertNil(app.session("arch-2"))
        XCTAssertFalse(app.keepsOpen("arch-2"))
        XCTAssertEqual(app.archivedCount, 1)
    }

    func testOlderHelperHidesUnsupportedOrganizationActions() throws {
        let (desk, app, _) = try makeDesk()

        let active = session("s1", title: "Work", workState: "ready")
        app.take([active], PendingWork(), archivedCount: nil)

        let window = WindowModel()
        window.show("s1")
        desk.setCurrentForTesting(window)

        XCTAssertFalse(app.supportsOrganization)
        XCTAssertFalse(desk.can(.pin))
        XCTAssertFalse(desk.can(.later))
        XCTAssertFalse(desk.can(.archive))
        XCTAssertTrue(desk.can(.listOrder))

        // On a newer helper, archiving stays disabled while work is in progress.
        let working = session("s2", title: "Checking", workState: "working", why: "checking", isActive: false)
        app.take([active, working], PendingWork(), archivedCount: 0)
        XCTAssertTrue(app.supportsOrganization)
        XCTAssertTrue(desk.can(.pin))
        XCTAssertTrue(desk.can(.later))
        XCTAssertTrue(desk.can(.archive))

        window.show("s2")
        XCTAssertFalse(desk.can(.archive))
    }

    // MARK: - PendingWork.sameInProject

    func testAppModelReadsAndFiltersSameInProject() throws {
        let (_, app, _) = try makeDesk()

        let s1 = session("s1", title: "Rate limits")
        let s2 = session("s2", title: "Auth fix")
        let a1 = approval("a1", session: "s1")
        let pending = PendingWork(
            approvals: [a1],
            questions: [],
            sameInProject: [
                "a1": [
                    PendingWork.SameCommand(id: "a1", sessionID: "s1", title: "Rate limits"),
                    PendingWork.SameCommand(id: "a2", sessionID: "s2", title: "Auth fix"),
                ],
                "missing": [
                    PendingWork.SameCommand(id: "a3", sessionID: "s3", title: "Gone"),
                ],
            ]
        )
        app.take([s1, s2], pending, archivedCount: 0)
        XCTAssertEqual(app.sameCommands(for: "a1"), [PendingWork.SameCommand(id: "a2", sessionID: "s2", title: "Auth fix")])
        XCTAssertTrue(app.sameCommands(for: "missing").isEmpty)

        // Older helper omits same_in_project.
        app.take([s1], PendingWork(approvals: [a1], questions: []), archivedCount: nil)
        XCTAssertTrue(app.sameInProject.isEmpty)
        XCTAssertTrue(app.sameCommands(for: "a1").isEmpty)
    }

    // MARK: - Deferred Delete Notices and Desk Undo

    func testDeferredDeleteHoldsNoticesUntilExpiryOrDisplacement() throws {
        let (_, app, _) = try makeDesk()

        let now = Date()
        let deadline = TimestampFormatter.iso(now.addingTimeInterval(10))
        let target = session("s1", title: "Copy work")

        app.applyDeleteResponse(
            DeleteSessionResponse(deleted: true, kept: "Kept on disk", note: "Copy in Trash", undoUntil: deadline),
            for: "s1",
            snapshot: target,
            now: now
        )
        XCTAssertTrue(app.listUndo.isActive(at: now))
        XCTAssertNil(app.problem)
        XCTAssertNil(app.news)

        // Merging late kept/note directly into the active undo entry (live WebSocket hookup is tracked in DONE.md).
        app.applySessionPurged(sessionID: "s1", kept: nil, note: "Moved to Trash")
        XCTAssertNil(app.problem)
        XCTAssertNil(app.news)

        // Expiring after 6 seconds surfaces kept and the merged note.
        app.expireListUndo(at: now.addingTimeInterval(ListUndo.duration))
        XCTAssertEqual(app.problem, "Kept on disk")
        XCTAssertEqual(app.news, "Moved to Trash")

        // An unrelated request completing with 200 OK must not wipe the surfaced delete kept warning.
        app.clearRequestProblem()
        XCTAssertEqual(app.problem, "Kept on disk")
        XCTAssertEqual(app.news, "Moved to Trash")

        // User dismissal clears the warning, and transient request errors still clear normally.
        app.problem = nil
        XCTAssertNil(app.problem)
        app.problem = "Transient error"
        app.clearRequestProblem()
        XCTAssertNil(app.problem)

        // Older helper omits undo_until and surfaces notices immediately without being cleared by request success.
        app.problem = nil
        app.news = nil
        app.applyDeleteResponse(
            DeleteSessionResponse(deleted: true, kept: "Kept immediately", note: "In Trash"),
            for: "s2",
            snapshot: session("s2", title: "Old"),
            now: now
        )
        XCTAssertFalse(app.listUndo.isActive(at: now))
        XCTAssertEqual(app.problem, "Kept immediately")
        XCTAssertEqual(app.news, "In Trash")
        app.clearRequestProblem()
        XCTAssertEqual(app.problem, "Kept immediately")

        // Displacing an active delete undo flushes its notice immediately.
        app.problem = nil
        app.news = nil
        app.applyDeleteResponse(
            DeleteSessionResponse(deleted: true, kept: "First kept", note: nil, undoUntil: deadline),
            for: "s3",
            snapshot: session("s3", title: "First"),
            now: now
        )
        app.applyDeleteResponse(
            DeleteSessionResponse(deleted: true, kept: "Second kept", note: nil, undoUntil: deadline),
            for: "s4",
            snapshot: session("s4", title: "Second"),
            now: now
        )
        XCTAssertEqual(app.problem, "First kept")
    }

    func testDeskUndoFiresOnlyWhenListUndoIsActive() throws {
        let (desk, app, _) = try makeDesk()

        let undoItem = NSMenuItem(title: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        XCTAssertFalse(desk.validateMenuItem(undoItem))
        desk.undo(nil)
        XCTAssertFalse(app.listUndo.isUndoing)

        // Already-expired undo deadline leaves validateMenuItem false and does not fire undo.
        let past = TimestampFormatter.iso(Date().addingTimeInterval(-1))
        app.applyDeleteResponse(
            DeleteSessionResponse(deleted: true, kept: "Gone", note: nil, undoUntil: past),
            for: "old",
            snapshot: session("old", title: "Expired")
        )
        XCTAssertFalse(desk.validateMenuItem(undoItem))
        desk.undo(nil)
        XCTAssertFalse(app.listUndo.isUndoing)

        // Active undo enables validateMenuItem and begins undo on invocation.
        let future = TimestampFormatter.iso(Date().addingTimeInterval(10))
        app.applyDeleteResponse(
            DeleteSessionResponse(deleted: true, kept: nil, note: nil, undoUntil: future),
            for: "s1",
            snapshot: session("s1", title: "Deleted")
        )
        XCTAssertTrue(desk.validateMenuItem(undoItem))

        // Modal sheet suppresses responder-chain undo.
        let window = WindowModel()
        window.ask = .delete("other")
        desk.setCurrentForTesting(window)
        XCTAssertFalse(desk.validateMenuItem(undoItem))
        desk.undo(nil)
        XCTAssertFalse(app.listUndo.isUndoing)

        window.ask = nil
        XCTAssertTrue(desk.validateMenuItem(undoItem))
        desk.undo(nil)
        XCTAssertTrue(app.listUndo.isUndoing)
    }

    func testMainMenuUndoFallsBackPastEmptyTextViewAndRespectsUndoableEdits() throws {
        final class UndoableTextView: NSTextView {
            let customUndo = UndoManager()
            override var undoManager: UndoManager? { customUndo }
        }

        let (desk, app, _) = try makeDesk()

        let textView = UndoableTextView()
        textView.isEditable = true
        textView.allowsUndo = true
        let menu = MainMenu(desk: desk, firstResponder: { textView })
        let editMenu = try XCTUnwrap(menu.buildMenu().bar.item(withTitle: "Edit")?.submenu)
        let undoItem = try XCTUnwrap(editMenu.item(withTitle: "Undo"))
        XCTAssertEqual(MainMenu.shortcutText(for: undoItem), "⌘Z")

        // Empty text view and no active ListUndo keep Edit -> Undo disabled.
        XCTAssertFalse(menu.validateMenuItem(undoItem))

        // Active ListUndo falls back past an empty focused text view and triggers Desk.undo.
        let future = TimestampFormatter.iso(Date().addingTimeInterval(10))
        app.applyDeleteResponse(
            DeleteSessionResponse(deleted: true, kept: nil, note: nil, undoUntil: future),
            for: "s1",
            snapshot: session("s1", title: "Deleted")
        )
        XCTAssertTrue(menu.validateMenuItem(undoItem))
        _ = NSApplication.shared.sendAction(undoItem.action!, to: undoItem.target, from: undoItem)
        XCTAssertTrue(app.listUndo.isUndoing)

        // When the focused text view has an undoable edit, Undo targets the text view instead of ListUndo.
        let (desk2, app2, _) = try makeDesk()
        let editor = UndoableTextView()
        editor.isEditable = true
        editor.allowsUndo = true
        var textUndid = false
        editor.customUndo.registerUndo(withTarget: editor) { _ in textUndid = true }
        app2.applyDeleteResponse(
            DeleteSessionResponse(deleted: true, kept: nil, note: nil, undoUntil: future),
            for: "s2",
            snapshot: session("s2", title: "Deleted")
        )
        let menu2 = MainMenu(desk: desk2, firstResponder: { editor })
        let undoItem2 = try XCTUnwrap(menu2.buildMenu().bar.item(withTitle: "Edit")?.submenu?.item(withTitle: "Undo"))
        XCTAssertTrue(menu2.validateMenuItem(undoItem2))
        _ = NSApplication.shared.sendAction(undoItem2.action!, to: undoItem2.target, from: undoItem2)
        XCTAssertTrue(textUndid)
        XCTAssertFalse(app2.listUndo.isUndoing)
    }

    func testMainMenuUndoWalksPastTextViewToAncestorAndKeepsValidatorPrecedence() throws {
        final class UndoableTextView: NSTextView {
            let customUndo: UndoManager
            var vetoUndo = false
            init(undoManager: UndoManager = UndoManager()) {
                customUndo = undoManager
                super.init(frame: .zero, textContainer: nil)
            }
            @available(*, unavailable) required init?(coder: NSCoder) { fatalError("not used") }
            override var undoManager: UndoManager? { customUndo }
            override func validateUserInterfaceItem(_ item: NSValidatedUserInterfaceItem) -> Bool {
                if vetoUndo, item.action == MainMenu.undoSelector { return false }
                return super.validateUserInterfaceItem(item)
            }
        }

        final class AncestorUndoResponder: NSResponder {
            let customUndo: UndoManager
            var undoActionCalls = 0
            init(undoManager: UndoManager = UndoManager()) {
                customUndo = undoManager
                super.init()
            }
            @available(*, unavailable) required init?(coder: NSCoder) { fatalError("not used") }
            override var undoManager: UndoManager? { customUndo }
            @objc func undo(_ sender: Any?) {
                undoActionCalls += 1
                customUndo.undo()
            }
        }

        final class MenuVetoResponder: NSResponder, NSMenuItemValidation, NSUserInterfaceValidations {
            let customUndo = UndoManager()
            override var undoManager: UndoManager? { customUndo }
            @objc func undo(_ sender: Any?) {}
            func validateMenuItem(_ menuItem: NSMenuItem) -> Bool { false }
            func validateUserInterfaceItem(_ item: NSValidatedUserInterfaceItem) -> Bool { true }
        }

        final class EmptyAlwaysValidResponder: NSResponder, NSUserInterfaceValidations {
            let customUndo = UndoManager()
            override var undoManager: UndoManager? { customUndo }
            @objc func undo(_ sender: Any?) {}
            func validateUserInterfaceItem(_ item: NSValidatedUserInterfaceItem) -> Bool { true }
        }

        // Empty, non-editable, or no-undo text views do not cut off an ancestor with its own UndoManager.
        for (editable, allowsUndo) in [(true, true), (false, true), (true, false)] {
            let (desk, app, _) = try makeDesk()
            let child = UndoableTextView()
            child.isEditable = editable
            child.allowsUndo = allowsUndo
            let ancestor = AncestorUndoResponder()
            var ancestorUndid = false
            ancestor.customUndo.registerUndo(withTarget: ancestor) { _ in ancestorUndid = true }
            child.nextResponder = ancestor

            let menu = MainMenu(desk: desk, firstResponder: { child })
            let undoItem = try XCTUnwrap(menu.buildMenu().bar.item(withTitle: "Edit")?.submenu?.item(withTitle: "Undo"))
            XCTAssertTrue(menu.validateMenuItem(undoItem))
            _ = NSApplication.shared.sendAction(undoItem.action!, to: undoItem.target, from: undoItem)
            XCTAssertEqual(ancestor.undoActionCalls, 1)
            XCTAssertTrue(ancestorUndid)
            XCTAssertFalse(app.listUndo.isUndoing)
        }

        // A non-editable text view sharing the ancestor's UndoManager keeps that manager locked out.
        let (lockedDesk, lockedApp, _) = try makeDesk()
        let shared = UndoManager()
        let lockedChild = UndoableTextView(undoManager: shared)
        lockedChild.isEditable = false
        lockedChild.allowsUndo = true
        let lockedAncestor = AncestorUndoResponder(undoManager: shared)
        var lockedUndid = false
        shared.registerUndo(withTarget: lockedAncestor) { _ in lockedUndid = true }
        lockedChild.nextResponder = lockedAncestor
        let future = TimestampFormatter.iso(Date().addingTimeInterval(10))
        lockedApp.applyDeleteResponse(
            DeleteSessionResponse(deleted: true, kept: nil, note: nil, undoUntil: future),
            for: "s-locked",
            snapshot: session("s-locked", title: "Deleted")
        )
        let lockedMenu = MainMenu(desk: lockedDesk, firstResponder: { lockedChild })
        let lockedUndoItem = try XCTUnwrap(lockedMenu.buildMenu().bar.item(withTitle: "Edit")?.submenu?.item(withTitle: "Undo"))
        XCTAssertTrue(lockedMenu.validateMenuItem(lockedUndoItem))
        _ = NSApplication.shared.sendAction(lockedUndoItem.action!, to: lockedUndoItem.target, from: lockedUndoItem)
        XCTAssertEqual(lockedAncestor.undoActionCalls, 0)
        XCTAssertFalse(lockedUndid)
        XCTAssertTrue(lockedApp.listUndo.isUndoing)

        // An editable text view routes through an ancestor `undo:` handler for the shared UndoManager.
        let (routedDesk, routedApp, _) = try makeDesk()
        let routedManager = UndoManager()
        let routedChild = UndoableTextView(undoManager: routedManager)
        routedChild.isEditable = true
        routedChild.allowsUndo = true
        let routedAncestor = AncestorUndoResponder(undoManager: routedManager)
        var routedUndid = false
        routedManager.registerUndo(withTarget: routedAncestor) { _ in routedUndid = true }
        routedChild.nextResponder = routedAncestor
        let routedMenu = MainMenu(desk: routedDesk, firstResponder: { routedChild })
        let routedUndoItem = try XCTUnwrap(routedMenu.buildMenu().bar.item(withTitle: "Edit")?.submenu?.item(withTitle: "Undo"))
        XCTAssertTrue(routedMenu.validateMenuItem(routedUndoItem))
        _ = NSApplication.shared.sendAction(routedUndoItem.action!, to: routedUndoItem.target, from: routedUndoItem)
        XCTAssertEqual(routedAncestor.undoActionCalls, 1)
        XCTAssertTrue(routedUndid)
        XCTAssertFalse(routedApp.listUndo.isUndoing)

        // A text view returning false from validateUserInterfaceItem cannot bypass validation via manager.undo().
        let (vetoDesk, vetoApp, _) = try makeDesk()
        let vetoedChild = UndoableTextView()
        vetoedChild.isEditable = true
        vetoedChild.allowsUndo = true
        vetoedChild.vetoUndo = true
        var vetoedUndid = false
        vetoedChild.customUndo.registerUndo(withTarget: vetoedChild) { _ in vetoedUndid = true }
        let vetoMenu = MainMenu(desk: vetoDesk, firstResponder: { vetoedChild })
        let vetoUndoItem = try XCTUnwrap(vetoMenu.buildMenu().bar.item(withTitle: "Edit")?.submenu?.item(withTitle: "Undo"))
        XCTAssertFalse(vetoMenu.validateMenuItem(vetoUndoItem))
        _ = NSApplication.shared.sendAction(vetoUndoItem.action!, to: vetoUndoItem.target, from: vetoUndoItem)
        XCTAssertFalse(vetoedUndid)
        XCTAssertFalse(vetoApp.listUndo.isUndoing)

        // NSMenuItemValidation wins over NSUserInterfaceValidations, and empty UndoManager still blocks undo.
        let menuVeto = MenuVetoResponder()
        menuVeto.customUndo.registerUndo(withTarget: menuVeto) { _ in }
        XCTAssertFalse(MainMenu.responderCanUndo(menuVeto))

        let emptyValid = EmptyAlwaysValidResponder()
        XCTAssertFalse(MainMenu.responderCanUndo(emptyValid))
    }

    func testBatchApprovalShownWorkAndRemoveResolvedApproval() throws {
        let (_, app, _) = try makeDesk()
        app.setClientForTesting(APIClient(config: ConnectionConfig(
            macName: "Test",
            lanURL: "http://127.0.0.1:8765",
            token: "test-token"
        )))

        // Stale or missing Work still sends asks == approval.id and why == "approval".
        let builtFromNil = AppModel.batchApprovalShownWork(current: nil, approvalID: "a1")
        XCTAssertEqual(builtFromNil.why, Work.Reason.approval.rawValue)
        XCTAssertEqual(builtFromNil.asks?.id, "a1")

        let staleWork = try JSONDecoder().decode(
            Work.self,
            from: Data(#"{"state":"working","why":"writing","line":"Editing"}"#.utf8)
        )
        let overridden = AppModel.batchApprovalShownWork(current: staleWork, approvalID: "a1")
        XCTAssertEqual(overridden.why, Work.Reason.approval.rawValue)
        XCTAssertEqual(overridden.asks?.id, "a1")

        let s1 = session("s1", title: "Rate limits", workState: "needs_you", why: "approval")
        let s2 = session("s2", title: "Auth fix", workState: "needs_you", why: "approval")
        let a1 = approval("a1", session: "s1")
        let a2 = approval("a2", session: "s2")
        app.take(
            [s1, s2],
            PendingWork(
                approvals: [a1, a2],
                questions: [],
                sameInProject: ["a1": [PendingWork.SameCommand(id: "a2", sessionID: "s2", title: "Auth fix")]]
            ),
            archivedCount: 0
        )

        let conversation = try XCTUnwrap(app.conversation("s1"))
        conversation.socket.pendingApprovals = [a1]
        conversation.socket.messages = [
            ChatMessage(
                id: "m1",
                sessionID: "s1",
                role: .assistant,
                content: "",
                toolCalls: [ToolCallItem(id: "call-a1", name: "run_command", argumentsJSON: "{}", status: .pendingApproval, approvalID: "a1")]
            ),
        ]

        app.removeResolvedApproval("a1", in: "s1", decision: .approve)
        XCTAssertTrue(app.approvals.isEmpty == false)
        XCTAssertEqual(app.approvals.map(\.id), ["a2"])
        XCTAssertTrue(app.sameInProject.isEmpty)
        XCTAssertTrue(conversation.socket.pendingApprovals.isEmpty)
        XCTAssertEqual(conversation.socket.messages.first?.toolCalls.first?.status, .running)
    }

    func testArchivedCacheTracksLocalAndRemoteArchivesAndPrunesStaleEntries() throws {
        let (_, app, _) = try makeDesk()

        // Local archive race: poll drops s1 before PATCH reply returns.
        let s1 = session("s1", title: "Open work", workState: "ready")
        app.take([s1], PendingWork(), archivedCount: 0)
        app.setArchived("s1", true)
        app.take([], PendingWork(), archivedCount: 1)
        XCTAssertEqual(app.session("s1")?.id, "s1")
        XCTAssertTrue(app.openableSessionIDs.contains("s1"))
        XCTAssertTrue(app.session("s1")?.isArchived == true)

        // Remote archive on a held session keeps it visible until verification resolves.
        let s2 = session("s2", title: "Remote archived", workState: "ready")
        app.take([s2], PendingWork(), archivedCount: 1)
        app.setHolderForTesting("s2", count: 1)
        let archGen = app.archivedGenerationForTesting()
        let delGen = app.deleteGenerationForTesting("s2")
        app.take([], PendingWork(), archivedCount: 2)
        XCTAssertTrue(app.openableSessionIDs.contains("s2"))
        let archivedS2 = session("s2", title: "Remote archived", archivedAt: "2026-12-25T13:00:00Z", workState: "done")
        app.applyVerifiedSession(.loaded(archivedS2), for: "s2", deleteGeneration: delGen, archivedGeneration: archGen)
        XCTAssertTrue(app.session("s2")?.isArchived == true)
        XCTAssertTrue(app.openableSessionIDs.contains("s2"))

        // If verification returns 404, the session is evicted.
        app.applyVerifiedSession(.notFound, for: "s2", deleteGeneration: delGen, archivedGeneration: archGen)
        XCTAssertNil(app.session("s2"))

        // Full archived page with hasMore == false prunes stale cached entries without pending changes.
        let keepArch = session("arch-keep", title: "Still archived", archivedAt: "2026-12-25T12:00:00Z", workState: "done")
        let staleArch = session("arch-stale", title: "Deleted elsewhere", archivedAt: "2026-12-24T12:00:00Z", workState: "done")
        app.cacheSession(staleArch)
        app.applyArchivedPage(SessionsResponse(sessions: [keepArch], archivedCount: 1, hasMore: false), reset: true)
        XCTAssertEqual(app.session("arch-keep")?.id, "arch-keep")
        XCTAssertNil(app.session("arch-stale"))

        // Terminal 404 from SessionSocket evicts cached archived sessions; non-404 leaves them open.
        app.handleSocketError(APIError.networkError("offline"), for: "arch-keep")
        XCTAssertEqual(app.session("arch-keep")?.id, "arch-keep")
        app.handleSocketError(APIError.serverError(statusCode: 404, message: "Session not found"), for: "arch-keep")
        XCTAssertNil(app.session("arch-keep"))

        // archivedCount == 0 clears cached entries without pending local changes; nil clears all.
        let extra = session("arch-zero", title: "Gone", archivedAt: "2026-12-23T12:00:00Z", workState: "done")
        app.cacheSession(extra)
        app.take([], PendingWork(), archivedCount: 0)
        XCTAssertNil(app.session("arch-zero"))

        app.cacheSession(extra)
        app.take([], PendingWork(), archivedCount: nil)
        XCTAssertNil(app.session("arch-zero"))
    }

    func testStaleSaveReplyAfterDeleteDoesNotResurrectSession() throws {
        let (_, app, _) = try makeDesk()

        let s1 = session("s1", title: "Race", workState: "ready")
        app.take([s1], PendingWork(), archivedCount: 0)
        let genBeforeDelete = app.deleteGenerationForTesting("s1")

        app.applyDeleteResponse(DeleteSessionResponse(deleted: true), for: "s1", snapshot: s1)
        XCTAssertNil(app.session("s1"))

        let staleArchived = session("s1", title: "Race", archivedAt: "2026-12-25T13:00:00Z", workState: "done")
        let applied = app.applySessionSaveReply(staleArchived, without: nil, deleteGeneration: genBeforeDelete)
        XCTAssertFalse(applied)
        XCTAssertNil(app.session("s1"))
        XCTAssertFalse(app.openableSessionIDs.contains("s1"))
        XCTAssertEqual(app.archivedCount, 0)
    }

    // MARK: - List Order and Later Presets

    func testListOrderPersistsAndRegroups() throws {
        let (desk, app, defaults) = try makeDesk()

        let s1 = session("s1", title: "One", workState: "done")
        let s2 = session("s2", title: "Two", workState: "ready")
        app.take([s1, s2], PendingWork(), archivedCount: 0)

        XCTAssertEqual(app.preferences.listOrder, .state)
        XCTAssertEqual(app.groups.order, .state)
        XCTAssertEqual(desk.title(.listOrder), Copy.List.byProject)

        desk.perform(.listOrder)
        XCTAssertEqual(app.preferences.listOrder, .project)
        XCTAssertEqual(app.groups.order, .project)
        XCTAssertEqual(desk.title(.listOrder), Copy.List.byState)

        let reloaded = Preferences(defaults: defaults)
        XCTAssertEqual(reloaded.listOrder, .project)
    }

    func testLaterPresetsAndUpdateSessionRequestForwarding() throws {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(secondsFromGMT: 0)!
        let morning = calendar.date(from: DateComponents(year: 2026, month: 12, day: 28, hour: 10))! // Monday
        let evening = calendar.date(from: DateComponents(year: 2026, month: 12, day: 28, hour: 18))! // Monday

        XCTAssertEqual(LaterPreset.options(for: morning, calendar: calendar), [.oneHour, .today, .nextMonday, .untilNeedsYou])
        XCTAssertEqual(LaterPreset.options(for: evening, calendar: calendar), [.oneHour, .tomorrow, .nextMonday, .untilNeedsYou])
        XCTAssertEqual(LaterPreset.untilNeedsYou.value(from: morning, calendar: calendar), "needs_you")

        let mondayTarget = try XCTUnwrap(TimestampFormatter.parse(LaterPreset.nextMonday.value(from: morning, calendar: calendar)))
        XCTAssertEqual(calendar.component(.day, from: mondayTarget), 4)
        XCTAssertEqual(calendar.component(.month, from: mondayTarget), 1)
        XCTAssertEqual(calendar.component(.hour, from: mondayTarget), 9)

        let request = UpdateSessionRequest(SessionChanges(pinned: true, later: "off", archived: false))
        let encoded = try JSONSerialization.jsonObject(with: JSONEncoder().encode(request)) as? [String: Any]
        XCTAssertEqual(encoded?["pinned"] as? Bool, true)
        XCTAssertEqual(encoded?["later"] as? String, "off")
        XCTAssertEqual(encoded?["archived"] as? Bool, false)
    }
}

extension ListModelTests {
    func testStopHasItsOwnSpaceEvenWhenThePanelCoversTheConversation() throws {
        let (_, app, _) = try makeDesk()
        app.setClientForTesting(APIClient(config: ConnectionConfig(macName: "Test", lanURL: "http://127.0.0.1:1", token: "test")))
        app.take([session("a", isActive: true), session("b")], PendingWork(), archivedCount: 0)
        let activity = ComputerActivity(session: "a", name: "Hands Test", now: "Press Send in Hands Test?")
        app.activeApps = [activity]
        XCTAssertEqual(app.appName(for: "a", beside: "Waiting"), "Hands Test")
        XCTAssertNil(app.appName(for: "a", beside: activity.now))
        XCTAssertNil(app.appName(for: "b", beside: "Waiting"))
        let working = session("a", workState: "working", isActive: true)
        let socket = try XCTUnwrap(app.conversation("a")?.socket)
        let open = WindowModel(session: working.id)
        XCTAssertFalse(Standing(working, socket, open, app).row?.actions.contains(.stop) == true)

        func size(_ content: some View, width: CGFloat) -> CGSize {
            NSHostingView(rootView: ComputerWindow(content: content).frame(width: width).environment(app)).fittingSize
        }
        let settings = size(SettingsView(), width: 780)
        XCTAssertGreaterThan(settings.height, 580)
        let bar = settings.height - 560
        for (id, width, panel) in [("a", 480.0, false), ("a", 480, true), ("a", 980, true), ("b", 480, false)] {
            let window = WindowModel(session: id)
            if panel { window.open(.workList) }
            let layout = WindowSpace(width: width, showsSidebar: false, hasSide: window.hasSide, wanted: 440)
            XCTAssertEqual(layout.sideCovers, panel && width == 480)
            let measured = size(MainWindow(window: window).frame(height: 480 - bar), width: width)
            XCTAssertEqual(measured.height, 480, accuracy: 1)
            XCTAssertEqual(measured.width, width)
        }
        app.activeApps = []
        XCTAssertTrue(Standing(working, socket, open, app).row?.actions.contains(.stop) == true)
        XCTAssertEqual(size(SettingsView(), width: 780).height, 560)
    }
}

extension ListModelTests {
    func testComputerSheet() throws {
        let data = try Driver.computerSheet()
        let image = try XCTUnwrap(NSBitmapImageRep(data: data))
        XCTAssertGreaterThan(image.pixelsWide, 1800)
        XCTAssertGreaterThan(image.pixelsHigh, 1400)
        if let path = ProcessInfo.processInfo.environment["HG_COMPUTER_SHEET"] {
            try data.write(to: URL(fileURLWithPath: path))
        }
    }

    func testInterruptedFileRead() throws {
        let error = try XCTUnwrap(APIError.from(MacChannelError.closed(code: 4503, reason: "Drive missing.")) as? APIError)
        XCTAssertEqual(error.statusCode, 503)
        XCTAssertEqual(error.errorDescription, "Drive missing.")
    }

    func testSlingshotReview() throws {
        let question = try XCTUnwrap(ComputerQuestion(json: #"""
        {"kind":"step","title":"Send?","choices":[{"decision":"reject","words":"No"},{"decision":"approve","words":"Yes"}],
         "fields":[{"name":"Other","value":"1"},{"name":"Subject","value":"2"},{"name":"To:","value":"3"},
                   {"name":"Total","value":"4"},{"name":"To:","value":"5"},{"name":"Other","value":"6","length":3000}]}
        """#))
        XCTAssertEqual(question.reviewLines.map(\.value), ["3", "5", "4", "2", "1", "6\n" + Copy.Computer.goesOn(3000)])
    }

    func testSlingshotSheet() throws {
        let data = try Driver.slingshotSheet()
        XCTAssertGreaterThan(try XCTUnwrap(NSBitmapImageRep(data: data)).pixelsWide, 1000)
        if let path = ProcessInfo.processInfo.environment["HG_SLINGSHOT_SHEET"] { try data.write(to: URL(fileURLWithPath: path)) }
    }
}
