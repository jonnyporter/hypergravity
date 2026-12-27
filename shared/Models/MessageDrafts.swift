import Foundation
import Observation
import os

/// One private snapshot per installation. Nothing here is part of a session request.
@MainActor @Observable
final class MessageDrafts {
    struct Entry: Codable, Sendable, Equatable {
        let text: String
        let pictures: [String]
    }

    #if HG_TESTING
    /// A test reads nothing that a run before it has left, and leaves nothing with the person.
    static let shared = MessageDrafts(folder: URL.temporaryDirectory
        .appendingPathComponent("MessageDrafts-\(ProcessInfo.processInfo.processIdentifier)"))
    #else
    static let shared = MessageDrafts(folder: URL.applicationSupportDirectory
        .appendingPathComponent(Bundle.main.bundleIdentifier ?? "Hypergravity")
        .appendingPathComponent("MessageDrafts"))
    #endif
    private let folder: URL
    private let writer = DispatchQueue(label: "MessageDrafts", qos: .utility)
    @ObservationIgnored private var entries: [String: Entry]
    @ObservationIgnored private var order: [String]
    private let pending = OSAllocatedUnfairLock<Snapshot?>(initialState: nil)
    private(set) var keys: Set<String> = []
    @ObservationIgnored private var checked: Set<String> = []
    @ObservationIgnored private var lastCount: Int?
    private(set) var generation = 0

    init(folder: URL) {
        self.folder = folder
        let data = try? Data(contentsOf: folder.appendingPathComponent("messages"))
        let saved = data.flatMap { try? JSONDecoder().decode(Snapshot.self, from: $0) }
        entries = saved?.entries ?? [:]
        order = saved?.order ?? []
        keys = Set(entries.keys)
    }

    private struct Snapshot: Codable, Sendable {
        let entries: [String: Entry]
        let order: [String]
    }

    static func project(_ path: String?) -> String { "project:" + (path ?? "") }
    subscript(key: String) -> Entry? { entries[key] }

    func put(_ key: String, _ text: String, _ pictures: [String] = []) {
        let keep = !text.isEmpty || !pictures.isEmpty
        let value = Entry(text: text, pictures: pictures.reduce(0) { $0 + $1.utf8.count } <= 2_000_000 ? pictures : [])
        guard entries[key] != (keep ? value : nil) else { return }
        order.removeAll { $0 == key }
        entries[key] = nil
        if !value.text.isEmpty || !value.pictures.isEmpty {
            entries[key] = value
            order.append(key)
        }
        var size = entries.values.reduce(0) { sum, entry in
            sum + entry.text.utf8.count + entry.pictures.reduce(0) { $0 + $1.utf8.count }
        }
        while order.count > 200 || size > 8_000_000 {
            guard let first = order.first else { break }
            order.removeFirst()
            if let old = entries.removeValue(forKey: first) {
                size -= old.text.utf8.count + old.pictures.reduce(0) { $0 + $1.utf8.count }
            }
        }
        if keys != Set(entries.keys) { keys = Set(entries.keys) }
        // Keep the deadline on the writer even while the main actor is busy.
        let snapshot = Snapshot(entries: entries, order: order)
        let schedule = pending.withLock { state in
            let first = state == nil
            state = snapshot
            return first
        }
        if schedule {
            writer.asyncAfter(deadline: .now() + 1) { [pending, folder] in
                Self.save(pending, in: folder)
            }
        }
    }

    /// A missing row could be archived. Only a complete response can confirm deletion.
    func reconcile(_ visible: Set<String>, archived: Int?, client: APIClient?) {
        guard let client, let archived else { return }
        let missing = keys.subtracting(visible).filter { !$0.contains(":") }
        guard lastCount != archived || checked != missing else { return }
        lastCount = archived
        checked = missing
        guard !missing.isEmpty else { return }
        let epoch = generation
        let before = entries
        Task {
            guard let result = try? await client.fetchSessionsList(includeArchived: true),
                  result.archivedCount != nil, result.hasMore != true, generation == epoch else {
                checked = []
                return
            }
            let found = Set(result.sessions.map(\.id))
            for id in missing.subtracting(found) where before[id] == entries[id] {
                put(id, "")
            }
        }
    }

    func erase() {
        generation += 1
        checked = []
        keys = []
        entries = [:]
        order = []
        pending.withLock { $0 = Snapshot(entries: [:], order: []) }
        flush()
    }

    func flush() {
        writer.async { [pending, folder] in Self.save(pending, in: folder) }
    }

    nonisolated private static func save(_ pending: OSAllocatedUnfairLock<Snapshot?>, in folder: URL) {
        let next = pending.withLock { state in
            defer { state = nil }
            return state
        }
        guard let state = next else { return }
        let file = folder.appendingPathComponent("messages")
        if state.entries.isEmpty {
            try? FileManager.default.removeItem(at: file)
            return
        }
        do {
            var directory = folder
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
            var flags = URLResourceValues()
            flags.isExcludedFromBackup = true
            try directory.setResourceValues(flags)
            let data = try JSONEncoder().encode(state)
            #if os(iOS)
            try data.write(to: file, options: [.atomic, .completeFileProtection])
            #else
            try data.write(to: file, options: .atomic)
            #endif
        } catch {
            // Keep the in-memory draft and never log its contents.
        }
    }

    func finish() async {
        flush()
        await withCheckedContinuation { done in writer.async { done.resume() } }
    }
}
