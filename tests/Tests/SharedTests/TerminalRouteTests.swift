import Foundation
import Testing
@testable import Shared

struct TerminalRouteTests {
    // MARK: - Route availability and 403/404 classification

    @Test func terminalRouteSupportDistinguishesMissingRouteFromPermissionAndNetworkErrors() {
        #expect(!TerminalRouteSupport.unknown.showsEntry)
        #expect(!TerminalRouteSupport.unsupported.showsEntry)
        #expect(!TerminalRouteSupport.unavailable.showsEntry)
        #expect(TerminalRouteSupport.supported.showsEntry)
        #expect(TerminalRouteSupport.phoneNotAllowed("Off").showsEntry)

        #expect(TerminalRouteSupport.classify(APIError.serverError(statusCode: 404, message: "")) == .unsupported)
        #expect(TerminalRouteSupport.classify(APIError.serverError(statusCode: 404, message: "Not Found")) == .unsupported)
        #expect(TerminalRouteSupport.classify(APIError.serverError(statusCode: 404, message: "Terminal not found")) == .unavailable)
        #expect(TerminalRouteSupport.classify(APIError.forbidden("")) == .phoneNotAllowed(Copy.Terminal.phoneOff))
        #expect(TerminalRouteSupport.classify(APIError.forbidden("Turn on terminal access.")) == .phoneNotAllowed("Turn on terminal access."))
        #expect(TerminalRouteSupport.classify(APIError.networkError("Offline")) == .unavailable)

        #expect(TerminalRouteSupport.supported.slashTermOutcome == .open)
        #expect(TerminalRouteSupport.phoneNotAllowed(Copy.Terminal.phoneOff).slashTermOutcome == .open)
        #expect(TerminalRouteSupport.unsupported.slashTermOutcome == .showUpdateMac)
        #expect(TerminalRouteSupport.unknown.slashTermOutcome == .probeFirst)
        #expect(TerminalRouteSupport.unavailable.slashTermOutcome == .probeFirst)
    }

    // MARK: - Terminal screen state machine and reconnect behavior

    @Test func terminalScreenStateGuardsModesShowsDisconnectReasonAndReconnects() {
        var state = TerminalScreenState()
        #expect(state.phase == .loading)
        #expect(!state.showsKeyBar)
        #expect(!state.isInputEnabled)
        #expect(!state.canAskAbout)
        #expect(!state.canCreateTab)

        state.applyDisconnected(message: "Offline")
        #expect(state.phase == .offlineUncached)
        #expect(!state.showsKeyBar)
        #expect(!state.canCreateTab)

        let ended = TerminalTab(id: "hist-1", title: "zsh", status: .history, isHistory: true)
        let live = TerminalTab(id: "live-1", title: "dev", status: .running, port: 5173)
        state.applyList([ended, live], preferredTabID: "hist-1")
        #expect(state.phase == .ready)
        #expect(state.selectedTab?.id == "hist-1")
        #expect(state.showsKeyBar)
        #expect(!state.isInputEnabled)
        #expect(state.showsEndedBanner)
        #expect(state.canAskAbout)
        #expect(state.canCreateTab)
        #expect(!state.needsCloseConfirmation(tabID: "hist-1"))
        #expect(state.needsCloseConfirmation(tabID: "live-1"))

        state.tabs.select(id: "live-1")
        #expect(state.isInputEnabled)
        #expect(!state.showsEndedBanner)
        #expect(state.shouldKeepLiveConnection(for: "live-1", connectedTabID: "live-1", hasActiveSocket: true))
        #expect(!state.shouldKeepLiveConnection(for: "live-1", connectedTabID: "live-1", hasActiveSocket: false))

        // Cached output stays visible read-only with the failure reason when disconnected.
        state.applyDisconnected(message: "Lost touch")
        #expect(state.phase == .ready)
        #expect(state.showsDisconnectedBanner)
        #expect(!state.showsProblemBanner)
        #expect(state.disconnectedBannerMessage == "Lost touch")
        #expect(!state.isInputEnabled)
        #expect(!state.canAskAbout)
        #expect(!state.canCreateTab)
        #expect(!state.needsCloseConfirmation(tabID: "live-1"))
        #expect(!state.shouldKeepLiveConnection(for: "live-1", connectedTabID: "live-1", hasActiveSocket: true))

        // Terminal socket end states require disconnecting so retry opens a new socket.
        #expect(TerminalScreenState.disconnectsOnSocketState(.disconnected))
        #expect(TerminalScreenState.disconnectsOnSocketState(.failed("Terminal not found")))
        #expect(TerminalScreenState.disconnectsOnSocketState(.exited(code: 0)))
        #expect(TerminalScreenState.disconnectsOnSocketState(.phoneNotAllowed("Off")))
        #expect(TerminalScreenState.disconnectsOnSocketState(.unavailable))
        #expect(!TerminalScreenState.disconnectsOnSocketState(.connecting))
        #expect(!TerminalScreenState.disconnectsOnSocketState(.connected(isHistory: false)))

        // Empty list clears stale problem; disconnect without a message falls back to copy.
        state.applyList([])
        #expect(state.phase == .empty)
        #expect(!state.showsKeyBar)
        #expect(state.canCreateTab)

        state.applyList([live])
        state.applyDisconnected(message: nil)
        #expect(state.disconnectedBannerMessage == Copy.Terminal.disconnected)

        // Permission off clears canvas and blocks input or tab creation.
        state.applyPhoneNotAllowed("")
        #expect(state.phase == .phoneNotAllowed(Copy.Terminal.phoneOff))
        #expect(!state.showsKeyBar)
        #expect(!state.isInputEnabled)
        #expect(!state.canAskAbout)
        #expect(!state.canCreateTab)

        // Missing route (404) hides terminal UI and shows update copy.
        state.applyUnsupported()
        #expect(state.phase == .unsupported)
        #expect(!state.showsKeyBar)
        #expect(!state.canCreateTab)
    }

    // MARK: - Output buffer and sticky modifier bridge

    @Test func outputBufferTrimsOnUTF8BoundaryAndIsolatesTabs() {
        var buffer = TerminalOutputBuffer(maxBytes: 4)
        buffer.append(Data("héllo".utf8), for: "t1") // h(1) é(2) l(1) l(1) o(1)
        #expect(String(decoding: buffer.data(for: "t1"), as: UTF8.self) == "llo")
        #expect(buffer.offsets["t1"] == 3)
        #expect(buffer.data(for: "t2").isEmpty)

        buffer.set(Data("ok".utf8), for: "t2")
        #expect(String(decoding: buffer.data(for: "t2"), as: UTF8.self) == "ok")
        buffer.remove(id: "t1")
        #expect(buffer.offsets["t1"] == nil)
        #expect(buffer.data(for: "t1").isEmpty)
        buffer.clear()
        #expect(buffer.data(for: "t2").isEmpty)
    }

    @Test func inputBridgeAppliesStickyModifiersOnceAndPassesRawBytesOtherwise() {
        var bar = TerminalKeyBarModel()
        let plain = TerminalInputBridge.encode(Data("ls".utf8), keyBar: &bar)
        #expect(plain == Data("ls".utf8))

        _ = bar.press(.ctrl)
        #expect(bar.ctrlArmed)
        let ctrlC = TerminalInputBridge.encode(Data("c".utf8), keyBar: &bar)
        #expect(ctrlC == Data([0x03]))
        #expect(!bar.ctrlArmed)
        let afterCtrlC = TerminalInputBridge.encode(Data("c".utf8), keyBar: &bar)
        #expect(afterCtrlC == Data("c".utf8))

        _ = bar.press(.alt)
        let altB = TerminalInputBridge.encode(Data("b".utf8), keyBar: &bar)
        #expect(altB == Data([0x1b, UInt8(ascii: "b")]))
        #expect(!bar.altArmed)

        // Non-UTF-8 bytes clear armed modifiers without failing.
        _ = bar.press(.ctrl)
        let raw = Data([0xff, 0xfe])
        let passedThrough = TerminalInputBridge.encode(raw, keyBar: &bar)
        #expect(passedThrough == raw)
        #expect(!bar.ctrlArmed)
    }

    // MARK: - Composer slash actions, skills, and /term gating

    @Test func composerSlashMatchingGatesTermShowsActionsAndAvoidsCommandAndSkillCollisions() {
        let baseCommands = [
            ComposerSlashModel.CommandEntry(word: "/model", note: "Switch agent or model"),
            ComposerSlashModel.CommandEntry(word: "/diff", note: "Show changes"),
            ComposerSlashModel.CommandEntry(word: "/mode", note: "Change mode and access"),
            ComposerSlashModel.CommandEntry(word: "/stop", note: "Stop run"),
        ]
        let withTerm = baseCommands + [
            ComposerSlashModel.CommandEntry(word: "/term", note: Copy.Terminal.openTermNote),
        ]
        let reserved: Set<String> = ["/model", "/diff", "/mode", "/stop", "/term"]

        let dev = ProjectAction(
            id: "dev",
            name: "Dev",
            command: "pnpm dev",
            source: .t3JSON,
            trusted: true,
            trustHash: "h1",
            previewURL: "http://localhost:5173"
        )
        let untrusted = ProjectAction(
            id: "test",
            name: "Test",
            command: "pytest",
            source: .t3JSON,
            trusted: false,
            trustHash: "h2"
        )
        let colliding = ProjectAction(
            id: "stop-dev",
            name: "Stop",
            command: "pkill vite",
            source: .t3JSON,
            trusted: true,
            trustHash: "h3"
        )
        let duplicate = ProjectAction(
            id: "dev-2",
            name: "Dev!",
            command: "npm run dev",
            source: .t3JSON,
            trusted: true,
            trustHash: "h4"
        )
        let deployAction = ProjectAction(
            id: "deploy-act",
            name: "Deploy",
            command: "fly deploy",
            source: .t3JSON,
            trusted: true,
            trustHash: "h5"
        )
        let activeSkill = ToolSkill(
            id: "sk1",
            name: "deploy",
            description: "Check deploy config",
            source: .project,
            path: "/repo/.claude/skills/deploy",
            enabled: true,
            isHidden: false
        )
        let inactiveSkill = ToolSkill(
            id: "sk2",
            name: "dev",
            description: "Disabled skill",
            source: .project,
            path: "/repo/.claude/skills/dev",
            enabled: false,
            isHidden: false
        )

        // When /api/terminals is unsupported or unknown, /term is omitted and action slugs avoid active skills.
        let hiddenTerm = ComposerSlashModel.matching(
            "/",
            commands: baseCommands,
            reservedCommandWords: reserved,
            actions: [dev, untrusted, colliding, duplicate, deployAction],
            skills: [activeSkill, inactiveSkill]
        )
        #expect(!hiddenTerm.contains(where: { $0.word == "/term" }))
        #expect(hiddenTerm.first(where: { $0.word == "/dev" })?.note == "Dev, http://localhost:5173")
        #expect(hiddenTerm.first(where: { $0.word == "/test" })?.note == "Test, Needs approval")
        #expect(hiddenTerm.first(where: { $0.word == "/stop-2" })?.note == "Stop, pkill vite")
        #expect(hiddenTerm.first(where: { $0.word == "/dev-2" })?.note == "Dev!, npm run dev")
        #expect(hiddenTerm.first(where: { $0.word == "/deploy-2" })?.note == "Deploy, fly deploy")
        #expect(hiddenTerm.filter { $0.word == "/deploy" }.count == 1)

        // When supported, /term appears and prefix filtering works across commands, actions, and skills.
        let filtered = ComposerSlashModel.matching(
            "/te",
            commands: withTerm,
            reservedCommandWords: reserved,
            actions: [dev, untrusted],
            skills: [activeSkill]
        )
        #expect(filtered.map(\.word) == ["/term", "/test"])

        // Trailing space closes the picker.
        let closed = ComposerSlashModel.matching(
            "/dev ",
            commands: withTerm,
            reservedCommandWords: reserved,
            actions: [dev],
            skills: [activeSkill]
        )
        #expect(closed.isEmpty)

        // Submitting commands, active skills, or multi-word messages never triggers a project action.
        #expect(ComposerSlashModel.submittedAction(for: "/stop", actions: [colliding], reservedCommandWords: reserved) == nil)
        #expect(ComposerSlashModel.submittedAction(for: "/stop-2", actions: [colliding], reservedCommandWords: reserved)?.id == "stop-dev")
        #expect(ComposerSlashModel.submittedAction(for: "/DEV", actions: [dev, untrusted], reservedCommandWords: reserved, skills: [inactiveSkill])?.id == "dev")
        #expect(ComposerSlashModel.submittedAction(for: "/deploy", actions: [deployAction], reservedCommandWords: reserved, skills: [activeSkill]) == nil)
        #expect(ComposerSlashModel.submittedAction(for: "/deploy to staging", actions: [deployAction], reservedCommandWords: reserved, skills: [activeSkill]) == nil)
        #expect(ComposerSlashModel.submittedAction(for: "/deploy-2", actions: [deployAction], reservedCommandWords: reserved, skills: [activeSkill])?.id == "deploy-act")
        #expect(ComposerSlashModel.submittedAction(for: "/test why did auth fail", actions: [untrusted], reservedCommandWords: reserved) == nil)
    }

    // MARK: - Trust gating, action outcomes, project tabs, reconnect retention, and errors

    @Test func actionRunDecisionAndOutcomeFailClosedAndSurfaceMessages() {
        let trusted = ProjectAction(id: "dev", name: "Dev", command: "pnpm dev", trusted: true, trustHash: "h1")
        let untrusted = ProjectAction(id: "setup", name: "Setup", command: "pnpm install", trusted: false, trustHash: "h2")
        let missingHash = ProjectAction(id: "bad", name: "Bad", command: "echo hi", trusted: true, trustHash: "")

        #expect(ActionRunDecision.evaluate(trusted) == .runDirectly)
        #expect(ActionRunDecision.evaluate(untrusted) == .confirm(trustHash: "h2"))
        #expect(ActionRunDecision.evaluate(untrusted, approvedHash: "h2") == .runDirectly)
        #expect(ActionRunDecision.evaluate(untrusted, approvedHash: "stale") == .confirm(trustHash: "h2"))
        #expect(ActionRunDecision.evaluate(missingHash) == .blockedMissingHash)

        #expect(ActionRunOutcome.evaluate(ProjectActionRunResponse(exitCode: 1, line: "pytest failed (exit 1)")) == .failed(message: "pytest failed (exit 1)"))
        #expect(ActionRunOutcome.evaluate(ProjectActionRunResponse(exitCode: 2, line: "")) == .failed(message: Copy.Actions.exited(code: 2)))
        #expect(ActionRunOutcome.evaluate(ProjectActionRunResponse(exitCode: 0, line: "All tests passed")) == .succeeded(notice: "All tests passed"))
        #expect(ActionRunOutcome.evaluate(ProjectActionRunResponse(line: "Started on http://localhost:5173")) == .succeeded(notice: "Started on http://localhost:5173"))
        #expect(ActionRunOutcome.evaluate(ProjectActionRunResponse(line: "   ")) == .succeeded(notice: nil))
    }

    @Test func projectScreenTabsRetainAcrossReconnectAndKeepFirstLoadErrorsVisible() {
        var state = ProjectActionsSpaceState()
        #expect(state.availableTabs == [.overview])
        #expect(!state.showsTabBar)
        // Before initial checks complete, keep the model across reconnects.
        #expect(state.shouldKeepAcrossReconnect)

        // First-load non-404 errors keep tabs visible with retry instead of faking an older helper.
        state.applyActionsError(message: "Server error (500)")
        #expect(state.hasCheckedActions)
        #expect(state.showsActionsTab)
        #expect(state.availableTabs == [.overview, .actions])
        #expect(state.needsRetryOnRefresh)
        #expect(state.shouldKeepAcrossReconnect)

        state.applySpaceError(message: "Timed out")
        #expect(state.hasCheckedSpace)
        #expect(state.showsSpaceTab)
        #expect(state.availableTabs == [.overview, .actions, .space])

        // Confirmed 404 on both routes with no active work allows reconnect cleanup.
        state.applyActionsResult(ProjectActionsResult(response: nil, isSupported: false))
        state.applySpaceResult(ProjectSpaceResult(space: nil, isSupported: false))
        #expect(!state.actionsSupported)
        #expect(!state.spaceSupported)
        #expect(!state.showsTabBar)
        #expect(!state.needsRetryOnRefresh)
        #expect(!state.shouldKeepAcrossReconnect)
        #expect(ProjectScreenTab.resolved(current: .actions, actionsSupported: false, spaceSupported: false) == .overview)

        // Partial support (actions 200, space 404) stays retained across reconnect.
        let running = ProjectAction(
            id: "dev",
            name: "Dev",
            command: "pnpm dev",
            trusted: true,
            trustHash: "h1",
            running: ProjectAction.Running(pid: 100, startedAt: "2026-12-26T00:00:00Z", ports: [5173], seconds: 60)
        )
        state.applyActionsResult(ProjectActionsResult(
            response: ProjectActionsResponse(source: .t3JSON, actions: [running]),
            isSupported: true
        ))
        #expect(state.availableTabs == [.overview, .actions])
        #expect(state.showsTabBar)
        #expect(state.shouldKeepAcrossReconnect)
        #expect(ProjectScreenTab.resolved(current: .space, actionsSupported: true, spaceSupported: false) == .overview)

        // Cached actions survive a later non-404 refresh error.
        state.applyActionsError(message: "Temporary failure")
        #expect(state.actionsResponse?.actions.map(\.id) == ["dev"])
        #expect(state.actionsProblem == "Temporary failure")

        state.applyStopResult(actionID: "dev", stopped: StoppedProgram(hasEnded: false, line: "Still running"))
        #expect(state.forceStopIDs.contains("dev"))
        #expect(state.actionNotices["dev"] == "Still running")

        state.applyStopResult(actionID: "dev", stopped: StoppedProgram(hasEnded: true, line: "Stopped"))
        #expect(!state.forceStopIDs.contains("dev"))

        let space = ProjectSpace(
            copyCount: 2,
            totalBytes: 4_000_000_000,
            clearableBytes: 2_000_000_000,
            folders: [ProjectSpaceFolder(copy: "copy-1", path: "node_modules", bytes: 2_000_000_000, safe: true)]
        )
        state.applySpaceResult(ProjectSpaceResult(space: space, isSupported: true))
        #expect(state.availableTabs == [.overview, .actions, .space])
        #expect(space.clearRequest(path: "/repo", confirmed: false) == nil)
        #expect(space.clearRequest(path: "/repo", confirmed: true)?.folders == ["copy-1/node_modules"])
    }

    @Test func setupRetryNeverAutoApprovesTrustHashes() {
        #expect(SetupRetryDecision.requestBody().trustHashes == nil)
    }

    @Test func addedRouteCopyStringsMatchVoiceRules() {
        let texts = [
            Copy.Project.overviewTab,
            Copy.Terminal.askShort,
            Copy.Terminal.openTermNote,
            Copy.Terminal.sessionMenu,
            Copy.Actions.commandLabel,
            Copy.Actions.previewURLLabel,
            Copy.Actions.exited(code: 1),
        ]
        for text in texts {
            #expect(!text.isEmpty)
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("!"))
        }
    }
}
