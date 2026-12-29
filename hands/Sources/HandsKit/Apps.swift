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
    /// The person's pointer sits over a window of this app right now.
    public var isHovered = false

    enum CodingKeys: String, CodingKey {
        case id, name, pid, isRunning = "is_running", isFront = "is_front", isOnScreen = "is_on_screen", isHovered = "is_hovered"
    }
}

/// Which apps there are. Those that are never offered are left out here already.
struct Apps: Sendable {
    /// Set in tests: nothing but this app exists.
    var only: String?

    func isNever(id: String, name: String = "", relaxed: Bool = false) -> Bool {
        if let only {
            guard id.lowercased() == only.lowercased() else { return true }
            if id.lowercased() == Rules.testApp { return false }
        }
        return Rules.isBlocked(id: id, name: name, relaxed: relaxed)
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

    func running(relaxed: Bool = false) -> [AppInfo] {
        NSWorkspace.shared.runningApplications.compactMap { app in
            guard let id = Self.id(of: app), !app.isTerminated, isOffered(app),
                  case let name = app.localizedName ?? id, !isNever(id: id, name: name, relaxed: relaxed) else { return nil }
            return AppInfo(id: id, name: name, pid: app.processIdentifier, isRunning: true, isFront: app.isActive)
        }
    }

    /// The app with the nearest window first, then those without one on this screen, in the order in which they came.
    static func nearest(_ apps: [AppInfo], windows: [ScreenWindow], hovered: pid_t? = nil) -> [AppInfo] {
        var place: [pid_t: Int] = [:]
        for (index, window) in windows.enumerated() where window.level == 0 && window.frame.width > 80 && window.frame.height > 80 {
            if place[window.pid] == nil { place[window.pid] = index }
        }
        let shown = apps.compactMap { app -> (Int, AppInfo)? in
            guard let pid = app.pid, let index = place[pid] else { return nil }
            var app = app
            app.isOnScreen = true
            app.isHovered = hovered != nil && pid == hovered
            return (index, app)
        }
        let rest = apps.filter { app in !shown.contains { $0.1.pid == app.pid } }.map { app -> AppInfo in
            var app = app
            app.isHovered = hovered != nil && app.pid == hovered
            return app
        }
        return shown.sorted { $0.0 < $1.0 }.map(\.1) + rest
    }

    /// By a part of the name, multi-word tokens, compact spacing, or the bundle identifier.
    static func fits(_ search: String, id: String, name: String) -> Bool {
        if name.localizedCaseInsensitiveContains(search) || id.lowercased() == search.lowercased() {
            return true
        }
        let compactQuery = search.lowercased().filter { $0.isLetter || $0.isNumber }
        guard compactQuery.count >= 2 else { return false }
        let compactName = name.lowercased().filter { $0.isLetter || $0.isNumber }
        if compactName.contains(compactQuery) { return true }
        let tokens = search.lowercased().split { !$0.isLetter && !$0.isNumber }.map(String.init)
        guard tokens.count >= 2 else { return false }
        let haystack = (name + " " + id).lowercased()
        return tokens.allSatisfy { haystack.contains($0) }
    }

    /// Apps that are on this Mac and do not run (including one subfolder level for Chrome/Edge/Brave/Safari web apps and suites).
    func installed(matching search: String, relaxed: Bool = false) -> [AppInfo] {
        guard only == nil, search.count >= 2 else { return [] }
        let home = NSHomeDirectory()
        let roots = [
            "/Applications",
            "/System/Applications",
            "/System/Volumes/Preboot/Cryptexes/App/System/Applications",
            home + "/Applications",
        ]
        var appPaths: [String] = []
        let fm = FileManager.default
        for root in roots {
            guard let entries = try? fm.contentsOfDirectory(atPath: root) else { continue }
            for entry in entries {
                let full = root + "/" + entry
                if entry.hasSuffix(".app") {
                    appPaths.append(full)
                } else if !entry.hasPrefix(".") {
                    var isDir: ObjCBool = false
                    if fm.fileExists(atPath: full, isDirectory: &isDir), isDir.boolValue,
                       let subEntries = try? fm.contentsOfDirectory(atPath: full) {
                        for sub in subEntries where sub.hasSuffix(".app") {
                            appPaths.append(full + "/" + sub)
                        }
                    }
                }
            }
        }
        var seenIDs = Set<String>()
        return appPaths.compactMap { path -> AppInfo? in
            let fileStem = ((path as NSString).lastPathComponent as NSString).deletingPathExtension
            let displayName = (fm.displayName(atPath: path) as NSString).deletingPathExtension
            let name = displayName.isEmpty ? fileStem : displayName
            let quickHit = Self.fits(search, id: "", name: name)
                || Self.fits(search, id: "", name: fileStem)
                || search.contains(".")
            guard quickHit, let bundle = Bundle(path: path), let id = bundle.bundleIdentifier,
                  Self.fits(search, id: id, name: name) || Self.fits(search, id: id, name: fileStem),
                  !isNever(id: id, name: name, relaxed: relaxed),
                  seenIDs.insert(id.lowercased()).inserted else { return nil }
            return AppInfo(id: id, name: name, pid: nil, isRunning: false, isFront: false)
        }.sorted { $0.name < $1.name }
    }

    func find(_ id: String, pid: pid_t?) -> NSRunningApplication? {
        if let pid {
            guard let app = NSRunningApplication(processIdentifier: pid), Self.id(of: app)?.lowercased() == id.lowercased() else { return nil }
            return app
        }
        let same = NSWorkspace.shared.runningApplications.filter { Self.id(of: $0)?.lowercased() == id.lowercased() && !$0.isTerminated }
        return same.first(where: { isOffered($0) && $0.isActive }) ?? same.first(where: isOffered) ?? same.first
    }

    /// Programs without a bundle have no name of their own. Their path stands for them.
    static func id(of app: NSRunningApplication) -> String? { app.bundleIdentifier ?? app.executableURL?.path }

    /// Validates an `http` or `https` web address.
    static func webURL(_ raw: String) throws -> URL {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let parsed = URL(string: trimmed),
              let scheme = parsed.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              let host = parsed.host, !host.isEmpty else {
            throw Trouble(.never, "Only http and https addresses can be opened.")
        }
        return parsed
    }

    /// Starts an app or brings it to the front, optionally opening a file or http/https URL.
    @MainActor
    func open(_ id: String, pid: pid_t? = nil, file: String?, url: String? = nil, inFront: Bool = false) async throws -> NSRunningApplication {
        let existing = find(id, pid: pid)
        if file == nil, url == nil, inFront, let existing, AXIsProcessTrusted() {
            let axApp = Element.app(existing.processIdentifier)
            if !axApp.elements(kAXWindowsAttribute).isEmpty {
                Self.bringToFront(existing)
                return existing
            }
        }
        guard let place = existing?.bundleURL ?? NSWorkspace.shared.urlForApplication(withBundleIdentifier: id) else {
            throw Trouble(.noApp, "There is no app \(id) on this Mac.")
        }
        let web = try url.map(Self.webURL)
        let settings = NSWorkspace.OpenConfiguration()
        settings.activates = inFront
        settings.addsToRecentItems = false
        settings.promptsUserIfNeeded = false
        let opened: NSRunningApplication
        do {
            if let web {
                opened = try await NSWorkspace.shared.open([web], withApplicationAt: place, configuration: settings)
            } else if let file {
                opened = try await NSWorkspace.shared.open([URL(fileURLWithPath: file)], withApplicationAt: place, configuration: settings)
            } else {
                opened = try await NSWorkspace.shared.openApplication(at: place, configuration: settings)
            }
        } catch {
            throw Trouble(.noApp, error.localizedDescription)
        }
        if inFront {
            Self.bringToFront(opened)
        }
        return opened
    }

    /// Unhides, unminimizes and raises the main or first window, then activates all windows.
    @MainActor
    static func bringToFront(_ app: NSRunningApplication) {
        app.unhide()
        if AXIsProcessTrusted() {
            let axApp = Element.app(app.processIdentifier)
            let windows = axApp.elements(kAXWindowsAttribute)
            let target = axApp.element(kAXFocusedWindowAttribute)
                ?? axApp.element(kAXMainWindowAttribute)
                ?? windows.first
            if let target {
                if target.flag(kAXMinimizedAttribute) {
                    target.set(kAXMinimizedAttribute, false)
                }
                target.set(kAXMainAttribute, true)
                target.perform(kAXRaiseAction)
            }
            axApp.set(kAXFrontmostAttribute, true)
        }
        app.activate(options: [.activateAllWindows])
    }
}
