import SwiftUI

struct ReferenceQuery: Hashable {
    let marker: Character
    let search: String
    let prefix: String

    init?(_ message: String) {
        let pasted = PastedDraft(message)
        let draft = pasted.prompt
        let token = draft[(draft.lastIndex(where: \.isWhitespace).map { draft.index(after: $0) } ?? draft.startIndex)...]
        guard let marker = token.first, "@#$/".contains(marker), token.count <= (marker == "@" ? 640 : 201),
              marker != "/" || (token.count == draft.count && pasted.files.isEmpty) else { return nil }
        self.marker = marker
        search = String(token.dropFirst())
        prefix = String(draft.dropLast(token.count))
    }

    func matching(_ choices: [ComposerReference]) -> [ComposerReference] {
        choices.filter {
            search.isEmpty || $0.title.localizedCaseInsensitiveContains(search)
                || $0.worker?.id.localizedCaseInsensitiveContains(search) == true
        }
    }

    func inserting(_ item: ComposerReference, into message: String) -> String {
        guard ReferenceQuery(message) == self else { return message }
        if item.isSnippet { return item.text }
        var pasted = PastedDraft(message)
        pasted.prompt = item.worker == nil ? prefix + item.text + " " : prefix
        return pasted.message
    }
}

struct ComposerReference: Identifiable, Hashable {
    let kind: String
    let title: String
    let text: String
    var isSnippet = false
    var worker: TurnWorker?
    var id: String { worker?.id ?? kind + "\n" + (isSnippet ? title : text) }

    static func agents(_ workers: [TurnWorker], query: ReferenceQuery) -> [Self] {
        let parts = query.search.split(separator: ":", maxSplits: 2, omittingEmptySubsequences: false).map(String.init)
        func row(_ worker: TurnWorker) -> Self {
            Self(kind: Copy.Screen.labelAgent, title: worker.title, text: "", worker: worker)
        }
        guard parts.count >= 2 else { return query.matching(workers.map(row)) }
        return workers.flatMap { worker -> [Self] in
            guard worker.agentID.caseInsensitiveCompare(parts[0]) == .orderedSame,
                  parts[1].isEmpty || worker.modelID.localizedCaseInsensitiveContains(parts[1]) else { return [] }
            guard parts.count == 3 else { return [row(worker)] }
            return (worker.efforts ?? []).filter { $0.hasPrefix(parts[2].lowercased()) }.map { effort in
                var selected = worker
                selected.effort = effort
                return row(selected)
            }
        }
    }

    static func session(_ session: SessionSummary) -> Self {
        let name = String(session.title.prefix(100))
        let note = (session.currentFocus ?? session.planSteps.last?.title ?? "").prefix(200)
        let text = "@[\(name)] (\(session.id))" + (note.isEmpty ? "" : " " + String(note))
        return Self(kind: Copy.Screen.referenceSession, title: name, text: text)
    }
}

extension TurnWorker {
    var token: String {
        let suffix = effort.map { ":" + $0 } ?? ((efforts ?? []).isEmpty ? "" : ":")
        return "@" + agentID + ":" + modelID + suffix
    }

    var chip: String { [title, Copy.Screen.oneMessage, blocked].compactMap { $0 }.joined(separator: " · ") }
}

struct ComposerReferences: View {
    let client: APIClient
    let session: SessionSummary
    @Binding var draft: String
    @ObservedObject var socket: SessionSocket
    var commands: [String] = []
    #if HG_TESTING
    var usesExamples = false
    #endif
    @State private var rows: [ComposerReference] = []
    @State private var removing: ComposerReference?
    @State private var issue: String?
    @State private var loaded: ReferenceQuery?

    var body: some View {
        let query = ReferenceQuery(draft)
        VStack(spacing: 0) {
            if let worker = socket.turnWorker {
                HStack {
                    VStack(alignment: .leading) {
                        Text(verbatim: worker.title + " · " + Copy.Screen.oneMessage).type(Sized.note)
                        if let why = worker.blocked {
                            Text(verbatim: why).type(Sized.note).foregroundStyle(HG.bad)
                            Button(Copy.Setup.retry) { Task { _ = await socket.checkWorker(worker) } }
                        }
                    }
                    if let efforts = worker.efforts, !efforts.isEmpty {
                        Menu(Copy.Models.thinkingEffort) {
                            ForEach(efforts, id: \.self) { level in
                                Button(level) {
                                    guard socket.turnWorker == worker else { return }
                                    socket.turnWorker?.effort = level
                                }
                            }
                        }
                        .type(Sized.note)
                    }
                    IconButton(.close, Copy.Setup.dismiss, size: Sized.iconSmall) { socket.turnWorker = nil }
                }
                .padding(.horizontal, 12)
                .background(HG.accentText.opacity(0.09), in: RoundedRectangle(cornerRadius: 14))
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            if let query, loaded == query, !rows.isEmpty {
                ScrollView {
                    LazyVStack(alignment: .leading) {
                        ForEach(Array(rows.enumerated()), id: \.element.id) { index, row in
                            Button {
                                guard ReferenceQuery(draft) == query else { return }
                                if let worker = row.worker { socket.turnWorker = worker }
                                draft = query.inserting(row, into: draft)
                            } label: {
                                HStack {
                                    Text(row.kind).foregroundStyle(HG.muted)
                                    if let worker = row.worker {
                                        VStack(alignment: .leading) {
                                            Text(verbatim: worker.title).lineLimit(1)
                                            Text(verbatim: worker.blocked ?? worker.token)
                                                .type(Sized.note).foregroundStyle(HG.muted).lineLimit(1)
                                        }
                                    } else {
                                        Text(verbatim: row.title).lineLimit(1)
                                    }
                                    Spacer()
                                    #if os(macOS)
                                    // The phone has no such keys to press.
                                    if row.worker != nil && index < 9 {
                                        Text(verbatim: "⌥⌘" + String(index + 1)).type(Sized.note)
                                    }
                                    #endif
                                }
                                .frame(minHeight: 44)
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .keyboardShortcut(row.worker != nil && index < 9
                                ? KeyboardShortcut(KeyEquivalent(Character(String(index + 1))), modifiers: [.option, .command])
                                : nil)
                            .contextMenu {
                                if row.isSnippet {
                                    Button(Copy.Screen.labelDelete3, sign: .trash, role: .destructive) { removing = row }
                                }
                            }
                        }
                    }
                }
                .frame(maxHeight: min(CGFloat(rows.count) * 52, 190))
                .pageMargins()
            }
        }
        .foregroundStyle(HG.ink)
        .confirmationDialog(Copy.Screen.removeSnippet, isPresented: Binding(
            get: { removing != nil }, set: { if !$0 { removing = nil } }
        ), titleVisibility: .visible, presenting: removing) { item in
            Button(item.title, role: .destructive) {
                Task {
                    do {
                        try await client.changeSnippet(item.title, text: item.text, remove: true)
                        rows.removeAll { $0 == item }
                    } catch { issue = error.localizedDescription }
                }
            }
        }
        .alert(issue ?? "", isPresented: Binding(get: { issue != nil }, set: { _ in issue = nil })) {}
        .task(id: query) {
            #if HG_TESTING
            if usesExamples { return }
            #endif
            loaded = nil
            rows = []
            guard let query else { return }
            if query.marker != "/" { try? await Task.sleep(for: .milliseconds(220)) }
            guard !Task.isCancelled else { return }
            let results = await find(query)
            guard !Task.isCancelled else { return }
            var seen = Set<String>()
            rows = results.filter { seen.insert($0.id).inserted }
            loaded = query
        }
    }

    private func find(_ query: ReferenceQuery) async -> [ComposerReference] {
        typealias Item = ComposerReference
        let path = session.copyOf ?? session.workspacePath
        switch query.marker {
        case "/":
            let snippets: [String: String] = (try? await client.send(method: "GET", path: "/api/snippets", timeout: 5)) ?? [:]
            let saved = snippets.keys.sorted().map {
                Item(kind: Copy.Screen.snippet, title: $0, text: snippets[$0] ?? "", isSnippet: true)
            }
            return query.matching(commands.map { Item(kind: Copy.Screen.referenceCommand, title: $0, text: $0) } + saved)
        case "$":
            let skills = try? await client.fetchTools(project: path).skills
            return query.matching((skills ?? []).filter(\.isActive).map {
                Item(kind: Copy.Screen.referenceSkill, title: $0.name, text: "$" + $0.name)
            })
        case "#":
            let issues = try? await client.fetchProjectIssues(path: path).issues
            let pulls = try? await client.fetchProjectRequests(path: path, view: .open).requests
            let tickets = (issues ?? []).map {
                Item(kind: Copy.Screen.referenceIssue, title: "#\($0.number) \($0.title)", text: $0.url)
            }
            return query.matching(tickets + (pulls ?? []).map {
                Item(kind: Copy.Screen.referenceRequest, title: "#\($0.number) \($0.title)", text: $0.url)
            })
        default:
            async let available = try? client.turnWorkers(session.id)
            if query.search.contains(":") {
                let choices = Item.agents(await available ?? [], query: query)
                if !choices.isEmpty { return choices }
            }
            let matches = try? await FilesCalls(client).names(query.search, in: .session(session.id), limit: 40)
            let files = (matches?.items ?? []).compactMap { file -> Item? in
                guard file.kind != .env, file.kind != .secret else { return nil }
                let document = file.kind?.isDocumentPreview == true || file.path.lowercased().hasSuffix(".md")
                let kind = document ? Copy.Screen.referenceDocument : Copy.Screen.labelFile
                return Item(kind: kind, title: file.path, text: "@" + file.path)
            }
            guard !Task.isCancelled else { return [] }
            let sessions = try? await client.fetchSessions()
            let projects = try? await client.fetchProjects()
            let agents = await available ?? []
            let other = (sessions ?? []).filter { $0.id != session.id }.map(Item.session)
            let folders = (projects ?? []).map {
                Item(kind: Copy.Screen.referenceProject, title: $0.name, text: "@" + $0.path)
            }
            let workers = Item.agents(agents, query: query)
            let ready = workers.filter { $0.worker?.blocked == nil }
            let unavailable = workers.filter { $0.worker?.blocked != nil }
            return ready + files + query.matching(other + folders) + unavailable
        }
    }
}

extension APIClient {
    func changeSnippet(_ name: String, text: String, remove: Bool = false) async throws {
        struct Body: Encodable { let name, text: String; let remove: Bool }
        let _: [String: String] = try await send(method: "POST", path: "/api/snippets",
                                               body: Body(name: name, text: text, remove: remove))
    }
}

struct SnippetMenu: ViewModifier {
    let client: APIClient?
    let text: String
    @State private var naming = false
    @State private var name = ""
    @State private var issue: String?

    func body(content: Content) -> some View {
        content.contextMenu {
            if client != nil && !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                Button(Copy.Screen.saveSnippet, sign: .bookmark) { name = ""; naming = true }
            }
        }
        .alert(Copy.Screen.saveSnippet, isPresented: $naming) {
            TextField(Copy.Screen.snippetName, text: $name)
            Button(Copy.Checks.cancel, role: .cancel) {}
            Button(Copy.Screen.labelSave) {
                if let key = SideQuestion.keyName(in: text + "\n" + name) {
                    issue = Copy.Env.keyInMessage(key, isStopped: true)
                    return
                }
                Task {
                    do { try await client?.changeSnippet(name, text: text) }
                    catch { issue = error.localizedDescription }
                }
            }.disabled(name.isEmpty)
        }
        .alert(issue ?? "", isPresented: Binding(get: { issue != nil }, set: { _ in issue = nil })) {}
    }
}

enum NextPrompt {
    static let key = "composer.suggestNext"

    static func make(message: ChatMessage?, work: Work?, plan: [PlanStep], busy: Bool) -> String? {
        guard !busy, work?.state != .working, work?.reason != .stopped, work?.reason != .failed,
              let message, message.role == .assistant else { return nil }
        func safe(_ raw: String?) -> String? {
            guard let value = raw?.trimmingCharacters(in: .whitespacesAndNewlines),
                  !value.isEmpty, value.count <= 240, !value.hasPrefix("/"),
                  !value.contains("\n"), KeyFinder.keys(in: value).isEmpty else { return nil }
            return value
        }
        if let supplied = safe(message.promptSuggestion) { return supplied }
        // The filled button above the box may offer to fix them already.
        if work?.checks?.state == .failed, work?.next?.action != .fixChecks {
            let failure = safe(work?.checks?.firstFailure) ?? safe(work?.checks?.name)
            return failure.map { Copy.Screen.fixFailedPrompt + ": " + $0 } ?? Copy.Screen.fixFailedPrompt
        }
        if let question = safe(message.content.split(separator: "\n").last.map(String.init)),
           question.hasSuffix("?"), !question.contains("```") {
            return Copy.Screen.questionPrompt + ": " + question
        }
        if let step = plan.first(where: { $0.status == .inProgress }) ?? plan.first(where: { $0.status == .pending }),
           let title = safe(step.title) { return Copy.Screen.planPrompt + ": " + title }
        return nil
    }
}

#if HG_TESTING
extension ComposerReferences {
    init(client: APIClient, session: SessionSummary, examples: [ComposerReference]) {
        self.init(client: client, session: session, draft: .constant("/"),
                  socket: SessionSocket(sessionID: session.id, apiClient: client))
        usesExamples = true
        _rows = State(initialValue: examples)
        _loaded = State(initialValue: ReferenceQuery("/"))
    }
}
#endif
