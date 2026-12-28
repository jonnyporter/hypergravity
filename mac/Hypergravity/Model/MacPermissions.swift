import AppKit
import Network

extension AppModel {
    func makePermissionGuide() -> PermissionGuide {
        #if HG_TESTING
        PermissionGuide(SamplePermissions())
        #else
        PermissionGuide(MacPermissions(app: self))
        #endif
    }
}

#if !HG_TESTING
@MainActor
private final class MacPermissions: PermissionSource {
    private weak var app: AppModel?
    private let defaults = UserDefaults.standard
    private let folders = FolderPermissions(defaults: .standard)
    private var lastKeys: [String]?
    private var network: Bool {
        get { defaults.bool(forKey: "Permission.networkReady") }
        set { defaults.set(newValue, forKey: "Permission.networkReady") }
    }
    private let device = DevicePermissions { item in
        switch item {
        case .notifications: Outside.openNotificationsSettings()
        case .microphone: MacPermissions.openPane("Microphone")
        case .speech: MacPermissions.openPane("SpeechRecognition")
        default: break
        }
    }

    init(app: AppModel) { self.app = app }

    func read() async -> AccessReport {
        var report = await device.read()
        guard let app else { return report }
        app.login.look()
        report[.login] = app.login.isOn
        if app.login.state == .needsApproval { report.settings.insert(.login) }
        report[.awake] = app.preferences.awakeForPhone
        report[.network] = network
        report[.disk] = false
        guard let client = app.client else { return report }
        if let keys = try? await client.accessFolders() {
            folders.update(keys)
            if lastKeys != keys || defaults.bool(forKey: "Permission.reviewFiles") {
                if NSApp.isActive { defaults.removeObject(forKey: "Permission.reviewFiles") }
                _ = await folders.check(nil, list: client.checkFolder)
                if !Task.isCancelled { lastKeys = keys }
            }
            folders.add(to: &report)
        }
        if let about = try? await client.fetchComputerAbout() {
            for row in about.permissions {
                if let item = AccessItem(rawValue: row.name), item == .accessibility || item == .screen {
                    report[item] = row.isGiven
                }
            }
        }
        return report
    }

    func publish(_ report: AccessReport) async {
        var copy = report
        copy.states.removeValue(forKey: AccessItem.disk.rawValue)
        try? await app?.client?.reportPermissions(copy)
    }

    func reopen(_ item: AccessItem) {
        if item == .login { app?.login.openSettings() }
        else { Outside.openComputerPermission(item.rawValue) }
    }

    func ask(_ item: AccessItem) async {
        guard let app else { return }
        switch item {
        case .desktop, .documents, .downloads, .drives:
            if let client = app.client, await folders.check(item, list: client.checkFolder) {
                defaults.set(true, forKey: "Permission.reviewFiles")
                Outside.openPrivacyFilesAndFolders()
            }
        case .accessibility, .screen:
            guard let client = app.client else { return }
            let key = "Permission." + item.rawValue
            if !defaults.bool(forKey: key) {
                guard let about = try? await client.askForComputerPermission(item.rawValue) else { return }
                defaults.set(true, forKey: key)
                if about.permissions.contains(where: { $0.name == item.rawValue && $0.isGiven }) { return }
            }
            guard !Task.isCancelled else { return }
            Outside.openComputerPermission(item.rawValue)
        case .network:
            if defaults.bool(forKey: "Permission.network") { Self.openPane("LocalNetwork") }
            defaults.set(true, forKey: "Permission.network")
            network = await browse()
        case .login:
            if app.login.state == .off { app.login.set(true) }
            if !app.login.isOn {
                app.login.openSettings()
            }
        case .awake:
            app.preferences.awakeForPhone = true
            await app.lookForPhones()
            app.updateKeepAwake()
        case .disk:
            defaults.set(true, forKey: "Permission.reviewFiles")
            Self.openPane("AllFiles")
        default:
            await device.ask(item)
            if item == .notifications { app.refreshNotificationPermission() }
        }
    }

    private static func openPane(_ pane: String) {
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_\(pane)") {
            NSWorkspace.shared.open(url)
        }
    }

    private func browse() async -> Bool {
        let browser = NWBrowser(for: .bonjour(type: "_hypergravity._tcp", domain: nil), using: .tcp)
        browser.start(queue: .main)
        defer { browser.cancel() }
        for _ in 0..<150 {
            do { try await Task.sleep(for: .milliseconds(200)) } catch { return false }
            switch browser.state {
            case .ready: return true
            case .failed, .cancelled: return false
            default: continue
            }
        }
        return false
    }
}
#endif
