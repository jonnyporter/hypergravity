import SwiftUI
import Testing
@testable import Shared

struct TerminalKeyBarTests {
    // MARK: - Renderer registry

    @MainActor
    @Test func rendererRegistryDefaultsToPlainAndSupportsReplacement() {
        let spy = RenderSpy()
        SpyTerminalRenderer.spy = spy
        defer {
            SpyTerminalRenderer.spy = nil
            TerminalRendererRegistry.reset()
        }

        let sample = TerminalRendererConfig(
            output: Data("\u{1b}[32mok\u{1b}[0m\r\n".utf8),
            sessionKey: "tab-1",
            isEditable: false,
            accessibilityLabel: "Build log"
        )

        _ = TerminalRendererRegistry.make(sample)
        #expect(spy.configs.isEmpty)

        TerminalRendererRegistry.register(SpyTerminalRenderer.self)
        _ = TerminalEmulatorView(config: sample).body
        #expect(spy.configs.count == 1)
        #expect(spy.configs[0].sessionKey == "tab-1")
        #expect(spy.configs[0].output == sample.output)
        #expect(!spy.configs[0].isEditable)
        #expect(spy.configs[0].accessibilityLabel == "Build log")

        TerminalRendererRegistry.reset()
        _ = TerminalRendererRegistry.make(sample)
        #expect(spy.configs.count == 1)

        // Direct closure assignment also matches how app startup installs SwiftTermView.
        var directCalls = 0
        TerminalRendererRegistry.make = { config in
            directCalls += 1
            return AnyView(PlainTerminalView(config: config))
        }
        _ = TerminalEmulatorView(output: Data("hi".utf8), sessionKey: "tab-2").body
        #expect(directCalls == 1)
    }

    // MARK: - ANSI stripping and buffer slicing

    @Test func ansiStripperRemovesSequencesAndHandlesLineRedraws() {
        #expect(TerminalANSI.strip("\u{1b}[31mFAIL\u{1b}[0m") == "FAIL")
        #expect(TerminalANSI.strip("\u{1b}[38;2;255;0;0mred\u{1b}[0m text") == "red text")
        #expect(TerminalANSI.strip("\u{1b}[2J\u{1b}[Hready") == "ready")
        #expect(TerminalANSI.strip("\u{1b}]0;harbor-api\u{07}prompt$ ") == "prompt$ ")
        #expect(TerminalANSI.strip("\u{1b}]0;harbor-api\u{1b}\\prompt$ ") == "prompt$ ")
        #expect(TerminalANSI.strip("\u{1b}(Babc\u{1b}=") == "abc")
        #expect(TerminalANSI.strip("hello\u{1b}[31") == "hello")
        #expect(TerminalANSI.strip("hello\u{1b}]0;unterminated") == "hello")

        #expect(TerminalANSI.strip("one\r\ntwo\r\n") == "one\ntwo\n")
        #expect(TerminalANSI.strip("10%\r50%\r100%") == "100%")
        #expect(TerminalANSI.strip("prompt$ \r") == "prompt$ ")
        #expect(TerminalANSI.strip("abc\r\u{1b}[Kdef") == "def")
        #expect(TerminalANSI.strip("one\n\u{08}two") == "one\ntwo")
        #expect(TerminalANSI.strip("abc\u{08}d") == "abd")
        #expect(TerminalANSI.strip("a\tb → ok ✓") == "a\tb → ok ✓")

        let utf8 = Data("héllo".utf8) // 6 bytes: h(1) é(2) l(1) l(1) o(1)
        let sliced = TerminalANSI.displayData(utf8, maxBytes: 4)
        #expect(String(decoding: sliced, as: UTF8.self) == "llo")
        #expect(TerminalANSI.displayData(utf8, maxBytes: 0).isEmpty)
    }

    // MARK: - Grid sizing and key encoding

    @Test func terminalGridAndKeyEncoderHandleSizingAndControlKeys() {
        #expect(TerminalGrid.measure(width: 820, height: 416, cellWidth: 10, lineHeight: 20) == TerminalGridSize(cols: 80, rows: 20))
        #expect(TerminalGrid.measure(width: 50, height: 30, cellWidth: 10, lineHeight: 20) == TerminalGridSize(cols: 20, rows: 4))
        #expect(TerminalGrid.measure(width: 0, height: 100, cellWidth: 0, lineHeight: 20) == TerminalGridSize(cols: 80, rows: 24))

        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 36, characters: "\r", charactersIgnoringModifiers: "\r", control: false, option: false, shift: false, command: false) == Data([0x0d]))
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 51, characters: nil, charactersIgnoringModifiers: nil, control: false, option: false, shift: false, command: false) == Data([0x7f]))
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 51, characters: nil, charactersIgnoringModifiers: nil, control: false, option: true, shift: false, command: false) == Data([0x1b, 0x7f]))
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 117, characters: nil, charactersIgnoringModifiers: nil, control: false, option: false, shift: false, command: false) == Data("\u{1b}[3~".utf8))
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 48, characters: "\t", charactersIgnoringModifiers: "\t", control: false, option: false, shift: false, command: false) == Data([0x09]))
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 48, characters: "\t", charactersIgnoringModifiers: "\t", control: false, option: false, shift: true, command: false) == Data("\u{1b}[Z".utf8))
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 53, characters: nil, charactersIgnoringModifiers: nil, control: false, option: false, shift: false, command: false) == Data([0x1b]))
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 126, characters: nil, charactersIgnoringModifiers: nil, control: false, option: false, shift: false, command: false) == Data("\u{1b}[A".utf8))
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 125, characters: nil, charactersIgnoringModifiers: nil, control: false, option: false, shift: false, command: false) == Data("\u{1b}[B".utf8))
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 124, characters: nil, charactersIgnoringModifiers: nil, control: false, option: false, shift: false, command: false) == Data("\u{1b}[C".utf8))
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 123, characters: nil, charactersIgnoringModifiers: nil, control: false, option: false, shift: false, command: false) == Data("\u{1b}[D".utf8))
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 115, characters: nil, charactersIgnoringModifiers: nil, control: false, option: false, shift: false, command: false) == Data("\u{1b}[H".utf8))
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 119, characters: nil, charactersIgnoringModifiers: nil, control: false, option: false, shift: false, command: false) == Data("\u{1b}[F".utf8))
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 116, characters: nil, charactersIgnoringModifiers: nil, control: false, option: false, shift: false, command: false) == Data("\u{1b}[5~".utf8))
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 121, characters: nil, charactersIgnoringModifiers: nil, control: false, option: false, shift: false, command: false) == Data("\u{1b}[6~".utf8))

        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 8, characters: "c", charactersIgnoringModifiers: "c", control: true, option: false, shift: false, command: false) == Data([0x03]))
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 2, characters: "d", charactersIgnoringModifiers: "d", control: true, option: false, shift: false, command: false) == Data([0x04]))
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 6, characters: "z", charactersIgnoringModifiers: "z", control: true, option: false, shift: false, command: false) == Data([0x1a]))
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 3, characters: "ƒ", charactersIgnoringModifiers: "f", control: false, option: true, shift: false, command: false) == Data([0x1b, UInt8(ascii: "f")]))

        // Command shortcuts, Control-backtick, and unmatched Control-digit pass through.
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 8, characters: "c", charactersIgnoringModifiers: "c", control: false, option: false, shift: false, command: true) == nil)
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 50, characters: "`", charactersIgnoringModifiers: "`", control: true, option: false, shift: false, command: false) == nil)
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 18, characters: "1", charactersIgnoringModifiers: "1", control: true, option: false, shift: false, command: false) == nil)
        #expect(TerminalKeyEncoder.encodeMacKey(keyCode: 0, characters: "ls", charactersIgnoringModifiers: "ls", control: false, option: false, shift: false, command: false) == Data("ls".utf8))

        #expect(TerminalKeyEncoder.encodeSoftwareInput("echo hi\n") == Data("echo hi\r".utf8))
        #expect(TerminalKeyEncoder.encodePaste("a\r\nb\nc") == Data("a\rb\rc".utf8))
    }

    // MARK: - Key bar layout and 44 pt accessibility targets

    @Test func terminalKeyBarLayoutKeeps44PtTargetsAndScrollsAtAccessibilitySize() {
        let rows = TerminalKeyBarLayout.rows
        #expect(rows.count == 2)
        #expect(rows[0] == TerminalKey.firstRow)
        #expect(rows[1] == TerminalKey.secondRow)
        #expect(rows[0].count == 8)
        #expect(rows[1].count == 8)
        #expect(Set(rows.flatMap { $0 }).count == 16)

        // All 8 keys at 44 pt minimum fit inside both 375 pt and 393 pt phones at default size.
        #expect(TerminalKeyBarLayout.minimumRowWidth(forCount: 8) <= 375)
        let phone = TerminalKeyBarLayout(isAccessibilitySize: false, availableWidth: 393)
        #expect(phone.keyMinWidth == 44)
        #expect(phone.keyMinHeight == 44)
        #expect(!phone.usesScrollableRows)

        let compactPhone = TerminalKeyBarLayout(isAccessibilitySize: false, availableWidth: 375)
        #expect(!compactPhone.usesScrollableRows)

        let veryNarrow = TerminalKeyBarLayout(isAccessibilitySize: false, availableWidth: 320)
        #expect(veryNarrow.usesScrollableRows)
        #expect(veryNarrow.keyMinWidth == 44)
        #expect(veryNarrow.keyMinHeight == 44)

        let accessible = TerminalKeyBarLayout(isAccessibilitySize: true, availableWidth: 430)
        #expect(accessible.usesScrollableRows)
        #expect(accessible.keyMinWidth == 44)
        #expect(accessible.keyMinHeight == 44)

        var model = TerminalKeyBarModel()
        #expect(!TerminalKeyBarLayout.isArmed(.ctrl, in: model))
        #expect(!TerminalKeyBarLayout.isArmed(.alt, in: model))
        _ = model.press(.ctrl)
        #expect(TerminalKeyBarLayout.isArmed(.ctrl, in: model))
        #expect(!TerminalKeyBarLayout.isArmed(.alt, in: model))
        #expect(!TerminalKeyBarLayout.isArmed(.ctrlC, in: model))
        _ = model.press(.alt)
        #expect(TerminalKeyBarLayout.isArmed(.alt, in: model))
        #expect(!TerminalKeyBarLayout.isEnabled(.escape, isInputEnabled: false))
        #expect(TerminalKeyBarLayout.isEnabled(.escape, isInputEnabled: true))

        for key in TerminalKey.allCases {
            #expect(!key.label.isEmpty)
            #expect(!key.spokenLabel.isEmpty)
            #expect(!key.label.contains("\u{2014}"))
            #expect(!key.spokenLabel.contains("\u{2014}"))
            #expect(!key.label.contains("!"))
            #expect(!key.spokenLabel.contains("!"))
        }
    }

    // MARK: - Drawer height clamping

    @Test func terminalDrawerLayoutClampsHeightBetween140And60Percent() {
        #expect(TerminalDrawerLayout.defaultHeight == 240)
        #expect(TerminalDrawerLayout.maxHeight(forWindowHeight: 800) == 480)
        #expect(TerminalDrawerLayout.maxHeight(forWindowHeight: 180) == 140)
        #expect(TerminalDrawerLayout.maxHeight(forWindowHeight: 0) == 240)

        #expect(TerminalDrawerLayout.clampHeight(80, windowHeight: 800) == 140)
        #expect(TerminalDrawerLayout.clampHeight(240, windowHeight: 800) == 240)
        #expect(TerminalDrawerLayout.clampHeight(700, windowHeight: 800) == 480)
        #expect(TerminalDrawerLayout.clampHeight(.nan, windowHeight: 800) == 240)

        // Dragging the top divider up (negative delta) grows the drawer.
        #expect(TerminalDrawerLayout.resizedHeight(startHeight: 240, dragDeltaY: -100, windowHeight: 800) == 340)
        #expect(TerminalDrawerLayout.resizedHeight(startHeight: 240, dragDeltaY: -500, windowHeight: 800) == 480)
        #expect(TerminalDrawerLayout.resizedHeight(startHeight: 240, dragDeltaY: 200, windowHeight: 800) == 140)
    }

    @Test func terminalSelectionResolutionKeepsMatchAndClearsShiftOrShrink() {
        let kept = TerminalSelection.resolve(
            previousRange: NSRange(location: 4, length: 5),
            previousText: "error",
            newText: "log error tail",
            sessionChanged: false
        )
        #expect(kept == TerminalSelection.Resolution(range: NSRange(location: 4, length: 5), cleared: false))

        let shifted = TerminalSelection.resolve(
            previousRange: NSRange(location: 4, length: 5),
            previousText: "error",
            newText: "error tail",
            sessionChanged: false
        )
        #expect(shifted == TerminalSelection.Resolution(range: NSRange(location: 0, length: 0), cleared: true))

        let shrunk = TerminalSelection.resolve(
            previousRange: NSRange(location: 10, length: 5),
            previousText: "error",
            newText: "short",
            sessionChanged: false
        )
        #expect(shrunk == TerminalSelection.Resolution(range: NSRange(location: 0, length: 0), cleared: true))

        let emptyBefore = TerminalSelection.resolve(
            previousRange: NSRange(location: 0, length: 0),
            previousText: nil,
            newText: "new output",
            sessionChanged: false
        )
        #expect(emptyBefore == TerminalSelection.Resolution(range: NSRange(location: 0, length: 0), cleared: false))

        let switched = TerminalSelection.resolve(
            previousRange: NSRange(location: 4, length: 5),
            previousText: "error",
            newText: "log error tail",
            sessionChanged: true
        )
        #expect(switched == TerminalSelection.Resolution(range: NSRange(location: 0, length: 0), cleared: true))

        #expect(TerminalSelection.substring(in: "log error", range: NSRange(location: 4, length: 5)) == "error")
        #expect(TerminalSelection.substring(in: "log", range: NSRange(location: 4, length: 5)) == nil)
    }

    @Test func terminalDrawerStateSeparatesBannersAndGatesCloseConfirmation() {
        let ended = TerminalTab(id: "old", title: "zsh", status: .ended, isHistory: true)
        let live = TerminalTab(id: "cur", title: "zsh", status: .running)
        let withEnded = TerminalDrawerState(
            tabs: TerminalTabs(tabs: [ended, live], selectedID: "old"),
            problem: "Could not start shell"
        )
        #expect(withEnded.showsProblemBanner)
        #expect(withEnded.showsEndedBanner)
        #expect(withEnded.canConfirmClose(tabID: "cur"))
        #expect(!withEnded.canConfirmClose(tabID: "old"))
        #expect(!withEnded.canConfirmClose(tabID: "missing"))

        let offline = TerminalDrawerState(
            tabs: TerminalTabs(tabs: [ended, live], selectedID: "old"),
            isDisconnected: true,
            problem: "Could not start shell"
        )
        #expect(!offline.showsProblemBanner)
        #expect(!offline.showsEndedBanner)
        #expect(!offline.canConfirmClose(tabID: "cur"))
    }

    // MARK: - Project actions and space section helpers

    @Test func projectActionRowWordsFormatRunningApprovalAndOpenVisibility() {
        let running = ProjectAction(
            id: "dev",
            name: "Dev",
            command: "pnpm dev",
            source: .t3JSON,
            trusted: true,
            trustHash: "h1",
            previewURL: "http://localhost:5173",
            running: ProjectAction.Running(pid: 42, startedAt: "2026-12-26T01:40:12Z", ports: [5173], seconds: 1080)
        )
        let macRunning = ProjectActionRowWords(action: running, hasOpenURLHandler: true)
        #expect(macRunning.detail == "http://localhost:5173, running 18 min")
        #expect(macRunning.showsOpenButton)
        #expect(macRunning.primaryButtonTitle == Copy.Actions.stop)
        #expect(!macRunning.isPrimaryDestructive)

        let phoneRunning = ProjectActionRowWords(action: running, hasOpenURLHandler: false)
        #expect(!phoneRunning.showsOpenButton)
        #expect(phoneRunning.primaryButtonTitle == Copy.Actions.stop)

        let forceStop = ProjectActionRowWords(action: running, hasOpenURLHandler: true, needsForceStop: true)
        #expect(forceStop.primaryButtonTitle == Copy.Project.forceStop)
        #expect(forceStop.isPrimaryDestructive)

        let stopping = ProjectActionRowWords(action: running, hasOpenURLHandler: true, isStopping: true)
        #expect(stopping.primaryButtonTitle == Copy.Actions.stopping)
        #expect(stopping.isPrimaryBusy)

        let setup = ProjectAction(
            id: "setup",
            name: "Setup",
            command: "pnpm install",
            trusted: false,
            trustHash: "h2",
            runOnCreate: true,
            previewURL: "javascript:alert(1)"
        )
        let setupWords = ProjectActionRowWords(action: setup, hasOpenURLHandler: true)
        #expect(setupWords.detail == "runs on new copy, Needs approval")
        #expect(!setupWords.showsOpenButton)
        #expect(setupWords.primaryButtonTitle == Copy.Actions.run)

        let startingWords = ProjectActionRowWords(action: setup, hasOpenURLHandler: true, isStarting: true)
        #expect(startingWords.primaryButtonTitle == Copy.Actions.starting)
        #expect(startingWords.isPrimaryBusy)

        let portOnly = ProjectAction(
            id: "api",
            name: "API",
            command: "uvicorn app:app",
            trusted: true,
            trustHash: "h3",
            running: ProjectAction.Running(pid: 99, startedAt: "2026-12-26T01:40:12Z", ports: [8000], seconds: 0)
        )
        #expect(ProjectActionRowWords(action: portOnly, hasOpenURLHandler: true).detail == Copy.Project.port(8000))

        let portAndAge = ProjectAction(
            id: "api-up",
            name: "API",
            command: "uvicorn app:app",
            trusted: true,
            trustHash: "h4",
            running: ProjectAction.Running(pid: 99, startedAt: "2026-12-26T01:40:12Z", ports: [8000], seconds: 1080)
        )
        #expect(ProjectActionRowWords(action: portAndAge, hasOpenURLHandler: true).detail == "port 8000, running 18 min")

        let multiPortAndAge = ProjectAction(
            id: "multi",
            name: "Stack",
            command: "foreman start",
            trusted: true,
            trustHash: "h5",
            running: ProjectAction.Running(pid: 101, startedAt: "2026-12-26T01:40:12Z", ports: [8000, 8001], seconds: 120)
        )
        #expect(ProjectActionRowWords(action: multiPortAndAge, hasOpenURLHandler: true).detail == "ports 8000, 8001, running 2 min")

        #expect(ProjectActionRowWords.sourceTrailing(for: ProjectActionsResponse(source: .suggested, actions: [])) == nil)
        #expect(ProjectActionRowWords.sourceTrailing(for: ProjectActionsResponse(source: .t3JSON, actions: [])) == Copy.Actions.fromT3)
        #expect(ProjectActionRowWords.sourceTrailing(for: ProjectActionsResponse(source: .suggested, actions: [setup])) == Copy.Actions.suggested)
    }

    @Test func projectSpaceSectionStateHandlesMeasuringEmptyClearableAndUnsafeFolders() {
        let measuring = ProjectSpaceSectionState(space: nil, isMeasuring: true)
        #expect(measuring.showsMeasuring)
        #expect(!measuring.showsEmpty)
        #expect(!measuring.showsClearButton)
        #expect(!measuring.canClearCaches)

        let empty = ProjectSpaceSectionState(space: ProjectSpace(copyCount: 0))
        #expect(!empty.showsMeasuring)
        #expect(empty.showsEmpty)
        #expect(!empty.showsClearButton)
        #expect(!empty.canClearCaches)

        let folders = (1...200).map { i in
            ProjectSpaceFolder(copy: "copy-\(i)", path: "node_modules", bytes: Int64(i) * 100_000_000, safe: true)
        }
        let populated = ProjectSpace(
            copyCount: 4,
            totalBytes: 11_200_000_000,
            clearableBytes: 6_400_000_000,
            folders: folders
        )
        let ready = ProjectSpaceSectionState(space: populated)
        #expect(ready.showsClearButton)
        #expect(ready.canClearCaches)
        #expect(ready.clearButtonTitle == Copy.Space.clearCaches)
        #expect(ready.visibleFolders.count == 10)
        #expect(ready.moreFoldersLine == "and 190 more")

        let clearing = ProjectSpaceSectionState(space: populated, isClearing: true)
        #expect(!clearing.canClearCaches)
        #expect(clearing.clearButtonTitle == Copy.Space.clearing)

        let offline = ProjectSpaceSectionState(space: populated, isReadOnly: true)
        #expect(!offline.canClearCaches)

        let unsafeOnly = ProjectSpace(
            copyCount: 1,
            totalBytes: 2_000_000_000,
            clearableBytes: 1_000_000_000,
            folders: [ProjectSpaceFolder(copy: "copy-1", path: "node_modules", bytes: 1_000_000_000, safe: false)]
        )
        let unsafeState = ProjectSpaceSectionState(space: unsafeOnly)
        #expect(!unsafeState.hasSafeClearTargets)
        #expect(unsafeState.clearableLine == nil)
        #expect(!unsafeState.showsClearButton)
        #expect(!unsafeState.canClearCaches)

        let noFolders = ProjectSpace(
            copyCount: 1,
            totalBytes: 2_000_000_000,
            clearableBytes: 1_000_000_000,
            folders: []
        )
        let noFoldersState = ProjectSpaceSectionState(space: noFolders)
        #expect(!noFoldersState.hasSafeClearTargets)
        #expect(noFoldersState.clearableLine == nil)
        #expect(!noFoldersState.showsClearButton)
        #expect(!noFoldersState.canClearCaches)
    }

    @Test func addedDraftCopyStringsMatchVoiceRules() {
        let strings = [
            Copy.Terminal.closeTab,
            Copy.Terminal.endShell,
            Copy.Terminal.resize,
            Copy.Actions.searchPlaceholder,
            Copy.Actions.noMatches,
            Copy.Actions.running("18 min"),
        ]
        for text in strings {
            #expect(!text.isEmpty)
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("!"))
        }
    }
}

@MainActor
private final class RenderSpy {
    var configs: [TerminalRendererConfig] = []
}

@MainActor
private struct SpyTerminalRenderer: TerminalRenderer {
    static var spy: RenderSpy?

    init(config: TerminalRendererConfig) {
        Self.spy?.configs.append(config)
    }

    var body: some View {
        EmptyView()
    }
}
