import SwiftUI

struct CloneProject: Codable, Identifiable, Sendable {
    let address: String
    let path: String
    let size: Int64?
    var id: String { path }

    var question: Sure {
        var facts = [address, PathWords.short(path)]
        if let size { facts.append(ByteCountFormatter.string(fromByteCount: size, countStyle: .file)) }
        return Sure(title: Copy.Project.fetchQuestion, action: Copy.Project.fetchProject, facts: facts,
                    undo: Copy.Project.fetchUndo, reversible: true, destructive: false)
    }

    struct Request: Encodable, Sendable {
        let id: UUID
        let operation: String
        let address: String
        let parent: String
    }
}

extension APIClient {
    func cloneProject(_ request: CloneProject.Request) async throws -> CloneProject? {
        try await send(method: "POST", path: "/api/project/clone", body: request, timeout: 1810)
    }
}

struct CloneChoice: View {
    let client: APIClient
    let parent: String
    let choose: (String) -> Void

    @State private var expanded = false
    @State private var address = ""
    @State private var proposed: CloneProject?
    @State private var job: Task<Void, Never>?
    @State private var problem: String?
    @State private var running: UUID?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let id = running {
                HStack {
                    ProgressView().controlSize(.small)
                    Button(Copy.Row.stop, .stop) { stop(id) }
                }
            } else if expanded {
                TextField(Copy.Project.repoAddress, text: $address)
                    .autocorrectionDisabled()
                    .onSubmit { begin(nil) }
                Button(Copy.Project.fetchProject) { begin(nil) }
                    .disabled(address.isEmpty)
            } else {
                Button(Copy.Project.fromAddress) { expanded = true }
            }
            if let problem { Text(verbatim: problem).foregroundStyle(HG.muted) }
        }
        .sheet(item: $proposed) { plan in
            SureLocal(plan.question) { begin(plan) }
        }
        .onDisappear { if let running { stop(running) } }
    }

    private func begin(_ plan: CloneProject?) {
        guard running == nil, !address.isEmpty else { return }
        let id = UUID()
        let request = CloneProject.Request(id: id, operation: plan == nil ? "preview" : "fetch",
                                           address: plan?.address ?? address,
                                           parent: plan.map { URL(fileURLWithPath: $0.path).deletingLastPathComponent().path } ?? parent)
        running = id
        problem = nil
        job = Task {
            defer { if running == id { running = nil } }
            do {
                guard let result = try await client.cloneProject(request), !Task.isCancelled else { return }
                if plan == nil { proposed = result } else {
                    running = nil
                    choose(result.path)
                }
            } catch {
                if !Task.isCancelled { problem = error.localizedDescription }
            }
        }
    }

    private func stop(_ id: UUID) {
        job?.cancel()
        Task {
            _ = try? await client.cloneProject(.init(id: id, operation: "stop", address: "", parent: ""))
        }
    }
}
