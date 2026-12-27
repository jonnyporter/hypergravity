import SwiftUI

struct DoctorLine: Decodable {
    let text, result: String
    let action: String?
    var folder: String?

    var needsAttention: Bool { !["fine", "unused", "off"].contains(result) }
}

struct DoctorSection: View {
    @Environment(AppModel.self) private var app
    @State private var lines: [DoctorLine] = []
    @State private var busy = false
    @State private var problem: String?
    let changed: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if !app.isConnected {
                if let notice = HelperNotice(app.supervisor.state) {
                    NoticeView(notice: notice)
                } else {
                    Text(Copy.Screen.labelStarting)
                }
            } else if let client = app.client {
                HStack {
                    MacLabel(Copy.List.doctor)
                    Spacer()
                    if busy { ProgressView().controlSize(.small) }
                    Button(Copy.List.runChecks) { run(client) }
                    if lines.contains(where: \.needsAttention) {
                        Button(Copy.List.fix) { run(client, action: "safe") }
                    }
                }
                ForEach(lines.indices, id: \.self) { i in
                    let row = lines[i]
                    HStack {
                        Text(row.text).type(.macBody).foregroundStyle(row.needsAttention ? HG.ink : HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer()
                        if let folder = row.folder {
                            Button(Copy.Screen.labelShowInFinder) { Outside.showInFinder(folder) }
                        }
                        if row.action == "kept" {
                            Button(Copy.List.clearStates) { run(client, action: "kept") }
                        } else if row.action == "processes" {
                            Button(Copy.List.endLeft) { run(client, action: "processes") }
                        }
                    }
                }
                if let problem { Text(problem).type(.macBody) }
                SupportReportButton(client: client)
            }
        }
        .disabled(busy)
        .padding(.bottom, 24)
        .onChange(of: app.isConnected) { lines = [] }
    }

    private func run(_ client: APIClient, action: String? = nil) {
        guard !busy else { return }
        busy = true
        problem = nil
        Task {
            defer { busy = false }
            do {
                if action == "kept" {
                    let _: [String: Bool] = try await client.send(
                        method: "POST", path: "/api/storage", body: ClearStates(), timeout: 60
                    )
                    changed()
                }
                if let action, action != "kept" {
                    lines = try await client.send(
                        method: "POST", path: "/api/doctor", body: Repair(action: action), timeout: 60
                    )
                } else {
                    lines = try await client.send(method: "GET", path: "/api/doctor", timeout: 60)
                }
            } catch {
                guard !error.isCancellation else { return }
                lines = []
                problem = (error as? APIError)?.isMissingRoute == true
                    ? Copy.Screen.labelHypergravityOnYourMacIsAnOlder : error.localizedDescription
            }
        }
    }

    private struct ClearStates: Encodable {
        let kind = "kept"
        let confirm = true
    }

    private struct Repair: Encodable {
        let action: String
        let confirm: Bool

        init(action: String) {
            self.action = action
            confirm = action == "processes"
        }
    }
}
