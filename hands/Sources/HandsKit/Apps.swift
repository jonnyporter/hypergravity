import AppKit

/// An app as the agents see it.
public struct AppInfo: Codable, Sendable, Equatable {
    public var id: String
    public var name: String
    public var pid: Int32?
    public var isRunning: Bool
    public var isFront: Bool
    /// A window of it can be seen right now.
    public var isOnScreen = false

    enum CodingKeys: String, CodingKey { case id, name, pid, isRunning = "is_running", isFront = "is_front", isOnScreen = "is_on_screen" }
}

/// Which apps there are. Those that are never offered are left out here already.
struct Apps: Sendable {
    /// Set in tests: nothing but this app exists.
    var only: String?

    func isNever(id: String, name: String = "") -> Bool {
        if let only {
            guard id.lowercased() == only.lowercased() else { return true }
            if id.lowercased() == Rules.testApp { return false }
        }
        return Rules.isNever(id: id, name: name)
    }

    /// Whether the front or its place may be given back to this app. In tests only our own app may be touched at all.
    func mayTouch(_ pid: pid_t) -> Bool {
        guard only != nil else { return true }
        return NSRunningApplication(processIdentifier: pid).flatMap(Self.id).map { !isNever(id: $0) } ?? false
    }

    /// Only apps with a place in the Dock. What is not in the list can't be used by its name either.
    func isOffered(_ app: NSRunningApplication) -> Bool {
        app.activationPolicy == .regular || only != nil && Self.id(of: app)?.lowercased() == only?.lowercased()
    }

    func running() -> [AppInfo] {
        NSWorkspace.shared.runningApplications.compactMap { app in
            guard let id = Self.id(of: app), !app.isTerminated, isOffered(app),
                  case let name = app.localizedName ?? id, !isNever(id: id, name: name) else { return nil }
            return AppInfo(id: id, name: name, pid: app.processIdentifier, isRunning: true, isFront: app.isActive)
        }
    }

    /// The app with the nearest window first, then those without one on this screen, in the order in which they came.
    static func nearest(_ apps: [AppInfo], windows: [ScreenWindow]) -> [AppInfo] {
        var place: [pid_t: Int] = [:]
        for (index, window) in windows.enumerated() where window.level == 0 && window.frame.width > 80 && window.frame.height > 80 {
            if place[window.pid] == nil { place[window.pid] = index }
        }
        let shown = apps.compactMap { app -> (Int, AppInfo)? in
            guard let pid = app.pid, let index = place[pid] else { return nil }
            var app = app
            app.isOnScreen = true
            return (index, app)
        }
        return shown.sorted { $0.0 < $1.0 }.map(\.1) + apps.filter { app in !shown.contains { $0.1.pid == app.pid } }
    }

    /// By a part of the name, or by the whole name that macOS has for it.
    static func fits(_ search: String, id: String, name: String) -> Bool {
        name.localizedCaseInsensitiveContains(search) || id.lowercased() == search.lowercased()
    }

    /// Apps that are on this Mac and do not run.
    func installed(matching search: String) -> [AppInfo] {
        guard only == nil, search.count >= 2 else { return [] }
        let places = ["/Applications", "/Applications/Utilities", "/System/Applications", "/System/Applications/Utilities", NSHomeDirectory() + "/Applications"]
        let files = places.flatMap { place in
            ((try? FileManager.default.contentsOfDirectory(atPath: place)) ?? []).filter { $0.hasSuffix(".app") }.map { place + "/" + $0 }
        }
        return files.compactMap { path -> AppInfo? in
            let name = (FileManager.default.displayName(atPath: path) as NSString).deletingPathExtension
            guard name.localizedCaseInsensitiveContains(search) || search.contains("."), let id = Bundle(path: path)?.bundleIdentifier,
                  Self.fits(search, id: id, name: name), !isNever(id: id, name: name) else { return nil }
            return AppInfo(id: id, name: name, pid: nil, isRunning: false, isFront: false)
        }.sorted { $0.name < $1.name }
    }

    func find(_ id: String, pid: pid_t?) -> NSRunningApplication? {
        if let pid {
            guard let app = NSRunningApplication(processIdentifier: pid), Self.id(of: app)?.lowercased() == id.lowercased() else { return nil }
            return app
        }
        let same = NSWorkspace.shared.runningApplications.filter { Self.id(of: $0)?.lowercased() == id.lowercased() && !$0.isTerminated }
        return same.first(where: isOffered) ?? same.first
    }

    /// Programs without a bundle have no name of their own. Their path stands for them.
    static func id(of app: NSRunningApplication) -> String? { app.bundleIdentifier ?? app.executableURL?.path }

    /// Starts an app without bringing it to the front, with a file if there is one.
    func open(_ id: String, file: String?, inFront: Bool = false) async throws -> NSRunningApplication {
        guard let place = NSWorkspace.shared.urlForApplication(withBundleIdentifier: id) else { throw Trouble(.noApp, "There is no app \(id) on this Mac.") }
        let settings = NSWorkspace.OpenConfiguration()
        settings.activates = inFront
        settings.addsToRecentItems = false
        settings.promptsUserIfNeeded = false
        do {
            guard let file else { return try await NSWorkspace.shared.openApplication(at: place, configuration: settings) }
            return try await NSWorkspace.shared.open([URL(fileURLWithPath: file)], withApplicationAt: place, configuration: settings)
        } catch {
            throw Trouble(.noApp, error.localizedDescription)
        }
    }
}
