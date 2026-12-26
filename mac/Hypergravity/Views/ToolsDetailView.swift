import AppKit
import SwiftUI

// MARK: - MCP server detail

/// Full settings, authentication, process controls, and per-tool trust policies for one MCP server.
struct ToolServerDetailView: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.dynamicTypeSize) private var typeSize

    let store: MacToolsStore
    let serverID: String

    @State private var form: ToolServerFormState?
    @State private var syncedForm: ToolServerFormState?
    @State private var formError: String?
    @State private var secretHeader = ""
    @State private var secretEnvKey = ""
    @State private var secretValue = ""
    @State private var secretError: String?
    @State private var isSavingSecret = false
    @State private var isConfirmingRemove = false

    private var server: ToolServer? { store.server(id: serverID) }
    private var hasLoadedDetail: Bool { store.loadedServerDetails.contains(serverID) }
    private var isBusy: Bool { store.isSavingServer.contains(serverID) }

    var body: some View {
        let capabilities = ToolsCapabilities.forDevice(.mac, isReachable: store.isReachable)
        VStack(spacing: 0) {
            topBar(capabilities: capabilities)
            if !store.isSupported {
                messageBody(Copy.Tools.updateMac)
            } else if store.serverMissing.contains(serverID) {
                messageBody(Copy.Tools.missingServer)
            } else if let server {
                content(server, capabilities: capabilities)
            } else if let problem = store.serverProblems[serverID] {
                messageBody(problem)
            } else {
                HStack(spacing: 10) {
                    TurningArc(size: 14, lineWidth: 1.5)
                    Text(Copy.Tools.looking).type(.macRow).foregroundStyle(HG.muted)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .onAppear {
            store.startWatching()
            if hasLoadedDetail, let current = server, form == nil {
                syncForm(from: current)
            }
        }
        .onDisappear {
            secretValue = ""
            store.stopWatching()
        }
        .task(id: "\(serverID)|\(app.isConnected)|\(app.connectionGeneration)") {
            store.attach(helper: app.client, isConnected: app.isConnected, connectionGeneration: app.connectionGeneration)
            guard app.isConnected else { return }
            await store.loadServerDetail(id: serverID)
            if hasLoadedDetail, let refreshed = server, form == nil || !hasPendingEdits {
                syncForm(from: refreshed)
            }
        }
        .onChange(of: server) { _, updated in
            if hasLoadedDetail, let updated, form == nil || !hasPendingEdits {
                syncForm(from: updated)
            }
        }
        .onExitCommand { window.macPage = .tools }
        .sheet(isPresented: $isConfirmingRemove) {
            if let server {
                RemoveToolServerSheet(name: server.name) {
                    Task {
                        if await store.removeServer(id: server.id) {
                            window.macPage = .tools
                        }
                    }
                }
            }
        }
    }

    private enum PrimaryAction {
        case signIn, retry, save
    }

    private func primaryAction(for server: ToolServer, capabilities: ToolsCapabilities) -> PrimaryAction? {
        guard store.isSupported, store.isReachable, !store.serverMissing.contains(serverID) else { return nil }
        if capabilities.canSignIn(server, on: .mac),
           server.state == .signInNeeded || (server.authKind == .oauth && !server.hasSecret && server.state != .ready && server.state != .signingIn) {
            return .signIn
        }
        if server.offersRetry { return .retry }
        if hasLoadedDetail, hasPendingEdits { return .save }
        return nil
    }

    private func topBar(capabilities: ToolsCapabilities) -> some View {
        let primary = server.flatMap { primaryAction(for: $0, capabilities: capabilities) }
        return TopBar(hasRule: true) {
            BackBarButton(title: Copy.Tools.title) { window.macPage = .tools }
            Spacer(minLength: 8)
            if let primary, let server {
                switch primary {
                case .signIn:
                    Button(Copy.Tools.signIn) {
                        Task { await store.signInServer(id: server.id) }
                    }
                    .buttonStyle(.macPill(isFilled: true))
                    .disabled(isBusy)
                case .retry:
                    Button(Copy.Tools.retry) {
                        Task { await store.retryServer(id: server.id) }
                    }
                    .buttonStyle(.macPill(isFilled: true))
                    .disabled(isBusy)
                case .save:
                    Button(Copy.Tools.save) {
                        Task { await saveSettings(for: server) }
                    }
                    .buttonStyle(.macPill(isFilled: true))
                    .disabled(isBusy)
                }
            }
        }
    }

    private func messageBody(_ text: String) -> some View {
        Text(text)
            .type(.macBody)
            .foregroundStyle(HG.muted)
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true)
            .padding(40)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    @ViewBuilder
    private func content(_ server: ToolServer, capabilities: ToolsCapabilities) -> some View {
        let primary = primaryAction(for: server, capabilities: capabilities)
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                header(server)
                SwitchRow(
                    title: Copy.Tools.enable,
                    hasRule: true,
                    isOn: Binding(
                        get: { server.enabled },
                        set: { enabled in Task { await store.updateServer(id: server.id, ToolServerUpdate(enabled: enabled)) } }
                    )
                )
                .disabled(!store.isReachable || isBusy)

                if hasLoadedDetail, form != nil {
                    settingsSection(server, hasPrimarySave: primary == .save)
                } else if store.isReachable && store.serverProblems[server.id] == nil {
                    HStack(spacing: 10) {
                        TurningArc(size: 13, lineWidth: 1.5)
                        Text(Copy.Tools.looking).type(.macNote).foregroundStyle(HG.muted)
                    }
                    .padding(.top, 12)
                    .overlay(alignment: .top) { Rule() }
                }
                secretSection(server, capabilities: capabilities, hasPrimarySignIn: primary == .signIn)
                if server.transport == .stdio && (server.process != nil || server.state == .ready || server.state == .connecting) {
                    processSection(server)
                }
                toolsSection(server)
                footerActions(server, primary: primary)
            }
            .frame(maxWidth: 640, alignment: .leading)
            .padding(.horizontal, 24)
            .padding(.top, 12)
            .padding(.bottom, 40)
            .frame(maxWidth: .infinity)
        }
        .scrollBounceBehavior(.basedOnSize)
        .opacity(store.isReachable ? 1 : 0.55)
    }

    private func header(_ server: ToolServer) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(verbatim: server.name)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .lineLimit(3)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityAddTraits(.isHeader)

            HStack(spacing: 8) {
                if let mark = server.mark {
                    StatusMark(kind: mark, size: 12)
                }
                Text(verbatim: server.displayLine)
                    .type(.macBody)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if let endpoint = server.transport == .stdio ? server.command : server.url, !endpoint.isEmpty {
                Text(verbatim: endpoint)
                    .type(.macMonoSmall)
                    .foregroundStyle(HG.dim)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .textSelection(.enabled)
            }

            if let support = server.agentSupport {
                Text(support.coverageLine)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
            }

            if server.state == .signingIn {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 10) {
                        TurningArc(size: 13, lineWidth: 1.5)
                        Text(server.signIn?.line ?? Copy.Tools.stateSigningIn)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        Button(Copy.Tools.cancel) {
                            Task { await store.cancelSignInServer(id: server.id) }
                        }
                        .buttonStyle(.macQuiet(HG.muted, .macRow))
                        .disabled(!store.isReachable || isBusy)
                    }
                    if let link = server.signIn?.link, let url = MacToolsStore.allowedSignInURL(link) {
                        Button(Copy.Agents.openPage) { store.openSignInURL(url) }
                            .buttonStyle(.macQuiet(HG.accentText, .macRow))
                    }
                }
                .padding(.top, 4)
            } else if server.signIn?.hasFailed == true {
                let text = server.signIn?.line.flatMap { $0.isEmpty ? nil : $0 } ?? Copy.Tools.signInFailed
                Text(text)
                    .type(.macNote)
                    .foregroundStyle(HG.bad)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if let problem = store.serverProblems[server.id] ?? server.rowProblem {
                ProblemLine(text: problem) { store.dismissServerProblem(id: server.id) }
            }

            if server.tooManyTools {
                NoteBox(text: Copy.Tools.tooManyToolsCapped)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private func settingsSection(_ server: ToolServer, hasPrimarySave: Bool) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            MacLabel(Copy.Tools.detailsHeading)

            VStack(alignment: .leading, spacing: 10) {
                Text(Copy.Tools.serverScope).type(.macNote).foregroundStyle(HG.dim)
                SegmentRow(
                    label: Copy.Tools.serverScope,
                    options: [ToolScope.global, .project],
                    selection: formBinding(\.scope),
                    minHeight: 30
                ) { option in
                    option == .project ? Copy.Tools.scopeProject : Copy.Tools.scopeGlobal
                }
                .disabled(!store.isReachable || isBusy)
            }

            if form?.scope == .project {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 10) {
                        editableField(Copy.Tools.serverProject, text: formBinding(\.projectPath), placeholder: Copy.Tools.serverProjectPlaceholder, mono: true)
                        Button(Copy.Tools.chooseFolder) { chooseProjectFolder() }
                            .buttonStyle(.macPill(isFilled: false, height: 28))
                            .padding(.top, 18)
                            .disabled(!store.isReachable || isBusy)
                    }
                    if let extras = form?.extraProjects, !extras.isEmpty {
                        ForEach(extras, id: \.self) { path in
                            Text(verbatim: PathWords.short(path))
                                .type(.macMonoSmall)
                                .foregroundStyle(HG.dim)
                                .lineLimit(1)
                                .truncationMode(.middle)
                        }
                    }
                }
            }

            if server.transport == .http {
                editableField(Copy.Tools.serverURL, text: formBinding(\.url), placeholder: Copy.Tools.serverURLPlaceholder, mono: true)
                if server.hasSecret, ToolsWeb.originChanged(from: server.url, to: form?.url) {
                    NoteBox(text: Copy.Tools.originChangeWarning)
                }
            } else if server.transport == .stdio {
                NoteBox(text: Copy.Tools.stdioWarning)
                editableField(Copy.Tools.serverCommand, text: formBinding(\.command), placeholder: Copy.Tools.serverCommandPlaceholder, mono: true)
                editableField(Copy.Tools.serverArgs, text: formBinding(\.argsText), placeholder: Copy.Tools.serverArgsPlaceholder, mono: true)
                editableField(Copy.Tools.serverEnvKeys, text: formBinding(\.envKeysText), placeholder: Copy.Tools.serverEnvKeysPlaceholder, mono: true)
            }

            editableField(Copy.Tools.serverTimeout, text: formBinding(\.timeoutText), placeholder: "30", mono: true)

            if let formError, !formError.isEmpty {
                Text(formError)
                    .type(.macNote)
                    .foregroundStyle(HG.bad)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if !hasPrimarySave, hasPendingEdits {
                Button(Copy.Tools.save) {
                    Task { await saveSettings(for: server) }
                }
                .buttonStyle(.macQuiet(HG.accentText, .macRow))
                .disabled(!store.isReachable || isBusy)
            }
        }
        .padding(.top, 12)
        .overlay(alignment: .top) { Rule() }
    }

    @ViewBuilder
    private func secretSection(_ server: ToolServer, capabilities: ToolsCapabilities, hasPrimarySignIn: Bool) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline) {
                MacLabel(Copy.Tools.secretHeading)
                Spacer()
                Text(server.hasSecret ? Copy.Tools.secretSaved : Copy.Tools.secretNotSet)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
            }

            if server.authKind == .oauth {
                if server.state != .signingIn, !hasPrimarySignIn, capabilities.canSignIn(server, on: .mac) {
                    Button(Copy.Tools.signIn) {
                        Task { await store.signInServer(id: server.id) }
                    }
                    .buttonStyle(.macQuiet(HG.accentText, .macRow))
                    .disabled(isBusy)
                }
            } else if server.transport == .http {
                editableField(Copy.Tools.serverHeaderName, text: $secretHeader, placeholder: Copy.Tools.serverHeaderPlaceholder, mono: true)
                secretInputRow(server: server)
            } else if server.transport == .stdio {
                editableField(Copy.Tools.envKeyName, text: $secretEnvKey, placeholder: Copy.Tools.envKeyPlaceholder, mono: true)
                secretInputRow(server: server)
            }

            if let secretError, !secretError.isEmpty {
                Text(secretError)
                    .type(.macNote)
                    .foregroundStyle(HG.bad)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.top, 12)
        .overlay(alignment: .top) { Rule() }
    }

    private func secretInputRow(server: ToolServer) -> some View {
        Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 8) {
                    secretField
                    saveSecretButton(server: server)
                }
            } else {
                HStack(spacing: 12) {
                    secretField
                    saveSecretButton(server: server)
                }
            }
        }
    }

    private var secretField: some View {
        SecureField("", text: $secretValue, prompt: Text(Copy.Tools.secretValuePlaceholder).foregroundStyle(HG.dim))
            .textFieldStyle(.plain)
            .type(.macMono)
            .foregroundStyle(HG.ink)
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .codeSurface()
            .accessibilityLabel(Copy.Tools.secretHeading)
    }

    private func saveSecretButton(server: ToolServer) -> some View {
        Button(Copy.Tools.save) {
            Task { await saveSecret(for: server) }
        }
        .buttonStyle(.macQuiet(HG.accentText, .macRow))
        .disabled(!store.isReachable || isSavingSecret || secretValue.isEmpty)
        .fixedSize()
    }

    private func processSection(_ server: ToolServer) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            MacLabel(Copy.Tools.processHeading)
            HStack(alignment: .center, spacing: 12) {
                VStack(alignment: .leading, spacing: 2) {
                    if let pid = server.process?.pid {
                        Text(verbatim: "PID \(pid)")
                            .type(.macMonoSmall)
                            .foregroundStyle(HG.ink)
                    }
                    if let rss = server.process?.rss, rss > 0 {
                        let formatted = ByteCountFormatter.string(fromByteCount: rss, countStyle: .memory)
                        Text(verbatim: formatted)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                    }
                    if let started = server.process?.startedAt, !started.isEmpty {
                        Text(verbatim: TimestampFormatter.short(started))
                            .type(.macNote)
                            .foregroundStyle(HG.dim)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)

                Button(Copy.Tools.stop) {
                    Task { await store.stopServer(id: server.id) }
                }
                .buttonStyle(.macPill(isFilled: false, height: 28))
                .disabled(!store.isReachable || isBusy)
            }
        }
        .padding(.top, 12)
        .overlay(alignment: .top) { Rule() }
    }

    private func toolsSection(_ server: ToolServer) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            MacLabel(Copy.Tools.toolsListHeading, trailing: server.tools.isEmpty ? nil : CountWords.number(server.tools.count))
            if server.tools.isEmpty {
                Text(Copy.Tools.noToolsYet)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .padding(.vertical, 8)
            } else {
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(server.tools) { tool in
                        toolRow(tool, on: server)
                    }
                }
                Rule()
            }
        }
        .padding(.top, 12)
        .overlay(alignment: .top) { Rule() }
    }

    private func toolRow(_ tool: ToolServer.Tool, on server: ToolServer) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                Text(verbatim: tool.name)
                    .type(.macMonoSmall)
                    .foregroundStyle(HG.ink)
                    .lineLimit(1)
                    .truncationMode(.tail)
                    .frame(maxWidth: .infinity, alignment: .leading)
                if tool.isReadOnlyClaimed {
                    Text(Copy.Tools.claimsReadOnly)
                        .type(.macNote)
                        .foregroundStyle(HG.dim)
                        .fixedSize()
                }
            }
            if !tool.description.isEmpty {
                Text(verbatim: tool.description)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if tool.schemaChanged {
                Text(Copy.Tools.schemaChanged)
                    .type(.macNote)
                    .foregroundStyle(HG.bad)
                    .fixedSize(horizontal: false, vertical: true)
            }
            SegmentRow(
                label: tool.name,
                options: ToolTrust.allCases,
                selection: Binding(
                    get: { tool.mode },
                    set: { mode in
                        guard mode != tool.mode else { return }
                        Task { await store.setToolTrust(serverID: server.id, toolName: tool.name, mode: mode) }
                    }
                ),
                minHeight: 28
            ) { trust in
                switch trust {
                case .ask: return Copy.Tools.trustAsk
                case .allow: return Copy.Tools.trustAllow
                case .blocked: return Copy.Tools.trustBlocked
                }
            }
            .disabled(!store.isReachable || isBusy)
        }
        .padding(.vertical, 10)
        .overlay(alignment: .top) { Rule() }
    }

    private func footerActions(_ server: ToolServer, primary: PrimaryAction?) -> some View {
        HStack(spacing: 16) {
            if primary != .retry {
                Button(Copy.Tools.retry) {
                    Task { await store.retryServer(id: server.id) }
                }
                .buttonStyle(.macQuiet(HG.accentText, .macRow))
                .disabled(!store.isReachable || isBusy)
            }
            Spacer(minLength: 8)
            Button(Copy.Tools.remove) { isConfirmingRemove = true }
                .buttonStyle(.macQuiet(HG.bad, .macRow))
                .disabled(!store.isReachable || isBusy)
        }
        .padding(.top, 12)
        .overlay(alignment: .top) { Rule() }
    }

    private func editableField(_ label: String, text: Binding<String>, placeholder: String, mono: Bool) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label).type(.macNote).foregroundStyle(HG.dim)
            TextField("", text: text, prompt: Text(placeholder).foregroundStyle(HG.dim))
                .textFieldStyle(.plain)
                .type(mono ? .macMonoSmall : .macRow)
                .foregroundStyle(HG.ink)
                .padding(.horizontal, 12)
                .padding(.vertical, 7)
                .codeSurface()
                .disabled(!store.isReachable || isBusy)
                .accessibilityLabel(label)
        }
    }

    private func formBinding(_ path: WritableKeyPath<ToolServerFormState, String>) -> Binding<String> {
        Binding(
            get: { form?[keyPath: path] ?? "" },
            set: { form?[keyPath: path] = $0 }
        )
    }

    private func formBinding(_ path: WritableKeyPath<ToolServerFormState, ToolScope>) -> Binding<ToolScope> {
        Binding(
            get: { form?[keyPath: path] ?? .global },
            set: { form?[keyPath: path] = $0 }
        )
    }

    private func syncForm(from server: ToolServer) {
        let baseline = ToolServerFormState(server: server)
        form = baseline
        syncedForm = baseline
        if secretHeader.isEmpty { secretHeader = server.headerName ?? "Authorization" }
        if secretEnvKey.isEmpty, let first = server.envKeys.first { secretEnvKey = first }
    }

    private var hasPendingEdits: Bool {
        guard let form, let syncedForm else { return false }
        return form != syncedForm
    }

    private func chooseProjectFolder() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.canCreateDirectories = false
        panel.prompt = Copy.Tools.chooseFolder
        guard panel.runModal() == .OK, let url = panel.url else { return }
        form?.projectPath = url.path
    }

    private func saveSettings(for server: ToolServer) async {
        guard hasLoadedDetail, let form else { return }
        if let validationError = form.validate() {
            formError = validationError
            return
        }
        guard let update = form.makeUpdate(against: server) else {
            syncForm(from: server)
            return
        }
        formError = await store.updateServer(id: server.id, update)
        if formError == nil, let refreshed = store.server(id: server.id) {
            syncForm(from: refreshed)
        }
    }

    private func saveSecret(for server: ToolServer) async {
        guard !secretValue.isEmpty else { return }
        let targetName = server.transport == .stdio ? secretEnvKey : secretHeader
        if let validationError = ToolServerSecretValidation.validate(
            transport: server.transport,
            name: targetName,
            value: secretValue
        ) {
            secretError = validationError
            return
        }
        let pending = secretValue
        secretValue = ""
        isSavingSecret = true
        defer { isSavingSecret = false }
        if server.transport == .stdio {
            let savedKey = targetName.trimmingCharacters(in: .whitespacesAndNewlines)
            secretError = await store.saveServerEnvSecret(id: server.id, key: savedKey, value: pending)
            if secretError == nil,
               var currentForm = form,
               var currentSynced = syncedForm {
                let serverKeys = store.server(id: server.id)?.envKeys ?? []
                let orderedKeys = serverKeys + (savedKey.isEmpty || serverKeys.contains(savedKey) ? [] : [savedKey])
                ToolServerFormState.mergingNewEnvKeys(into: &currentForm, synced: &currentSynced, serverKeys: orderedKeys)
                form = currentForm
                syncedForm = currentSynced
            }
        } else {
            secretError = await store.saveServerHeaderSecret(id: server.id, header: targetName, value: pending)
            if secretError == nil, let confirmed = store.server(id: server.id)?.headerName, !confirmed.isEmpty {
                secretHeader = confirmed
            }
        }
    }
}

private struct RemoveToolServerSheet: View {
    @Environment(\.dismiss) private var dismiss

    let name: String
    let onConfirm: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(Copy.Tools.removeServerTitle(name))
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
            Text(Copy.Tools.removeServerNote)
                .type(.macBody)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 8)
            HStack(spacing: 10) {
                Spacer()
                Button(Copy.Tools.cancel) { dismiss() }
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                Button(Copy.Tools.remove) {
                    onConfirm()
                    dismiss()
                }
                .buttonStyle(.macPill(removes: true))
                .keyboardShortcut(.defaultAction)
            }
            .padding(.top, 22)
        }
        .padding(26)
        .frame(width: 440, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
    }
}

// MARK: - Skill detail

/// Read-only inspection and visibility toggles for one discovered `SKILL.md` skill.
struct SkillDetailView: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    let store: MacToolsStore
    let skillID: String

    @State private var draft: SkillScopeDraft?
    @State private var syncedDraft: SkillScopeDraft?
    @State private var draftSkillID: String?

    private var skill: ToolSkill? { store.skill(id: skillID) }
    private var isBusy: Bool { store.isSavingSkill.contains(skillID) }

    var body: some View {
        VStack(spacing: 0) {
            topBar
            if !store.isSupported {
                messageBody(Copy.Tools.updateMac)
            } else if store.skillMissing.contains(skillID) {
                messageBody(Copy.Tools.missingSkill)
            } else if let skill {
                content(skill)
            } else if let problem = store.skillProblems[skillID] {
                messageBody(problem)
            } else {
                HStack(spacing: 10) {
                    TurningArc(size: 14, lineWidth: 1.5)
                    Text(Copy.Tools.looking).type(.macRow).foregroundStyle(HG.muted)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .onAppear {
            if let skill, draftSkillID != skill.id || draft == nil { syncDraft(from: skill) }
        }
        .task(id: "\(skillID)|\(app.isConnected)|\(app.connectionGeneration)") {
            store.attach(helper: app.client, isConnected: app.isConnected, connectionGeneration: app.connectionGeneration)
            guard app.isConnected else { return }
            await store.loadSkillDetail(id: skillID)
            if let refreshed = skill, draftSkillID != refreshed.id || draft == nil || !hasPendingScopeEdit {
                syncDraft(from: refreshed)
            }
        }
        .onChange(of: skill) { _, updated in
            if let updated, draftSkillID != updated.id || draft == nil || !hasPendingScopeEdit {
                syncDraft(from: updated)
            }
        }
        .onExitCommand { window.macPage = .tools }
    }

    private var hasPendingScopeEdit: Bool {
        guard let draft, let syncedDraft else { return false }
        return draft != syncedDraft
    }

    private var topBar: some View {
        TopBar(hasRule: true) {
            BackBarButton(title: Copy.Tools.title) { window.macPage = .tools }
            Spacer(minLength: 8)
            if store.isSupported, store.isReachable, hasPendingScopeEdit, let skill, let draft {
                Button(Copy.Tools.save) {
                    Task { await saveScope(for: skill) }
                }
                .buttonStyle(.macPill(isFilled: true))
                .disabled(isBusy || !draft.canSave)
            }
        }
    }

    private func messageBody(_ text: String) -> some View {
        Text(text)
            .type(.macBody)
            .foregroundStyle(HG.muted)
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true)
            .padding(40)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func content(_ skill: ToolSkill) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                header(skill)
                switches(skill)
                scopeSection(skill)
                capabilitiesSection(skill)
                if let body = skill.body, !body.isEmpty {
                    previewSection(body)
                }
            }
            .frame(maxWidth: 640, alignment: .leading)
            .padding(.horizontal, 24)
            .padding(.top, 12)
            .padding(.bottom, 40)
            .frame(maxWidth: .infinity)
        }
        .scrollBounceBehavior(.basedOnSize)
        .opacity(store.isReachable ? 1 : 0.55)
    }

    private func header(_ skill: ToolSkill) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(verbatim: skill.name)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .lineLimit(3)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityAddTraits(.isHeader)

            if !skill.description.isEmpty {
                Text(verbatim: skill.description)
                    .type(.macBody)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }

            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text(verbatim: "\(skill.source.label), \(PathWords.short(skill.path))")
                    .type(.macMonoSmall)
                    .foregroundStyle(HG.dim)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)

                if store.isReachable, !skill.path.isEmpty {
                    Button(Copy.Tools.revealInFinder) {
                        Task { await store.revealSkill(id: skill.id) }
                    }
                    .buttonStyle(.macQuiet(HG.accentText, .macRow))
                    .fixedSize()
                }
            }

            if skill.isShadowed {
                NoteBox(text: Copy.Tools.skillShadowed)
            }
            if skill.hasUnseen {
                Text(Copy.Tools.skillUnseenWarning)
                    .type(.macNote)
                    .foregroundStyle(HG.bad)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.badSoft) }
            }
            if let problem = store.skillProblems[skill.id] {
                ProblemLine(text: problem) { store.dismissSkillProblem(id: skill.id) }
            }
        }
    }

    private func switches(_ skill: ToolSkill) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            SwitchRow(
                title: Copy.Tools.enable,
                hasRule: true,
                isOn: Binding(
                    get: { skill.enabled },
                    set: { enabled in Task { await store.updateSkill(id: skill.id, ToolSkillUpdate(enabled: enabled)) } }
                )
            )
            SwitchRow(
                title: Copy.Tools.hide,
                hasRule: true,
                isOn: Binding(
                    get: { skill.isHidden },
                    set: { isHidden in Task { await store.updateSkill(id: skill.id, ToolSkillUpdate(isHidden: isHidden)) } }
                )
            )
            Rule()
        }
        .disabled(!store.isReachable || isBusy)
    }

    private func scopeSection(_ skill: ToolSkill) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            MacLabel(Copy.Tools.serverScope)
            SegmentRow(
                label: Copy.Tools.serverScope,
                options: [ToolScope.global, .project],
                selection: Binding(
                    get: { draft?.scope ?? (skill.scope == .project ? .project : .global) },
                    set: { next in
                        if draft == nil { syncDraft(from: skill) }
                        draft?.scope = next
                    }
                ),
                minHeight: 30
            ) { option in
                option == .project ? Copy.Tools.scopeProject : Copy.Tools.scopeGlobal
            }
            .disabled(!store.isReachable || isBusy)

            if draft?.scope == .project {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 10) {
                        TextField(
                            "",
                            text: Binding(
                                get: { draft?.projectPath ?? "" },
                                set: { next in
                                    if draft == nil { syncDraft(from: skill) }
                                    draft?.projectPath = next
                                }
                            ),
                            prompt: Text(Copy.Tools.serverProjectPlaceholder).foregroundStyle(HG.dim)
                        )
                        .textFieldStyle(.plain)
                        .type(.macMonoSmall)
                        .foregroundStyle(HG.ink)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 7)
                        .codeSurface()
                        .disabled(!store.isReachable || isBusy)
                        Button(Copy.Tools.chooseFolder) { chooseProjectFolder() }
                            .buttonStyle(.macPill(isFilled: false, height: 28))
                            .disabled(!store.isReachable || isBusy)
                    }
                    if let extras = draft?.extraProjects, !extras.isEmpty {
                        ForEach(extras, id: \.self) { path in
                            Text(verbatim: PathWords.short(path))
                                .type(.macMonoSmall)
                                .foregroundStyle(HG.dim)
                                .lineLimit(1)
                                .truncationMode(.middle)
                        }
                    }
                }
            }
        }
    }

    private func capabilitiesSection(_ skill: ToolSkill) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            if !skill.cues.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    MacLabel(Copy.Tools.cuesHeading)
                    ForEach(skill.cues, id: \.self) { cue in
                        Text(cue.label)
                            .type(.macRow)
                            .foregroundStyle(HG.muted)
                    }
                }
            }

            if !skill.allowedTools.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    MacLabel(Copy.Tools.allowedToolsHeading)
                    Text(verbatim: skill.allowedTools.joined(separator: ", "))
                        .type(.macMonoSmall)
                        .foregroundStyle(HG.ink)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            if !skill.scripts.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    MacLabel(Copy.Tools.scriptsHeading, trailing: CountWords.number(skill.scripts.count))
                    ForEach(skill.scripts, id: \.self) { script in
                        Text(verbatim: script)
                            .type(.macMonoSmall)
                            .foregroundStyle(HG.ink)
                            .textSelection(.enabled)
                    }
                }
            }

            if skill.fileCount != nil || skill.sizeBytes != nil {
                let parts = [
                    skill.fileCount.map { CountWords.files($0) },
                    skill.sizeBytes.map { ByteCountFormatter.string(fromByteCount: $0, countStyle: .file) },
                ].compactMap { $0 }
                if !parts.isEmpty {
                    Text(verbatim: parts.joined(separator: ", "))
                        .type(.macNote)
                        .foregroundStyle(HG.dim)
                }
            }
        }
        .padding(.top, 12)
        .overlay(alignment: .top) { Rule() }
    }

    private func previewSection(_ body: String) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            MacLabel(Copy.Tools.previewHeading)
            ScrollView {
                Text(verbatim: body)
                    .type(.macMonoSmall)
                    .foregroundStyle(HG.ink)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(14)
            }
            .frame(maxHeight: 360)
            .codeSurface()
        }
        .padding(.top, 12)
        .overlay(alignment: .top) { Rule() }
    }

    private func syncDraft(from skill: ToolSkill) {
        let next = SkillScopeDraft(skill: skill)
        draft = next
        syncedDraft = next
        draftSkillID = skill.id
    }

    private func chooseProjectFolder() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.canCreateDirectories = false
        panel.prompt = Copy.Tools.chooseFolder
        guard panel.runModal() == .OK, let url = panel.url else { return }
        if draft == nil, let skill { syncDraft(from: skill) }
        draft?.projectPath = url.path
    }

    private func saveScope(for skill: ToolSkill) async {
        guard let draft, let update = draft.makeUpdate(against: skill) else {
            syncDraft(from: skill)
            return
        }
        await store.updateSkill(id: skill.id, update)
        if store.skillProblems[skill.id] == nil, let refreshed = store.skill(id: skill.id) {
            syncDraft(from: refreshed)
        }
    }
}
