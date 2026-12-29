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
    private let rootFolder: URL
    private var folder: URL
    private let writer = DispatchQueue(label: "MessageDrafts", qos: .utility)
    @ObservationIgnored private var entries: [String: Entry]
    @ObservationIgnored private var order: [String]
    private let pending = OSAllocatedUnfairLock<[URL: Snapshot]>(initialState: [:])
    private(set) var keys: Set<String> = []
    @ObservationIgnored private var checked: Set<String> = []
    @ObservationIgnored private var lastCount: Int?
    private(set) var generation = 0
    @ObservationIgnored private var currentComputerID: String?

    init(folder: URL) {
        self.rootFolder = folder
        self.folder = folder
        let data = try? Data(contentsOf: folder.appendingPathComponent("messages"))
        let saved = data.flatMap { try? JSONDecoder().decode(Snapshot.self, from: $0) }
        entries = saved?.entries ?? [:]
        order = saved?.order ?? []
        keys = Set(entries.keys)
    }

    private static func folderForComputer(_ serverID: String?, under root: URL) -> URL {
        guard let serverID, !serverID.isEmpty else { return root }
        let safe = serverID.unicodeScalars.map { CharacterSet.alphanumerics.contains($0) || $0 == "-" || $0 == "_" ? String($0) : "_" }.joined()
        guard !safe.isEmpty else { return root }
        return root.appendingPathComponent("computer-\(safe)")
    }

    /// Switches active draft storage to a specific paired computer so drafts and reconciliation stay isolated per computer.
    func switchComputer(to computerID: String?, allowLegacyMigration: Bool = true) {
        let normalized = computerID?.trimmingCharacters(in: .whitespacesAndNewlines)
        let targetID = (normalized?.isEmpty == false) ? normalized : nil
        guard targetID != currentComputerID else { return }
        let previousFolder = folder
        let targetFolder = Self.folderForComputer(targetID, under: rootFolder)
        writer.sync { [pending] in
            Self.save(pending, in: previousFolder)
            Self.save(pending, in: targetFolder)
        }
        currentComputerID = targetID
        // Migrate legacy unscoped drafts only when initializing the sole paired computer.
        let legacyFile = rootFolder.appendingPathComponent("messages")
        let targetFile = targetFolder.appendingPathComponent("messages")
        if allowLegacyMigration,
           targetID != nil,
           !FileManager.default.fileExists(atPath: targetFile.path),
           FileManager.default.fileExists(atPath: legacyFile.path) {
            try? FileManager.default.createDirectory(at: targetFolder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            try? FileManager.default.moveItem(at: legacyFile, to: targetFile)
        }
        folder = targetFolder
        generation += 1
        checked = []
        lastCount = nil
        let data = try? Data(contentsOf: targetFile)
        let saved = data.flatMap { try? JSONDecoder().decode(Snapshot.self, from: $0) }
        entries = saved?.entries ?? [:]
        order = saved?.order ?? []
        keys = Set(entries.keys)
    }

    /// Removes persisted drafts for a specific unpaired computer without affecting other paired computers.
    func eraseComputer(_ serverID: String?) {
        let normalized = serverID?.trimmingCharacters(in: .whitespacesAndNewlines)
        let targetID = (normalized?.isEmpty == false) ? normalized : nil
        if targetID == currentComputerID {
            erase()
            return
        }
        guard let targetID else { return }
        let targetFolder = Self.folderForComputer(targetID, under: rootFolder)
        _ = pending.withLock { $0.removeValue(forKey: targetFolder) }
        writer.sync {
            try? FileManager.default.removeItem(at: targetFolder)
        }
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
        let targetFolder = folder
        let schedule = pending.withLock { state in
            let first = state[targetFolder] == nil
            state[targetFolder] = snapshot
            return first
        }
        if schedule {
            writer.asyncAfter(deadline: .now() + 1) { [pending, targetFolder] in
                Self.save(pending, in: targetFolder)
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
        lastCount = nil
        keys = []
        entries = [:]
        order = []
        let targetFolder = folder
        pending.withLock { $0[targetFolder] = Snapshot(entries: [:], order: []) }
        flush()
    }

    func flush() {
        let targetFolder = folder
        writer.async { [pending, targetFolder] in Self.save(pending, in: targetFolder) }
    }

    nonisolated private static func save(_ pending: OSAllocatedUnfairLock<[URL: Snapshot]>, in folder: URL) {
        let next = pending.withLock { state in
            state.removeValue(forKey: folder)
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
