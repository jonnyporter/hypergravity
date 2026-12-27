import AppKit
import Darwin
import os

struct Admission: Codable {
    static let variable = "HG_UPDATE_TICKET"
    let change: UUID
    let launcher: ProcessStamp
    let token: UUID

    func consume(_ folder: UpdateFolder, id: UUID, token supplied: String?) throws {
        guard change == id, token.uuidString == supplied, ProcessStamp.read(launcher.pid) == launcher,
              try folder.read(Self.self, "admission")?.token == token else { throw UpdateFault.busy }
        try folder.discard("admission")
        unsetenv(Self.variable)
    }
}

/// LaunchServices gives the app its normal login environment and a life of its own.
/// Its completion can arrive after the new app has begun checking in.
enum UpdateLaunch {
    static func configuration(ticket: UUID?) -> NSWorkspace.OpenConfiguration {
        let config = NSWorkspace.OpenConfiguration()
        config.createsNewApplicationInstance = true
        config.allowsRunningApplicationSubstitution = false
        config.addsToRecentItems = false
        config.promptsUserIfNeeded = false
        if let ticket { config.environment = [Admission.variable: ticket.uuidString] }
        return config
    }

    @discardableResult
    static func open(_ app: URL, ticket: UUID? = nil,
                     until end: SuspendingClock.Instant = .now.advanced(by: .seconds(120))) throws -> pid_t {
        // macOS goes on showing the icon it remembers until the app's folder has a newer date and is registered again.
        try? FileManager.default.setAttributes([.modificationDate: Date()], ofItemAtPath: app.path)
        LSRegisterURL(app as CFURL, true)
        let result = OSAllocatedUnfairLock<pid_t?>(initialState: nil)
        NSWorkspace.shared.openApplication(at: app, configuration: configuration(ticket: ticket)) { instance, _ in
            let pid = instance?.processIdentifier ?? -1
            result.withLock { $0 = pid }
        }
        while SuspendingClock.now < end {
            if let pid = result.withLock({ $0 }) {
                try checkUpdate(pid > 1 && ProcessStamp.path(pid) == app.appending(path: "Contents/MacOS/Hypergravity").path,
                                .startup)
                return pid
            }
            RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.05))
        }
        throw UpdateFault.startup
    }
}

final class TrialLaunch {
    private var family = [ProcessStamp]()

    func start(_ change: PendingUpdate, source: UpdateSource, storage: UpdateStorage) throws -> Bool {
        guard let me = ProcessStamp.read(getpid()) else { throw UpdateFault.startup }
        let dir = storage.folder
        for name in ["healthy", "started"] { try dir.discard(name) }
        let ticket = Admission(change: change.id, launcher: me, token: UUID())
        try dir.store(ticket, "admission")
        defer { try? dir.discard("admission") }
        let deadline = SuspendingClock.now.advanced(by: .seconds(120))
        do {
            let pid = try UpdateLaunch.open(source.location, ticket: ticket.token, until: deadline)
            return try wait(pid, change: change, folder: dir, until: deadline)
        } catch {
            if family.isEmpty, let app = try? dir.read(ProcessStamp.self, "started"),
               ProcessStamp.read(app.pid) == app,
               ProcessStamp.path(app.pid) == source.location.appending(path: "Contents/MacOS/Hypergravity").path {
                family = [app]
            }
            throw error
        }
    }

    func wait(_ pid: pid_t, change: PendingUpdate, folder: UpdateFolder, until end: SuspendingClock.Instant,
              now: () -> SuspendingClock.Instant = { .now }) throws -> Bool {
        guard let stamp = ProcessStamp.read(pid) else { return false }
        family = [stamp]
        while ProcessStamp.read(pid) == stamp && now() < end {
            for child in try stamp.family() where !family.contains(child) { family.append(child) }
            if let health = try? folder.read(UpdateHealth.self, "healthy") {
                if health.matches(change, child: stamp), family.contains(health.helper) { return true }
                break
            }
            Thread.sleep(forTimeInterval: 0.2)
        }
        try stop()
        return false
    }

    func stop() throws {
        if let stamp = family.first, ProcessStamp.read(stamp.pid) == stamp {
            for child in try stamp.family() where !family.contains(child) { family.append(child) }
            if ProcessStamp.read(stamp.pid) == stamp { kill(stamp.pid, SIGTERM) }
        }
        if (try? ProcessStamp.wait(family, seconds: 10)) == nil {
            for child in family.reversed() where ProcessStamp.read(child.pid) == child { kill(child.pid, SIGKILL) }
            try ProcessStamp.wait(family)
        }
        family = []
    }
}
