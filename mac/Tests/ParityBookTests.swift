import AppKit
import Metal
import SwiftUI
import XCTest

/// Offscreen parity screenshot gallery for Windows desktop implementation reference.
/// Gated on `HG_PARITY_BOOK` so normal `./mac/run-tests.sh` skips PNG generation.
/// Uses 100% synthetic in-memory fixtures and touches zero live user state or sockets.
@MainActor
final class ParityBookTests: XCTestCase {
    private let stubPort = 19421

    override func setUp() async throws {
        try await super.setUp()
        resetDrafts()
    }

    override func tearDown() async throws {
        ParityStubURLProtocol.unregister(port: stubPort)
        ParityFixtures.pcHardwareMode = false
        ParityFixtures.computerWorkActive = false
        MacVoices.shared.connect(nil)
        BlackHoleView.bookPicture = nil
        BlackHoleView.bookLibrary = nil
        resetDrafts()
        try await super.tearDown()
    }

    private func resetDrafts() {
        MessageDrafts.shared.put("quick:question", "")
        MessageDrafts.shared.put(MessageDrafts.project(nil), "")
        MessageDrafts.shared.put(MessageDrafts.project("/example/Harbor"), "")
        MessageDrafts.shared.put(MessageDrafts.project("/example/Windward"), "")
        for id in ["0", "1", "2", "3", "4", "5", "quick-0"] {
            MessageDrafts.shared.put(id, "")
        }
    }

    func testParityGallery() async throws {
        guard let destination = ProcessInfo.processInfo.environment["HG_PARITY_BOOK"],
              !destination.isEmpty else {
            return
        }
        _ = NSApplication.shared
        try PictureBookTests.registerFonts()
        try configureHoleRenderer()

        let root = URL(fileURLWithPath: destination)
        for sub in ["menubar", "settings", "pages", "slingshot"] {
            try FileManager.default.createDirectory(
                at: root.appendingPathComponent(sub, isDirectory: true),
                withIntermediateDirectories: true
            )
        }

        ParityStubURLProtocol.register(port: stubPort) { request in
            ParityFixtures.respond(to: request)
        }

        try await renderMenuBarGallery(into: root.appendingPathComponent("menubar", isDirectory: true))
        try await renderSettingsGallery(into: root.appendingPathComponent("settings", isDirectory: true))
        try await renderPagesGallery(into: root.appendingPathComponent("pages", isDirectory: true))
        try await renderSlingshotGallery(into: root.appendingPathComponent("slingshot", isDirectory: true))
    }

    // MARK: - BlackHole Shader Hook

    private func configureHoleRenderer() throws {
        if let library = ProcessInfo.processInfo.environment["HG_BOOK_LIBRARY"],
           !library.isEmpty,
           FileManager.default.fileExists(atPath: library) {
            PictureBookTests.drawHoles(with: library)
            BlackHoleView.bookPicture = { shader, size in
                let renderer = ImageRenderer(
                    content: Rectangle()
                        .fill(.black)
                        .frame(width: size, height: size)
                        .colorEffect(shader)
                )
                renderer.scale = 2
                guard let image = renderer.cgImage else {
                    XCTFail("Failed to rasterize BlackHoleView shader")
                    return Image(systemName: "circle.fill")
                }
                return Image(decorative: image, scale: 2)
            }
        } else {
            let disk = try OpeningDisk()
            BlackHoleView.bookPicture = { _, size in
                do {
                    return try disk.picture(max(2, Int(size * 2))).resizable()
                } catch {
                    XCTFail(String(describing: error))
                    return Image(systemName: "circle.fill")
                }
            }
        }
    }

    // MARK: - Isolated AppModel Factory

    private func makeIsolatedClient() -> APIClient {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [ParityStubURLProtocol.self]
        return APIClient(
            config: ConnectionConfig(
                macName: "Studio",
                lanURL: "http://127.0.0.1:\(stubPort)",
                token: "fixture",
                serverID: "studio"
            ),
            urlSessionConfiguration: config
        )
    }

    private func makeStubKeymap() -> KeymapStore {
        KeymapStore(fileURL: URL(fileURLWithPath: "/example/keybindings.json"), loadImmediately: false)
    }

    private func makeIsolatedApp(
        pcHardware: Bool = false,
        includeExtraSessions: Bool = true
    ) async throws -> (AppModel, UserDefaults, KeymapStore) {
        ParityFixtures.pcHardwareMode = pcHardware
        let defaults = try TestDefaults.make(in: self)
        let preferences = Preferences(defaults: defaults)
        preferences.offeredPermissions = true
        preferences.hasSlingshot = true
        preferences.hasQuickQuestion = true
        preferences.showsMenuBarItem = true
        preferences.keepsAwake = true
        preferences.listOrder = .project

        let login = LoginItem(keeper: .init(read: { .off }, add: {}, remove: {}, openSettings: {}))
        let app = AppModel(preferences: preferences, login: login)
        let client = makeIsolatedClient()
        app.setClientForTesting(client)
        app.supervisor.showForTesting(
            .running(.init(port: 9100, serverID: "studio", version: "0.2.0", owner: .app)),
            step: .waiting
        )

        let models = pcHardware ? ParityFixtures.pcModels : ParityFixtures.macModels
        let agents = ParityFixtures.agents
        app.setOverviewForTesting(models: models, agents: agents)
        app.setStatusForTesting(try ParityFixtures.serverStatus(pcHardware: pcHardware))
        app.setWorkersForTesting(try ParityFixtures.workersResponse(), support: .supported)
        app.setPhonesForTesting(ParityFixtures.pairedPhones)

        let sessions = try ParityFixtures.sessions(includeExtras: includeExtraSessions)
        let pending = try ParityFixtures.pendingWork()
        app.take(sessions, pending, archivedCount: 4)

        app.setOffersForTesting()
        if let work = app.modelsWork {
            work.take(ModelsResponse(
                models: models,
                places: ParityFixtures.modelPlaces(pcHardware: pcHardware),
                engines: [pcHardware ? "llama_cpp" : "mlx": EngineStatus(there: true)]
            ))
            await work.loadSettings()
            await work.loadSuggested()
        }
        await app.lookForAgents()
        await app.lookForPhones()

        let palette = Palette()
        let files = OpenFiles(MadeUpFiles.example, MadeUpEnv.example) { key in
            CodeLook.of(key.path, palette)
        }
        app.setFilesForTesting(files)
        await files.tree(.session("0")).load()

        await app.permissions.refresh()
        _ = await app.loadExternalMCP()
        await app.loadModelSettings()
        await app.loadProjects()
        await app.refreshNight()
        if let rules = app.rulesList {
            await rules.load()
        }

        if let c0 = app.conversation("0") {
            ParityFixtures.populateConversation(c0)
            await c0.loadChanges()
            await c0.git.look()
        }

        return (app, defaults, makeStubKeymap())
    }

    // MARK: - Offscreen Retina @2x Rendering Helpers

    private func renderWindow<V: View>(
        _ view: V,
        width: Int,
        height: Int,
        defaults: UserDefaults,
        settleMs: Int = 180,
        scrollToFraction: CGFloat? = nil,
        to url: URL
    ) async throws {
        let content = view
            .defaultAppStorage(defaults)
            .environment(\.colorScheme, .dark)
            .environment(\.displayScale, 2)
            .dynamicTypeSize(.large)
            .frame(width: CGFloat(width), height: CGFloat(height))
            .background(HG.background)

        let host = NSHostingView(rootView: content)
        host.appearance = NSAppearance(named: .darkAqua)
        host.frame = NSRect(x: 0, y: 0, width: width, height: height)

        let surface = NSWindow(
            contentRect: host.bounds,
            styleMask: .borderless,
            backing: .buffered,
            defer: true
        )
        surface.isReleasedWhenClosed = false
        surface.appearance = NSAppearance(named: .darkAqua)
        surface.contentView = host
        defer { surface.contentView = nil }

        let steps = max(4, settleMs / 25)
        for _ in 0..<steps {
            host.layoutSubtreeIfNeeded()
            try await Task.sleep(for: .milliseconds(25))
            RunLoop.main.run(until: Date().addingTimeInterval(0.01))
        }
        host.layoutSubtreeIfNeeded()

        if let fraction = scrollToFraction, let scroll = Self.deepestScrollView(in: host),
           let doc = scroll.documentView {
            let maxScroll = max(0, doc.frame.height - scroll.contentView.bounds.height)
            let targetY = min(maxScroll, max(0, maxScroll * fraction))
            scroll.contentView.scroll(to: NSPoint(x: 0, y: targetY))
            scroll.reflectScrolledClipView(scroll.contentView)
            host.layoutSubtreeIfNeeded()
            try await Task.sleep(for: .milliseconds(40))
            host.layoutSubtreeIfNeeded()
        }

        XCTAssertFalse(surface.isVisible)
        try writeRetinaPNG(from: host, to: url)
    }

    private func renderFitting<V: View>(
        _ view: V,
        defaults: UserDefaults,
        settleMs: Int = 120,
        background: Color = HG.background,
        to url: URL
    ) async throws {
        let content = view
            .defaultAppStorage(defaults)
            .environment(\.colorScheme, .dark)
            .environment(\.displayScale, 2)
            .dynamicTypeSize(.large)
            .background(background)

        let host = NSHostingView(rootView: content)
        host.appearance = NSAppearance(named: .darkAqua)
        host.frame = NSRect(origin: .zero, size: host.fittingSize)

        let surface = NSWindow(
            contentRect: host.bounds,
            styleMask: .borderless,
            backing: .buffered,
            defer: true
        )
        surface.isReleasedWhenClosed = false
        surface.appearance = NSAppearance(named: .darkAqua)
        surface.contentView = host
        defer { surface.contentView = nil }

        let steps = max(3, settleMs / 25)
        for _ in 0..<steps {
            host.frame = NSRect(origin: .zero, size: host.fittingSize)
            host.layoutSubtreeIfNeeded()
            try await Task.sleep(for: .milliseconds(25))
            RunLoop.main.run(until: Date().addingTimeInterval(0.01))
        }
        host.frame = NSRect(origin: .zero, size: host.fittingSize)
        host.layoutSubtreeIfNeeded()

        XCTAssertFalse(surface.isVisible)
        try writeRetinaPNG(from: host, to: url)
    }

    private func renderPanel(
        _ panel: NSPanel,
        settleMs: Int = 140,
        to url: URL
    ) async throws {
        let view = try XCTUnwrap(panel.contentView)
        panel.appearance = NSAppearance(named: .darkAqua)
        let steps = max(3, settleMs / 25)
        for _ in 0..<steps {
            panel.setContentSize(view.fittingSize)
            view.layoutSubtreeIfNeeded()
            try await Task.sleep(for: .milliseconds(25))
            RunLoop.main.run(until: Date().addingTimeInterval(0.01))
        }
        panel.setContentSize(view.fittingSize)
        view.layoutSubtreeIfNeeded()
        XCTAssertFalse(panel.isVisible)
        try writeRetinaPNG(from: view, to: url)
    }

    private func writeRetinaPNG(from view: NSView, to url: URL) throws {
        let size = view.bounds.size
        let pixelsWide = max(2, Int((size.width * 2).rounded()))
        let pixelsHigh = max(2, Int((size.height * 2).rounded()))
        let rep = try XCTUnwrap(NSBitmapImageRep(
            bitmapDataPlanes: nil,
            pixelsWide: pixelsWide,
            pixelsHigh: pixelsHigh,
            bitsPerSample: 8,
            samplesPerPixel: 4,
            hasAlpha: true,
            isPlanar: false,
            colorSpaceName: .deviceRGB,
            bytesPerRow: 0,
            bitsPerPixel: 0
        ))
        rep.size = size
        view.cacheDisplay(in: view.bounds, to: rep)
        let png = try XCTUnwrap(rep.representation(using: .png, properties: [:]))
        try png.write(to: url, options: .atomic)
    }

    private static func deepestScrollView(in root: NSView?) -> NSScrollView? {
        guard let root else { return nil }
        var candidates: [NSScrollView] = []
        func collect(_ view: NSView) {
            if let scroll = view as? NSScrollView, (scroll.documentView?.frame.height ?? 0) > scroll.contentView.bounds.height + 20 {
                candidates.append(scroll)
            }
            for child in view.subviews { collect(child) }
        }
        collect(root)
        return candidates.max { ($0.documentView?.frame.height ?? 0) < ($1.documentView?.frame.height ?? 0) }
    }

    // MARK: - 1. Menu Bar Gallery

    private func renderMenuBarGallery(into folder: URL) async throws {
        let (app, defaults, _) = try await makeIsolatedApp(includeExtraSessions: true)

        let normalPanel = StatusItem.makePanel(app, isIntroduction: false)
        defer { normalPanel.contentViewController = nil }
        try await renderPanel(normalPanel, settleMs: 180, to: folder.appendingPathComponent("menu-bar-panel.png"))

        let introPanel = StatusItem.makePanel(app, isIntroduction: true)
        defer { introPanel.contentViewController = nil }
        try await renderPanel(introPanel, settleMs: 180, to: folder.appendingPathComponent("menu-bar-intro.png"))

        for waiting in [false, true] {
            let swatch = MenuBarIconSwatch(isWaiting: waiting)
            let name = waiting ? "menu-bar-icon-waiting.png" : "menu-bar-icon-idle.png"
            try await renderFitting(swatch, defaults: defaults, settleMs: 50, to: folder.appendingPathComponent(name))
        }
    }

    // MARK: - 2. Settings Gallery (All 14 Tabs)

    private func renderSettingsGallery(into folder: URL) async throws {
        let (app, defaults, keymap) = try await makeIsolatedApp()

        // Connect synthetic voices for Settings -> Voice
        let voicesHelper = ParityVoicesHelper(now: try ParityFixtures.voicesNow())
        MacVoices.shared.connect(voicesHelper)
        await MacVoices.shared.look()

        // Refresh helper settings & agents management support so every section renders in full
        app.refresh(all: true)
        try await Task.sleep(for: .milliseconds(120))

        let sampleLanguage = AppLanguage(defaults: defaults, available: AppLanguage.tags, preferred: ["en"])
        let allPages = SettingsPage.pages(for: sampleLanguage)

        let tabs: [(SettingsPage, String)] = [
            (.general, "general.png"),
            (.permissions, "permissions.png"),
            (.computer, "computer.png"),
            (.voice, "voice.png"),
            (.colors, "colors.png"),
            (.limits, "limits.png"),
            (.places, "places.png"),
            (.thisMac, "this-mac.png"),
            (.models, "models.png"),
            (.agents, "agents.png"),
            (.connection, "connection.png"),
            (.language, "language.png"),
            (.keyboard, "keyboard.png"),
            (.trackers, "trackers.png"),
        ]

        for (page, filename) in tabs {
            defaults.set(page.rawValue, forKey: SettingsPage.key)
            let outURL = folder.appendingPathComponent(filename)
            if page == .language {
                // Bundle.main inside xctest only exposes 1 localization, so render LanguageSettingsView in the exact 780x560 Settings chrome.
                let view = ParitySettingsShell(pages: allPages, chosen: .language) {
                    LanguageSettingsView()
                        .environment(sampleLanguage)
                }
                .environment(app)
                .environment(keymap)
                try await renderWindow(view, width: 780, height: 560, defaults: defaults, settleMs: 120, to: outURL)
            } else if page == .places {
                // WindowLife forces scenePhase = .background offscreen, which suppresses PlacesView.task; active phase loads computers, devices, and guest links.
                let view = ParitySettingsShell(pages: allPages, chosen: .places) {
                    PageScroll {
                        PlacesView()
                    }
                    .environment(\.scenePhase, .active)
                }
                .environment(app)
                .environment(keymap)
                try await renderWindow(view, width: 780, height: 560, defaults: defaults, settleMs: 220, to: outURL)
            } else {
                let view = SettingsView()
                    .environment(app)
                    .environment(keymap)
                    .environment(sampleLanguage)
                try await renderWindow(view, width: 780, height: 560, defaults: defaults, settleMs: 240, to: outURL)
            }
        }
    }

    // MARK: - 3. Pages, Side Panels, Overlays & Popovers Gallery

    private func renderPagesGallery(into folder: URL) async throws {
        // 3A. This Mac & This PC (Discrete GPU) & Models & Tools
        do {
            let (macApp, macDefaults, _) = try await makeIsolatedApp(pcHardware: false)
            let macWin = WindowModel()
            let makeMacShell = {
                ParityWarmPhaseShell {
                    HStack(spacing: 0) {
                        Sidebar().frame(width: 299)
                        HG.rule.frame(width: 1)
                        MacView()
                    }
                    .macLook()
                    .environment(macApp)
                    .environment(macWin)
                }
            }

            macWin.showMac(.overview)
            try await renderWindow(
                makeMacShell(),
                width: 1440, height: 900, defaults: macDefaults, settleMs: 320,
                to: folder.appendingPathComponent("this-mac-overview.png")
            )

            macWin.showMac(.model("m1"))
            try await renderWindow(
                makeMacShell(),
                width: 1440, height: 900, defaults: macDefaults, settleMs: 280,
                to: folder.appendingPathComponent("model-detail.png")
            )

            macWin.showMac(.getModel)
            try await renderWindow(
                makeMacShell(),
                width: 1440, height: 900, defaults: macDefaults, settleMs: 280,
                to: folder.appendingPathComponent("get-model.png")
            )

            macWin.showMac(.tools)
            try await renderWindow(
                makeMacShell(),
                width: 1440, height: 900, defaults: macDefaults, settleMs: 280,
                to: folder.appendingPathComponent("tools-overview.png")
            )

            macWin.showMac(.toolServer("harbor-db"))
            try await renderWindow(
                makeMacShell(),
                width: 1440, height: 900, defaults: macDefaults, settleMs: 280,
                to: folder.appendingPathComponent("tool-server-detail.png")
            )

            macWin.showMac(.skill("delivery-audit"))
            try await renderWindow(
                makeMacShell(),
                width: 1440, height: 900, defaults: macDefaults, settleMs: 280,
                to: folder.appendingPathComponent("skill-detail.png")
            )
        }

        // Discrete GPU Windows PC hardware view (RTX 4090, 24 GB VRAM, 64 GB RAM, CUDA)
        do {
            let (pcApp, pcDefaults, _) = try await makeIsolatedApp(pcHardware: true)
            let pcWin = WindowModel()
            pcWin.showMac(.overview)
            let pcShell = ParityWarmPhaseShell {
                HStack(spacing: 0) {
                    Sidebar().frame(width: 299)
                    HG.rule.frame(width: 1)
                    MacView()
                }
                .macLook()
                .environment(pcApp)
                .environment(pcWin)
            }

            try await renderWindow(
                pcShell,
                width: 1440, height: 900, defaults: pcDefaults, settleMs: 320,
                to: folder.appendingPathComponent("this-pc-hardware.png")
            )
        }

        // 3B. Project Overview, Checkpoints Side Panel, Merge Queue
        do {
            let (projApp, projDefaults, _) = try await makeIsolatedApp()
            let projWin = WindowModel()
            projWin.showProject("/example/Harbor")
            if let work = projApp.projectWork(for: "/example/Harbor") {
                await work.load()
            }
            if let extras = projApp.projectExtras(for: "/example/Harbor") {
                await extras.load()
            }

            try await renderWindow(
                MainWindow(window: projWin).environment(projApp),
                width: 1440, height: 900, defaults: projDefaults, settleMs: 280,
                to: folder.appendingPathComponent("project-overview.png")
            )

            // Merge queue section scrolled into frame inside full MainWindow chrome
            try await renderWindow(
                MainWindow(window: projWin).environment(projApp),
                width: 1440, height: 900, defaults: projDefaults, settleMs: 280,
                scrollToFraction: 0.46,
                to: folder.appendingPathComponent("project-merge-queue.png")
            )

            // Checkpoints detail side panel open beside ProjectView
            projDefaults.set(520.0, forKey: "SidePanelWidth")
            projWin.projectSide = .checkpoint(ParityFixtures.sampleCheckpoint)
            try await renderWindow(
                MainWindow(window: projWin).environment(projApp),
                width: 1440, height: 900, defaults: projDefaults, settleMs: 280,
                to: folder.appendingPathComponent("project-checkpoints.png")
            )
        }

        // 3C. Rules List, Rule Editor, Night Shift, Week Digest, Decisions Queue
        do {
            let (rulesApp, rulesDefaults, _) = try await makeIsolatedApp()
            let rulesWin = WindowModel()
            let client = try XCTUnwrap(rulesApp.client)
            let listModel = RulesListModel(client: client, device: .mac)
            await listModel.load()

            let makeRulesShell = {
                HStack(spacing: 0) {
                    Sidebar().frame(width: 299)
                    HG.rule.frame(width: 1)
                    RulesView(client: client, list: listModel)
                }
                .macLook()
                .environment(rulesApp)
                .environment(rulesWin)
            }

            rulesWin.showRules(tab: .active)
            try await renderWindow(
                makeRulesShell(),
                width: 1440, height: 900, defaults: rulesDefaults, settleMs: 280,
                to: folder.appendingPathComponent("rules-list.png")
            )

            // Full RuleEditorView inside MainWindow chrome
            do {
                let editingRule = try ParityFixtures.sampleRuleDetail()
                let editorModel = RuleEditorModel(
                    client: client,
                    projectPath: "/example/Harbor",
                    editing: editingRule,
                    device: .mac
                )
                let editorPage = HStack(spacing: 0) {
                    Sidebar().frame(width: 299)
                    HG.rule.frame(width: 1)
                    VStack(spacing: 0) {
                        TopBar {
                            RuleEditorHead(model: editorModel, onBack: {})
                        }
                        RuleEditorView(
                            model: editorModel,
                            onBack: {},
                            onSaved: { _ in },
                            workers: rulesApp.chooserSource
                        )
                        .frame(maxWidth: 720)
                        .frame(maxWidth: .infinity)
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
                .macLook()
                .environment(rulesApp)
                .environment(rulesWin)

                try await renderWindow(
                    editorPage,
                    width: 1440, height: 900, defaults: rulesDefaults, settleMs: 220,
                    to: folder.appendingPathComponent("rule-editor.png")
                )
            }

            rulesWin.showRules(tab: .night)
            try await renderWindow(
                makeRulesShell(),
                width: 1440, height: 900, defaults: rulesDefaults, settleMs: 300,
                to: folder.appendingPathComponent("night-shift.png")
            )

            rulesWin.showRules(tab: .week)
            try await renderWindow(
                makeRulesShell(),
                width: 1440, height: 900, defaults: rulesDefaults, settleMs: 300,
                to: folder.appendingPathComponent("week-digest.png")
            )

            rulesWin.showDecisions()
            // Wait past ApprovalGuard.delay (500ms) so decision pills render enabled at full contrast
            try await renderWindow(
                MainWindow(window: rulesWin).environment(rulesApp),
                width: 1440, height: 900, defaults: rulesDefaults, settleMs: 650,
                to: folder.appendingPathComponent("decisions-queue.png")
            )
        }

        // 3D. Side Panels (Split Diff >= 760pt, PR, Main, Clash, Env, Race, Computer List & Approval)
        do {
            let (sideApp, sideDefaults, _) = try await makeIsolatedApp()
            let sideWin = WindowModel()
            sideWin.show("0")

            // Split diff >= 760pt + review notes + inline comment + GitBox
            sideDefaults.set(820.0, forKey: "SidePanelWidth")
            sideDefaults.set(true, forKey: "SideBySide")
            sideWin.open(.changes)
            try await renderWindow(
                MainWindow(window: sideWin).environment(sideApp),
                width: 1440, height: 900, defaults: sideDefaults, settleMs: 280,
                to: folder.appendingPathComponent("side-changes-split.png")
            )

            sideDefaults.set(500.0, forKey: "SidePanelWidth")

            // Pull Request side panel
            sideWin.open(.request)
            try await renderWindow(
                MainWindow(window: sideWin).environment(sideApp),
                width: 1440, height: 900, defaults: sideDefaults, settleMs: 280,
                to: folder.appendingPathComponent("side-pr.png")
            )

            // Main (merge into main) side panel
            sideWin.open(.main)
            try await renderWindow(
                MainWindow(window: sideWin).environment(sideApp),
                width: 1440, height: 900, defaults: sideDefaults, settleMs: 280,
                to: folder.appendingPathComponent("side-main.png")
            )

            // Clash (merge conflicts) side panel on session 3
            sideWin.show("3")
            if let c3 = sideApp.conversation("3") {
                ParityFixtures.populateConversation(c3)
            }
            sideWin.open(.clash)
            try await renderWindow(
                MainWindow(window: sideWin).environment(sideApp),
                width: 1440, height: 900, defaults: sideDefaults, settleMs: 280,
                to: folder.appendingPathComponent("side-clash.png")
            )

            // Environment (.env) side panel
            sideWin.show("0")
            sideWin.open(.env)
            try await renderWindow(
                MainWindow(window: sideWin).environment(sideApp),
                width: 1440, height: 900, defaults: sideDefaults, settleMs: 260,
                to: folder.appendingPathComponent("side-env.png")
            )

            // Race comparison side panel
            let race = try ParityFixtures.sampleRace()
            sideApp.setRacesForTesting(["race-1": race], supported: true)
            sideWin.open(.race)
            try await renderWindow(
                MainWindow(window: sideWin).environment(sideApp),
                width: 1440, height: 900, defaults: sideDefaults, settleMs: 240,
                to: folder.appendingPathComponent("side-race.png")
            )

            // Computer Use: Work List & Approval Card side panels
            if let c0 = sideApp.conversation("0") {
                ParityFixtures.computerWorkActive = true
                defer { ParityFixtures.computerWorkActive = false }
                try ParityFixtures.populateComputerUse(on: c0.socket, app: sideApp)
                let sendApproval = c0.socket.pendingApprovals.last
                c0.socket.pendingApprovals = []
                sideWin.open(.workList)
                try await renderWindow(
                    MainWindow(window: sideWin).environment(sideApp),
                    width: 1440, height: 900, defaults: sideDefaults, settleMs: 260,
                    to: folder.appendingPathComponent("side-computer-list.png")
                )

                if let sendApproval {
                    c0.socket.pendingApprovals = [sendApproval]
                    sideWin.look(at: sendApproval)
                    try await renderWindow(
                        MainWindow(window: sideWin).environment(sideApp),
                        width: 1440, height: 900, defaults: sideDefaults, settleMs: 650,
                        to: folder.appendingPathComponent("side-computer-approval.png")
                    )
                }
            }
            sideApp.activeApps = []
        }

        // 3E. Floating Panels, Overlays, Popovers, Sheets & Standalone Windows
        do {
            let (app, defaults, keymap) = try await makeIsolatedApp()

            // Quick Question floating panel (620pt wide with answered question)
            let quickView = ParityQuickQuestionSample()
                .environment(app)
            let quickHost = NSHostingController(rootView: quickView)
            quickHost.sizingOptions = [.preferredContentSize]
            quickHost.safeAreaRegions = []
            let quickPanel = FloatingPanel(contentViewController: quickHost)
            defer { quickPanel.contentViewController = nil }
            try await renderPanel(quickPanel, settleMs: 180, to: folder.appendingPathComponent("quick-question.png"))

            // Command & Session Search Overlay (Cmd+K)
            let searchWin = WindowModel()
            searchWin.show("0")
            searchWin.isSearching = true
            try await renderWindow(
                MainWindow(window: searchWin).environment(app).environment(keymap),
                width: 1440, height: 900, defaults: defaults, settleMs: 220,
                to: folder.appendingPathComponent("search-panel.png")
            )

            // Go to File Overlay (Cmd+P)
            let filesWin = WindowModel()
            filesWin.show("0")
            filesWin.finding = .files
            try await renderWindow(
                MainWindow(window: filesWin).environment(app),
                width: 1440, height: 900, defaults: defaults, settleMs: 220,
                to: folder.appendingPathComponent("finder-files.png")
            )

            // Find in Files Overlay (Shift+Cmd+F)
            let wordsWin = WindowModel()
            wordsWin.show("0")
            wordsWin.words.words = "parse"
            wordsWin.finding = .words
            // Wait > 120ms for FinderPanel.findWords() debounce
            try await renderWindow(
                MainWindow(window: wordsWin).environment(app),
                width: 1440, height: 900, defaults: defaults, settleMs: 300,
                to: folder.appendingPathComponent("finder-words.png")
            )

            // Model Chooser Full 2-Column Popover with Reasoning + Fast + Context Length Dials
            let chooserSample = ChooserSample(
                name: "full",
                known: ChooserSample.everybody,
                chosen: [Worker(modelID: "m1")],
                effort: .high,
                isFast: false,
                length: 131_072,
                efforts: ["m1": [.none, .low, .medium, .high]],
                extras: { $0 == .thisMac ? [Copy.Screen.labelModelsAndMemory] : [] },
                below: Copy.Workers.startRace,
                change: { state, _ in state.showsLength = true }
            )
            let chooserCard = VStack(alignment: .leading, spacing: 10) {
                ModelChooser(
                    chooserSample.choices,
                    dials: chooserSample.dials,
                    desk: chooserSample.desk,
                    state: chooserSample.state,
                    onTake: { _ in },
                    onClose: {}
                )
                .background(HG.background)
                .clipShape(RoundedRectangle(cornerRadius: 12))
                .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(HG.rule, lineWidth: 1) }

                MessageBox(prompt: "Message the agent", text: .constant(""), pictures: .constant([]), onSend: {}) {
                    ChoiceButton(choice: .mode, title: "Agent", label: "Mode") { _ in EmptyView() }
                    ChoiceButton(choice: .worker, title: "", words: chooserSample.words, label: "Worker", isBare: true) { _ in EmptyView() }
                    ChoiceButton(choice: .folder, title: "Harbor", label: "Folder") { _ in EmptyView() }
                } actions: {
                    SendButton(isFilled: false) {}
                }
                .environment(WindowModel())
            }
            .frame(width: ModelChooser.width)
            .padding(24)
            .macLook()
            try await renderFitting(
                chooserCard,
                defaults: defaults,
                settleMs: 160,
                to: folder.appendingPathComponent("model-chooser-full.png")
            )

            // Mode Choice Popover over MessageBox
            if let c0 = app.conversation("0") {
                try ParityFixtures.populateComputerUse(on: c0.socket, app: app)
                app.activeApps = []
                let choice = ModeChoice(
                    computer: c0.socket,
                    mode: .agent,
                    bypassModes: true,
                    agent: AgentInfo(id: "codex", name: "Codex"),
                    approvesFiles: .constant(false),
                    sandbox: .constant(.workspace)
                ) { _ in }
                let modeCard = VStack(alignment: .leading, spacing: 10) {
                    choice.options(close: {})
                        .padding(18)
                        .frame(width: 380)
                        .background(HG.raised, in: RoundedRectangle(cornerRadius: 12))
                        .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(HG.rule, lineWidth: 1) }

                    MessageBox(prompt: "Message the agent", text: .constant(""), pictures: .constant([]), onSend: {}) {
                        choice
                        Text("Codex").type(.macNote).foregroundStyle(HG.muted)
                        Text("Harbor").type(.macNote).foregroundStyle(HG.muted)
                    } actions: {
                        SendButton(isFilled: false) {}
                    }
                    .environment(WindowModel())
                }
                .frame(width: 540)
                .padding(24)
                .macLook()
                .environment(app)
                try await renderFitting(
                    modeCard,
                    defaults: defaults,
                    settleMs: 120,
                    to: folder.appendingPathComponent("mode-popover.png")
                )
            }

            // Why Line Popover anchored over diff context
            if let client = app.client {
                let target = WhyLineTarget(
                    path: "/example/Harbor",
                    file: "Shipping/Delivery.swift",
                    line: 26,
                    sessionID: "0"
                )
                let whyCard = VStack(alignment: .leading, spacing: 12) {
                    DiffView(path: "Shipping/Delivery.swift", diff: ParityFixtures.sampleFileDiff)
                    HStack {
                        Spacer()
                        WhyLinePopover(
                            target: target,
                            client: client,
                            onOpenMessage: { _, _ in },
                            onUnsupported: {},
                            onClose: {}
                        )
                        .background(HG.raised, in: RoundedRectangle(cornerRadius: 12))
                        .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(HG.rule, lineWidth: 1) }
                    }
                }
                .frame(width: 620)
                .padding(24)
                .macLook()
                try await renderFitting(
                    whyCard,
                    defaults: defaults,
                    settleMs: 200,
                    to: folder.appendingPathComponent("why-line-popover.png")
                )
            }

            // About Window (440x480)
            try await renderWindow(
                AboutView().environment(app),
                width: 440, height: 480, defaults: defaults, settleMs: 120,
                to: folder.appendingPathComponent("about-window.png")
            )

            // Import Conversations Sheet (760x580)
            let importWin = WindowModel()
            try await renderWindow(
                ImportView().environment(app).environment(importWin),
                width: 760, height: 580, defaults: defaults, settleMs: 260,
                to: folder.appendingPathComponent("import-sheet.png")
            )

            // Separate Single-Session Window (860x700, isSingle == true, no sidebar)
            if let c0 = app.conversation("0") {
                c0.socket.pendingApprovals = []
            }
            let singleWin = WindowModel(session: "0")
            try await renderWindow(
                MainWindow(window: singleWin).environment(app),
                width: 860, height: 700, defaults: defaults, settleMs: 220,
                to: folder.appendingPathComponent("separate-session.png")
            )
        }
    }

    // MARK: - 4. Slingshot Gallery

    private func renderSlingshotGallery(into folder: URL) async throws {
        let (app, _, _) = try await makeIsolatedApp()
        let client = try XCTUnwrap(app.client)

        // 1. Slingshot ComputerCard approval prompt
        do {
            let sling = Slingshot(app: app)
            let conv = Conversation(id: "slingshot-approval", client: client, startedAt: nil)
            let sampleScreen = ZStack(alignment: .topLeading) {
                Color.white
                Text(verbatim: "Harbor Shipping Manifest").font(.headline).foregroundStyle(.black).offset(x: 18, y: 16)
                Text(verbatim: "$48.00 · Customs clearance").font(.subheadline).foregroundStyle(.black.opacity(0.75)).offset(x: 18, y: 44)
                Text(verbatim: "Send").font(.headline).foregroundStyle(.black)
                    .frame(width: 84, height: 28)
                    .background(Color(white: 0.9), in: RoundedRectangle(cornerRadius: 7))
                    .offset(x: 244, y: 84)
            }
            .frame(width: 350, height: 128)
            let previewRenderer = ImageRenderer(content: sampleScreen)
            previewRenderer.scale = 2
            conv.socket.examplePicture = previewRenderer.nsImage?.tiffRepresentation

            let approval = ApprovalRequest(
                id: "send-1",
                sessionID: conv.id,
                toolCallID: "call-1",
                toolName: "app_press",
                summary: "Press Send in Mail?",
                argumentsJSON: """
                {"kind":"step","title":"Press Send in Mail?","window":"Harbor Shipping Manifest",
                 "text":"This sends the customs manifest to the carrier.",
                 "picture":"example","frame":[0.68,0.63,0.26,0.25],
                 "fields":[{"name":"To","value":"dispatch@example.org"},{"name":"Amount","value":"$48.00"}],
                 "choices":[{"decision":"approve","words":"Go ahead"},{"decision":"reject","words":"Don't"}]}
                """
            )
            conv.socket.pendingApprovals = [approval]
            sling.show(
                try ParityFixtures.computerAbout(accessibilityGiven: true),
                isStarting: false,
                messages: [ChatMessage(id: "1", sessionID: conv.id, role: .user, content: "Send the Friday customs manifest.")],
                question: approval,
                in: conv
            )
            sling.ear.show(listening: true, words: "")
            try renderSlingshotView(
                SlingshotView(sling: sling, still: true).environment(app).environment(sling.window),
                to: folder.appendingPathComponent("approval.png")
            )
        }

        // 2. Slingshot waiting for Accessibility permission
        do {
            let sling = Slingshot(app: app)
            sling.show(
                try ParityFixtures.computerAbout(accessibilityGiven: false),
                isStarting: false,
                messages: []
            )
            sling.ear.show(listening: false, words: "")
            try renderSlingshotView(
                SlingshotView(sling: sling, still: true).environment(app).environment(sling.window),
                to: folder.appendingPathComponent("permission.png")
            )
        }

        // 3. Refreshed thinking.png with live status bar + pulsing dot
        do {
            let sling = Slingshot(app: app)
            let conv = Conversation(id: "slingshot-thinking", client: client, startedAt: nil)
            sling.show(
                try ParityFixtures.computerAbout(accessibilityGiven: true),
                isStarting: true,
                action: "",
                thinking: "Reading Shipping/Delivery.swift",
                messages: [
                    ChatMessage(
                        id: "1",
                        sessionID: conv.id,
                        role: .user,
                        content: "Check why Friday parcels in Boise roll over to Monday."
                    )
                ],
                in: conv
            )
            sling.ear.show(listening: true, words: "")
            try renderSlingshotView(
                SlingshotView(sling: sling, still: true).environment(app).environment(sling.window),
                to: folder.appendingPathComponent("thinking.png")
            )
        }
    }

    private func renderSlingshotView<V: View>(_ view: V, to url: URL) throws {
        let renderer = ImageRenderer(
            content: view
                .environment(\.colorScheme, .dark)
                .environment(\.displayScale, 2)
                .dynamicTypeSize(.large)
        )
        renderer.scale = 2
        let cgImage = try XCTUnwrap(renderer.cgImage)
        let rep = NSBitmapImageRep(cgImage: cgImage)
        XCTAssertEqual(rep.pixelsWide, 680)
        let png = try XCTUnwrap(rep.representation(using: .png, properties: [:]))
        try png.write(to: url, options: .atomic)
    }
}

// MARK: - Helper Views for Swatches, Settings Shell & Quick Question

private struct MenuBarIconSwatch: View {
    let isWaiting: Bool

    var body: some View {
        HStack(spacing: 24) {
            VStack(spacing: 8) {
                HStack(spacing: 14) {
                    Image(nsImage: MenuBarMark.image(isWaiting: isWaiting))
                        .renderingMode(.template)
                        .foregroundStyle(.white)
                        .frame(width: 24, height: 18)
                }
                .padding(.horizontal, 14)
                .frame(height: 28)
                .background(Color(white: 0.14), in: RoundedRectangle(cornerRadius: 7, style: .continuous))
                .overlay {
                    RoundedRectangle(cornerRadius: 7, style: .continuous)
                        .strokeBorder(HG.rule, lineWidth: 1)
                }
                Text("24 × 18 pt")
                    .type(.macMonoSmall)
                    .foregroundStyle(HG.muted)
                    .fixedSize()
            }

            HG.rule.frame(width: 1, height: 84)

            VStack(spacing: 8) {
                Image(nsImage: MenuBarMark.image(isWaiting: isWaiting))
                    .renderingMode(.template)
                    .resizable()
                    .interpolation(.high)
                    .aspectRatio(contentMode: .fit)
                    .foregroundStyle(.white)
                    .frame(width: 96, height: 72)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 10)
                    .background(Color.black, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .overlay {
                        RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .strokeBorder(HG.rule, lineWidth: 1)
                    }
                Text(isWaiting ? "4× vector (waiting dot)" : "4× vector (idle)")
                    .type(.macMonoSmall)
                    .foregroundStyle(HG.muted)
                    .fixedSize()
            }
        }
        .padding(20)
        .background(HG.background)
    }
}

/// Briefly runs `.active` scenePhase so `.task` loaders (`PlacesView`) populate state, then settles in
/// `.background` so `BlackHoleView` rasterizes via `BlackHoleView.bookPicture` offscreen.
private struct ParityWarmPhaseShell<Content: View>: View {
    @ViewBuilder let content: Content
    @State private var phase: ScenePhase = .active

    var body: some View {
        content
            .environment(\.scenePhase, phase)
            .task {
                try? await Task.sleep(for: .milliseconds(160))
                phase = .background
            }
    }
}

private struct ParitySettingsShell<Detail: View>: View {
    let pages: [SettingsPage]
    let chosen: SettingsPage
    @ViewBuilder let detail: Detail

    var body: some View {
        HStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 0) {
                ScrollViewReader { reader in
                    ScrollView {
                        VStack(alignment: .leading, spacing: 2) {
                            ForEach(pages) { item in
                                Button {} label: {
                                    Text(item.title)
                                        .type(item == chosen ? .macRowStrong : .macRow)
                                        .foregroundStyle(item == chosen ? HG.ink : HG.muted)
                                        .multilineTextAlignment(.leading)
                                        .fixedSize(horizontal: false, vertical: true)
                                        .padding(.horizontal, 10)
                                        .padding(.vertical, 4)
                                        .frame(maxWidth: .infinity, minHeight: 34, alignment: .leading)
                                        .background {
                                            RoundedRectangle(cornerRadius: 9)
                                                .fill(item == chosen ? HG.accentSoft : .clear)
                                        }
                                }
                                .buttonStyle(.row)
                                .id(item)
                            }
                        }
                        .padding(12)
                    }
                    .scrollBounceBehavior(.basedOnSize)
                    .onAppear { reader.scrollTo(chosen) }
                }
                if !AboutView.version.isEmpty {
                    Text(Copy.Screen.labelVersion(AboutView.version))
                        .type(.macNote)
                        .foregroundStyle(HG.dim)
                        .padding(.horizontal, 22)
                        .padding(.vertical, 10)
                }
            }
            .frame(width: 216)
            HG.rule.frame(width: 1)
            detail
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        }
        .frame(width: 780, height: 560)
        .macLook()
    }
}

/// Renders the exact QuickView geometry and typography with a populated synthetic Ask answer.
private struct ParityQuickQuestionSample: View {
    private let question = "Where are weekend delivery cutoffs rounded?"
    private let answer = """
    `Shipping/Delivery.swift` rounds weekend cutoffs inside `deliveryDay(_:destination:)`:

    ```swift
    var local = Calendar(identifier: .gregorian)
    local.timeZone = destination
    let cutoffHour = local.isDateInWeekend(orderDate) ? 15 : 17
    ```

    Orders placed after `cutoffHour` roll forward to the next business morning in the destination time zone.
    """

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 14) {
                Text(verbatim: question)
                    .type(.macBody)
                    .foregroundStyle(HG.ink)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.horizontal, 22)
            .padding(.vertical, 18)

            Rule()

            VStack(alignment: .leading, spacing: 12) {
                MessageText(text: answer)
            }
            .padding(22)
            .frame(maxWidth: .infinity, alignment: .leading)

            Rule()

            HStack {
                Text(Copy.Screen.labelInMakesNoChanges("Harbor"))
                    .type(.macNote)
                    .foregroundStyle(HG.dim)
                Spacer()
                Button(Copy.Screen.labelOpenInWindow, .outside) {}
                    .buttonStyle(.macQuiet())
            }
            .padding(.horizontal, 22)
            .frame(height: 38)
        }
        .frame(width: 620)
        .background(HG.raised)
        .macLook()
    }
}

private final class ParityVoicesHelper: VoicesHelper, @unchecked Sendable {
    let now: VoicesNow
    init(now: VoicesNow) { self.now = now }
    func fetchVoices(patience: TimeInterval) async throws -> VoicesNow { now }
    func chooseVoice(_ id: String, speed: Double) async throws -> VoicesNow { now }
    func downloadVoices() async throws -> VoicesNow { now }
    func stopVoiceDownload() async throws -> VoicesNow { now }
    func removeVoices() async throws -> VoicesNow { now }
    func fetchVoiceSample(_ id: String) async throws -> Data { Data() }
    func speak(_ text: String, small: Bool, patience: TimeInterval) async throws -> Data { Data() }
}

// MARK: - In-Memory URLProtocol Stub (Zero Socket / Disk IO)

private final class ParityStubURLProtocol: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) private static var handlers: [Int: (URLRequest) -> (Int, Data)] = [:]
    private static let lock = NSLock()

    static func register(port: Int, handler: @escaping (URLRequest) -> (Int, Data)) {
        lock.lock()
        handlers[port] = handler
        lock.unlock()
    }

    static func unregister(port: Int) {
        lock.lock()
        handlers.removeValue(forKey: port)
        lock.unlock()
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        guard let url = request.url else {
            client?.urlProtocol(self, didFailWithError: URLError(.badURL))
            return
        }
        Self.lock.lock()
        let handler = url.port.flatMap { Self.handlers[$0] } ?? Self.handlers.values.first
        Self.lock.unlock()

        let (statusCode, data) = handler?(request) ?? (200, Data("{}".utf8))
        let response = HTTPURLResponse(
            url: url,
            statusCode: statusCode,
            httpVersion: "HTTP/1.1",
            headerFields: ["Content-Type": "application/json"]
        )!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: data)
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}

// MARK: - 100% Synthetic Fixture Payloads

private enum ParityFixtures {
    static let now = Date(timeIntervalSince1970: 1_798_520_000)
    nonisolated(unsafe) static var pcHardwareMode = false
    nonisolated(unsafe) static var computerWorkActive = false

    static var agents: [AgentInfo] {
        let five: [ReasoningEffort] = [.low, .medium, .high, .xhigh, .max]
        let nowTS = Date().timeIntervalSince1970
        let claudeModels: [AgentInfo.Model] = [
            AgentInfo.Model(id: "default", name: "Its default", efforts: five, standsFor: "Opus 5.6"),
            AgentInfo.Model(id: "sonnet", name: "Sonnet 5.6", efforts: five, purpose: "Best for everyday coding"),
            AgentInfo.Model(id: "haiku", name: "Haiku 5.5", efforts: [], purpose: "Fastest for quick answers"),
        ]
        let claudeUsage: [AgentInfo.Usage] = [
            AgentInfo.Usage(name: "5 hours", used: 0.18, resetsAt: nowTS + 3.2 * 3600),
            AgentInfo.Usage(name: "Week", used: 0.41, resetsAt: nowTS + 70 * 3600),
        ]
        let claude = AgentInfo(
            id: "claude",
            name: "Claude Code",
            version: "1.4.2",
            models: claudeModels,
            defaultModel: "default",
            usage: claudeUsage,
            plan: "Max"
        )
        let claudeAccount = AgentInfo(
            id: "claude:harbor",
            name: "Claude Code",
            models: claudeModels,
            defaultModel: "sonnet",
            usage: [AgentInfo.Usage(name: "Week", used: 0.24, resetsAt: nowTS + 82 * 3600)],
            plan: "Team",
            kind: .account,
            parentID: "claude",
            label: "Harbor Logistics"
        )
        let codexModels: [AgentInfo.Model] = [
            AgentInfo.Model(id: "gpt-6.3-astra", name: "GPT-6.3-Astra", efforts: five, defaultEffort: .medium),
            AgentInfo.Model(id: "gpt-6.3-astra-mini", name: "GPT-6.3-Astra-Mini", efforts: five),
        ]
        let codexUsage: [AgentInfo.Usage] = [
            AgentInfo.Usage(name: "5 hours", used: 0.26, resetsAt: nowTS + 2.0 * 3600),
            AgentInfo.Usage(name: "Week", used: 0.56, resetsAt: nowTS + 96 * 3600),
        ]
        let codex = AgentInfo(
            id: "codex",
            name: "Codex",
            version: "0.48.0",
            models: codexModels,
            defaultModel: "gpt-6.3-astra",
            usage: codexUsage,
            plan: "Pro"
        )
        let antigravity = AgentInfo(
            id: "antigravity",
            name: "Antigravity",
            models: [
                AgentInfo.Model(id: "neon", name: "Gemini 4 Neon", efforts: [.low, .medium, .high]),
                AgentInfo.Model(id: "helium", name: "Gemini 4 Helium", efforts: [.low, .medium, .high]),
            ],
            defaultModel: "neon",
            usage: [AgentInfo.Usage(name: "Week", used: 0.64, resetsAt: nowTS + 54 * 3600)]
        )
        let customACP = AgentInfo(
            id: "acp:harbor-bot",
            name: "Harbor Reviewer",
            command: "harbor-acp serve",
            kind: .acp
        )
        let customEndpoint = AgentInfo(
            id: "endpoint:workstation",
            name: "Workstation vLLM",
            models: [AgentInfo.Model(id: "qwen3-coder-32b", name: "Qwen3 Coder 32B")],
            defaultModel: "qwen3-coder-32b",
            kind: .api,
            endpointProtocol: .openai,
            baseURL: "https://llm.harbor.example.org/v1",
            hasKey: true
        )
        return [claude, claudeAccount, codex, antigravity, customACP, customEndpoint]
    }

    static var macModels: [ModelInfo] {
        [
            ModelInfo(
                id: "m1",
                displayName: "Qwen3 Coder Next 80B",
                architecture: "qwen3",
                paramsLabel: "80B",
                quantFormat: "MLX 4-bit",
                sizeBytes: 45_100_000_000,
                loaded: true,
                fitsInMemory: true,
                contextMax: 262_144,
                contextAuto: 65_536,
                contextPossible: 262_144,
                contextMemory: [
                    ContextMemory(tokens: 32_768, bytes: 47_000_000_000),
                    ContextMemory(tokens: 65_536, bytes: 50_000_000_000),
                    ContextMemory(tokens: 131_072, bytes: 56_000_000_000),
                    ContextMemory(tokens: 262_144, bytes: 68_000_000_000),
                ],
                state: .loaded,
                engine: "mlx",
                usesTools: true,
                thinks: true,
                contextLength: 65_536,
                memoryBytes: 48_400_000_000,
                fit: .yes,
                folder: "/example/Models/Qwen3-Coder-Next-80B-MLX-4bit",
                publisher: "Qwen",
                repo: "mlx-community/Qwen3-Coder-Next-80B-4bit",
                helper: ModelHelper(
                    state: .there,
                    used: true,
                    sizeBytes: 1_800_000_000,
                    line: "Qwen3 Coder Draft 1.5B speeds up generation"
                )
            ),
            ModelInfo(
                id: "m2",
                displayName: "Gemma 4 Vision 31B",
                architecture: "gemma4",
                paramsLabel: "31B",
                quantFormat: "MLX 4-bit",
                sizeBytes: 18_400_000_000,
                loaded: false,
                isVision: true,
                fitsInMemory: true,
                contextMax: 131_072,
                contextAuto: 65_536,
                contextPossible: 131_072,
                state: .ready,
                engine: "mlx",
                fit: .yes,
                folder: "/example/Models/Gemma-4-31B"
            ),
            ModelInfo(
                id: "m3",
                displayName: "Devstral 2 24B",
                architecture: "mistral",
                paramsLabel: "24B",
                quantFormat: "MLX 4-bit",
                sizeBytes: 14_200_000_000,
                loaded: false,
                fitsInMemory: true,
                contextMax: 131_072,
                contextAuto: 32_768,
                contextPossible: 131_072,
                state: .ready,
                engine: "mlx",
                fit: .yes,
                folder: "/example/Models/Devstral-2-24B"
            ),
            ModelInfo(
                id: "m4",
                displayName: "DeepSeek V4 380B",
                architecture: "deepseek",
                paramsLabel: "380B",
                quantFormat: "MLX 4-bit",
                sizeBytes: 214_000_000_000,
                loaded: false,
                fitsInMemory: false,
                state: .tooLarge,
                line: "Needs 220 GB memory",
                fit: .no
            ),
        ]
    }

    static var pcModels: [ModelInfo] {
        [
            ModelInfo(
                id: "pc-m1",
                displayName: "Qwen3 Coder 32B",
                architecture: "qwen3",
                paramsLabel: "32B",
                quantFormat: "GGUF Q4_K_M",
                sizeBytes: 14_800_000_000,
                loaded: true,
                fitsInMemory: true,
                contextMax: 131_072,
                contextAuto: 65_536,
                contextPossible: 131_072,
                state: .loaded,
                engine: "llama_cpp",
                usesTools: true,
                thinks: true,
                contextLength: 65_536,
                memoryBytes: 14_800_000_000,
                fit: .yes,
                folder: "/example/Models/Qwen3-Coder-32B-Q4_K_M.gguf"
            ),
            ModelInfo(
                id: "pc-m2",
                displayName: "Gemma 4 Vision 27B",
                architecture: "gemma4",
                paramsLabel: "27B",
                quantFormat: "GGUF Q4_K_M",
                sizeBytes: 16_200_000_000,
                loaded: false,
                isVision: true,
                fitsInMemory: true,
                state: .ready,
                engine: "llama_cpp",
                fit: .yes
            ),
            ModelInfo(
                id: "pc-m3",
                displayName: "Devstral 2 24B",
                architecture: "mistral",
                paramsLabel: "24B",
                quantFormat: "GGUF Q4_K_M",
                sizeBytes: 14_100_000_000,
                loaded: false,
                fitsInMemory: true,
                state: .ready,
                engine: "llama_cpp",
                fit: .yes
            ),
            ModelInfo(
                id: "pc-m4",
                displayName: "Llama 4 Maverick 120B",
                architecture: "llama4",
                paramsLabel: "120B",
                quantFormat: "GGUF Q4_K_M",
                sizeBytes: 68_000_000_000,
                loaded: false,
                fitsInMemory: false,
                state: .tooLarge,
                line: "Exceeds 24 GB VRAM (runs partially on CPU RAM)",
                fit: .no
            ),
        ]
    }

    static func modelPlaces(pcHardware: Bool) -> [ModelPlace] {
        [
            ModelPlace(
                path: "/example/Models",
                name: "Models",
                kind: .own,
                state: .there,
                models: 3
            ),
            ModelPlace(
                path: "/example/SharedWeights",
                name: pcHardware ? "NVMe Weights" : "External SSD",
                kind: .added,
                state: .there,
                models: 1
            ),
        ]
    }

    static var pairedPhones: [PairedPhone] {
        [
            PairedPhone(
                id: "phone-1",
                name: "Ada iPhone",
                model: "iPhone17,1",
                app: "0.2.0",
                pairedAt: "2026-12-20T10:00:00Z",
                lastSeen: "2026-12-28T18:44:00Z",
                connected: true,
                route: "lan",
                hasPush: true,
                rights: "all",
                allowTerminal: true,
                supportsTerminal: true
            ),
            PairedPhone(
                id: "phone-2",
                name: "Harbor iPad",
                model: "iPad16,3",
                app: "0.2.0",
                pairedAt: "2026-12-21T14:30:00Z",
                lastSeen: "2026-12-28T15:10:00Z",
                connected: false,
                route: "relay",
                hasPush: true,
                rights: "answer",
                allowTerminal: false,
                supportsTerminal: true
            ),
        ]
    }

    static var suggestedModelOffers: [ModelOffer] {
        [
            ModelOffer(
                repo: "mlx-community/Qwen3-Coder-Next-80B-4bit",
                displayName: "Qwen3 Coder Next 80B",
                publisher: "Qwen",
                architecture: "qwen3",
                paramsLabel: "80B",
                engine: "mlx",
                variant: "4-bit",
                quantFormat: "MLX 4-bit",
                sizeBytes: 45_100_000_000,
                fit: .yes,
                contextAuto: 65_536,
                usesTools: true,
                thinks: true,
                licence: "Apache 2.0",
                have: .yes,
                modelID: "m1",
                note: "Strongest local coding and multi-file refactoring model for 128 GB unified memory."
            ),
            ModelOffer(
                repo: "mlx-community/Qwen3.5-Coder-32B-4bit",
                displayName: "Qwen3.5 Coder 32B",
                publisher: "Qwen",
                architecture: "qwen3",
                paramsLabel: "32B",
                engine: "mlx",
                variant: "4-bit",
                quantFormat: "MLX 4-bit",
                sizeBytes: 18_600_000_000,
                fit: .yes,
                contextAuto: 131_072,
                usesTools: true,
                thinks: true,
                licence: "Apache 2.0",
                roomLine: "Fits comfortably with 80 GB free for Xcode and Docker",
                note: "Fast agent loop with tool calling and speculative draft support."
            ),
            ModelOffer(
                repo: "mlx-community/Llama-4-Scout-17B-16E-4bit",
                displayName: "Llama 4 Scout 17B",
                publisher: "Meta",
                architecture: "llama4",
                paramsLabel: "17B MoE",
                engine: "mlx",
                variant: "4-bit",
                quantFormat: "MLX 4-bit",
                sizeBytes: 24_800_000_000,
                fit: .yes,
                contextAuto: 131_072,
                isVision: true,
                usesTools: true,
                thinks: false,
                licence: "Llama 4 Community",
                note: "Multimodal coding and UI screenshot inspection with long context."
            ),
            ModelOffer(
                repo: "mlx-community/DeepSeek-R1-Distill-32B-4bit",
                displayName: "DeepSeek R1 Distill 32B",
                publisher: "DeepSeek",
                architecture: "qwen2",
                paramsLabel: "32B",
                engine: "mlx",
                variant: "4-bit",
                quantFormat: "MLX 4-bit",
                sizeBytes: 18_900_000_000,
                fit: .yes,
                contextAuto: 65_536,
                usesTools: true,
                thinks: true,
                licence: "MIT",
                note: "Deep step-by-step reasoning for tricky algorithm and concurrency bugs."
            ),
        ]
    }

    static func serverStatus(pcHardware: Bool) throws -> ServerStatus {
        let json: String
        if pcHardware {
            json = """
            {
              "server_id": "workstation",
              "hostname": "Workstation",
              "os": "windows",
              "arch": "x86_64",
              "bypass_modes": true,
              "work_without_project": true,
              "starts_agents_early": true,
              "starts_live": true,
              "takes_files": true,
              "lan_url": "http://192.0.2.40:9100",
              "wormhole_connected": true,
              "lm_studio_online": false,
              "loaded_models": ["pc-m1"],
              "default_workspace": "/example/Harbor",
              "memory_total_gb": 64.0,
              "memory_used_gb": 22.0,
              "memory_available_gb": 42.0,
              "swap_used_gb": 0.0,
              "model_memory_gb": 1.6,
              "push_ready": true,
              "push_devices": 2,
              "hardware": {
                "os": "windows",
                "os_name": "Windows 11 Pro",
                "arch": "x86_64",
                "cpu": "AMD Ryzen 9 9950X",
                "memory_unified": false,
                "memory_total_gb": 64.0,
                "memory_used_gb": 22.0,
                "memory_available_gb": 42.0,
                "gpu_name": "NVIDIA GeForce RTX 4090",
                "gpu_vendor": "nvidia",
                "gpu_backend": "cuda",
                "gpu_count": 1,
                "gpu_memory_total_gb": 24.0,
                "gpu_memory_used_gb": 14.8,
                "gpu_memory_available_gb": 9.2
              },
              "model": {
                "model_id": "pc-m1",
                "display_name": "Qwen3 Coder 32B",
                "engine": "llama_cpp",
                "state": "loaded",
                "memory_bytes": 14800000000,
                "write_per_second": 94.2,
                "context_length": 65536
              }
            }
            """
        } else {
            json = """
            {
              "server_id": "studio",
              "hostname": "Studio",
              "os": "darwin",
              "arch": "arm64",
              "bypass_modes": true,
              "work_without_project": true,
              "starts_agents_early": true,
              "starts_live": true,
              "takes_files": true,
              "lan_url": "http://192.0.2.24:9100",
              "wormhole_connected": true,
              "lm_studio_online": false,
              "loaded_models": ["m1"],
              "default_workspace": "/example/Harbor",
              "memory_total_gb": 128.0,
              "memory_used_gb": 97.0,
              "memory_available_gb": 31.0,
              "swap_used_gb": 0.0,
              "model_memory_gb": 45.1,
              "push_ready": true,
              "push_devices": 2,
              "hardware": {
                "os": "darwin",
                "os_name": "macOS 15",
                "arch": "arm64",
                "cpu": "Apple M4 Max",
                "memory_unified": true,
                "memory_total_gb": 128.0,
                "memory_used_gb": 97.0,
                "memory_available_gb": 31.0,
                "gpu_name": "Apple M4 Max (40-core GPU)",
                "gpu_vendor": "apple",
                "gpu_backend": "metal",
                "gpu_count": 1
              },
              "model": {
                "model_id": "m1",
                "display_name": "Qwen3 Coder Next 80B",
                "engine": "mlx",
                "state": "loaded",
                "memory_bytes": 48400000000,
                "write_per_second": 48.5,
                "context_length": 65536
              }
            }
            """
        }
        return try JSONDecoder().decode(ServerStatus.self, from: Data(json.utf8))
    }

    static func workersResponse() throws -> WorkersResponse {
        let nowTS = Date().timeIntervalSince1970
        let json = """
        {
          "agents": [
            {
              "id": "claude",
              "name": "Claude Code",
              "outlook": {"left": 0.59, "to_come": 0.65, "resets_at": \(nowTS + 70 * 3600), "seen_at": \(nowTS - 120)},
              "record": {"sessions": 28, "landed": 24, "median_minutes": 4.2, "median_rounds": 1.3, "undone": 0},
              "cost": {"tokens": 4820000, "estimated_usd": 18.40, "sessions": 28}
            },
            {
              "id": "codex",
              "name": "Codex",
              "outlook": {"left": 0.44, "to_come": 0.55, "resets_at": \(nowTS + 96 * 3600), "seen_at": \(nowTS - 90)},
              "record": {"sessions": 19, "landed": 17, "median_minutes": 3.1, "median_rounds": 1.1, "undone": 0},
              "cost": {"tokens": 3150000, "estimated_usd": 12.10, "sessions": 19}
            }
          ],
          "settings": {
            "auto_route": true,
            "suggest_local_when_low": true,
            "fallback_order": ["claude", "codex", "local"],
            "guards": {
              "same_error_limit": 3,
              "emptied_min_lines": 40,
              "emptied_min_bytes": 1024,
              "min_free_disk_gb": 5.0
            }
          }
        }
        """
        return try JSONDecoder().decode(WorkersResponse.self, from: Data(json.utf8))
    }

    static func sessions(includeExtras: Bool) throws -> [SessionSummary] {
        let rows: [(String, String, String, String, String, String, String)] = [
            ("0", "Harbor", "Delivery dates across time zones", "claude", "needs_you", "checks_failed", "One check failed"),
            ("1", "Harbor", "Track returned parcels", "codex", "working", "writing", "Editing Shipping/Returns.swift"),
            ("2", "Windward", "Fix chart legend on compact screens", "claude", "ready", "checked", "32 checks passed"),
            ("3", "FieldNotes", "Import historic station records", "codex", "needs_you", "clash", "Changes overlap in Shipping/Delivery.swift"),
            ("4", "Harbor", "Export customs manifest", "claude", "ready", "changed", "3 files changed"),
            ("5", "Windward", "Compare hourly barometer readings", "codex", "working", "checking", "Running WindwardTests"),
        ]
        let activeRows = includeExtras ? rows : Array(rows.prefix(4))
        var result: [SessionSummary] = []
        for row in activeRows {
            let base = """
            {
              "id": "\(row.0)",
              "title": "\(row.2)",
              "workspace_path": "/example/\(row.1)",
              "copy_of": "/example/\(row.1)",
              "branch": "hg/delivery-cutoff-\(row.0)",
              "agent_id": "\(row.3)",
              "model_id": "default",
              "created_at": "2026-12-28T14:00:00Z",
              "updated_at": "2026-12-28T18:45:00Z",
              "message_count": 8,
              "agent_mode": "agent",
              "sandbox_policy": "workspace",
              "auto_approve": false,
              "reasoning_effort": "medium",
              "context_length": 65536,
              "plan_steps": [
                {"title": "Find the local cutoff", "status": "done"},
                {"title": "Use destination calendar", "status": "done"},
                {"title": "Verify Friday evening parcels", "status": "in_progress"}
              ]
            }
            """
            var session = try JSONDecoder().decode(SessionSummary.self, from: Data(base.utf8))
            if row.0 == "0" {
                let workJSON = """
                {
                  "state": "needs_you",
                  "why": "checks_failed",
                  "line": "One check failed in `DeliveryTests`",
                  "checks": {"state": "failed", "name": "DeliveryTests", "passed": 83, "failed": 1, "first_failure": "Expected Friday in Boise, got Saturday"},
                  "changes": {"files": 2, "added": 18, "removed": 5, "open_files": 2, "commits": 2},
                  "main": {"state": "open", "branch": "main", "ahead": 2, "behind": 1, "lines": 23, "piece": "piece-0"},
                  "request": {"number": 48, "url": "https://github.com/harbor-example/harbor/pull/48", "state": "open", "failed": 0},
                  "race": {"id": "race-1", "state": "ready"},
                  "next": {"do": "fix_checks", "title": "Fix failed check"},
                  "also": [{"do": "land", "title": "Merge into main"}]
                }
                """
                session.work = try JSONDecoder().decode(Work.self, from: Data(workJSON.utf8))
            } else if row.0 == "3" {
                let clashWork = """
                {
                  "state": "needs_you",
                  "why": "clash",
                  "line": "Changes overlap with `main` in `Shipping/Delivery.swift`",
                  "clash": {
                    "state": "lines",
                    "with": [
                      {"title": "main", "files": ["Shipping/Delivery.swift", "Shipping/Cutoff.swift"], "kind": "lines", "is_main": true}
                    ]
                  },
                  "main": {"state": "open", "branch": "main", "ahead": 1, "behind": 2, "piece": "piece-3"},
                  "next": {"do": "fix_clash", "title": "Resolve overlap"}
                }
                """
                session.work = try JSONDecoder().decode(Work.self, from: Data(clashWork.utf8))
            } else {
                let workJSON = """
                {
                  "state": "\(row.4)",
                  "why": "\(row.5)",
                  "line": "\(row.6)",
                  "next": \(row.4 == "ready" ? #"{"do":"land","title":"Merge into main"}"# : "null")
                }
                """
                session.work = try JSONDecoder().decode(Work.self, from: Data(workJSON.utf8))
            }
            result.append(session)
        }
        return result
    }

    static func pendingWork() throws -> PendingWork {
        let json = """
        {
          "approvals": [],
          "questions": []
        }
        """
        return try JSONDecoder().decode(PendingWork.self, from: Data(json.utf8))
    }

    @MainActor
    static func populateConversation(_ conversation: Conversation) {
        conversation.socket.messages = [
            ChatMessage(
                id: "m1",
                sessionID: conversation.id,
                role: .user,
                content: "Use the destination time zone when computing Friday delivery cutoffs, and verify Boise, London, and Sydney."
            ),
            ChatMessage(
                id: "m2",
                sessionID: conversation.id,
                role: .assistant,
                content: """
                I updated `Shipping/Delivery.swift` so `deliveryDay` evaluates the 17:00 cutoff in the destination calendar instead of the host system time zone.

                | Destination | Before | After |
                | --- | --- | --- |
                | Boise | Saturday | Friday |
                | London | Friday | Friday |
                | Sydney | Monday | Monday |

                `DeliveryTests` caught one remaining weekend rollover assertion on line 57.
                """
            ),
        ]
    }

    static let sampleDiffText = """
    @@ -22,7 +22,9 @@
     struct DeliverySchedule {
         func deliveryDay(_ orderDate: Date, destination: TimeZone) -> Date {
    -        let local = Calendar.current
    -        let cutoffHour = 18
    +        var local = Calendar(identifier: .gregorian)
    +        local.timeZone = destination
    +        let cutoffHour = local.isDateInWeekend(orderDate) ? 15 : 17
    +        let day = local.startOfDay(for: orderDate)
             return CutoffMath.advance(from: day, hour: cutoffHour, in: local)
         }
     }
    """ + "\n"

    static var sampleFileDiff: FileDiff {
        FileDiff(sampleDiffText)
    }

    static func voicesNow() throws -> VoicesNow {
        let all = [
            ("af_heart", "Heart", "american", "woman"),
            ("af_bella", "Bella", "american", "woman"),
            ("af_nova", "Nova", "american", "woman"),
            ("am_michael", "Michael", "american", "man"),
            ("am_fenrir", "Fenrir", "american", "man"),
            ("bf_emma", "Emma", "british", "woman"),
            ("bm_george", "George", "british", "man"),
        ]
        .map { #"{"id":"\#($0.0)","name":"\#($0.1)","english":"\#($0.2)","person":"\#($0.3)"}"# }
        .joined(separator: ",")
        let json = """
        {
          "state": "ready",
          "voice": "af_heart",
          "speed": 1.0,
          "progress": 1.0,
          "download_bytes": 331293712,
          "kept_bytes": 167408264,
          "voices": [\(all)]
        }
        """
        return try JSONDecoder().decode(VoicesNow.self, from: Data(json.utf8))
    }

    static func computerAbout(accessibilityGiven: Bool) throws -> ComputerAbout {
        let json = """
        {
          "is_there": true,
          "is_on": true,
          "asks": "each",
          "permissions": [
            {
              "name": "accessibility",
              "is_given": \(accessibilityGiven),
              "is_needed": true,
              "title": "Use your apps",
              "text": "Allows agents to inspect windows and press controls in apps you approve."
            },
            {
              "name": "screen",
              "is_given": true,
              "is_needed": false,
              "title": "See their windows",
              "text": "Captures a preview of the target window before high-impact actions."
            }
          ]
        }
        """
        return try JSONDecoder().decode(ComputerAbout.self, from: Data(json.utf8))
    }

    static let activeComputerStateJSON = """
    {
      "live": true,
      "is_there": true,
      "is_on": true,
      "is_working": true,
      "now": "Filling customs total in Expenses",
      "app": {"id": "example.expenses", "name": "Expenses"},
      "work_list": {
        "words": "1 done, 2 left",
        "items": [
          {"text": "Read Friday parcel totals from Harbor", "state": "done"},
          {"text": "Enter customs manifest amount in Expenses", "state": "open"},
          {"text": "Save PDF receipt into /example/Harbor/Receipts", "state": "open"}
        ]
      },
      "steps": [
        {
          "app": {"id": "example.expenses", "name": "Expenses"},
          "action": "fill",
          "line": "Entered $48.00 in Customs Total",
          "status": "done"
        }
      ]
    }
    """

    @MainActor
    static func populateComputerUse(on socket: SessionSocket, app: AppModel) throws {
        let about = try computerAbout(accessibilityGiven: true)
        let state = try JSONDecoder().decode(ComputerState.self, from: Data(activeComputerStateJSON.utf8))
        socket.setComputerForTesting(about, state)

        let sampleWindow = ZStack(alignment: .topLeading) {
            Color.white
            Text(verbatim: "Expenses · April Manifest").font(.headline).foregroundStyle(.black).offset(x: 20, y: 18)
            Text(verbatim: "Amount: $48.00   To: finance@example.org").font(.subheadline).foregroundStyle(.black.opacity(0.8)).offset(x: 20, y: 50)
            Text(verbatim: "Send").font(.headline).foregroundStyle(.black)
                .frame(width: 88, height: 30)
                .background(Color(white: 0.9), in: RoundedRectangle(cornerRadius: 7))
                .offset(x: 280, y: 104)
        }
        .frame(width: 400, height: 154)
        let renderer = ImageRenderer(content: sampleWindow)
        renderer.scale = 2
        socket.examplePicture = renderer.nsImage?.tiffRepresentation

        let sendApproval = ApprovalRequest(
            id: "comp-send",
            sessionID: socket.sessionID,
            toolCallID: "tc-4",
            toolName: "app_press",
            summary: "Press Send in Expenses?",
            argumentsJSON: """
            {
              "kind": "step",
              "title": "Press Send in Expenses?",
              "window": "Expenses · April Manifest",
              "text": "This submits the manifest report to accounting.",
              "picture": "example",
              "frame": [0.69, 0.65, 0.24, 0.23],
              "fields": [
                {"name": "To", "value": "finance@example.org"},
                {"name": "Amount", "value": "$48.00"},
                {"name": "Subject", "value": "Harbor Friday Manifest"}
              ],
              "choices": [
                {"decision": "approve", "words": "Go ahead"},
                {"decision": "reject", "words": "Don't"}
              ]
            }
            """
        )
        socket.pendingApprovals = [sendApproval]
        app.activeApps = [ComputerActivity(session: socket.sessionID, name: "Expenses", now: "Press Send in Expenses?")]
    }

    static var sampleCheckpoint: ProjectCheckpoint {
        ProjectCheckpoint(
            id: "cp-1",
            title: "Before destination cutoff refactor",
            kind: .byHand,
            at: "2026-12-28T16:20:00Z",
            branch: "main",
            tree: "a4f91c2",
            files: 4
        )
    }

    static func sampleRuleDetail() throws -> RuleDetail {
        let spec = RuleSpec(
            id: "morning-delivery",
            name: "Morning delivery check",
            sentence: "Every weekday at 08:00, run DeliveryTests and summarize any timezone regressions",
            when: RuleWhen(kind: .schedule, days: RuleDay.weekdays, time: "08:00", zone: "UTC"),
            place: RuleWhere(projectPath: "/example/Harbor"),
            who: RuleWho(agent: "claude", model: "sonnet", effort: "medium")
        )
        return RuleDetail(
            id: "morning-delivery",
            spec: spec,
            projectPath: "/example/Harbor",
            filePath: ".hypergravity/rules/morning-delivery.toml",
            enabled: true,
            enabledHash: "7b8f91e",
            currentHash: "7b8f91e",
            nextDueAt: "2026-12-29T08:00:00Z"
        )
    }

    static func sampleRace() throws -> RaceComparison {
        let json = """
        {
          "id": "race-1",
          "project": "/example/Harbor",
          "base_commit": "a4f91c2",
          "recommended_session_id": "0",
          "why_recommended": "Codex passed all 84 checks with a smaller diff in Shipping/Delivery.swift.",
          "entries": [
            {
              "session_id": "0",
              "agent_id": "codex",
              "model_id": "gpt-6.3-astra",
              "checks_passed": 84,
              "checks_failed": 0,
              "files": 2,
              "added": 14,
              "removed": 4,
              "seconds": 95,
              "estimated_usd": 0.38,
              "copy_removed": false
            },
            {
              "session_id": "1",
              "agent_id": "claude",
              "model_id": "sonnet",
              "checks_passed": 83,
              "checks_failed": 1,
              "files": 3,
              "added": 29,
              "removed": 11,
              "seconds": 128,
              "estimated_usd": 0.54,
              "copy_removed": false
            }
          ]
        }
        """
        return try JSONDecoder().decode(RaceComparison.self, from: Data(json.utf8))
    }

    // MARK: - HTTP Stub Router

    static func respond(to request: URLRequest) -> (Int, Data) {
        let path = request.url?.path ?? "/"
        let method = (request.httpMethod ?? "GET").uppercased()

        func ok(_ json: String) -> (Int, Data) {
            (200, Data(json.utf8))
        }

        switch (method, path) {
        case ("GET", "/health"):
            return ok(#"{"status":"ok","server_id":"studio","app":"Hypergravity","hostname":"Studio","version":"0.2.0"}"#)

        case ("GET", "/api/settings"), ("PATCH", "/api/settings"):
            return ok("""
            {
              "version": "0.2.0",
              "started_by": "app",
              "port": 9100,
              "default_workspace": "/example/Harbor",
              "default_model": "m1",
              "lm_studio_url": "http://127.0.0.1:1234",
              "relay_enabled": true,
              "relay_connected": true,
              "check_finished_work": "ask"
            }
            """)

        case ("GET", "/api/status"):
            if let data = try? JSONEncoder().encode(serverStatus(pcHardware: pcHardwareMode)) {
                return (200, data)
            }
            return ok(#"{"hostname":"Studio","memory_total_gb":128,"memory_used_gb":97,"memory_available_gb":31}"#)

        case ("GET", "/api/models"):
            let models = pcHardwareMode ? pcModels : macModels
            let reply = ModelsResponse(
                models: models,
                places: modelPlaces(pcHardware: pcHardwareMode),
                engines: [pcHardwareMode ? "llama_cpp" : "mlx": EngineStatus(there: true)]
            )
            if let data = try? JSONEncoder().encode(reply) {
                return (200, data)
            }
            return ok(#"{"models":[],"places":[]}"#)

        case ("GET", "/api/models/suggested"), ("GET", "/api/models/search"):
            let reply = ModelOffersResponse(models: suggestedModelOffers)
            if let data = try? JSONEncoder().encode(reply) {
                return (200, data)
            }
            return ok(#"{"models":[]}"#)

        case ("GET", "/api/workers"):
            if let reply = try? workersResponse(),
               let data = try? JSONEncoder().encode(reply) {
                return (200, data)
            }
            return ok(#"{"agents":[]}"#)

        case ("GET", "/api/races/race-1"):
            if let race = try? sampleRace(),
               let data = try? JSONEncoder().encode(race) {
                return (200, data)
            }
            return ok(#"{"id":"race-1","entries":[]}"#)

        case ("GET", "/api/sessions/0/computer"):
            if computerWorkActive {
                return ok(activeComputerStateJSON)
            }
            return ok(#"{"is_there":true,"is_on":true,"is_working":false}"#)

        case ("GET", "/api/agents"):
            if let listData = try? JSONEncoder().encode(agents),
               let listText = String(data: listData, encoding: .utf8) {
                return ok(#"{"supports_management":true,"agents":\#(listText)}"#)
            }
            return ok(#"{"supports_management":true,"agents":[]}"#)

        case ("GET", "/api/mcp/external"), ("GET", "/api/agents/mcp"):
            return ok("""
            {
              "enabled": true,
              "connected_clients": 2,
              "url": "http://127.0.0.1:9100/mcp",
              "config_snippet": "{\\n  \\"mcpServers\\": {\\n    \\"hypergravity\\": {\\n      \\"url\\": \\"http://127.0.0.1:9100/mcp\\"\\n    }\\n  }\\n}"
            }
            """)

        case ("GET", "/api/devices"):
            return ok("""
            {
              "paired_before": true,
              "old_phone_here": false,
              "devices": [
                {
                  "id": "phone-1",
                  "kind": "phone",
                  "name": "Ada iPhone",
                  "model": "iPhone17,1",
                  "app": "0.2.0",
                  "paired_at": "2026-12-20T10:00:00Z",
                  "last_seen": "2026-12-28T18:44:00Z",
                  "connected": true,
                  "route": "lan",
                  "has_push": true,
                  "rights": "all",
                  "allow_terminal": true
                },
                {
                  "id": "phone-2",
                  "kind": "phone",
                  "name": "Harbor iPad",
                  "model": "iPad16,3",
                  "app": "0.2.0",
                  "paired_at": "2026-12-21T14:30:00Z",
                  "last_seen": "2026-12-28T15:10:00Z",
                  "connected": false,
                  "route": "relay",
                  "has_push": true,
                  "rights": "answer",
                  "allow_terminal": false
                }
              ]
            }
            """)

        case ("GET", "/api/places"):
            return ok("""
            {
              "places": [
                {
                  "id": "local",
                  "name": "Studio",
                  "kind": "local",
                  "state": "ready",
                  "is_local": true,
                  "os": "darwin",
                  "arch": "arm64"
                },
                {
                  "id": "workstation",
                  "name": "Workstation",
                  "kind": "mac",
                  "state": "ready",
                  "route": "lan",
                  "os": "windows",
                  "arch": "x86_64",
                  "helper_version": "0.2.0",
                  "models": [{"id": "pc-m1", "name": "Qwen3 Coder 32B (RTX 4090)", "loaded": true}]
                },
                {
                  "id": "buildbox",
                  "name": "Buildbox",
                  "kind": "ssh",
                  "state": "ready",
                  "host": "buildbox.harbor.example.org",
                  "os": "linux",
                  "arch": "x86_64",
                  "helper_version": "0.2.0",
                  "models": []
                },
                {
                  "id": "field-mac",
                  "name": "Field MacBook",
                  "kind": "mac",
                  "state": "offline",
                  "route": "relay",
                  "os": "darwin",
                  "arch": "arm64",
                  "models": []
                }
              ]
            }
            """)

        case ("GET", "/api/guests"):
            return ok("""
            {
              "links": [
                {
                  "id": "guest-1",
                  "session_id": "0",
                  "session_title": "Delivery dates across time zones",
                  "expires_at": "2027-01-05T18:00:00Z",
                  "waiting_suggestions": 2,
                  "revoked": false
                }
              ]
            }
            """)

        case ("GET", "/api/doctor"):
            return ok("""
            [
              {"text": "Helper database and write-ahead log healthy", "result": "fine"},
              {"text": "Git 2.47 and ripgrep available in PATH", "result": "fine"},
              {"text": "2 stale worktree state snapshots can be packed", "result": "attention", "action": "kept"}
            ]
            """)

        case ("GET", "/api/storage"):
            return ok("""
            {
              "conversations": 48200000,
              "kept": 128400000,
              "projects": [
                {
                  "path": "/example/Harbor",
                  "checkpoints": 342000000,
                  "copies": {
                    "copy_count": 3,
                    "total_bytes": 6420000000,
                    "clearable_bytes": 2840000000,
                    "folders": [
                      {"copy": "Harbor", "path": ".build", "bytes": 2840000000, "safe": true},
                      {"copy": "Delivery dates", "path": "DerivedData", "bytes": 1120000000, "safe": true}
                    ]
                  }
                }
              ]
            }
            """)

        case ("GET", "/api/models/settings"):
            return ok("""
            {
              "folder": "/example/Models",
              "default_folder": "/example/Models",
              "idle_minutes": 30,
              "keep_read_gb": 20,
              "use_helper_models": true,
              "run_with": "own"
            }
            """)

        case ("GET", "/api/models/loading"):
            return ok(#"{"loading":null}"#)

        case ("GET", "/api/models/downloads"):
            return ok(#"{"downloads":[]}"#)

        case ("GET", "/api/computer"):
            return ok("""
            {
              "is_there": true,
              "is_on": true,
              "asks": "each",
              "permissions": [
                {
                  "name": "accessibility",
                  "is_given": true,
                  "is_needed": true,
                  "title": "Use your apps",
                  "text": "Allows agents to read windows and click buttons in apps you approve."
                },
                {
                  "name": "screen",
                  "is_given": true,
                  "is_needed": false,
                  "title": "See their windows",
                  "text": "Captures a window preview before sending or submitting forms."
                }
              ]
            }
            """)

        case ("GET", "/api/computer/grants"):
            return ok("""
            {
              "grants": [
                {
                  "owner": "0",
                  "project": "/example/Harbor",
                  "title": "Delivery dates across time zones",
                  "allowed": {"what": "example.expenses", "line": "Expenses", "kind": "app", "until": "session"}
                },
                {
                  "owner": "/example/Harbor",
                  "project": "/example/Harbor",
                  "title": "",
                  "allowed": {"what": "example.notes", "line": "Notes", "kind": "app", "until": "project"}
                }
              ]
            }
            """)

        case ("GET", "/api/computer/learned"):
            return ok("""
            {
              "learned": [
                {
                  "id": "learn-1",
                  "app": "Expenses",
                  "saved": 1798400000,
                  "steps": ["Open Manifests", "Fill Customs Total", "Export PDF Receipt"]
                }
              ]
            }
            """)

        case ("GET", "/api/hosts"):
            return ok("""
            {
              "hosts": [
                {
                  "id": "github",
                  "name": "GitHub",
                  "priority": 10,
                  "supports_issues": true,
                  "supports_pull_requests": true,
                  "auth_kind": "cli",
                  "auth_state": "signed_in",
                  "signed_in": true,
                  "account": "ada-harbor",
                  "accounts": ["ada-harbor"],
                  "cli": "gh"
                },
                {
                  "id": "linear",
                  "name": "Linear",
                  "priority": 20,
                  "supports_issues": true,
                  "supports_pull_requests": false,
                  "auth_kind": "token",
                  "auth_state": "signed_in",
                  "signed_in": true,
                  "account": "ada@example.org",
                  "has_token": true,
                  "url": "https://linear.app"
                },
                {
                  "id": "gitlab",
                  "name": "GitLab",
                  "priority": 30,
                  "supports_issues": true,
                  "supports_pull_requests": true,
                  "auth_kind": "cli",
                  "auth_state": "signed_out",
                  "signed_in": false,
                  "cli": "glab",
                  "sign_in_command": "glab auth login"
                },
                {
                  "id": "jira",
                  "name": "Jira",
                  "priority": 40,
                  "supports_issues": true,
                  "supports_pull_requests": false,
                  "auth_kind": "token",
                  "auth_state": "signed_out",
                  "signed_in": false,
                  "has_token": false
                }
              ]
            }
            """)

        case ("GET", "/api/projects"):
            return ok("""
            {
              "projects": [
                {"path": "/example/Harbor", "name": "Harbor", "pinned": true, "archived": false, "needs_you": 1, "ready": 2, "working": 1, "done": 5, "updated_at": "2026-12-28T18:45:00Z"},
                {"path": "/example/Windward", "name": "Windward", "pinned": false, "archived": false, "needs_you": 0, "ready": 1, "working": 1, "done": 3, "updated_at": "2026-12-28T17:15:00Z"}
              ]
            }
            """)

        case ("GET", "/api/project"):
            return ok("""
            {
              "path": "/example/Harbor",
              "name": "Harbor",
              "has_git": true,
              "target": "main",
              "headline": "2 branches ready to merge, 1 session running checks",
              "detail": "main is clean at commit a4f91c2",
              "checks_by_itself": true,
              "lands_by": "merge",
              "takes_requests": true,
              "auto_trash_hours": 24,
              "strip_agent_names": true,
              "fetch_before_merge": true,
              "host": {"kind": "github", "cli": "gh", "signed_in": true, "account": "ada-harbor", "accounts": ["ada-harbor"]},
              "host_kind": "github",
              "host_account": "ada-harbor",
              "tracker_kind": "linear",
              "tracker_project": "HAR",
              "tracker_account": "ada@example.org",
              "tracker_url": "https://linear.app",
              "last_merge": {"commit": "a4f91c2", "title": "Normalize customs manifest weights", "author": "Ada", "at": "2026-12-28T15:10:00Z", "added": 42, "removed": 11},
              "pieces": [
                {
                  "id": "piece-0",
                  "kind": "folder",
                  "title": "Delivery dates across time zones",
                  "note": "2 commits ahead of main · 1 check failed",
                  "stage": "working",
                  "session": "0",
                  "agent": "Claude Code",
                  "branch": "hg/delivery-cutoff-0",
                  "folder": "/example/Harbor-copies/delivery-cutoff",
                  "commits": 2,
                  "open_files": 2
                },
                {
                  "id": "piece-4",
                  "kind": "folder",
                  "title": "Export customs manifest",
                  "note": "Ready to merge · 84 checks passed",
                  "stage": "committed",
                  "session": "4",
                  "agent": "Codex",
                  "branch": "hg/customs-manifest",
                  "folder": "/example/Harbor-copies/customs-manifest",
                  "commits": 3,
                  "open_files": 0
                }
              ],
              "programs": [
                {
                  "pid": 48210,
                  "started_at": "2026-12-28T18:10:00Z",
                  "seconds": 2100,
                  "name": "harbor-dev",
                  "command": "swift run harbor-server 8080",
                  "folder": "/example/Harbor",
                  "project": "/example/Harbor",
                  "ports": [8080],
                  "cpu": 2.4,
                  "memory": 148000000
                }
              ],
              "checks": [
                {
                  "id": "delivery",
                  "name": "DeliveryTests",
                  "command": "swift test DeliveryTests",
                  "is_chosen": true,
                  "result": {"state": "passed", "passed": 84, "failed": 0, "seconds": 8.4}
                },
                {
                  "id": "lint",
                  "name": "SwiftFormat",
                  "command": "swift format lint",
                  "is_chosen": true,
                  "result": {"state": "passed", "passed": 42, "failed": 0, "seconds": 1.6}
                }
              ],
              "merge_queue": {
                "batch_id": "batch-1",
                "auto_resolve": true,
                "eligible": [
                  {"session_id": "4", "title": "Export customs manifest", "why": "checked", "tip": "b82d41e", "tree": "f190c2a", "behind": 0},
                  {"session_id": "2", "title": "Validate weekend carrier rates", "why": "checked", "tip": "c91e52f", "tree": "d482a1b", "behind": 1}
                ],
                "items": [
                  {"session_id": "4", "title": "Export customs manifest", "place": 1, "step": "check", "line": "Running DeliveryTests on rebased tree"},
                  {"session_id": "2", "title": "Validate weekend carrier rates", "place": 2, "step": "wait", "line": "Waiting for Export customs manifest"}
                ]
              }
            }
            """)

        case ("GET", "/api/project/checkpoints"):
            return ok("""
            {
              "checkpoints": [
                {"id": "cp-1", "title": "Before destination cutoff refactor", "kind": "by_hand", "at": "2026-12-28T16:20:00Z", "branch": "main", "tree": "a4f91c2", "files": 4},
                {"id": "cp-2", "title": "Automatic snapshot before batch merge", "kind": "by_itself", "at": "2026-12-28T14:05:00Z", "branch": "main", "tree": "91c04ab", "files": 2}
              ]
            }
            """)

        case ("POST", "/api/project/checkpoints/cp-1/preview"):
            return ok("""
            {
              "changes": [
                {"path": "Shipping/Delivery.swift", "kind": "changed"},
                {"path": "Shipping/CutoffMath.swift", "kind": "changed"},
                {"path": "Tests/DeliveryTests.swift", "kind": "changed"},
                {"path": "Shipping/LegacyZoneTable.json", "kind": "created"}
              ],
              "cannot_restore": [],
              "branch_moved": false
            }
            """)

        case ("GET", "/api/project/actions"):
            return ok("""
            {
              "actions": [
                {
                  "id": "dev-server",
                  "name": "Run Harbor Server",
                  "command": "swift run harbor-server 8080",
                  "preview_url": "http://127.0.0.1:8080",
                  "trusted": true,
                  "trust_hash": "hash-1",
                  "running": {"pid": 48210, "started_at": "2026-12-28T18:10:00Z"}
                },
                {
                  "id": "seed-manifest",
                  "name": "Seed Sample Manifests",
                  "command": "swift run harbor-seed fixtures",
                  "trusted": true,
                  "trust_hash": "hash-2"
                }
              ]
            }
            """)

        case ("GET", "/api/project/space"):
            return ok("""
            {
              "copy_count": 3,
              "total_bytes": 6420000000,
              "clearable_bytes": 2840000000,
              "folders": [
                {"copy": "Harbor", "path": ".build", "bytes": 2840000000, "safe": true},
                {"copy": "Delivery dates", "path": "Sources/Shipping", "bytes": 840000000, "safe": false}
              ]
            }
            """)

        case ("GET", "/api/project/requests"):
            return ok("""
            {
              "requests": [
                {
                  "number": 48,
                  "title": "Use destination calendar for Friday delivery cutoffs",
                  "url": "https://github.com/harbor-example/harbor/pull/48",
                  "state": "open",
                  "is_draft": false,
                  "failed": 0,
                  "unresolved_comments": 1,
                  "base": "main",
                  "head_sha": "e4a91c2b8d10",
                  "author": "ada-harbor",
                  "host": "github",
                  "updated_at": "2026-12-28T18:40:00Z"
                },
                {
                  "number": 45,
                  "title": "Add customs tariff rounding for multi-parcel crates",
                  "url": "https://github.com/harbor-example/harbor/pull/45",
                  "state": "open",
                  "is_draft": false,
                  "failed": 0,
                  "unresolved_comments": 0,
                  "base": "main",
                  "head_sha": "c19f02a47b11",
                  "author": "ben-harbor",
                  "host": "github",
                  "updated_at": "2026-12-28T15:20:00Z"
                }
              ],
              "page": 1,
              "has_more": false
            }
            """)

        case ("GET", "/api/project/issues"):
            return ok("""
            {
              "tracker": "linear",
              "issues_enabled": true,
              "issues": [
                {
                  "key": "HAR-142",
                  "number": 142,
                  "title": "Friday orders after 17:00 local time slip past Monday dispatch",
                  "state": "open",
                  "labels": ["shipping", "timezone"],
                  "url": "https://linear.app/harbor-example/issue/HAR-142",
                  "body_excerpt": "Orders placed in Boise at 16:30 MST were compared against UTC."
                },
                {
                  "key": "HAR-138",
                  "number": 138,
                  "title": "Include customs harmonized code on consolidated pallet labels",
                  "state": "open",
                  "labels": ["customs"],
                  "url": "https://linear.app/harbor-example/issue/HAR-138",
                  "body_excerpt": "Carrier manifests need 6-digit HS codes per line item."
                }
              ],
              "page": 1,
              "has_more": false
            }
            """)

        case ("GET", "/api/project/piece"):
            return ok("""
            {
              "id": "piece-0",
              "state": "open",
              "branch": "hg/delivery-cutoff-0",
              "folder": "/example/Harbor-copies/delivery-cutoff",
              "files": 2,
              "added": 18,
              "removed": 5,
              "open_files": 2,
              "behind": 1,
              "clash": [],
              "commits": [
                {"commit": "e4a91c2", "title": "Evaluate delivery cutoff in destination calendar", "author": "Ada", "at": "2026-12-28T18:30:00Z", "added": 14, "removed": 4},
                {"commit": "b19d04a", "title": "Add Boise, London, and Sydney cutoff fixtures", "author": "Ada", "at": "2026-12-28T17:55:00Z", "added": 4, "removed": 1}
              ]
            }
            """)

        case ("GET", "/api/project/why-line"):
            return ok("""
            {
              "file": "Shipping/Delivery.swift",
              "line": 26,
              "kind": "step",
              "confidence": "exact",
              "is_held_back": false,
              "commit": "e4a91c2b8d10",
              "author": "Ada",
              "pull_request": 48,
              "date": "2026-12-28T18:30:00Z",
              "session": "0",
              "step": "step-2",
              "message_id": "m1",
              "message": "Use the destination time zone when computing Friday delivery cutoffs, and verify Boise, London, and Sydney.",
              "worker": "Claude Code · Sonnet 5.6",
              "note": "Written by Claude Code in Delivery dates across time zones"
            }
            """)

        case ("GET", "/api/tools"):
            return ok("""
            {
              "is_looking": false,
              "web": {
                "enabled": true,
                "provider": "duckduckgo",
                "has_secret": false,
                "allowed_domains": ["docs.swift.org", "developer.apple.com", "harbor.example.org"],
                "blocked_domains": []
              },
              "servers": [
                {
                  "id": "harbor-db",
                  "name": "Harbor Postgres Inspector",
                  "transport": "stdio",
                  "enabled": true,
                  "state": "ready",
                  "line": "Ready · 4 tools",
                  "command": "uvx",
                  "args": ["mcp-postgres", "readonly"],
                  "env_keys": ["HARBOR_DB_URL"],
                  "auth_kind": "env",
                  "has_secret": true,
                  "scope": "project",
                  "projects": ["/example/Harbor"],
                  "timeout_seconds": 30,
                  "tool_count": 4,
                  "process": {"pid": 51904, "rss": 64200000, "started_at": "2026-12-28T16:00:00Z"},
                  "agent_support": {"local": true, "claude": true, "codex": true, "antigravity": true}
                },
                {
                  "id": "carrier-rates",
                  "name": "Carrier Rates API",
                  "transport": "http",
                  "enabled": true,
                  "state": "ready",
                  "line": "Ready · 3 tools",
                  "url": "https://rates.harbor.example.org/mcp",
                  "header_name": "Authorization",
                  "auth_kind": "header",
                  "has_secret": true,
                  "scope": "global",
                  "projects": [],
                  "timeout_seconds": 30,
                  "tool_count": 3,
                  "agent_support": {"local": true, "claude": true, "codex": true, "antigravity": false}
                },
                {
                  "id": "linear-mcp",
                  "name": "Linear Workspace",
                  "transport": "http",
                  "enabled": true,
                  "state": "sign_in_needed",
                  "line": "Sign-in needed",
                  "url": "https://mcp.linear.app/sse",
                  "auth_kind": "oauth",
                  "has_secret": false,
                  "sign_in_on": ["mac"],
                  "scope": "global",
                  "projects": [],
                  "timeout_seconds": 30,
                  "tool_count": 0
                }
              ],
              "skills": [
                {
                  "id": "delivery-audit",
                  "name": "delivery-audit",
                  "description": "Audits carrier cutoff rules, holiday tables, and regional timezone conversions across Shipping modules.",
                  "path": "/example/Harbor/.hypergravity/skills/delivery-audit/SKILL.md",
                  "source": "project",
                  "scope": "project",
                  "projects": ["/example/Harbor"],
                  "enabled": true,
                  "is_hidden": false,
                  "is_shadowed": false,
                  "script_count": 2,
                  "cues": ["runs_scripts"]
                },
                {
                  "id": "customs-tariff",
                  "name": "customs-tariff",
                  "description": "Validates harmonized tariff codes and commercial invoice totals before manifest export.",
                  "path": "/example/Harbor/.hypergravity/skills/customs-tariff/SKILL.md",
                  "source": "project",
                  "scope": "project",
                  "projects": ["/example/Harbor"],
                  "enabled": true,
                  "is_hidden": false,
                  "is_shadowed": false,
                  "script_count": 1,
                  "cues": []
                }
              ],
              "skill_folders": [
                {"path": "/example/Harbor/.hypergravity/skills", "name": "Harbor Skills", "kind": "project", "skill_count": 2}
              ]
            }
            """)

        case ("GET", "/api/tools/servers/harbor-db"):
            return ok("""
            {
              "id": "harbor-db",
              "name": "Harbor Postgres Inspector",
              "transport": "stdio",
              "enabled": true,
              "state": "ready",
              "line": "Ready · 4 tools",
              "command": "uvx",
              "args": ["mcp-postgres", "readonly"],
              "env_keys": ["HARBOR_DB_URL"],
              "auth_kind": "env",
              "has_secret": true,
              "scope": "project",
              "projects": ["/example/Harbor"],
              "timeout_seconds": 30,
              "tool_count": 4,
              "process": {"pid": 51904, "rss": 64200000, "started_at": "2026-12-28T16:00:00Z"},
              "agent_support": {"local": true, "claude": true, "codex": true, "antigravity": true},
              "tools": [
                {
                  "name": "list_tables",
                  "description": "Lists database schemas, tables, and approximate row counts.",
                  "mode": "allow",
                  "enabled": true,
                  "annotations": {"read_only_hint": true}
                },
                {
                  "name": "query_shipments",
                  "description": "Runs a read-only SQL query against shipment and cutoff schedules.",
                  "mode": "ask",
                  "enabled": true,
                  "annotations": {"read_only_hint": true}
                },
                {
                  "name": "explain_plan",
                  "description": "Returns the execution plan for a candidate query without mutating rows.",
                  "mode": "allow",
                  "enabled": true,
                  "annotations": {"read_only_hint": true}
                },
                {
                  "name": "reset_staging_seed",
                  "description": "Resets local staging shipment rows back to baseline fixtures.",
                  "mode": "blocked",
                  "enabled": true,
                  "schema_changed": false
                }
              ]
            }
            """)

        case ("GET", "/api/tools/skills/delivery-audit"):
            return ok("""
            {
              "id": "delivery-audit",
              "name": "delivery-audit",
              "description": "Audits carrier cutoff rules, holiday tables, and regional timezone conversions across Shipping modules.",
              "path": "/example/Harbor/.hypergravity/skills/delivery-audit/SKILL.md",
              "source": "project",
              "scope": "project",
              "projects": ["/example/Harbor"],
              "enabled": true,
              "is_hidden": false,
              "is_shadowed": false,
              "script_count": 2,
              "cues": ["runs_scripts"],
              "body": "# Delivery Audit Skill\\n\\n1. Inspect `Shipping/Delivery.swift` for host-timezone leaks (`Calendar.current` without explicit `timeZone`).\\n2. Run `swift test DeliveryTests` across UTC-7, UTC+0, and UTC+11 fixtures.\\n3. Verify Friday evening dispatch rolls to the next business day in the destination city."
            }
            """)

        case ("GET", "/api/rules"):
            return ok("""
            {
              "paused_all": false,
              "disk_paused": false,
              "waiting": [
                {
                  "rule_id": "pr-triage",
                  "rule_name": "Triage failing PR checks",
                  "project_path": "/example/Harbor",
                  "kind": "approval",
                  "line": "Wants to post review summary on PR #48",
                  "step_run_id": "step-run-1",
                  "payload_sha256": "9f82c10e4a1b",
                  "at": "2026-12-28T18:35:00Z"
                }
              ],
              "rules": [
                {
                  "id": "morning-delivery",
                  "project_path": "/example/Harbor",
                  "file_path": ".hypergravity/rules/morning-delivery.toml",
                  "enabled": true,
                  "next_due_at": "2026-12-29T08:00:00Z",
                  "spec": {
                    "id": "morning-delivery",
                    "name": "Morning delivery check",
                    "sentence": "Every weekday at 08:00, run DeliveryTests and summarize any timezone regressions",
                    "when": {"kind": "schedule", "days": ["mon","tue","wed","thu","fri"], "time": "08:00", "zone": "UTC"},
                    "where": {"project_path": "/example/Harbor"},
                    "who": {"agent": "claude", "model": "sonnet", "effort": "medium"}
                  }
                },
                {
                  "id": "pr-triage",
                  "project_path": "/example/Harbor",
                  "file_path": ".hypergravity/rules/pr-triage.toml",
                  "enabled": true,
                  "spec": {
                    "id": "pr-triage",
                    "name": "Triage failing PR checks",
                    "sentence": "When a pull request check fails on GitHub, diagnose the failure in a clean copy",
                    "when": {"kind": "github", "events": ["pr_check_failed"]},
                    "where": {"project_path": "/example/Harbor"},
                    "who": {"agent": "codex", "model": "gpt-6.3-astra", "effort": "medium"}
                  }
                },
                {
                  "id": "windward-weekly",
                  "project_path": "/example/Windward",
                  "file_path": ".hypergravity/rules/windward-weekly.toml",
                  "enabled": false,
                  "paused_reason": "manual",
                  "spec": {
                    "id": "windward-weekly",
                    "name": "Weekly station calibration",
                    "sentence": "Every Monday at 09:00, compare station drift against NOAA reference tables",
                    "when": {"kind": "schedule", "days": ["mon"], "time": "09:00", "zone": "UTC"},
                    "where": {"project_path": "/example/Windward"},
                    "who": {"agent": "local", "model": "m1"}
                  }
                }
              ],
              "suggestions": [
                {
                  "id": "sug-1",
                  "source": "correction",
                  "status": "pending",
                  "project_path": "/example/Harbor",
                  "target": "agents_md",
                  "sentence": "Always inject an explicit destination TimeZone into Calendar rather than reading Calendar.current.",
                  "draft_content": "- Always inject an explicit destination `TimeZone` into `Calendar` rather than reading `Calendar.current`."
                }
              ]
            }
            """)

        case ("GET", "/api/night"):
            return ok("""
            {
              "shift": {
                "id": "shift-tonight",
                "state": "draft",
                "morning_hour": 7,
                "disk_floor_gb": 5.0,
                "only_when_idle": true,
                "task_count": 3
              },
              "power": {
                "can_start": true,
                "can_start_local": true,
                "max_parallel": 2,
                "summary": "AC power connected · 184 GB free disk · ready until 7:00 AM",
                "disk_free_gb": 184.0,
                "disk_floor_gb": 5.0,
                "power_source": "ac",
                "on_battery": false,
                "keep_awake_allowed": true,
                "thermal_state": "nominal"
              },
              "settings": {
                "morning_hour": 7,
                "disk_floor_gb": 5.0,
                "only_when_idle": true
              },
              "last_report": {
                "shift_id": "shift-prev",
                "is_unread": true,
                "ended_at": "2026-12-28T07:00:00Z",
                "ready_count": 2,
                "needs_you_count": 1,
                "not_done_count": 1,
                "estimated_usd": 1.84
              },
              "night_keep_awake": false,
              "queued_count": 3
            }
            """)

        case ("GET", "/api/night/plan"):
            return ok("""
            {
              "plan_hash": "plan-9182c4",
              "items": [
                {
                  "id": "nt-1",
                  "project": "/example/Harbor",
                  "project_name": "Harbor",
                  "title": "Add holiday cutoff fixtures for Tokyo, Zurich, and Vancouver",
                  "agent_id": "codex",
                  "agent_name": "Codex",
                  "fit": "fits",
                  "state": "queued",
                  "agent_mode": "agent",
                  "sandbox_policy": "workspace",
                  "auto_approve": true
                },
                {
                  "id": "nt-2",
                  "project": "/example/Harbor",
                  "project_name": "Harbor",
                  "title": "Benchmark manifest CSV export on 50,000 parcel rows",
                  "agent_id": "claude",
                  "agent_name": "Claude Code",
                  "fit": "fits",
                  "state": "queued",
                  "agent_mode": "agent",
                  "sandbox_policy": "workspace",
                  "auto_approve": true
                },
                {
                  "id": "nt-3",
                  "project": "/example/Windward",
                  "project_name": "Windward",
                  "title": "Audit compact chart axis labels at Accessibility XXL text size",
                  "agent_id": "local",
                  "agent_name": "Qwen3 Coder Next 80B",
                  "fit": "fits",
                  "state": "queued",
                  "agent_mode": "agent",
                  "sandbox_policy": "workspace",
                  "auto_approve": false
                }
              ]
            }
            """)

        case ("GET", "/api/night/report"):
            return ok("""
            {
              "shift_id": "shift-prev",
              "is_unread": true,
              "ended_at": "2026-12-28T07:00:00Z",
              "ready": [
                {"task_id": "r-1", "session_id": "4", "title": "Export customs manifest", "proof": "84 checks passed · 3 files changed"},
                {"task_id": "r-2", "session_id": "2", "title": "Fix chart legend on compact screens", "proof": "32 checks passed · 1 file changed"}
              ],
              "needs_you": [
                {"task_id": "ny-1", "session_id": "0", "title": "Delivery dates across time zones", "question": "Should Saturday drop-offs roll to Monday morning?", "why": "question"}
              ],
              "not_done": [
                {"task_id": "nd-1", "session_id": "3", "title": "Import historic station records", "reason": "Stopped when branch overlapped with main"}
              ],
              "cost": {
                "duration_seconds": 4380,
                "local_tasks": 1,
                "estimated_usd": 1.84,
                "by_agent": [
                  {"agent_id": "codex", "agent_name": "Codex", "tasks": 2, "estimated_usd": 1.12},
                  {"agent_id": "claude", "agent_name": "Claude Code", "tasks": 1, "estimated_usd": 0.72},
                  {"agent_id": "local", "agent_name": "This Mac", "tasks": 1, "estimated_usd": 0.0}
                ]
              }
            }
            """)

        case ("POST", "/api/night/report/seen"):
            return ok(#"{"ok":true}"#)

        case ("GET", "/api/week"):
            return ok("""
            {
              "in_main": {"sessions": 14, "commits": 31, "files": 48, "added": 1240, "removed": 390},
              "waiting": {
                "for_you_seconds": 1840,
                "for_agents_seconds": 2610,
                "top_blocker": {
                  "project": "/example/Harbor",
                  "command": "swift test DeliveryTests",
                  "count": 7,
                  "can_always_allow": true
                }
              },
              "caught": {
                "checks": [
                  {"check_name": "DeliveryTests", "failures": 5},
                  {"check_name": "SwiftFormat", "failures": 2}
                ],
                "guards": [
                  {"line": "Stopped 1 run after repeating the same compiler error 3 times"}
                ]
              },
              "rework": {
                "agents": [
                  {"agent_id": "claude", "agent_name": "Claude Code", "sessions": 18, "needed_fixes": 2},
                  {"agent_id": "codex", "agent_name": "Codex", "sessions": 14, "needed_fixes": 1}
                ]
              },
              "spend": {
                "agents": [
                  {"agent_id": "claude", "agent_name": "Claude Code", "sessions": 18, "tokens": 3840000, "estimated_usd": 14.60},
                  {"agent_id": "codex", "agent_name": "Codex", "sessions": 14, "tokens": 2410000, "estimated_usd": 9.20},
                  {"agent_id": "local", "agent_name": "This Mac", "sessions": 9, "tokens": 1950000, "estimated_usd": 0.0}
                ]
              }
            }
            """)

        case ("GET", "/api/decisions"):
            return ok("""
            {
              "count": 3,
              "estimated_seconds": 45,
              "items": [
                {
                  "session_id": "0",
                  "title": "Delivery dates across time zones",
                  "project": "Harbor",
                  "why": "question",
                  "line": "How should Saturday parcel drop-offs be scheduled?",
                  "question_id": "q-sat",
                  "options": [
                    "Roll forward to Monday 08:00 in destination zone",
                    "Keep Saturday cutoff at 12:00 local time",
                    "Ask carrier tariff table per region"
                  ],
                  "allow_custom": true,
                  "can_decide": true,
                  "proof": {
                    "kind": "question",
                    "text": "Shipping/Delivery.swift currently uses a 15:00 weekend cutoff for both Saturday and Sunday.",
                    "note": "Affects 3 test cases in DeliveryTests"
                  },
                  "order": 1
                },
                {
                  "session_id": "4",
                  "title": "Export customs manifest",
                  "project": "Harbor",
                  "why": "approval",
                  "line": "Run `swift test ManifestExportTests`",
                  "asks": {"kind": "approval", "id": "ap-1", "at_stake": false, "fits_banner": true},
                  "tool_name": "run_command",
                  "sandboxed": true,
                  "can_decide": true,
                  "proof": {
                    "kind": "command",
                    "text": "swift test ManifestExportTests"
                  },
                  "actions": [
                    {"do": "allow", "title": "Allow"},
                    {"do": "always_allow", "title": "Always allow in Harbor"},
                    {"do": "refuse", "title": "Refuse", "quiet": true}
                  ],
                  "order": 2
                },
                {
                  "title": "Triage failing PR checks",
                  "project": "Harbor",
                  "why": "rule_step",
                  "line": "Post diagnosis comment on PR #48",
                  "rule_id": "pr-triage",
                  "step_run_id": "step-run-1",
                  "payload_sha256": "9f82c10e4a1b",
                  "effect": "local_copy",
                  "can_decide": true,
                  "proof": {
                    "kind": "rule_step",
                    "text": "Summary ready for PR #48: Boise Friday 16:45 cutoff fixed in commit e4a91c2."
                  },
                  "actions": [
                    {"do": "allow", "title": "Allow once"},
                    {"do": "refuse", "title": "Deny", "quiet": true}
                  ],
                  "order": 3
                }
              ]
            }
            """)

        case ("GET", "/api/sessions/0/changes"):
            let escapedDiff = sampleDiffText
                .replacingOccurrences(of: "\\", with: "\\\\")
                .replacingOccurrences(of: "\"", with: "\\\"")
                .replacingOccurrences(of: "\n", with: "\\n")
            return ok("""
            {
              "is_git_repo": true,
              "branch": "hg/delivery-cutoff-0",
              "tree": "tree-e4a91c2",
              "files": [
                {
                  "path": "Shipping/Delivery.swift",
                  "status": "M",
                  "diff": "\(escapedDiff)",
                  "is_own": true,
                  "content_hash": "hash-deliv-1",
                  "is_fine": false,
                  "parts": [
                    {"id": "p1", "header": "@@ -22,7 +22,9 @@", "included": true, "content_hash": "hunk-1"}
                  ]
                },
                {
                  "path": "Tests/DeliveryTests.swift",
                  "status": "M",
                  "diff": "@@ -54,4 +54,5 @@\\n func testBoiseFridayCutoff() {\\n-    XCTAssertEqual(day, .saturday)\\n+    XCTAssertEqual(day, .friday)\\n+    XCTAssertEqual(zone.identifier, \\"America/Boise\\")\\n }\\n",
                  "is_own": true,
                  "content_hash": "hash-tests-1",
                  "is_fine": true,
                  "parts": []
                }
              ],
              "read_first": {
                "total": 18,
                "places": [
                  {"path": "Shipping/Delivery.swift", "first": 25, "last": 28, "reason": "Changes weekend cutoff hour from 18:00 to 15:00/17:00", "weight": 10}
                ]
              },
              "review": {
                "state": "done",
                "agent_id": "codex",
                "tree": "tree-e4a91c2",
                "is_stale": false,
                "summary": "Destination calendar injection looks solid. Verify whether Saturday afternoon drop-offs should use 15:00 or roll straight to Monday.",
                "notes": [
                  {
                    "path": "Shipping/Delivery.swift",
                    "line": 27,
                    "kind": "question",
                    "text": "Check if public holidays should share the 15:00 weekend cutoff."
                  }
                ]
              },
              "comments": [
                {
                  "id": "c-1",
                  "path": "Shipping/Delivery.swift",
                  "line": 26,
                  "side": "new",
                  "excerpt": "local.timeZone = destination",
                  "body": "Keep Gregorian explicit here so user locale settings never shift ISO week numbers.",
                  "created_at": "2026-12-28T18:42:00Z"
                }
              ]
            }
            """)

        case ("GET", "/api/sessions/0/git"):
            return ok("""
            {
              "is_repo": true,
              "branch": "hg/delivery-cutoff-0",
              "main_branch": "main",
              "has_commits": true,
              "remote": "github.com/harbor-example/harbor",
              "unpushed": 1,
              "ahead_of_main": 2,
              "behind": 1,
              "last_commit": "Evaluate delivery cutoff in destination calendar",
              "is_own_copy": true,
              "original_branch": "main",
              "ahead_of_original": 2,
              "can_open_pull_request": true,
              "pull_request": {
                "url": "https://github.com/harbor-example/harbor/pull/48",
                "number": 48,
                "state": "open",
                "title": "Use destination calendar for Friday delivery cutoffs"
              }
            }
            """)

        case ("GET", "/api/sessions/0/git/incoming"):
            return ok("""
            {
              "branch": "main",
              "before": "a4f91c2",
              "tip": "d108e4f",
              "count": 1
            }
            """)

        case ("GET", "/api/sessions/0/request"):
            return ok("""
            {
              "request": {
                "number": 48,
                "title": "Use destination calendar for Friday delivery cutoffs",
                "url": "https://github.com/harbor-example/harbor/pull/48",
                "state": "open",
                "is_draft": false,
                "failed": 0,
                "unresolved_comments": 1,
                "base": "main",
                "head_sha": "e4a91c2b8d10",
                "author": "ada-harbor",
                "host": "github",
                "updated_at": "2026-12-28T18:40:00Z"
              },
              "base": "main",
              "head_sha": "e4a91c2b8d10",
              "auto_merge": false,
              "watch_auto_fix": true,
              "watch_rounds": 1,
              "watch_stopped": false,
              "checks": [
                {"name": "build-and-test (macOS)", "state": "completed", "conclusion": "success", "workflow_name": "CI"},
                {"name": "delivery-timezone-matrix", "state": "completed", "conclusion": "success", "workflow_name": "CI"},
                {"name": "swift-format-lint", "state": "completed", "conclusion": "success", "workflow_name": "Lint"}
              ],
              "threads": [
                {
                  "id": "th-1",
                  "author": "ben-harbor",
                  "body": "Should we also clamp carrier pickup times when a regional holiday falls on Friday?",
                  "path": "Shipping/Delivery.swift",
                  "line": 27,
                  "at": "2026-12-28T18:36:00Z",
                  "resolved": false,
                  "outdated": false
                }
              ]
            }
            """)

        case ("GET", "/api/sessions/3/clash"):
            return ok("""
            {
              "places": [
                {
                  "id": 1,
                  "path": "Shipping/Delivery.swift",
                  "before": ["func deliveryDay(_ orderDate: Date, destination: TimeZone) -> Date {"],
                  "base": ["    let cutoffHour = 18"],
                  "first": ["    let cutoffHour = local.isDateInWeekend(orderDate) ? 15 : 17"],
                  "second": ["    let cutoffHour = CarrierSchedule.defaultCutoffHour(for: destination)"],
                  "after": ["    return CutoffMath.advance(from: day, hour: cutoffHour, in: local)"],
                  "first_start": 24,
                  "second_start": 24
                }
              ],
              "whole_files": ["Shipping/Cutoff.swift"]
            }
            """)

        case ("GET", "/api/imports"):
            return ok("""
            {
              "total": 4,
              "scanned_at": "2026-12-28T18:30:00Z",
              "is_scanning": false,
              "has_more": false,
              "offset": 0,
              "limit": 50,
              "sources": [
                {"id": "claude", "count": 2},
                {"id": "codex", "count": 1},
                {"id": "pi", "count": 1}
              ],
              "groups": [
                {
                  "project": "/example/Harbor",
                  "name": "Harbor",
                  "count": 3,
                  "items": [
                    {
                      "id": "imp-1",
                      "source": "claude",
                      "source_id": "conv_harbor_91a",
                      "title": "Refactor carrier zone cutoffs for international parcels",
                      "project": "/example/Harbor",
                      "project_name": "Harbor",
                      "updated_at": "2026-12-28T16:40:00Z",
                      "message_count": 18,
                      "resume_kind": "native",
                      "summary": "Extracted CutoffMath and added Boise/London/Sydney calendar fixtures."
                    },
                    {
                      "id": "imp-2",
                      "source": "codex",
                      "source_id": "thread_harbor_42b",
                      "title": "Generate harmonized customs manifest CSV headers",
                      "project": "/example/Harbor",
                      "project_name": "Harbor",
                      "updated_at": "2026-12-27T19:15:00Z",
                      "message_count": 11,
                      "resume_kind": "native",
                      "summary": "Added 6-digit HS code validation and pallet weight summaries."
                    },
                    {
                      "id": "imp-3",
                      "source": "pi",
                      "source_id": "pi_harbor_07",
                      "title": "Compare SQLite WAL checkpoint intervals under batch import",
                      "project": "/example/Harbor",
                      "project_name": "Harbor",
                      "updated_at": "2026-12-26T11:05:00Z",
                      "message_count": 9,
                      "resume_kind": "summary",
                      "summary": "Measured busy_timeout and page cache footprint across 50k parcel rows."
                    }
                  ]
                },
                {
                  "project": "/example/Windward",
                  "name": "Windward",
                  "count": 1,
                  "items": [
                    {
                      "id": "imp-4",
                      "source": "claude",
                      "source_id": "conv_windward_12c",
                      "title": "Fix barometer sparkline clipping on narrow widths",
                      "project": "/example/Windward",
                      "project_name": "Windward",
                      "updated_at": "2026-12-25T15:50:00Z",
                      "message_count": 14,
                      "resume_kind": "native",
                      "summary": "Adjusted chart legend wrapping and baseline alignment."
                    }
                  ]
                }
              ]
            }
            """)

        case ("GET", "/api/sessions/search"):
            return ok("""
            {
              "hits": [
                {
                  "session": {
                    "id": "0",
                    "title": "Delivery dates across time zones",
                    "workspace_path": "/example/Harbor",
                    "agent_id": "claude",
                    "model_id": "default",
                    "created_at": "2026-12-28T14:00:00Z",
                    "updated_at": "2026-12-28T18:45:00Z",
                    "message_count": 8
                  },
                  "match": {"field": "file", "text": "Shipping/Delivery.swift"}
                }
              ],
              "has_more": false
            }
            """)

        default:
            return ok("{}")
        }
    }
}
