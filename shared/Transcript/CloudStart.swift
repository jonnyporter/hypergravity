import SwiftUI

extension Notification.Name {
    static let cloudChanged = Notification.Name("CloudChanged")
}

@MainActor @Observable
final class CloudStart {
    var project: CloudProject?
    var chosen = false
    var busy = false
    var checking = false
    private(set) var offline = false
    var problem: String?
    var question: String?
    var session: CloudReceipt?
    private var client: APIClient?
    private var folder = ""
    private var revision = 0

    func watch(_ api: APIClient?, folder path: String) async {
        if folder != path || client !== api {
            revision += 1
            folder = path
            client = api
            project = nil
            offline = false
            chosen = false
            question = nil
            session = nil
            busy = false
            checking = false
            problem = nil
        }
        guard api != nil, !WithoutProject.covers(path) else { return }
        while !Task.isCancelled {
            if !busy && question == nil { await refresh() }
            do { try await Task.sleep(for: .seconds(60)) } catch { return }
        }
    }

    func choose() {
        chosen.toggle()
        problem = nil
        checking = chosen
        Task { await refresh() }
    }

    private func refresh() async {
        guard let client else { return }
        revision += 1
        let id = revision
        defer { if revision == id { checking = false } }
        do {
            let result = try await client.cloudProject(folder, inspect: chosen)
            guard id == revision, !Task.isCancelled, question == nil else { return }
            if chosen && project?.repository != result.repository {
                chosen = false
            }
            project = result
            offline = false
        } catch {
            if id == revision && !Task.isCancelled { offline = true }
        }
    }

    func push() {
        guard let client, let project, !busy, !offline else { return }
        busy = true
        revision += 1
        let id = revision
        problem = nil
        Task {
            do { try await client.pushCloud(folder, project: project) }
            catch is CancellationError {}
            catch { if id == revision { problem = error.localizedDescription } }
            guard id == revision else { return }
            busy = false
            checking = true
            await refresh()
        }
    }

    func canSend(_ text: String) -> Bool {
        chosen && !busy && !checking && question == nil && project?.offersStart == true &&
        project?.pushed == true && !offline &&
        !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    func send(_ text: String, agree: Bool = false, clear: @escaping () -> Void) {
        guard let project, let client, canSend(text) else { return }
        let draft = PastedDraft(text)
        guard draft.given.isEmpty, draft.files.isEmpty else { problem = Copy.Cloud.textOnly; return }
        if !agree && project.agreed != true { question = text; return }
        revision += 1
        let id = revision
        busy = true
        problem = Copy.Cloud.starting
        Task {
            do {
                let item = try await client.startCloud(folder, project: project, text: text, agree: agree)
                NotificationCenter.default.post(name: .cloudChanged, object: nil)
                guard id == revision else { return }
                clear()
                session = item
                problem = nil
            } catch let error as APIError where error.statusCode == 409 {
                if id == revision { problem = error.localizedDescription }
            } catch {
                NotificationCenter.default.post(name: .cloudChanged, object: nil)
                if id == revision { problem = Copy.Cloud.uncertain }
            }
            guard id == revision else { return }
            busy = false
            await refresh()
        }
    }
}

struct CloudChip: View {
    let start: CloudStart

    var body: some View {
        if start.project?.offersStart == true || start.chosen {
            let title = start.chosen ? Copy.Cloud.cloud : Copy.Cloud.mac
            Button(action: start.choose) {
                HStack(spacing: 5) {
                    IconView(start.chosen ? .cloud : .mac, size: Sized.iconSmall, color: HG.muted)
                    #if os(iOS)
                    if start.chosen { Text(verbatim: title).lineLimit(1) }
                    #else
                    Text(verbatim: title).lineLimit(1)
                    #endif
                }
            }
            #if os(macOS)
            .buttonStyle(.macQuiet())
            .help(start.chosen ? Copy.Cloud.mac : Copy.Cloud.cloud)
            #else
            .buttonStyle(.quiet())
            #endif
            .accessibilityLabel(title)
            .accessibilityHint(start.chosen ? Copy.Cloud.mac : Copy.Cloud.cloud)
            .disabled(start.busy)
        }
    }
}

struct CloudNotice: View {
    let start: CloudStart

    private func notice(_ project: CloudProject) -> String {
        if start.checking { return Copy.Cloud.checking }
        if start.offline { return Copy.Cloud.offline }
        if !project.offersStart { return Copy.Cloud.unavailable }
        guard let pushed = project.pushed else { return Copy.Cloud.check }
        if !pushed {
            return project.remaining.isEmpty ? Copy.Cloud.missing : Copy.Cloud.missing + " " + project.remaining
        }
        return project.remaining
    }

    var body: some View {
        if start.chosen, let project = start.project {
            let line = start.problem ?? notice(project)
            if !line.isEmpty {
                HStack(spacing: 10) {
                    Text(verbatim: line).type(Sized.note).foregroundStyle(HG.muted)
                    if !start.checking && !start.busy && !start.offline && (project.pushed == false || (project.commits ?? 0) > 0) {
                        Button(Copy.Sure.push, action: start.push)
                            #if os(macOS)
                            .buttonStyle(.macQuiet(HG.accentText))
                            #else
                            .buttonStyle(.quiet(HG.accentText))
                            #endif
                            .fixedSize()
                    }
                    if start.problem == Copy.Cloud.uncertain {
                        Link(destination: URL(string: "https://claude.ai/code")!) {
                            IconView(.outside, size: Sized.iconSmall, color: HG.accentText)
                        }.accessibilityLabel(Copy.Cloud.web)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }
}

struct CloudPresentation: ViewModifier {
    @Bindable var start: CloudStart
    let client: APIClient?
    let folder: String
    @Binding var text: String
    let open: (SessionSummary) -> Void
    @Environment(\.scenePhase) private var phase

    func body(content: Content) -> some View {
        content
            .task(id: Watch(folder: folder, client: client.map(ObjectIdentifier.init), active: phase == .active)) {
                if phase == .active { await start.watch(client, folder: folder) }
            }
            .sheet(isPresented: Binding(get: { start.question != nil }, set: { if !$0 { start.question = nil } })) {
                if let project = start.project, let message = start.question {
                    SureLocal(project.consent) {
                        start.question = nil
                        guard message == text else { return }
                        start.send(message, agree: true) { if message == text { text = "" } }
                    }
                }
            }
            .sheet(item: $start.session) { item in
                CloudPage(client: client, folder: folder, item: item, open: open)
            }
    }

    private struct Watch: Equatable {
        let folder: String
        let client: ObjectIdentifier?
        let active: Bool
    }
}
