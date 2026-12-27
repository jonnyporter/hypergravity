import Darwin
import Foundation
import OSLog

private struct Request: Codable {
    let change: PendingUpdate
    let recovery: Bool
    let processes: [ProcessStamp]
}

struct UpdateHealth: Codable {
    let transaction: UUID
    let app: ProcessStamp
    let helper: ProcessStamp
    let build: String

    func matches(_ change: PendingUpdate, child: ProcessStamp) -> Bool {
        transaction == change.id && app == child && app != helper && build == change.next.build &&
        ProcessStamp.read(app.pid) == app && ProcessStamp.read(helper.pid) == helper
    }
}

/// Held from before starting the helper until the app exits.
public final class UpdateSession: Sendable {
    public let storage: UpdateStorage
    public let source: UpdateSource
    private let instance: FileHandle
    private let trial: PendingUpdate?

    public convenience init(_ source: UpdateSource, storage: UpdateStorage) throws {
        try self.init(source, storage: storage) { step in
            try Self.launch(source, change: step, recovery: true, helper: nil)
        }
    }

    init(_ source: UpdateSource, storage: UpdateStorage, recover: (PendingUpdate) throws -> Void) throws {
        self.source = source
        self.storage = storage
        let folder = storage.folder
        do { instance = try folder.lock("instance") }
        catch UpdateFault.busy {
            do { try folder.lock("exchange").close() }
            catch UpdateFault.busy { throw UpdateFault.exchanging }
            throw UpdateFault.busy
        }
        let guardFile: FileHandle?
        do { guardFile = try folder.lock("exchange") }
        catch UpdateFault.busy { guardFile = nil }
        let state: UpdateState
        do { state = try storage.state() }
        catch {
            if guardFile == nil { throw UpdateFault.exchanging }
            throw error
        }
        if let guardFile {
            defer { withExtendedLifetime(guardFile) {} }
            trial = nil
            if let pending = state.pending {
                try checkUpdate(state.path == source.location.path, .busy)
                if source.running == pending.previous {
                    try Exchange.clear(pending, storage: storage, source: source)
                } else {
                    try checkUpdate(source.running == pending.next, .changed)
                    try guardFile.close()
                    try recover(pending)
                    throw UpdateFault.recovering
                }
            }
            if let exchange = try? Exchange(storage, source, create: false) {
                try exchange.clean()
            }
            for name in ["unpack", "healthy", "admission", "started"] { try? folder.discard(name) }
        } else {
            do {
                guard let pending = state.pending, pending.next == source.running, state.path == source.location.path,
                      let ticket = try folder.read(Admission.self, "admission"),
                      let app = ProcessStamp.read(getpid()) else { throw UpdateFault.exchanging }
                try ticket.consume(folder, id: pending.id, token: ProcessInfo.processInfo.environment[Admission.variable])
                try folder.store(app, "started")
                trial = pending
            } catch { throw UpdateFault.exchanging }
        }
    }

    public var startingUpdate: Bool { trial != nil }

    public func committed() throws -> Bool {
        guard let trial else { return true }
        let state = try storage.state()
        if state.pending == nil {
            try checkUpdate(state.lastBuild == trial.next.build, .startup)
            return true
        }
        try checkUpdate(state.pending?.id == trial.id && (try? storage.folder.lock("exchange")) == nil, .startup)
        return false
    }

    func relaunch(_ path: URL, open: (URL) throws -> Void = { _ = try UpdateLaunch.open($0) }) throws {
        try checkUpdate(flock(instance.fileDescriptor, LOCK_UN) == 0)
        do { try open(path) }
        catch {
            try checkUpdate(flock(instance.fileDescriptor, LOCK_EX | LOCK_NB) == 0, .exchanging)
            throw error
        }
    }

    public func healthy(helper: pid_t, build: String) throws {
        guard let trial else { return }
        guard let app = ProcessStamp.read(getpid()), let server = ProcessStamp.read(helper),
              build == trial.next.build, try app.family().contains(server),
              ProcessStamp.path(helper) == source.location.appending(path: "Contents/Resources/helper/bin/hypergravity-helper").path
        else { throw UpdateFault.startup }
        let proof = UpdateHealth(transaction: trial.id, app: app, helper: server, build: build)
        try storage.folder.store(proof, "healthy")
    }

    /// The app stays alive until its child has verified the caller and accepted the job.
    public func handOff(_ update: PreparedUpdate, helper: pid_t) throws {
        try checkUpdate(update.storage === storage && update.source.location == source.location, .changed)
        try Self.launch(source, change: update.change, recovery: false, helper: helper)
    }

    static func write(_ data: Data, to handle: FileHandle) throws {
        defer { try? handle.close() }
        try checkUpdate(fcntl(handle.fileDescriptor, F_SETNOSIGPIPE, 1) == 0)
        do { try handle.write(contentsOf: data) }
        catch { throw UpdateFault.busy }
    }

    private static func launch(_ source: UpdateSource, change: PendingUpdate, recovery: Bool, helper: pid_t?) throws {
        guard let parent = ProcessStamp.read(getpid()) else { throw UpdateFault.busy }
        let processes = try parent.family()
        if let helper {
            guard let child = ProcessStamp.read(helper), processes.contains(child) else { throw UpdateFault.busy }
        }
        if !recovery { try ProcessStamp.ensureFree(source.location, except: Set(processes.map(\.pid))) }
        let task = Process(), input = Pipe(), reply = Pipe()
        task.executableURL = source.location.appending(path: "Contents/Helpers/hypergravity-update")
        task.standardInput = input
        task.standardOutput = reply
        task.standardError = FileHandle.nullDevice
        task.environment = UpdateProgram.environment
        let request = Request(change: change, recovery: recovery, processes: processes)
        let data = try JSONEncoder().encode(request)
        try checkUpdate(data.count < 512 * 1024, .busy)
        try task.run()
        try write(data, to: input.fileHandleForWriting)
        var descriptor = pollfd(fd: reply.fileHandleForReading.fileDescriptor, events: Int16(POLLIN), revents: 0)
        let end = SuspendingClock.now.advanced(by: .seconds(60))
        while SuspendingClock.now < end && poll(&descriptor, 1, 200) == 0 {}
        guard descriptor.revents & Int16(POLLIN) != 0,
              try reply.fileHandleForReading.read(upToCount: 1) == Data([1]) else {
            if task.isRunning { task.terminate() }
            throw UpdateFault.busy
        }
    }
}

/// The packed program accepts no path, team, URL or requirement from the command line.
public enum UpdateProgram {
    static var environment: [String: String] {
        guard let user = getpwuid(getuid())?.pointee else { return [:] }
        return ["HOME": String(cString: user.pw_dir), "USER": String(cString: user.pw_name),
                "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"]
    }

    static func waitForExit(_ processes: [ProcessStamp], app: URL, storage: UpdateStorage,
                            seconds: Int = 60, recovery: Bool = false) throws -> String? {
        do {
            try ProcessStamp.wait(processes, seconds: seconds)
            if !recovery { try ProcessStamp.ensureFree(app, except: [getpid()]) }
            return nil
        } catch {
            let notice = (error as? UpdateFault) == .bundleBusy ? "bundleBusy" : "timeout"
            try storage.change { $0.notice = notice }
            return notice
        }
    }

    /// Failure to clear the journal can wait until the next launch. The
    /// caller still verifies the old app and its seal before reopening it.
    static func recoverForLaunch(_ step: PendingUpdate, in exchange: Exchange) throws {
        do {
            try exchange.recover(step)
        } catch {
            try exchange.parent.check()
            guard exchange.parent.id == step.parent, try exchange.parent.identity(exchange.name) == step.old else {
                throw error
            }
            Logger().error("The original app is back. Its update journal still needs to be closed.")
        }
    }

    public static func run() -> Int32 {
        do {
            let pid = getppid()
            guard let parent = ProcessStamp.read(pid), let path = ProcessStamp.path(pid) else { throw UpdateFault.signature }
            let app = URL(filePath: path).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            guard ProcessStamp.path(getpid()) == app.appending(path: "Contents/Helpers/hypergravity-update").path,
                  try AppPolicy.team(of: getpid()) == AppPolicy.team(of: pid) else { throw UpdateFault.signature }
            let source = try UpdateSource.attached(to: app, pid: pid)
            let storage = try UpdateStorage()
            let lock = try storage.folder.lock("exchange")
            defer { withExtendedLifetime(lock) {} }
            let exchange = try Exchange(storage, source, create: false)
            guard let bytes = try FileHandle.standardInput.readToEnd(), bytes.count < 512 * 1024 else {
                throw UpdateFault.changed
            }
            let request = try JSONDecoder().decode(Request.self, from: bytes)
            let step = request.change
            try checkUpdate(request.processes.first == parent && ProcessStamp.read(pid) == parent, .changed)
            if request.recovery {
                try checkUpdate(try storage.state().pending?.id == step.id, .changed)
            } else {
                try exchange.validate(step)
            }
            try UpdateSession.write(Data([1]), to: FileHandle.standardOutput)
            if let notice = try waitForExit(request.processes, app: app, storage: storage, recovery: request.recovery) {
                if ProcessStamp.read(parent.pid) != parent && !request.recovery {
                    try checkUpdate(try source.policy.restoration.check(app, expected: step.previous) == step.oldSeal, .changed)
                    try lock.close()
                    try UpdateLaunch.open(app)
                }
                Logger().error("Update postponed. \(notice, privacy: .public)")
                return 1
            }
            let instance = try storage.folder.lock("instance")
            try instance.close()
            if request.recovery {
                try recoverForLaunch(step, in: exchange)
            } else {
                let trial = TrialLaunch()
                do {
                    try exchange.run(step) {
                        try trial.start(step, source: source, storage: storage)
                    }
                    return 0
                } catch {
                    let state = try storage.state()
                    if state.pending?.id == step.id {
                        try trial.stop()
                        try recoverForLaunch(step, in: exchange)
                    } else if state.previous?.version == step.previous && state.notice == "installed" {
                        return 0
                    } else if state.notice != "failed" && state.notice != "restoreFailed" {
                        _ = try? storage.change { $0.notice = "notInstalled" }
                    }
                    Logger().error("Update did not finish. Opening the original version.")
                }
            }
            try checkUpdate(try source.policy.restoration.check(app, expected: step.previous) == step.oldSeal, .changed)
            try lock.close()
            try UpdateLaunch.open(app)
            return 1
        } catch {
            Logger().error("Update refused or interrupted. Check the app before trying again.")
            return 1
        }
    }

}
