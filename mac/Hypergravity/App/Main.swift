import AppKit
import CoreText
import SwiftUI

@main
enum Main {
    @MainActor private static let delegate = AppDelegate()

    @MainActor
    static func main() {
        let application = NSApplication.shared
        application.delegate = delegate
        #if HG_TESTING
        application.setActivationPolicy(.accessory)
        #else
        application.setActivationPolicy(.regular)
        #endif
        application.run()
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private let desk = Desk.shared
    private lazy var menu = MainMenu(desk: desk)
    private lazy var statusItem = StatusItem(desk: desk)
    private lazy var notifier = Notifier(desk: desk)
    private lazy var presence = Presence(desk: desk)
    private lazy var quick = QuickQuestion(app: desk.app)
    private var isQuitting = false

    func applicationWillFinishLaunching(_ note: Notification) {
        menu.install(in: .shared)
        UserDefaults.standard.register(defaults: ["NSQuitAlwaysKeepsWindows": false])
    }

    func applicationDidFinishLaunching(_ note: Notification) {
        notifier.start()
        presence.start()
        desk.app.start()
        statusItem.follow()
        desk.onLeftAlone = { [weak self] in self?.statusItem.introduce() }
        quick.follow()
        #if HG_TESTING
        Driver.shared.start(desk, quick)
        #else
        // Opened at login it stays in the menu bar, if it has a place there.
        switch LaunchPolicy.launchAction(
            isLoginLaunch: isLoginLaunch,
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

    private var isLoginLaunch: Bool {
        guard let event = NSAppleEventManager.shared().currentAppleEvent, event.eventID == kAEOpenApplication else { return false }
        return event.paramDescriptor(forKeyword: keyAEPropData)?.enumCodeValue == keyAELaunchedAsLogInItem
    }

    func applicationShouldHandleReopen(_ application: NSApplication, hasVisibleWindows: Bool) -> Bool {
        if !hasVisibleWindows { desk.openMain() }
        return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ application: NSApplication) -> Bool { false }
    func applicationSupportsSecureRestorableState(_ application: NSApplication) -> Bool { true }

    /// Opens a `hypergravity://project?path=` link, or starts a session in a dropped folder.
    func application(_ application: NSApplication, open urls: [URL]) {
        if let projectPath = urls.lazy.compactMap(ProjectURL.path(from:)).first {
            desk.showProject(projectPath)
            return
        }
        if let folder = urls.first(where: DroppedFiles.isFolder) { desk.startNew(folder: folder.path) }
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
        let new = NSMenuItem(title: "New session", action: #selector(openFromDock(_:)), keyEquivalent: "")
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
        guard mayQuit() else { return .terminateCancel }
        isQuitting = true
        Clipboard.takeBack()
        statusItem.close()
        Task {
            notifier.stop()
            await presence.stop()
            await desk.app.stop()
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
        alert.messageText = busy.count == 1 ? "“\(busy[0].title)” isn’t done" : "\(busy.count) sessions aren’t done"
        alert.informativeText = "Quitting stops ongoing work, and your phone can’t reach this Mac until you reopen Hypergravity. Messages and file changes so far are kept."
        alert.addButton(withTitle: "Quit")
        alert.addButton(withTitle: "Cancel")
        NSApplication.shared.activate()
        return alert.runModal() == .alertFirstButtonReturn
        #endif
    }

    private var isShuttingDown: Bool {
        guard let event = NSAppleEventManager.shared().currentAppleEvent, event.eventID == kAEQuitApplication else { return false }
        return event.attributeDescriptor(forKeyword: kAEQuitReason) != nil
    }
}
