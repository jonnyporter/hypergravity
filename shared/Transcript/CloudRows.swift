import SwiftUI

/// Only receipt ids are kept on this device. The helper owns the messages.
@MainActor @Observable
final class CloudHistory {
    private(set) var folders: [String] = []
    private var rows: [String: [CloudReceipt]] = [:]
    private let defaults: UserDefaults
    private let key = "ForgottenCloudReceipts"
    private weak var source: APIClient?

    init(defaults: UserDefaults = .standard) { self.defaults = defaults }

    func items(_ folder: String) -> [CloudReceipt] { rows[folder] ?? [] }

    func forget(_ id: String) {
        defaults.set((defaults.stringArray(forKey: key) ?? []) + [id], forKey: key)
        for path in folders { rows[path]?.removeAll { $0.id == id } }
        folders.removeAll { rows[$0]?.isEmpty != false }
        NotificationCenter.default.post(name: .cloudChanged, object: nil)
    }

    func update(_ folder: String, sessions: [CloudReceipt]) {
        let hidden = Set(defaults.stringArray(forKey: key) ?? [])
        rows[folder] = sessions.filter { !hidden.contains($0.id) }
        if rows[folder]?.isEmpty == true { folders.removeAll { $0 == folder } }
        else if !folders.contains(folder) { folders.append(folder) }
    }

    func refresh(_ client: APIClient?) async {
        if source !== client {
            folders = []
            rows = [:]
            source = client
        }
        guard let client, let paths = try? await client.cloudFolders(), !Task.isCancelled else { return }
        folders.removeAll { !paths.contains($0) }
        rows = rows.filter { paths.contains($0.key) }
        for path in paths {
            guard !Task.isCancelled else { return }
            if let project = try? await client.cloudProject(path, inspect: true), !Task.isCancelled {
                update(path, sessions: project.sessions ?? [])
            }
        }
    }
}

struct CloudList: ViewModifier {
    let client: APIClient?
    var visible = true
    @Environment(\.scenePhase) private var phase
    @State private var history = CloudHistory()
    @State private var revision = 0

    private struct Watch: Equatable {
        let client: ObjectIdentifier?
        let active: Bool
        let revision: Int
    }

    func body(content: Content) -> some View {
        let watch = Watch(client: client.map(ObjectIdentifier.init), active: visible && phase == .active, revision: revision)
        content.environment(history)
            .onReceive(NotificationCenter.default.publisher(for: .cloudChanged)) { _ in revision += 1 }
            .task(id: watch) {
                guard watch.active else { return }
                while !Task.isCancelled {
                    await history.refresh(client)
                    do { try await Task.sleep(for: .seconds(60)) } catch { return }
                }
            }
    }
}

struct CloudRows: View {
    let client: APIClient?
    var folder: String?
    var excluding: [String] = []
    let open: (SessionSummary) -> Void
    @Environment(CloudHistory.self) private var history
    private struct Selection: Identifiable {
        let folder: String
        let item: CloudReceipt
        var id: String { item.id }
    }

    @State private var selected: Selection?
    @State private var forgetting: CloudReceipt?

    var body: some View {
        ForEach(folder.map { [$0] } ?? history.folders.filter { !excluding.contains($0) }, id: \.self) { path in
            if folder == nil {
                Text(verbatim: PathWords.name(path)).type(Sized.note).foregroundStyle(HG.muted)
                    .padding(.top, 12)
            }
            ForEach(history.items(path)) { item in
                HStack(spacing: 8) {
                    Button { selected = Selection(folder: path, item: item) } label: { CloudRow(item: item) }
                        .buttonStyle(.plain)
                        .contextMenu {
                            Button(Copy.Cloud.forget, sign: .trash) { forgetting = item }
                        }
                        .accessibilityAction(named: Text(Copy.Cloud.forget)) { forgetting = item }
                    IconButton(.trash, Copy.Cloud.forget, color: HG.muted) { forgetting = item }
                        .accessibilityHint(Text(verbatim: item.messages.first ?? Copy.Cloud.cloud))
                }
            }
        }
        .sheet(item: $selected) { selection in
            CloudPage(client: client, folder: selection.folder, item: selection.item, open: open)
        }
        .sheet(item: $forgetting) { item in
            SureLocal(Sure(title: Copy.Cloud.forgetTitle, action: Copy.Cloud.forget,
                           facts: [item.messages.first ?? Copy.Cloud.cloud, Copy.Cloud.forgetDetail], undo: Copy.Sure.undo,
                           reversible: false, destructive: false)) { history.forget(item.id) }
        }
    }
}

struct CloudRow: View {
    let item: CloudReceipt

    var body: some View {
        HStack(spacing: 10) {
            IconView(.cloud, size: Sized.iconSmall, color: HG.muted)
            VStack(alignment: .leading, spacing: 3) {
                Text(verbatim: item.messages.first ?? Copy.Cloud.cloud)
                    .type(Sized.text).foregroundStyle(HG.ink).lineLimit(1)
                Text(verbatim: item.local == nil && item.remote != nil && item.candidates?.isEmpty == true ? Copy.Cloud.active : item.status).type(Sized.note).foregroundStyle(HG.muted).lineLimit(2)
            }
            Spacer(minLength: 0)
        }
        .padding(.vertical, 8)
        .contentShape(Rectangle())
    }
}
