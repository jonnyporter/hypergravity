import Darwin
import Foundation

struct PendingUpdate: Codable, Equatable, Sendable {
    let id: UUID
    let slot: UpdateSlot
    let previous: UpdateVersion
    let next: UpdateVersion
    let old: FileID
    let new: FileID
    let oldSeal: BundleSeal
    let newSeal: BundleSeal
    let release: UpdateRelease?
    let parent: FileID
    let shelf: FileID
}

public struct PreparedUpdate: Sendable {
    let change: PendingUpdate
    let storage: UpdateStorage
    let source: UpdateSource
    public var version: UpdateVersion { change.next }
}

/// The two slots are private siblings of the app, even if the download lives on another disk.
/// Only a successful start changes which slot contains the previous app.
struct Exchange {
    enum Point: CaseIterable { case recorded, swapped, launched, committed, reverted }

    let source: UpdateSource
    let storage: UpdateStorage
    let parent: UpdateFolder
    let shelf: UpdateFolder
    let name: String

    init(_ storage: UpdateStorage, _ source: UpdateSource, create: Bool = true) throws {
        self.storage = storage
        self.source = source
        parent = try UpdateFolder(source.location.deletingLastPathComponent(), privateFolder: false)
        name = source.location.lastPathComponent
        try checkUpdate(name.hasSuffix(".app") && faccessat(parent.fd, ".", W_OK, 0) == 0)
        let suffix = hexDigest(Data(name.utf8)).prefix(16)
        shelf = try parent.child(".hypergravity-update-\(getuid())-\(suffix)", create: create)
        try checkUpdate(parent.id.volume == shelf.id.volume)
    }

    static func checkVolume(parent: FileID, old: FileID, new: FileID) throws {
        try checkUpdate(old.volume == parent.volume && new.volume == old.volume, .access)
    }

    func prepare(
        _ release: UpdateRelease?, now: Date = Date(),
        warm: (Process) -> Void = { HelperWarmup.run($0) }
    ) throws -> PreparedUpdate {
        let state = try storage.state()
        try checkUpdate(state.pending == nil, .busy)
        try storage.folder.releaseReserve()
        let before = try source.policy.check(source.location, expected: source.running)
        let slot: UpdateSlot
        let expected: UpdateVersion
        let seal: BundleSeal
        if let release {
            try checkUpdate(try storage.offered(source, manual: true) == release, .changed)
            let dir = storage.folder
            let receive = try dir.lock("receiving")
            defer { try? receive.close() }
            defer {
                for name in ["unpack", "partial", "resume"] { try? dir.discard(name) }
            }
            try dir.discard("unpack")
            let input = try dir.file("partial")
            let app = try UpdateArchive.unpack(input, release: release, into: dir.child("unpack"))
            expected = UpdateVersion(release.version, release.build)
            seal = try source.policy.check(app, expected: expected)
            try Applications.clearQuarantine(app)
            slot = state.previous?.slot == .first ? .second : .first
            try shelf.discard(slot.rawValue)
            let destination = try shelf.child(slot.rawValue)
            do {
                try UpdateArchive.ditto(["--clone", app.path, destination.url.path])
                try destination.check()
                try checkUpdate(try BundleSeal(destination) == seal, .changed)
                // Warm the actual files to be exchanged, with a disposable home.
                let home = try dir.child("unpack", create: false).child("warm")
                warm(HelperWarmup.process(in: destination.url, home: home.url))
            } catch {
                try? shelf.discard(slot.rawValue)
                throw error
            }
        } else {
            guard let prior = state.previous, prior.until > now, state.path == source.location.path else {
                throw UpdateFault.expired
            }
            slot = prior.slot
            expected = prior.version
            seal = prior.seal
            try checkUpdate(try source.policy.restoration.check(shelf.url.appending(path: slot.rawValue), expected: expected) == seal, .changed)
        }
        guard let old = try parent.identity(name), let new = try shelf.identity(slot.rawValue) else {
            throw UpdateFault.changed
        }
        try Self.checkVolume(parent: parent.id, old: old, new: new)
        try UpdateCopies(storage).checkSpace()
        let pending = PendingUpdate(id: UUID(), slot: slot, previous: source.running, next: expected,
                                    old: old, new: new, oldSeal: before, newSeal: seal, release: release,
                                    parent: parent.id, shelf: shelf.id)
        return PreparedUpdate(change: pending, storage: storage, source: source)
    }

    func validate(_ step: PendingUpdate) throws {
        try checkUpdate(source.running == step.previous && parent.id == step.parent && shelf.id == step.shelf, .changed)
        if let release = step.release {
            try checkUpdate(try storage.offered(source, manual: true) == release &&
                            step.next == UpdateVersion(release.version, release.build), .changed)
        } else {
            let state = try storage.state()
            try checkUpdate(state.path == source.location.path && state.previous?.slot == step.slot &&
                            state.previous?.version == step.next && state.previous?.seal == step.newSeal &&
                            (state.previous?.until ?? .distantPast) > Date(), .expired)
        }
    }

    private func exchanged(_ step: PendingUpdate) throws -> Bool {
        try parent.check()
        try shelf.check()
        try checkUpdate(parent.id == step.parent && shelf.id == step.shelf, .changed)
        let live = try parent.identity(name), peer = try shelf.identity(step.slot.rawValue)
        if live == step.old && peer == step.new { return false }
        if live == step.new && peer == step.old { return true }
        throw UpdateFault.changed
    }

    private func swap(_ step: PendingUpdate, back: Bool) throws {
        let incoming = shelf.url.appending(path: step.slot.rawValue)
        let expected = back ? step.previous : step.next
        let seal = back ? step.oldSeal : step.newSeal
        try checkUpdate(try exchanged(step) == back, .changed)
        if !back {
            try checkUpdate(try source.policy.check(source.location, expected: step.previous) == step.oldSeal, .changed)
        }
        let policy = back || step.release == nil ? source.policy.restoration : source.policy
        try checkUpdate(try policy.check(incoming, expected: expected) == seal, .changed)
        if !back { try ProcessStamp.ensureFree(source.location, except: [getpid()]) }
        try checkUpdate(try exchanged(step) == back, .changed)
        try checkUpdate(renameatx_np(parent.fd, name, shelf.fd, step.slot.rawValue, UInt32(RENAME_SWAP)) == 0)
        try parent.sync()
        try shelf.sync()
    }

    /// A journal is durable before the only rename. A crash before the final write is
    /// treated like an unsuccessful launch, even if the candidate had answered.
    func run(_ step: PendingUpdate, start: () throws -> Bool, observe: (Point) throws -> Void = { _ in }) throws {
        try validate(step)
        try checkUpdate(try !exchanged(step), .changed)
        try checkUpdate(try storage.state().pending == nil, .busy)
        let copies = try UpdateCopies(storage)
        let bytes = try copies.save(step.id)
        try copies.reserve(bytes, in: storage.folder)
        var recorded = false
        defer { if !recorded { try? storage.folder.releaseReserve() } }
        try storage.change { state in
            try checkUpdate(state.pending == nil, .busy)
            state.path = source.location.path
            // Prepare both outcomes now. Recovery can finish on a full disk.
            var back = state
            back.failed = step.next.build
            back.notice = "failed"
            try storage.folder.store(back, "rollback")
            back.notice = "restoreFailed"
            try storage.folder.store(back, "keep-data")
            state.pending = step
        }
        recorded = true
        try observe(.recorded)
        try swap(step, back: false)
        try observe(.swapped)
        let healthy = try start()
        try observe(.launched)
        guard healthy else {
            try recover(step, observe: observe)
            throw UpdateFault.startup
        }
        try checkUpdate(try exchanged(step), .changed)
        try storage.change { state in
            try checkUpdate(state.pending?.id == step.id, .changed)
            state.pending = nil
            state.previous = PreviousApp(version: step.previous, until: Date().addingTimeInterval(14 * 86400),
                                         bytes: step.oldSeal.bytes, slot: step.slot, seal: step.oldSeal)
            state.lastBuild = step.next.build
            state.installed = step.release
            state.notice = "installed"
            if try Build(step.next.build) < Build(step.previous.build) { state.skipped = step.previous.build }
        }
        try? storage.folder.releaseReserve()
        try? storage.folder.discard("rollback")
        try? storage.folder.discard("keep-data")
        try observe(.committed)
    }

    // Only the failure to restore a snapshot removes the first file
    // while the journal still names a pending exchange.
    private static func keepingData(_ folder: UpdateFolder) -> Bool {
        (try? folder.identity("rollback")) == nil && (try? folder.identity("keep-data")) != nil
    }

    func recover(_ step: PendingUpdate, observe: (Point) throws -> Void = { _ in },
                 restore: (UpdateStorage, UUID) throws -> Void = { try UpdateCopies($0).restore($1) }) throws {
        let state = try storage.state()
        try checkUpdate(state.pending?.id == step.id && state.path == source.location.path, .changed)
        try storage.folder.releaseReserve()
        var kept = Self.keepingData(storage.folder)
        if try parent.identity(name) != step.old {
            try checkUpdate(try exchanged(step), .changed)
            do {
                if !kept { try restore(storage, step.id) }
            } catch {
                // Remember the outcome across a crash on either side of the swap.
                kept = true
                _ = unlinkat(storage.folder.fd, "rollback", 0)
                try? storage.folder.sync()
            }
            try swap(step, back: true)
        }
        try observe(.reverted)
        try Self.clear(step, storage: storage, source: source, kept: kept)
    }

    static func clear(_ step: PendingUpdate, storage: UpdateStorage, source: UpdateSource, kept: Bool = false) throws {
        let parent = try UpdateFolder(source.location.deletingLastPathComponent(), privateFolder: false)
        try checkUpdate(parent.id == step.parent && (try parent.identity(source.location.lastPathComponent)) == step.old, .changed)
        let folder = storage.folder
        let lock = try folder.lock("writing", wait: .seconds(5))
        defer { try? lock.close() }
        var state = try storage.state()
        try checkUpdate(state.pending?.id == step.id, .changed)
        try folder.releaseReserve()
        state.pending = nil
        state.failed = step.next.build
        let keepData = kept || keepingData(folder)
        let outcome = keepData ? "keep-data" : "rollback"
        state.notice = keepData ? "restoreFailed" : "failed"
        if (try? folder.read(UpdateState.self, outcome)) == state,
           renameat(folder.fd, outcome, folder.fd, "state") == 0 {
            try folder.sync()
        } else {
            try folder.store(state, "state")
        }
        try? folder.discard("rollback")
        try? folder.discard("keep-data")
    }

    func clean(now: Date = Date()) throws {
        let state = try storage.state()
        guard state.pending == nil else { return }
        try storage.folder.releaseReserve()
        guard state.path == source.location.path else { return }
        if let previous = state.previous, previous.until <= now {
            try storage.change { $0.previous = nil }
        }
        let keep = try storage.state().previous?.slot
        for slot in [UpdateSlot.first, .second] where slot != keep { try shelf.discard(slot.rawValue) }
    }
}

extension UpdateStorage {
    public func prepare(_ release: UpdateRelease?, from source: UpdateSource) throws -> PreparedUpdate {
        let lock = try folder.lock("exchange")
        defer { try? lock.close() }
        do { return try Exchange(self, source).prepare(release) }
        catch {
            if release != nil, let received = try? folder.lock("receiving") {
                defer { try? received.close() }
                for name in ["unpack", "partial", "resume"] { try? folder.discard(name) }
            }
            throw error
        }
    }
}
