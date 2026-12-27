import SwiftUI

struct MacStorage: Decodable {
    struct Project: Decodable, Identifiable {
        let path: String
        let copies: ProjectSpace
        let checkpoints: Int64?
        var id: String { path }
    }

    let conversations, kept: Int64
    let projects: [Project]
    var copies: Int64 { projects.reduce(0) { $0 + $1.copies.totalBytes } }
    var checkpoints: Int64 { projects.reduce(0) { $0 + ($1.checkpoints ?? 0) } }
}

struct ThisMacPage: View {
    @Environment(AppModel.self) private var app
    @State private var storage: MacStorage?
    @State private var busy = false
    @State private var notice: String?
    @State private var toClear: MacStorage.Project?

    private struct Change: Encodable {
        enum Kind: String, Encodable { case conversations, kept, checkpoints }
        let kind: Kind
        var path: String?
        var confirm = true
    }

    var body: some View {
        PageScroll {
            DoctorSection { refresh() }
            Group {
                HStack {
                    MacLabel(Copy.List.diskUse)
                    Spacer()
                    if busy { ProgressView().controlSize(.small) }
                    Button(Copy.List.measure) { refresh() }
                }
                if let storage {
                    row(Copy.List.storedChats, storage.conversations) {
                        Button(Copy.List.packChats) { change(Change(kind: .conversations)) }
                    }
                    row(Copy.List.storedCopies, storage.copies) {}
                    ForEach(storage.projects.filter { $0.copies.clearableBytes > 0 }) { project in
                        projectRow(project) {
                            Button(Copy.List.clearBuilds) { toClear = project }
                        }
                    }
                    row(Copy.List.storedGit, storage.checkpoints) {}
                    ForEach(storage.projects.filter { ($0.checkpoints ?? 0) > 0 }) { project in
                        projectRow(project) {
                            Button(Copy.List.packGit) { change(Change(kind: .checkpoints, path: project.path)) }
                        }
                    }
                    row(Copy.List.storedStates, storage.kept) {
                        Button(Copy.List.clearStates) { change(Change(kind: .kept)) }.disabled(storage.kept == 0)
                    }
                }
                if let notice { Text(notice).type(.macBody).padding(.top, 12) }
            }.disabled(busy || app.client == nil)
        }
        .sheet(item: $toClear) { project in
            ClearCachesSheet(space: project.copies, onCancel: { toClear = nil }, onConfirm: {
                toClear = nil
                clear(project)
            })
        }
        .task(id: app.isConnected) {
            storage = nil
            if app.isConnected { await run() }
        }
    }

    @ViewBuilder private func row(_ name: String, _ bytes: Int64, @ViewBuilder action: () -> some View) -> some View {
        HG.rule.frame(height: 1)
        HStack {
            Text(name).type(.macRow)
            Spacer()
            Text(ProjectSpace.formatDecimalSize(bytes)).type(.macBody).foregroundStyle(HG.muted)
            action()
        }.padding(.vertical, 14)
    }

    private func projectRow(_ project: MacStorage.Project, @ViewBuilder action: () -> some View) -> some View {
        HStack {
            Text(verbatim: project.path).lineLimit(1).truncationMode(.middle).help(project.path)
            Spacer()
            action()
        }.padding(.bottom, 10)
    }

    private func refresh() { Task { await run() } }

    private func change(_ item: Change) {
        Task {
            await run { client in
                let _: [String: Bool] = try await client.send(
                    method: "POST", path: "/api/storage", body: item, timeout: 180
                )
                return nil
            }
        }
    }

    private func clear(_ project: MacStorage.Project) {
        guard let request = project.copies.clearRequest(path: project.path, confirmed: true) else { return }
        Task { await run { try await $0.clearProjectSpace(request).line } }
    }

    private func run(_ action: (@MainActor (APIClient) async throws -> String?)? = nil) async {
        guard let client = app.client, !busy else { return }
        busy = true
        defer { busy = false }
        notice = nil
        do {
            notice = try await action?(client)
            storage = try await client.send(method: "GET", path: "/api/storage", timeout: 120)
        } catch {
            guard !error.isCancellation else { return }
            if let error = error as? APIError, error.isMissingRoute {
                notice = Copy.Screen.labelHypergravityOnYourMacIsAnOlder
            } else {
                notice = error.localizedDescription
            }
        }
    }
}
