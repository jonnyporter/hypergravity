import AppKit
import CoreSpotlight
import CoreText
import SwiftUI
import WidgetKit

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private let desk = Desk.shared
    private lazy var menu = MainMenu(desk: desk)
    private lazy var statusItem = StatusItem(desk: desk)
    private lazy var notifier = Notifier(desk: desk)
    private lazy var presence = Presence(desk: desk)
    private lazy var quick = QuickQuestion(app: desk.app)
    private lazy var slingshot = Slingshot(app: desk.app)
    private var iconAppearance: NSKeyValueObservation?
    private var isQuitting = false

    func applicationWillFinishLaunching(_ note: Notification) {
        // Signed copies must finish update recovery before touching helper data.
        if Bundle.main.object(forInfoDictionaryKey: "HGUpdateKeys") == nil { desk.app.start() }
        menu.install(in: .shared)
        UserDefaults.standard.register(defaults: ["NSQuitAlwaysKeepsWindows": false])
    }

    func applicationDidFinishLaunching(_ note: Notification) {
        if Bundle.main.object(forInfoDictionaryKey: "HGUpdateKeys") == nil {
            MacUpdates.shared.startBrowserChecks()
            start(login: isLoginLaunch)
            return
        }
        let login = isLoginLaunch
        Task {
            guard await MacUpdates.shared.begin(desk.app, offerMove: !login) else { exit(0) }
            start(login: login)
        }
    }

    private func start(login: Bool) {
        desk.app.start()
        NotificationCenter.default.addObserver(
            self, selector: #selector(languageChanged(_:)), name: AppLanguage.changed, object: nil
        )
        DeviceIcon.apply()
        iconAppearance = NSApp.observe(\.effectiveAppearance) { _, _ in
            Task { @MainActor in DeviceIcon.apply() }
        }
        notifier.start()
        presence.screenChanged = { [weak self] locked, asleep in self?.slingshot.screen(locked: locked, asleep: asleep) }
        presence.start()
        statusItem.follow()
        desk.onLeftAlone = { [weak self] in self?.statusItem.introduce() }
        desk.onCloseMenuBar = { [weak self] in self?.statusItem.close(animated: true) }
        quick.follow()
        slingshot.follow()
        desk.onSlingshot = { [weak self] in
            self?.statusItem.close(animated: true)
            self?.slingshot.toggle()
        }
        #if HG_TESTING
        Driver.shared.start(desk, quick)
        #else
        // Opened at login it stays in the menu bar, if it has a place there.
        switch LaunchPolicy.launchAction(
            isLoginLaunch: login,
            showsMenuBarItem: desk.app.preferences.showsMenuBarItem,
            hasWindows: !desk.windows.isEmpty
        ) {
        case .stayInMenuBar:
            desk.followDock()
        case .openMain:
            desk.openMain()
        case .none:
            break
        }
        // Once after the update to version 3, for a phone that has to scan the code again. Its person
        // only has to point it at this Mac.
        desk.app.onOldPhone = { [weak self] in
            guard let desk = self?.desk,
                  LaunchPolicy.shouldOfferPairingForOldPhone(hasShownNewCode: desk.app.preferences.hasShownNewCode) else { return }
            desk.app.preferences.hasShownNewCode = true
            desk.offerPairing()
        }
        #endif
    }

    @objc private func languageChanged(_ notification: Notification) {
        menu.install(in: .shared)
        desk.refreshWindowTitles()
        notifier.refreshCategories()
        WidgetCenter.shared.reloadAllTimelines()
        desk.app.refresh(all: true)
    }

    private var isLoginLaunch: Bool {
        guard let event = NSAppleEventManager.shared().currentAppleEvent, event.eventID == kAEOpenApplication else { return false }
        return event.paramDescriptor(forKeyword: keyAEPropData)?.enumCodeValue == keyAELaunchedAsLogInItem
    }

    func applicationShouldHandleReopen(_ application: NSApplication, hasVisibleWindows: Bool) -> Bool {
        if !hasVisibleWindows { desk.openMain() }
        return true
    }

    func applicationDidResignActive(_ note: Notification) { MessageDrafts.shared.flush() }

    func applicationShouldTerminateAfterLastWindowClosed(_ application: NSApplication) -> Bool { false }
    func applicationSupportsSecureRestorableState(_ application: NSApplication) -> Bool { true }

    private var opening: Task<Void, Never>?

    func application(_ application: NSApplication, open urls: [URL]) {
        guard let url = urls.first else { return }
        opening?.cancel()
        if url.isFileURL {
            if let folder = urls.first(where: DroppedFiles.isFolder) { desk.startNew(folder: folder.path) }
            return
        }
        guard let link = GlanceDeepLink.parse(url) else { return desk.linkProblem(GlanceCopy.linkInvalid) }
        opening = Task { await desk.follow(link) }
    }

    func application(
        _ application: NSApplication, continue activity: NSUserActivity,
        restorationHandler: @escaping ([any NSUserActivityRestoring]) -> Void
    ) -> Bool {
        guard activity.activityType == CSSearchableItemActionType,
              let id = activity.userInfo?[CSSearchableItemActivityIdentifier] as? String,
              case let .session(parsed, nil, nil) = GlanceDeepLink.parse("hypergravity://session/" + id),
              parsed == id else { return false }
        opening?.cancel()
        opening = Task { await desk.follow(.session(id: id)) }
        return true
    }

    func applicationDockMenu(_ application: NSApplication) -> NSMenu? {
        let menu = NSMenu()
        for session in desk.app.groups.waiting.prefix(5) {
            let item = NSMenuItem(title: session.title, action: #selector(openFromDock(_:)), keyEquivalent: "")
            item.representedObject = session.id
            item.target = self
            menu.addItem(item)
        }
        if !menu.items.isEmpty { menu.addItem(.separator()) }
        let new = NSMenuItem(title: Copy.Screen.labelNewSession, action: #selector(openFromDock(_:)), keyEquivalent: "")
        new.target = self
        menu.addItem(new)
        return menu
    }

    @objc private func openFromDock(_ item: NSMenuItem) {
        if let id = item.representedObject as? String { desk.show(id) } else { desk.startNew() }
    }

    // MARK: - Quitting

    func applicationShouldTerminate(_ application: NSApplication) -> NSApplication.TerminateReply {
        guard !isQuitting else { return .terminateLater }
        guard MacUpdates.shared.acceptedQuit || mayQuit() else { return .terminateCancel }
        MacUpdates.shared.stop()
        isQuitting = true
        Clipboard.takeBack()
        statusItem.close()
        slingshot.stop()
        Task {
            await slingshot.session.settled()
            await MessageDrafts.shared.finish()
            notifier.stop()
            await presence.stop()
            await desk.app.stop()
            await MacUpdates.shared.openInstalledCopy()
            application.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
    }

    /// Sessions end with the helper, so it asks. Not when the Mac shuts down, and not when the
    /// helper belongs to someone else and goes on.
    private func mayQuit() -> Bool {
        let busy = desk.app.busySessions
        guard !busy.isEmpty, desk.app.supervisor.running?.owner == .app, !isShuttingDown else { return true }
        #if HG_TESTING
        return true
        #else
        let alert = NSAlert()
        alert.messageText = busy.count == 1 ? Copy.Screen.labelIsnTDone("\(busy[0].title)") : Copy.Screen.labelSessionsArenTDone("\(busy.count)")
        alert.informativeText = Copy.Screen.labelQuittingStopsOngoingWorkAndYourPhone
        alert.addButton(withTitle: Copy.Screen.labelQuit)
        alert.addButton(withTitle: Copy.Screen.labelCancel)
        NSApplication.shared.activate()
        return alert.runModal() == .alertFirstButtonReturn
        #endif
    }

    private var isShuttingDown: Bool {
        guard let event = NSAppleEventManager.shared().currentAppleEvent, event.eventID == kAEQuitApplication else { return false }
        return event.attributeDescriptor(forKeyword: kAEQuitReason) != nil
    }
}
