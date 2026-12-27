import Foundation

/// Display only. A saved row cannot be used as a session or a work instruction.
struct LaunchList: Codable, Equatable, Sendable {
    struct Row: Codable, Equatable, Identifiable, Sendable {
        let id: String
        let title: String
        let folder: String?
        let startsGroup: Bool
    }

    let version: Int
    let serverID: String
    let rows: [Row]

    init(serverID: String, groups: SessionGroups) {
        version = 1
        self.serverID = serverID
        var visible: [Row] = []
        for group in groups.groups {
            for (index, entry) in groups.entries(in: group).enumerated() {
                let row: Row
                switch entry {
                case let .session(session):
                    let folder = session.hasNoProject ? "" : (session.effectiveProjectPath as NSString).lastPathComponent
                    row = Row(id: session.id, title: String(session.title.prefix(160)),
                              folder: String(folder.prefix(64)), startsGroup: index == 0)
                case let .plan(plan):
                    row = Row(id: entry.id, title: String(plan.title.prefix(160)), folder: nil, startsGroup: index == 0)
                }
                visible.append(row)
                if visible.count == 80 { break }
            }
            if visible.count == 80 { break }
        }
        rows = visible
    }
}

@MainActor
final class LaunchListStore {
    private let file: URL
    private var saved: LaunchList?
    private var purged: Set<String> = []

    func forget(_ id: String) {
        purged.insert(id)
        if saved?.rows.contains(where: { $0.id == id }) == true { clear() }
    }

    init(folder: URL = URL.applicationSupportDirectory.appending(path: "Hypergravity")) {
        file = folder.appending(path: "launch.json")
    }

    func read(serverID: String?) -> LaunchList? {
        guard let serverID, !serverID.isEmpty,
              let attributes = try? FileManager.default.attributesOfItem(atPath: file.path),
              attributes[.type] as? FileAttributeType == .typeRegular,
              attributes[.posixPermissions] as? Int == 0o600,
              (attributes[.size] as? Int ?? Int.max) <= 262144,
              let data = try? Data(contentsOf: file),
              let list = try? JSONDecoder().decode(LaunchList.self, from: data),
              list.version == 1, list.serverID == serverID, list.rows.count <= 80,
              Set(list.rows.map(\.id)).count == list.rows.count else {
            clear()
            return nil
        }
        saved = list
        return list
    }

    /// Commit removals before returning. Progress updates with unchanged titles cost no writes.
    func save(_ list: LaunchList) {
        guard !list.serverID.isEmpty else { return clear() }
        purged.formIntersection(list.rows.map(\.id))
        guard purged.isEmpty else { return }
        guard saved != list else { return }
        let folder = file.deletingLastPathComponent()
        let temporary = folder.appending(path: UUID().uuidString)
        do {
            let data = try JSONEncoder().encode(list)
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
            guard data.count <= 262144, FileManager.default.createFile(
                atPath: temporary.path, contents: nil, attributes: [.posixPermissions: 0o600]
            ) else { return clear() }
            defer { unlink(temporary.path) }
            try data.write(to: temporary)
            guard rename(temporary.path, file.path) == 0 else { return clear() }
            saved = list
        } catch {
            clear()
        }
    }

    func clear() {
        saved = nil
        unlink(file.path)
    }
}
