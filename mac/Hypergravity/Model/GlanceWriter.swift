import Foundation
import WidgetKit

/// One writer for the running helper. A reply from an earlier helper cannot replace its snapshot.
@MainActor
final class GlanceWriter {
    private(set) var task: Task<Void, Never>?
    private var identity: WidgetConnectionCredentials?
    private var next: Date = .distantPast
    private let store: GlanceSnapshotStore
    private let credentials: any WidgetConnectionStoring
    private let reload: () -> Void
    private let read: () async throws -> GlanceSnapshot

    init(
        store: GlanceSnapshotStore = GlanceSnapshotStore(),
        credentials: any WidgetConnectionStoring = KeychainWidgetConnectionStore(requireAccessGroup: true),
        reload: @escaping () -> Void = { WidgetCenter.shared.reloadAllTimelines() },
        read: @escaping () async throws -> GlanceSnapshot = { try await WidgetClient().fetchGlance() }
    ) {
        self.store = store
        self.credentials = credentials
        self.reload = reload
        self.read = read
    }

    func connect(_ settings: WidgetConnectionCredentials) {
        guard settings != identity else { return }
        let previous = identity ?? credentials.load()
        disconnect()
        if previous?.serverID != settings.serverID {
            store.clear()
            reload()
        }
        guard let port = settings.loopbackPort, !settings.token.isEmpty, settings.serverID != nil,
              settings == WidgetConnectionCredentials(macName: settings.macName, loopbackPort: port,
                                                      token: settings.token, serverID: settings.serverID) else { return }
        do {
            try credentials.save(settings)
            identity = settings
        } catch {
            store.recordFailure()
            reload()
        }
    }

    func disconnect() {
        task?.cancel()
        task = nil
        identity = nil
        next = .distantPast
        try? credentials.clear()
    }

    func update(now: Date = Date(), force: Bool = false) {
        guard let identity, task == nil, force || now >= next else { return }
        next = now.addingTimeInterval(15)
        task = Task {
            guard !Task.isCancelled else { return }
            do {
                let snapshot = try await read()
                guard !Task.isCancelled, self.identity == identity else { return }
                write(snapshot, now: now)
            } catch {
                guard !Task.isCancelled, self.identity == identity else { return }
                write(nil, now: now)
            }
            task = nil
            reload()
        }
    }

    private func write(_ snapshot: GlanceSnapshot?, now: Date) {
        let save = { [store] in
            let current = store.load()?.updatedAt ?? 0
            if let snapshot {
                if snapshot.updatedAt >= current { store.save(snapshot) }
            } else if now.timeIntervalSince1970 >= current {
                store.recordFailure(at: now)
            }
        }
        #if HYPERGRAVITY_WIDGETS
        guard let folder = FileManager.default.containerURL(
            forSecurityApplicationGroupIdentifier: GlanceSnapshotStore.macAppGroup
        ) else { save(); return }
        NSFileCoordinator(filePresenter: nil).coordinate(
            writingItemAt: folder.appendingPathComponent("glance.snapshot.lock"),
            options: [], error: nil
        ) { _ in save() }
        #else
        save()
        #endif
    }
}
