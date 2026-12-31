import AppKit
import Observation
import SwiftUI

/// The app's windows. The menus, the menu bar item, notifications and the Dock all come here,
/// and each session has at most one window of its own.
@MainActor
@Observable
final class Desk: NSObject {
    static let shared = Desk(app: AppModel())

    let app: AppModel
    /// What the window in front shows. The menus act on it.
    private(set) var current: WindowModel?

    @ObservationIgnored private(set) var windows: [Shown] = []
    @ObservationIgnored private weak var lastFocused: Shown?
    @ObservationIgnored private var isOffering = false
    /// The last window was closed and it goes on in the menu bar.
    @ObservationIgnored var onLeftAlone: () -> Void = {}
    /// Brings up the small window for a task on the whole Mac.
    @ObservationIgnored var onSlingshot: () -> Void = {}
    /// Closes the menu bar dropdown panel when opening a window or Slingshot.
    @ObservationIgnored var onCloseMenuBar: () -> Void = {}

    /// A window and what it is for.
    final class Shown {
        let kind: Kind
        let window: NSWindow
        let model: WindowModel?

        init(kind: Kind, window: NSWindow, model: WindowModel?) {
            self.kind = kind
            self.window = window
            self.model = model
        }
    }

    enum Kind: Hashable {
        case main, session(String), file(FileKey), page(String), welcome, pair, settings, about
    }

    init(app: AppModel) {
        self.app = app
        super.init()
    }

    #if HG_TESTING
    func setCurrentForTesting(_ model: WindowModel?) {
        current = model
    }
    #endif

    // MARK: - Opening

    /// Slingshot cannot use the screen-control tools on its own host. Address
    /// the visible session directly, never a background window or another app.
    func slingshotTarget() -> Slingshot.ChatTarget? {
        guard let shown = lastFocused, shown.window.isVisible, !shown.window.isMiniaturized,
              shown.window.attachedSheet == nil, let model = shown.model, model === current,
              let id = model.sessionID, let session = app.session(id), session.archivedAt == nil,
              session.helperOf == nil, let conversation = app.conversation(id) else { return nil }
        return Slingshot.ChatTarget(id: id, title: session.title) { [weak self, weak conversation] text in
            guard let self, let conversation, self.slingshotTarget()?.id == id,
                  self.app.conversation(id) === conversation else { return false }
            return await conversation.sendFromSlingshot(text)
        }
    }

    /// A return from another app should restore the same session, file or settings window.
    func returnToApp() {
        guard let lastFocused, windows.contains(where: { $0 === lastFocused }) else {
            openMain()
            return
        }
        onCloseMenuBar()
        front(lastFocused)
    }

    /// The main window, made when it is not there. A session of its own stays where it is.
    @discardableResult
    func openMain(showing id: String? = nil) -> WindowModel {
        onCloseMenuBar()
        if let shown = find(.main), let model = shown.model {
            if let id { model.show(id) }
            front(shown)
            return model
        }
        let model = WindowModel()
        if let id { model.show(id) }
        let window = makeWindow(
            MainWindow(window: model), title: Copy.Screen.labelHypergravity,
            size: NSSize(width: 1180, height: 760), least: NSSize(width: 720, height: 480), saved: Copy.Screen.labelMain
        )
        open(Shown(kind: .main, window: window, model: model))
        return model
    }

    /// Shows a session where it is open already, otherwise in the main window.
    func show(_ id: String) {
        onCloseMenuBar()
        if let shown = find(.session(id)) {
            front(shown)
        } else {
            openMain(showing: id)
        }
    }

    func openAlone(_ id: String) {
        if let shown = find(.session(id)) { return front(shown) }
        let model = WindowModel(session: id)
        let window = makeWindow(
            MainWindow(window: model), title: app.session(id)?.title ?? Copy.Screen.labelSession,
            size: NSSize(width: 860, height: 700), least: NSSize(width: 480, height: 480), saved: nil
        )
        let others = windows.filter { if case .session = $0.kind { return true } else { return false } }.count
        if let main = find(.main)?.window {
            let step = CGFloat(others + 1) * 28
            window.setFrameTopLeftPoint(NSPoint(x: main.frame.minX + step, y: main.frame.maxY - step))
        }
        open(Shown(kind: .session(id), window: window, model: model))
        // It would be there twice otherwise.
        if let main = find(.main)?.model, main.sessionID == id { main.startNew() }
    }

    /// A file in a window of its own. It is the same text as in the panel, not a second one.
    func openFile(_ key: FileKey, _ target: FileTarget? = nil) {
        guard let files = app.files else { return }
        let work = files.work(key)
        if let target { work.target = target }
        if let shown = find(.file(key)) { return front(shown) }
        let folder = switch key.place {
        case .session(let id): app.session(id)?.workspacePath ?? ""
        case .project(let folder): folder
        }
        let window = makeWindow(
            FileWindow(work: work, files: files, folder: folder), title: work.key.name,
            size: NSSize(width: 860, height: 720), least: NSSize(width: 420, height: 260), saved: nil
        )
        let others = windows.filter { if case .file = $0.kind { return true } else { return false } }.count
        if let below = current.flatMap({ model in windows.first { $0.model === model } })?.window {
            let step = CGFloat(others + 1) * 28
            window.setFrameTopLeftPoint(NSPoint(x: below.frame.minX + step, y: below.frame.maxY - step))
        }
        open(Shown(kind: .file(key), window: window, model: nil))
    }

    /// All changes of a session as one page, in a window beside the conversation.
    func openPage(_ id: String, title: String) {
        if let shown = find(.page(id)) { return front(shown) }
        guard let client = app.client else { return }
        let window = makeWindow(
            RequestPageWindow(sessionID: id, title: title, client: client), title: title,
            size: NSSize(width: 1180, height: 820), least: NSSize(width: 480, height: 400), saved: nil
        )
        open(Shown(kind: .page(id), window: window, model: nil))
    }

    func startNew(folder: String? = nil) { openMain().startNew(folder: folder) }

    func showMac() { openMain().showMac() }

    func showProject(_ path: String) { openMain().showProject(path) }

    func openPairing() {
        onCloseMenuBar()
        openFixed(.pair, Copy.Screen.labelPairAPhone, PairView { [weak self] in self?.find(.pair)?.window.close() })
    }

    /// By itself, so it comes in front and leaves the keyboard where it is.
    func offerPairing() {
        isOffering = true
        openPairing()
        isOffering = false
    }

    /// No longer called at launch; kept for `MainMenu` and `Driver` until `WelcomeView` is retired.
    func openWelcome() {
        openFixed(.welcome, Copy.Screen.labelWelcome, WelcomeView { [weak self] pairs in
            guard let self else { return }
            app.preferences.isWelcomed = true
            find(.welcome)?.window.close()
            if pairs { openPairing() }
        })
    }

    func openAbout() { openFixed(.about, Copy.Screen.labelAboutHypergravity, AboutView()) }

    func openSettings(_ page: SettingsPage? = nil) {
        if let page { UserDefaults.standard.set(page.rawValue, forKey: SettingsPage.key) }
        openFixed(.settings, Copy.Screen.labelSettings, SettingsView())
    }

    func model(_ kind: Kind) -> WindowModel? { find(kind)?.model }

    private func find(_ kind: Kind) -> Shown? { windows.first { $0.kind == kind } }

    /// Without a window it leaves the Dock, as long as it has its place in the menu bar.
    func followDock() {
        #if !HG_TESTING
        let policy: NSApplication.ActivationPolicy = windows.isEmpty && app.preferences.showsMenuBarItem ? .accessory : .regular
        if NSApplication.shared.activationPolicy() != policy { NSApplication.shared.setActivationPolicy(policy) }
        #endif
    }

    private func front(_ shown: Shown) {
        if isOffering { return shown.window.orderFrontRegardless() }
        if shown.window.isMiniaturized { shown.window.deminiaturize(nil) }
        shown.window.show()
        current = shown.model ?? current
    }

    private func open(_ shown: Shown) {
        shown.model?.openInWindow = { [weak self] in self?.openFile($0, $1) }
        shown.window.delegate = self
        windows.append(shown)
        followDock()
        front(shown)
    }

    func refreshWindowTitles() {
        for shown in windows {
            switch shown.kind {
            case .main: shown.window.title = Copy.Screen.labelHypergravity
            case .session(let id): shown.window.title = app.session(id)?.title ?? Copy.Screen.labelSession
            case .file, .page: break
            case .welcome: shown.window.title = Copy.Screen.labelWelcome
            case .pair: shown.window.title = Copy.Screen.labelPairAPhone
            case .settings: shown.window.title = Copy.Screen.labelSettings
            case .about: shown.window.title = Copy.Screen.labelAboutHypergravity
            }
        }
    }

    /// A window with one size.
    private func openFixed(_ kind: Kind, _ title: String, _ content: some View) {
        if let shown = find(kind) { return front(shown) }
        let window = makeWindow(content, title: title, size: nil, least: nil, saved: nil)
        window.styleMask.remove([.resizable, .miniaturizable])
        window.collectionBehavior.insert(.fullScreenAuxiliary)
        if kind == .settings {
            window.titleVisibility = .visible
            window.styleMask.remove(.fullSizeContentView)
        }
        window.center(over: windows.last { $0.model != nil && $0.window.isVisible && !$0.window.isMiniaturized }?.window)
        open(Shown(kind: kind, window: window, model: nil))
    }

    private func makeWindow(_ content: some View, title: String, size: NSSize?, least: NSSize?, saved: String?) -> NSWindow {
        let host = NSHostingController(rootView: ComputerWindow(content: content).environment(app).appLanguage())
        // The content has its own margins up to the edge, under the window's buttons too.
        host.safeAreaRegions = []
        host.sizingOptions = size == nil ? [.preferredContentSize] : []
        let window = NSWindow(contentViewController: host)
        window.styleMask = [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView]
        window.title = title
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.isReleasedWhenClosed = false
        window.isRestorable = false
        window.tabbingMode = .disallowed
        if size != nil {
            // An empty toolbar puts the window's three buttons into the middle of the top line.
            window.toolbar = NSToolbar()
            window.toolbarStyle = .unified
        }
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = NSColor(HG.background)
        if let least { window.contentMinSize = least }
        if let size {
            window.setContentSize(size)
            window.center()
        }
        if let saved {
            window.setFrameUsingName(saved)
            window.setFrameAutosaveName(saved)
        }
        return window
    }
}

extension Desk: NSMenuItemValidation {
    /// Responder-chain fallback for `⌘Z` when no text editor has an undoable edit.
    @objc func undo(_ sender: Any?) {
        guard current?.ask == nil, app.canUndoList else { return }
        app.triggerUndo()
    }

    func validateMenuItem(_ menuItem: NSMenuItem) -> Bool {
        guard menuItem.action == #selector(undo(_:)) else { return false }
        return current?.ask == nil && app.canUndoList
    }
}

extension Desk: NSWindowDelegate {
    private func shown(_ note: Notification) -> Shown? { windows.first { $0.window === note.object as? NSWindow } }

    func windowDidBecomeKey(_ note: Notification) {
        if let window = shown(note) { lastFocused = window }
        // The pairing window or the settings do not take a session away from the menus.
        if let model = shown(note)?.model { current = model }
    }

    func windowWillClose(_ note: Notification) {
        guard let shown = shown(note) else { return }
        // Releases any ModelsWork watch held for a queued start in this window.
        shown.model?.cancelQueuedStart()
        windows.removeAll { $0 === shown }
        if shown.model != nil, current === shown.model { current = windows.last { $0.model != nil }?.model }
        // Ends what the views had under way.
        DispatchQueue.main.async { [weak self] in
            shown.window.contentViewController = nil
            guard let self, windows.isEmpty, app.preferences.showsMenuBarItem else { return }
            followDock()
            onLeftAlone()
        }
    }

    func windowWillEnterFullScreen(_ note: Notification) { setFullScreen(note, true) }
    func windowWillExitFullScreen(_ note: Notification) { setFullScreen(note, false) }

    /// The buttons are gone in full screen, so there is no need for the toolbar either.
    private func setFullScreen(_ note: Notification, _ isFull: Bool) {
        guard let shown = shown(note), let model = shown.model else { return }
        model.isFullScreen = isFull
        shown.window.toolbar?.isVisible = !isFull
    }
}

extension NSWindow {
    /// In the middle of the app's window, or of the screen when there is none.
    ///
    /// A window that takes its size from what is in it has none before that was laid out. Placed
    /// earlier, it grows out of the middle to the right.
    func center(over other: NSWindow?) {
        if let view = contentViewController?.view {
            view.layoutSubtreeIfNeeded()
            let size = view.fittingSize
            if size.width > 0, size.height > 0 { setContentSize(size) }
        }
        guard let space = (other?.screen ?? NSScreen.main)?.visibleFrame else { return center() }
        setFrame(Self.middle(of: other?.frame ?? space, for: frame.size, within: space), display: false)
    }

    static func middle(of base: NSRect, for size: NSSize, within space: NSRect) -> NSRect {
        let x = max(space.minX, min(base.midX - size.width / 2, space.maxX - size.width))
        // The title bar stays in reach, also where the window is higher than the screen.
        let y = min(max(space.minY, base.midY - size.height / 2), space.maxY - size.height)
        return NSRect(x: x.rounded(), y: y.rounded(), width: size.width, height: size.height)
    }
}

private extension NSWindow {
    func show() {
        #if HG_TESTING
        Driver.show(self)
        #else
        NSApplication.shared.activate()
        makeKeyAndOrderFront(nil)
        #endif
    }
}

extension View {
    func appLanguage() -> some View { modifier(LanguageEnvironment()) }
}

private struct LanguageEnvironment: ViewModifier {
    func body(content: Content) -> some View {
        content.environment(AppLanguage.shared).environment(\.locale, AppLanguage.locale)
    }
}
