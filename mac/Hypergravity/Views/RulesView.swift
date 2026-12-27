import SwiftUI

struct RulesView: View {
    let client: APIClient
    let list: RulesListModel
    @Environment(WindowModel.self) private var window
    @Environment(AppModel.self) private var app
    @State private var detail: RuleDetailModel?
    @State private var editor: RuleEditorModel?
    @State private var suggestion: RuleSuggestion?
    @State private var problem: String?
    @State private var cancelling = false

    private func tab(_ title: String, _ tab: WindowModel.RulesTab) -> some View {
        let isHere = window.rulesTab == tab
        return Button(title) { window.rulesTab = tab }
            .buttonStyle(.macQuiet(isHere ? HG.ink : HG.dim, .macRowStrong))
            .accessibilityAddTraits(isHere ? .isSelected : [])
    }

    var body: some View {
        VStack(spacing: 0) {
            if let problem {
                Text(problem).type(.macNote).foregroundStyle(HG.bad).padding()
            }
            if editor == nil && detail == nil {
                TopBar(hasRule: true) {
                    tab(Copy.Rules.title, .active)
                    if app.night != nil || window.rulesTab == .night { tab(Copy.Night.title, .night) }
                    if app.supportsWeek { tab(Copy.Week.title, .week) }
                    Spacer()
                }
            }
            if let editor {
                if !editor.isEditing {
                    TopBar(hasRule: true) {
                        Text(editor.projectPath.isEmpty ? Copy.Rules.selectProject : PathWords.short(editor.projectPath))
                            .lineLimit(1).truncationMode(.middle)
                        Spacer()
                        Button(Copy.Rules.selectProject) {
                            FolderPanel.choose(from: editor.projectPath) { folder in
                                self.editor = RuleEditorModel(
                                    client: client, projectPath: folder, prefilledSentence: editor.sentence, device: .mac
                                )
                            }
                        }.buttonStyle(.macQuiet())
                    }
                }
                RuleEditorView(model: editor, onBack: back, onSaved: saved, workers: app.chooserSource)
                    .id(ObjectIdentifier(editor))
                    .disabled(editor.projectPath.isEmpty)
            } else if let detail {
                RuleDetailView(
                    model: detail, onBack: back,
                    onEdit: { editor = RuleEditorModel(client: client, projectPath: $0.projectPath, editing: $0, device: .mac) },
                    onOpenFile: { openFile($0, project: detail.rule?.projectPath) },
                    onOpenProject: { window.showProject($0) },
                    onCopy: { value in
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(value, forType: .string)
                    },
                    onDeleted: back, workers: app.chooserSource
                ).id(ObjectIdentifier(detail))
            } else {
                if window.rulesTab == .night {
                    NightShiftView(client: client, list: list)
                } else if window.rulesTab == .week {
                    WeekView(client: client)
                } else {
                RulesListView(
                    model: list, onNewRule: newRule, onSelectRule: show,
                    onReviewWaiting: { show($0.ruleID) }, onCancelWaiting: cancel,
                    onReviewSuggestion: review,
                    onOpenFile: { path in
                        let projects = Set(list.response.rules.filter { $0.filePath == path }.map(\.projectPath))
                        openFile(path, project: projects.count == 1 ? projects.first : nil)
                    }
                ).disabled(cancelling)
                }
            }
        }
        .frame(maxWidth: 720)
        .frame(maxWidth: .infinity)
        .onChange(of: window.selectedRule, initial: true) { _, id in
            if let id, id != detail?.ruleID { show(id) }
            if id == nil { detail = nil }
        }
        .onChange(of: window.newRuleRequest) { _, _ in newRule() }
        .onExitCommand(perform: back)
        .sheet(item: $suggestion) { item in
            RuleSuggestionReview(item: item, list: list)
        }
    }

    private func review(_ item: RuleSuggestion) {
        if item.target == .rule {
            editor = RuleEditorModel(
                client: client, projectPath: item.projectPath, prefilledSentence: item.sentence, device: .mac
            )
        } else {
            suggestion = item
        }
    }

    private func newRule() {
        guard editor == nil, list.isSupported, app.isConnected else { return }
        problem = nil
        editor = RuleEditorModel(client: client, projectPath: app.newestProjectPath ?? app.suggestedFolder ?? "", device: .mac)
    }

    private func show(_ id: String) {
        guard !id.isEmpty else { return }
        problem = nil
        window.selectedRule = id
        detail = RuleDetailModel(client: client, ruleID: id, device: .mac)
    }

    private func saved(_ response: RuleMutationResponse) {
        window.rulesTab = .active
        window.selectedRule = response.rule.id
        detail = RuleDetailModel(
            client: client, ruleID: response.rule.id, device: .mac, initialDetail: response.rule,
            oneTimeSecret: response.webhookSecret.map { .init(hookURL: response.hookURL, secret: $0) }
        )
        editor = nil
        Task { await list.load() }
    }

    private func back() {
        problem = nil
        if let editor {
            if !editor.isSaving { self.editor = nil }
        } else if detail != nil {
            window.selectedRule = nil
            detail = nil
            Task { await list.load() }
        }
    }

    private func cancel(_ item: RuleWaitingItem) {
        guard !cancelling else { return }
        guard item.stepRunID?.isEmpty == false, item.payloadSHA256?.isEmpty == false else {
            show(item.ruleID)
            return
        }
        cancelling = true
        problem = nil
        Task {
            defer { cancelling = false }
            let helper = RuleDetailModel(client: client, ruleID: item.ruleID, device: .mac)
            if await helper.decide(waiting: item, decision: .cancel) {
                await list.load()
            } else {
                problem = helper.problem ?? Copy.Rules.validationError
            }
        }
    }

    private func openFile(_ path: String, project: String?) {
        guard let project, let key = Self.file(path, project: project), let open = window.openInWindow else {
            problem = Copy.Rules.fileNotFound
            return
        }
        problem = nil
        open(key, nil)
    }

    static func file(_ path: String, project: String) -> FileKey? {
        guard project.hasPrefix("/") else { return nil }
        let prefix = project.hasSuffix("/") ? project : project + "/"
        let relative = path.hasPrefix(prefix) ? String(path.dropFirst(prefix.count)) : path
        let parts = relative.split(separator: "/", omittingEmptySubsequences: false)
        guard parts.count == 3, parts[0] == ".hypergravity", parts[1] == "rules",
              parts[2].hasSuffix(".toml"), !relative.contains("\\") else { return nil }
        return FileKey(place: .project(project), path: relative)
    }
}

struct RuleSuggestionReview: View {
    let item: RuleSuggestion
    let list: RulesListModel
    @Environment(\.dismiss) private var dismiss
    @State private var sentence = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(item.displayTitle).type(.macBar)
            Text(Copy.Rules.addToFile(item.projectName + " " + item.displayTargetFile)).type(.macRow)
            if let sources = item.sourcesLine() { Text(sources).type(.macNote).foregroundStyle(HG.muted) }
            TextField(Copy.Rules.editorPrompt, text: $sentence)
                .onAppear { sentence = item.draftContent.isEmpty ? item.sentence : item.draftContent }
            ScrollView {
                Text(verbatim: sentence == item.draftContent ? item.diffPreview ?? sentence : "+ " + sentence)
                    .type(.macMonoSmall).textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            if let problem = list.problem { Text(problem).foregroundStyle(HG.bad) }
            HStack {
                Button(Copy.Rules.cancel) { dismiss() }.keyboardShortcut(.cancelAction)
                Spacer()
                Button(Copy.Rules.notNow) {
                    Task { await list.snoozeSuggestion(id: item.id); if list.problem == nil { dismiss() } }
                }
                Button(Copy.Rules.neverForThis) {
                    Task { await list.neverSuggestion(id: item.id); if list.problem == nil { dismiss() } }
                }
                Button(Copy.Places.accept) {
                    Task {
                        if await list.acceptSuggestion(id: item.id, expectedHash: item.currentHash, sentence: sentence) != nil {
                            dismiss()
                        }
                    }
                }
                .buttonStyle(.pill(.filled, height: 36, fillsWidth: false))
                .disabled(item.target == .unknown || sentence.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }.buttonStyle(.macQuiet())
        }
        .disabled(list.busySuggestionIDs.contains(item.id))
        .padding(24).frame(width: 560, height: 390).background(HG.background)
    }
}
