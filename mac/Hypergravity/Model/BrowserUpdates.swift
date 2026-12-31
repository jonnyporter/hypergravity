import AppKit
import Observation
import UpdateKit

@MainActor @Observable
final class BrowserUpdates {
    private let prefs: UserDefaults
    private let key = "desktopReleases." + AppVersion.short
    private(set) var checking = false
    private(set) var offer: DesktopRelease.Offer?
    private(set) var error: String?
    private(set) var lastCheck: Date?
    private var hiddenUntil = Date.distantPast
    private var now = Date()
    @ObservationIgnored private var clock: Task<Void, Never>?
    @ObservationIgnored private var request: Task<Void, Never>?
    var automatic: Bool {
        didSet {
            prefs.set(!automatic, forKey: "disableDesktopChecks")
            if automatic { tick() }
        }
    }

    init(prefs: UserDefaults = .standard) {
        self.prefs = prefs
        automatic = !prefs.bool(forKey: "disableDesktopChecks")
        lastCheck = prefs.object(forKey: key + ".checked") as? Date
        hiddenUntil = prefs.object(forKey: key + ".later") as? Date ?? .distantPast
        if let tag = prefs.string(forKey: key + ".offer") {
            offer = DesktopRelease.Offer(tag, after: AppVersion.short)
        }
    }

    var visible: DesktopRelease.Offer? { automatic && now >= hiddenUntil ? offer : nil }
    var message: String {
        if checking { return "Checking GitHub…" }
        if let error { return error }
        if let offer { return "Version " + offer.version + " is available. Install the download manually." }
        return lastCheck == nil ? "Check GitHub for a newer version." : "No newer download found at the last check."
    }

    func start() {
        clock = Task { [weak self] in
            while !Task.isCancelled {
                self?.tick()
                try? await Task.sleep(for: .seconds(60))
            }
        }
    }

    private func tick() {
        now = Date()
        guard automatic else { return }
        if let date = prefs.object(forKey: key + ".attempt") as? Date,
           (0..<86400).contains(now.timeIntervalSince(date)) { return }
        check()
    }

    func check() {
        guard !checking else { return }
        checking = true
        error = nil
        prefs.set(Date(), forKey: key + ".attempt")
        request = Task {
            defer { checking = false }
            do {
                let update = try await DesktopRelease.latest(after: AppVersion.short)
                if update?.version != offer?.version {
                    hiddenUntil = .distantPast
                    prefs.removeObject(forKey: key + ".later")
                }
                offer = update
                lastCheck = Date()
                prefs.set(lastCheck, forKey: key + ".checked")
                prefs.set(update?.version, forKey: key + ".offer")
            } catch { self.error = "Couldn’t reach GitHub. Try again later." }
        }
    }

    func later() {
        hiddenUntil = Date().addingTimeInterval(86400)
        prefs.set(hiddenUntil, forKey: key + ".later")
    }

    func stop() {
        clock?.cancel()
        request?.cancel()
    }
}
