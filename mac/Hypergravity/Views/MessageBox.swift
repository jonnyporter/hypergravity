import Combine
import SwiftUI
import UniformTypeIdentifiers

/// Only leading mentions select helpers. The rest of the draft belongs to the person.
enum HelperSelection {
    struct Swarm {
        let count: Int
        let effort: ReasoningEffort?
        let task: String
    }

    private static let testInstruction = "2 after 1: Add and run tests against the implementation."

    // The selector shows the full routing choice. Only the task belongs in the editable text.
    // Derive the prefix on each edit so clearing or recalling a draft cannot revive an old team.
    static func taskField(_ draft: Binding<String>) -> Binding<String> {
        Binding(get: {
            let current = draft.wrappedValue
            return swarm(in: current)?.task ?? current
        }, set: { task in
            let current = draft.wrappedValue
            if let team = swarm(in: current) {
                draft.wrappedValue = current.dropLast(team.task.count) + task
            } else {
                draft.wrappedValue = task
            }
        })
    }

    static func needsTask(_ draft: String) -> Bool {
        guard draft.first == "@" else { return false }
        let prompt = PastedDraft(draft).prompt
        guard let team = swarm(in: prompt) ?? swarm(in: prompt + "\n") else { return false }
        var task = team.task.trimmingCharacters(in: .whitespacesAndNewlines)
        for prefix in ["Review together:", "Work in copies:"] where task.hasPrefix(prefix) {
            task = task.dropFirst(prefix.count).trimmingCharacters(in: .whitespacesAndNewlines)
            break
        }
        return task.isEmpty || task == testInstruction
    }

    struct Lead {
        let worker: Worker?
        let effort: ReasoningEffort
        let mode: AgentMode

        var token: String? {
            guard let worker, let model = worker.chosenAgentModel else { return nil }
            let address = "@\(model):\(worker.agentID)"
            return HelperSelection.valid(address) ? address : nil
        }

        func canEdit(_ path: String?) -> Bool {
            guard let path, !path.isEmpty, !WithoutProject.covers(path) else { return false }
            return mode != .ask && mode != .plan
        }
    }

    static func model(_ token: String, providers: [AgentInfo]) -> AgentInfo.Model? {
        let address = token.dropFirst().split(separator: ":")
        guard address.count == 2,
              let provider = providers.first(where: { $0.id == address[1] && $0.state == .ready && $0.placeID == nil })
        else { return nil }
        return provider.models.first { $0.id == address[0] }
    }

    // A generated header occupies its own line. Never consume prose that begins the same way.
    static func swarm(in prompt: String) -> Swarm? {
        let tokens = selected(in: prompt)
        guard tokens.count == 1 else { return nil }
        let rest = prompt.dropFirst(tokens[0].count).drop(while: \.isWhitespace)
        guard let end = rest.firstIndex(of: "\n") else { return nil }
        let line = String(rest[..<end])
        guard line.range(of: #"(?i)^swarm of [23]( at [a-z][a-z0-9_-]{0,23})?$"#, options: .regularExpression) != nil
        else { return nil }
        let parts = line.lowercased().split(separator: " ")
        guard let count = Int(parts[2]) else { return nil }
        return Swarm(count: count, effort: parts.count == 5 ? ReasoningEffort(String(parts[4])) : nil,
                     task: String(rest[rest.index(after: end)...]))
    }

    static func choosing(_ count: Int, effort: ReasoningEffort?, in prompt: String) -> String {
        let tokens = selected(in: prompt)
        guard tokens.count == 1, (1...3).contains(count) else { return prompt }
        let task = swarm(in: prompt)?.task ?? String(prompt.dropFirst(tokens[0].count).drop(while: \.isWhitespace))
        let level = effort.map { " at " + $0.rawValue.prefix(1).uppercased() + $0.rawValue.dropFirst() } ?? ""
        let header = count == 1 ? "" : "Swarm of \(count)\(level)\n"
        return tokens[0] + " " + header + task
    }

    static func valid(_ token: String) -> Bool {
        token.range(of: #"^@[\w.-]+(?::[\w.-]+)?$"#, options: .regularExpression) != nil
    }

    static func selected(in prompt: String) -> [String] {
        guard prompt.first == "@" else { return [] }
        return prompt.split(maxSplits: 3, whereSeparator: \.isWhitespace)
            .prefix(3).map(String.init).prefix(while: valid).map { $0 }
    }

    static func toggling(_ token: String, in prompt: String) -> String {
        guard valid(token) else { return prompt }
        var selected = selected(in: prompt)
        if let swarm = swarm(in: prompt) { return selected == [token] ? swarm.task : prompt }
        var task = prompt[...]
        for name in selected {
            task = task.dropFirst(name.count).drop(while: \.isWhitespace)
        }
        if let index = selected.firstIndex(of: token) {
            selected.remove(at: index)
        } else {
            guard selected.count < 3 else { return prompt }
            selected.append(token)
        }
        return (selected.isEmpty ? "" : selected.joined(separator: " ") + " ") + task
    }

    enum Plan { case review, copies, ordered }

    static func swapping(_ prompt: String) -> String {
        var members = selected(in: prompt)
        guard members.count > 1 else { return prompt }
        var task = prompt[...]
        for name in members { task = task.dropFirst(name.count).drop(while: \.isWhitespace) }
        members.swapAt(0, 1)
        return members.joined(separator: " ") + " " + task
    }

    static func planned(_ prompt: String, _ plan: Plan) -> String {
        let members = selected(in: prompt)
        let swarm = swarm(in: prompt)
        guard members.count > 1 || swarm != nil else { return prompt }
        var task = prompt[...]
        for name in members { task = task.dropFirst(name.count).drop(while: \.isWhitespace) }
        if let swarm { task = swarm.task[...] }
        for prefix in ["Review together: ", "Work in copies: "] where task.hasPrefix(prefix) {
            task = task.dropFirst(prefix.count)
            break
        }
        let header = plan == .review ? "Review together: " : "Work in copies: "
        var body = String(task)
        if plan == .ordered {
            // Keep any assignments already written, including custom test instructions.
            var lines = body.components(separatedBy: "\n")
            if let index = lines.firstIndex(where: { $0.hasPrefix("2:") || $0.hasPrefix("2.") }) {
                lines[index] = "2 after 1:" + lines[index].dropFirst(2)
            } else if !lines.contains(where: { $0.hasPrefix("2 after ") }) {
                lines.append(testInstruction)
            }
            body = lines.joined(separator: "\n")
        }
        let result = members.joined(separator: " ") + " " + header + body
        if let swarm { return choosing(swarm.count, effort: swarm.effort, in: result) }
        return result
    }
}

private struct TeamPlanMenu: View {
    @Binding var draft: String
    let providers: [AgentInfo]
    let lead: HelperSelection.Lead?
    let canEdit: Bool

    var body: some View {
        let members = HelperSelection.selected(in: draft)
        let swarm = HelperSelection.swarm(in: draft)
        let model = members.first.flatMap { HelperSelection.model($0, providers: providers) }
        if !members.isEmpty {
            if let swarm {
                HStack(spacing: 8) {
                    Image(systemName: "person.3").foregroundStyle(HG.accentText)
                    Text(verbatim: model?.name ?? String(members[0].dropFirst()))
                        .type(.smallStrong).lineLimit(1).truncationMode(.middle)
                    if model != nil, let provider = providers.first(where: { members[0].hasSuffix(":" + $0.id) }) {
                        Text(verbatim: provider.name).type(.small).foregroundStyle(HG.muted).lineLimit(1)
                    }
                    Spacer(minLength: 0)
                    IconButton(.close, Copy.HelperComposer.remove, size: Sized.iconSmall) { draft = swarm.task }
                        .accessibilityIdentifier("message.removeTeam")
                }.padding(.bottom, 6)
            }
            HStack(spacing: 10) {
                if members.count == 1 {
                    let levels = model?.efforts ?? []
                    let count = swarm?.count ?? 1
                    let inherited = lead.flatMap { $0.token == members[0] && levels.contains($0.effort) ? $0.effort : nil }
                    let effort = swarm == nil ? inherited : swarm?.effort
                    Picker(selection: Binding(get: { count }, set: { draft = HelperSelection.choosing($0, effort: effort, in: draft) })) {
                        Text(Copy.HelperComposer.one).tag(1)
                        Text(Copy.HelperComposer.two).tag(2)
                        Text(Copy.HelperComposer.three).tag(3)
                    } label: { Text(Copy.Helpers.agents) }
                    .pickerStyle(.menu).labelsHidden().fixedSize()
                    .accessibilityIdentifier("message.teamSize")
                    if count > 1 && !levels.isEmpty {
                        Picker(selection: Binding(get: { effort }, set: { draft = HelperSelection.choosing(count, effort: $0, in: draft) })) {
                            Text(Copy.HelperComposer.auto).tag(ReasoningEffort?.none)
                            ForEach(levels) { level in Text(level.word).tag(Optional(level)) }
                            if let effort, !levels.contains(effort) { Text(effort.word).tag(Optional(effort)) }
                        } label: { Text(Copy.HelperComposer.effort) }
                        .pickerStyle(.menu).labelsHidden().fixedSize()
                        .accessibilityIdentifier("message.teamEffort")
                    }
                }
                if members.count > 1 || swarm != nil {
                    Menu {
                        Button(Copy.Helpers.reviewTogether) { draft = HelperSelection.planned(draft, .review) }
                        Button(Copy.Helpers.copies) { draft = HelperSelection.planned(draft, .copies) }.disabled(!canEdit)
                        Button(Copy.Helpers.inOrder) { draft = HelperSelection.planned(draft, .ordered) }.disabled(!canEdit)
                        if !canEdit { Text(Copy.HelperComposer.copiesNeedProject) }
                        if members.count > 1 {
                            Divider()
                            Button(Copy.Helpers.swap) { draft = HelperSelection.swapping(draft) }
                        }
                        Divider()
                        Text(Copy.HelperComposer.usage)
                    } label: {
                        Label(Copy.Helpers.planTeam, systemImage: "person.2").type(.smallStrong)
                    }
                    .menuStyle(.borderlessButton).fixedSize()
                    .accessibilityIdentifier("message.teamPlan")
                }
                if swarm == nil {
                    Text(verbatim: members.count == 1 ? model?.name ?? String(members[0].dropFirst()) :
                            members.enumerated().map { index, token in
                                "\(index + 1) " + token.dropFirst().prefix(while: { $0 != ":" })
                            }.joined(separator: "   "))
                        .type(.small).foregroundStyle(HG.muted).lineLimit(1)
                } else if let effort = swarm?.effort, model?.efforts.isEmpty != false {
                    Text(effort.word).type(.smallStrong).foregroundStyle(HG.muted)
                }
            }
            .controlSize(.small)
            .padding(.bottom, 8)
        }
    }
}

private struct HelperMenu: View {
    let providers: [AgentInfo]
    let lead: HelperSelection.Lead?
    @Binding var draft: String

    var body: some View {
        let chosen = HelperSelection.selected(in: draft)
        Menu {
            Text(Copy.Freely.ask)
            Divider()
            if chosen.isEmpty, let lead, let token = lead.token,
               let model = HelperSelection.model(token, providers: providers) {
                let effort = model.efforts.contains(lead.effort) ? lead.effort : nil
                Menu(Copy.HelperComposer.swarm(model.name)) {
                    Button(Copy.HelperComposer.two) { draft = HelperSelection.choosing(2, effort: effort, in: token + " " + draft) }
                    Button(Copy.HelperComposer.three) { draft = HelperSelection.choosing(3, effort: effort, in: token + " " + draft) }
                    Divider()
                    Text(Copy.HelperComposer.usage)
                }
                Divider()
            }
            ForEach(providers) { agent in
                Menu(agent.name) {
                    let models = agent.models.filter { $0.id != "default" && HelperSelection.valid("@\($0.id):\(agent.id)") }
                    choice(agent.name, "@\(agent.id)", chosen)
                    if !models.isEmpty {
                        Divider()
                        ForEach(models) { model in
                            choice(model.name, "@\(model.id):\(agent.id)", chosen)
                        }
                    }
                }
            }
        } label: {
            Text("@").type(.macBody).foregroundStyle(chosen.isEmpty ? HG.muted : HG.accentText)
                .frame(width: 26, height: 26)
                .background(chosen.isEmpty ? Color.clear : HG.accentSoft, in: Circle())
                .contentShape(Rectangle())
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .fixedSize()
        .help(Copy.Helpers.agents + " · " + Copy.Freely.ask)
        .accessibilityLabel(Copy.Helpers.agents)
        .accessibilityValue(chosen.joined(separator: ", "))
        .accessibilityIdentifier("message.helpers")
    }

    private func choice(_ title: String, _ token: String, _ chosen: [String]) -> some View {
        let selected = chosen.contains(token)
        return Button {
            draft = HelperSelection.toggling(token, in: draft)
        } label: {
            if selected { Label(title, systemImage: "checkmark") } else { Text(title) }
        }
        .disabled(!selected && (chosen.count >= 3 || HelperSelection.swarm(in: draft) != nil))
    }
}

/// Keep one instance of each choice. Two copies in ViewThatFits could disagree
/// about the open picker, replacing its button when the shorter label fit again.
private struct MessageFooter: Layout {
    static var layoutProperties: LayoutProperties { HStackLayout.layoutProperties }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        arrange(subviews, width: proposal.width)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        _ = arrange(subviews, width: bounds.width, origin: bounds.origin)
    }

    private func arrange(_ views: Subviews, width: CGFloat?, origin: CGPoint? = nil) -> CGSize {
        guard let actions = views.last else { return .zero }
        let row = AnyLayout(HStackLayout(spacing: 18))
        var cache = row.makeCache(subviews: views)
        let ideal = row.sizeThatFits(proposal: .unspecified, subviews: views, cache: &cache)
        guard let width, width.isFinite else { return ideal }
        let proposal = ProposedViewSize(width: width, height: nil)
        if ideal.width <= width {
            let size = row.sizeThatFits(proposal: proposal, subviews: views, cache: &cache)
            if let origin {
                row.placeSubviews(in: CGRect(origin: origin, size: size), proposal: proposal, subviews: views, cache: &cache)
            }
            return size
        }

        let choices = views.dropLast()
        let top = AnyLayout(HStackLayout(spacing: 14))
        var topCache = top.makeCache(subviews: choices)
        let size = top.sizeThatFits(proposal: proposal, subviews: choices, cache: &topCache)
        let bottom = actions.sizeThatFits(.unspecified)
        if let origin {
            top.placeSubviews(in: CGRect(origin: origin, size: size), proposal: proposal, subviews: choices, cache: &topCache)
            actions.place(at: CGPoint(x: origin.x + width, y: origin.y + size.height + 10), anchor: .topTrailing, proposal: .unspecified)
        }
        return CGSize(width: max(size.width, bottom.width), height: size.height + 10 + bottom.height)
    }
}

/// The box at the bottom of a conversation and on the first screen: text, pictures, a line of
/// quiet choices and what can be done.
struct MessageBox<Choices: View, Actions: View>: View {
    let prompt: String
    @Binding var text: String
    @Binding var pictures: [String]
    /// File names are written relative to it.
    var folder: String?
    /// The project, when `folder` is a copy of it.
    var copyOf: String? = nil
    /// Only some models can look at pictures.
    var seesPictures = true
    var recall: ((Bool, Bool) -> Bool)? = nil
    var suggestion: String? = nil
    var dismissSuggestion: (() -> Void)? = nil
    var focusRequest = 0
    /// Nil until the caller connects structured message attachments (d6-4b / d6-2c).
    var attachments: Binding<[MessageAttachment]>? = nil
    /// Optional injected controller; defaults to an owned instance when `attachments` is set.
    var windowCapture: WindowCapture? = nil
    var pins: Binding<[PreviewPin]>? = nil
    /// Optional voice controls for on-device dictation and guarded audio clip recording.
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.isInFront) private var isInFront
    @Environment(WindowModel.self) private var window
    @Environment(AppModel.self) private var app: AppModel?
    @State private var hostID: ObjectIdentifier?
    @State private var sheetPresented = false
    var voice: VoiceControlsModel? = nil
    var voiceSource: DictationSource? = nil
    var acceptsAudio = false
    var isImportedPhoneSession = false
    var showAudioModePicker = true
    /// What was let go beside it, somewhere on the page.
    var dropped: DroppedThings? = nil
    /// Something is held over the page.
    var isHeld = false
    /// Where a folder says where to work. In a conversation it is a name in the text.
    var onFolder: ((URL) -> Void)? = nil
    /// Where documents go before their message. An older helper takes none, and gets their names.
    var documents: (any GivenService)? = nil
    /// What a model on this Mac gets ready for while the words are typed.
    var textOnly = false
    var allowsHelpers = true
    var helperLead: HelperSelection.Lead? = nil
    var coming: ComingMessage? = nil
    let onSend: () -> Void
    @ViewBuilder let choices: Choices
    @ViewBuilder let actions: Actions

    @State private var height: CGFloat = 20
    @State private var isTarget = false
    @State private var problem: String?
    @State private var ownedCapture = WindowCapture()
    @State private var draftGeneration = 0
    @State private var chipIDs = AttachmentChipIDs()

    static var mostPictures: Int { ImageEncodingHelper.mostPictures }

    private var activeCapture: WindowCapture { windowCapture ?? ownedCapture }

    private var showsVoice: Bool {
        hostID != nil && isInFront && scenePhase == .active && !window.isSearching && window.finding == nil
            && !window.isImporting && window.ask == nil && !sheetPresented
    }

    private var dictionaryTaskID: String {
        guard let voice, let voiceSource else { return "" }
        return "\(ObjectIdentifier(voice))|\(voiceSource.fallbackKey)"
    }

    @State private var isTyping = false

    var body: some View {
        // Documents stand above the words, and the hint is only about these.
        let showHelpers = allowsHelpers && !textOnly && !isImportedPhoneSession
        let draft = PastedDraft.field($text)
        let field = showHelpers ? HelperSelection.taskField(draft) : draft
        let hasNoWords = field.wrappedValue.isEmpty
        VStack(alignment: .leading, spacing: 0) {
            if let pins, !pins.wrappedValue.isEmpty {
                PinLines(pins: pins.wrappedValue, showsRules: true) { pin in
                    pins.wrappedValue.removeAll { $0.id == pin.id }
                }
                .padding(.bottom, 8)
            }
            if !pictures.isEmpty { DraftPictures(pictures: $pictures).padding(.bottom, 12) }
            if let attachments, !attachments.wrappedValue.isEmpty {
                attachmentRow(attachments).padding(.bottom, 12)
            }
            if let voice, voice.state.attachedClip != nil {
                AudioClipRow(voice: voice, acceptsAudio: acceptsAudio).padding(.bottom, 12)
            }
            PasteFiles(draft: $text)
            if showHelpers {
                TeamPlanMenu(draft: draft, providers: app?.agents ?? [],
                             lead: helperLead, canEdit: helperLead?.canEdit(folder) == true)
            }
            MessageField(
                text: field,
                height: $height,
                label: prompt,
                hintKey: { tab in
                    guard let suggestion, text.isEmpty else { return false }
                    dismissSuggestion?()
                    if tab { text = suggestion }
                    return tab
                },
                recall: recall,
                focusRequest: focusRequest,
                onFocus: { isTyping = $0 },
                onSend: {
                    guard !isImportedPhoneSession else { return }
                    draftGeneration &+= 1
                    activeCapture.cancel()
                    onSend()
                },
                onPictures: { add($0) },
                onFiles: { add(files: $0) }
            )
            .frame(height: height)
            .overlay(alignment: .topLeading) {
                if hasNoWords {
                    HStack(spacing: 8) {
                        Text(suggestion ?? prompt).lineLimit(1)
                            .type(.macBody)
                        if suggestion != nil, isTyping {
                            Text(Copy.Screen.tabKey)
                                .type(.macNote)
                                .padding(.horizontal, 5)
                                .overlay { RoundedRectangle(cornerRadius: 4).strokeBorder(HG.dim.opacity(0.6)) }
                                .fixedSize()
                        }
                    }
                    .foregroundStyle(HG.dim)
                    .allowsHitTesting(false)
                    .accessibilityHidden(true)
                }
            }
            if attachments != nil, activeCapture.isArmed {
                HStack(spacing: 12) {
                    Text(Copy.Docs.captureHint)
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                    Spacer(minLength: 0)
                    IconButton(.close, Copy.Docs.cancel, size: Sized.iconSmall) { activeCapture.cancel() }
                }
                .padding(.top, 8)
            }
            if let voice {
                VoiceStatusRow(voice: voice, currentDraft: $text, acceptsAudio: acceptsAudio)
                    .padding(.top, 8)
            }
            if let note {
                Text(note).type(.macNote).foregroundStyle(HG.muted).padding(.top, 8)
            }
            MessageFooter {
                choices
                Spacer(minLength: 0)
                footerActions
            }
            .padding(.top, 12)
        }
        .padding(.horizontal, 16)
        .padding(.top, 14)
        .padding(.bottom, 10)
        .raisedCard(held: isTarget || isHeld)
        .overlay {
            if isTarget || isHeld { RoundedRectangle(cornerRadius: Space.cardRadius).strokeBorder(HG.accent, lineWidth: 1.5) }
        }
        .onDrop(of: [.fileURL, .image], isTargeted: $isTarget) { drop($0) }
        .onChange(of: dropped) { _, things in
            guard let things else { return }
            add(files: things.files)
            add(things.pictures)
        }
        .onChange(of: pictures) { old, new in
            if !old.isEmpty, new.isEmpty {
                draftGeneration &+= 1
                activeCapture.cancel()
            }
            problem = nil
            activeCapture.clearProblem()
        }
        .onChange(of: text) { old, new in
            if !old.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, new.isEmpty {
                draftGeneration &+= 1
                activeCapture.cancel()
            }
            voice?.syncDraftChange(new)
        }
        .onChange(of: attachments?.wrappedValue.count ?? 0) { old, new in
            if old > 0, new == 0 {
                draftGeneration &+= 1
                activeCapture.cancel()
            }
            chipIDs.sync(count: new)
        }
        .background(WindowReader { host in
            hostID = host.map(ObjectIdentifier.init)
            sheetPresented = host?.attachedSheet != nil
        })
        .onReceive(NotificationCenter.default.publisher(for: NSWindow.willBeginSheetNotification)) { note in
            if let host = note.object as? NSWindow, ObjectIdentifier(host) == hostID { sheetPresented = true }
        }
        .onReceive(NotificationCenter.default.publisher(for: NSWindow.didEndSheetNotification)) { note in
            if let host = note.object as? NSWindow, ObjectIdentifier(host) == hostID { sheetPresented = false }
        }
        .onChange(of: showsVoice, initial: true) { _, visible in
            window.setVoiceVisible(voice, visible)
        }
        .onChange(of: voiceSource?.identityKey) { _, _ in voice?.cancelAll() }
        .onChange(of: acceptsAudio) { _, new in
            voice?.syncCapabilities(acceptsAudio: new, isImportedPhoneSession: isImportedPhoneSession)
        }
        .onChange(of: isImportedPhoneSession) { _, new in
            voice?.syncCapabilities(acceptsAudio: acceptsAudio, isImportedPhoneSession: new)
        }
        .getsModelReady(for: coming, text: text, client: isInFront ? app?.client : nil)
        .task(id: dictionaryTaskID) {
            guard let voice, let voiceSource else { return }
            await voice.loadDictionary(for: voiceSource)
        }
        .onAppear {
            chipIDs.sync(count: attachments?.wrappedValue.count ?? 0)
            bindCaptureCallback()
            voice?.syncCapabilities(acceptsAudio: acceptsAudio, isImportedPhoneSession: isImportedPhoneSession)
        }
        .onChange(of: ObjectIdentifier(activeCapture)) { _, _ in bindCaptureCallback() }
        .onDisappear {
            activeCapture.disarm()
            window.setVoiceVisible(voice, false)
        }
        .sheet(
            isPresented: Binding(
                get: { attachments != nil && activeCapture.showsPermissionSheet },
                set: { if !$0 { activeCapture.dismissPermissionSheet() } }
            )
        ) {
            WindowCaptureSheet(
                onAllow: { activeCapture.allowPermissions() },
                onCancel: { activeCapture.dismissPermissionSheet() }
            )
        }
    }

    private var footerActions: some View {
        HStack(spacing: 4) {
            if allowsHelpers && !textOnly && !isImportedPhoneSession, let app {
                let ready = app.agents.filter { $0.state == .ready && $0.placeID == nil && HelperSelection.valid("@\($0.id)") }
                if !ready.isEmpty {
                    HelperMenu(providers: ready, lead: helperLead, draft: PastedDraft.field($text))
                }
            }
            IconButton(.attach, textOnly ? Copy.Cloud.textOnly : Copy.Box.attach) {
                if textOnly { problem = Copy.Cloud.textOnly } else { chooseFiles() }
            }
            if let attachments { captureButton(attachments) }
            if let voice {
                VoiceMicControl(
                    voice: voice,
                    source: voiceSource,
                    currentDraft: $text,
                    acceptsAudio: acceptsAudio,
                    isImportedPhoneSession: isImportedPhoneSession,
                    showModeMenu: showAudioModePicker,
                    isInFront: showsVoice
                )
                .disabled(isImportedPhoneSession || (voice.state.mode == .recordAudio && voice.state.attachedClip != nil))
            }
            HStack(spacing: 10) { actions }.padding(.leading, 6)
        }
        .fixedSize()
    }

    /// The same as dropping them here.
    private func chooseFiles() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = true
        panel.prompt = Copy.Screen.labelChoose
        if let folder { panel.directoryURL = URL(fileURLWithPath: folder) }
        guard panel.runModal() == .OK else { return }
        take(panel.urls)
    }

    private var note: String? {
        if let problem { return problem }
        if attachments != nil, let captureProblem = activeCapture.problem { return captureProblem }
        if isImportedPhoneSession { return Copy.Speaking.importedPhoneNote }
        return !pictures.isEmpty && !seesPictures ? Copy.Screen.labelThisModelDoesnTSupportImagesChoose : nil
    }

    private func captureButton(_ attachments: Binding<[MessageAttachment]>) -> some View {
        IconButton(activeCapture.isArmed ? .close : .capture, activeCapture.isArmed ? Copy.Docs.cancel : Copy.Docs.captureWindow,
                   isActive: activeCapture.isArmed) {
            if activeCapture.isArmed {
                activeCapture.cancel()
            } else {
                problem = nil
                activeCapture.trigger(
                    pictureCount: pictures.count,
                    attachmentCount: attachments.wrappedValue.count
                )
            }
        }
    }

    private func attachmentRow(_ attachments: Binding<[MessageAttachment]>) -> some View {
        let items = chipIDs.items(for: attachments.wrappedValue)
        return VStack(alignment: .leading, spacing: 6) {
            ForEach(items, id: \.id) { item in
                WindowCaptureChip(attachment: item.attachment, index: item.index) {
                    guard let currentIndex = chipIDs.index(of: item.id),
                          attachments.wrappedValue.indices.contains(currentIndex) else {
                        return
                    }
                    chipIDs.remove(at: currentIndex)
                    attachments.wrappedValue.remove(at: currentIndex)
                }
            }
        }
    }

    private func bindCaptureCallback() {
        guard let attachments else {
            activeCapture.onCaptured = nil
            return
        }
        activeCapture.onCaptured = { result in
            attachCaptured(result, to: attachments)
        }
    }

    private func attachCaptured(_ result: WindowCaptureResult, to attachments: Binding<[MessageAttachment]>) {
        if let limitProblem = WindowCapturePolicy.canAttach(
            pictureCount: pictures.count,
            attachmentCount: attachments.wrappedValue.count,
            mostPictures: Self.mostPictures
        ) {
            problem = limitProblem
            return
        }
        let startGeneration = draftGeneration
        let startedText = text
        let startedPictures = pictures
        let startedAttachments = attachments.wrappedValue
        Task {
            guard let encoded = await ImageEncodingHelper.encodeJPEGDataURLOffMain(from: result.imageData) else {
                guard startGeneration == draftGeneration else { return }
                problem = Copy.Screen.labelCouldnTReadThisImage
                return
            }
            guard WindowCapturePolicy.shouldApplyCapture(
                startGeneration: startGeneration,
                currentGeneration: draftGeneration,
                startedText: startedText,
                currentText: text,
                startedPictures: startedPictures,
                currentPictures: pictures,
                startedAttachments: startedAttachments,
                currentAttachments: attachments.wrappedValue
            ) else {
                return
            }
            guard attachments.wrappedValue.count < MessageAttachment.maxCount else {
                problem = Copy.Docs.captureLimitReached
                return
            }
            if !pictures.contains(encoded) {
                guard pictures.count < Self.mostPictures else {
                    problem = Copy.Screen.labelAMessageCanIncludeAtMostImages("\(Self.mostPictures)")
                    return
                }
                pictures.append(encoded)
            }
            chipIDs.sync(count: attachments.wrappedValue.count)
            chipIDs.append()
            attachments.wrappedValue.append(result.attachment)
        }
    }

    // MARK: - Pictures and files

    private func add(_ data: [Data]) {
        guard !textOnly else { problem = Copy.Cloud.textOnly; return }
        Task {
            for picture in data {
                guard pictures.count < Self.mostPictures else {
                    problem = Copy.Screen.labelAMessageCanIncludeAtMostImages("\(Self.mostPictures)")
                    return
                }
                guard let encoded = await ImageEncodingHelper.encodeJPEGDataURLOffMain(from: picture) else {
                    problem = Copy.Screen.labelCouldnTReadThisImage
                    continue
                }
                if !pictures.contains(encoded) { pictures.append(encoded) }
            }
        }
    }

    /// Dropped here or chosen. Where a session begins, one folder is where to work.
    private func take(_ files: [URL]) {
        if let onFolder, files.count == 1, DroppedFiles.isFolder(files[0]) { onFolder(files[0]) } else { add(files: files) }
    }

    /// Pictures and documents are attached. Of a folder, and of what lies where the agent works, the name goes into the text.
    private func add(files: [URL]) {
        guard !textOnly else { problem = Copy.Cloud.textOnly; return }
        var names: [String] = [], given: [GivenFile] = []
        let room = GivenFile.most - PastedDraft(text).given.count
        problem = nil
        for file in files.map({ DroppedFiles.same($0, in: folder, copyOf: copyOf) }) {
            switch DroppedFiles.way(of: file, in: folder, takesFiles: documents != nil) {
            case .picture:
                if let data = try? Data(contentsOf: file) { add([data]) }
            case .document:
                if given.count < room { given.append(GivenFiles.shared.keep(file)) } else { problem = Copy.Given.most(GivenFile.most) }
            case .name:
                names.append(DroppedFiles.name(file.path, in: folder))
            case .inPlace:
                names.append(Copy.Docs.inPlace + " " + DroppedFiles.name(file.path, in: folder))
            }
        }
        if !given.isEmpty {
            text = PastedDraft.add(given, to: text)
            GivenFiles.shared.begin(given, through: documents)
        }
        guard !names.isEmpty else { return }
        var draft = PastedDraft(text)
        let space = draft.prompt.isEmpty || draft.prompt.last?.isWhitespace == true ? "" : " "
        draft.prompt += space + names.joined(separator: " ") + " "
        text = draft.message
    }

    private func drop(_ providers: [NSItemProvider]) -> Bool {
        DroppedFiles.read(providers) { files, pictures in
            take(files)
            add(pictures)
        }
        return !providers.isEmpty
    }
}

/// Let go once. The same files a second time are something new.
struct DroppedThings: Equatable {
    private let id = UUID()
    let files: [URL]
    let pictures: [Data]

    init(files: [URL], pictures: [Data]) { (self.files, self.pictures) = (files, pictures) }
}

enum DroppedFiles {
    /// Relative to the session's folder where it lies inside, in quotes where it has spaces.
    static func name(_ path: String, in folder: String?) -> String {
        var name = path
        if let folder {
            let root = folder.hasSuffix("/") ? folder : folder + "/"
            if path == folder { name = "." } else if path.hasPrefix(root) { name = String(path.dropFirst(root.count)) }
        }
        return name.contains(where: \.isWhitespace) ? "\"\(name)\"" : name
    }

    /// Some documents are folders too, but nobody sees them as one.
    static func isFolder(_ url: URL) -> Bool {
        let about = try? url.resourceValues(forKeys: [.isDirectoryKey, .isPackageKey])
        return about?.isDirectory == true && about?.isPackage != true
    }

    /// Whoever picks a file in the project means the same one in the copy where the agent works, as long as both say the same.
    static func same(_ url: URL, in folder: String?, copyOf: String?) -> URL {
        guard let folder, let copyOf, url.path.hasPrefix(copyOf + "/") else { return url }
        let there = URL(fileURLWithPath: folder + url.path.dropFirst(copyOf.count)), files = FileManager.default
        let isSame = isFolder(url) ? isFolder(there) : files.contentsEqual(atPath: url.path, andPath: there.path)
        return isSame ? there : url
    }

    /// What a file becomes in a message.
    enum Way: Equatable { case picture, document, name, inPlace }

    static func way(of url: URL, in folder: String?, takesFiles: Bool) -> Way {
        let isLarge = PastedDraft.useInPlace(bytes: try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize)
        if !isLarge, GivenFile.isPicture(url) { return .picture }
        let lies = folder.map { url.path.hasPrefix($0.hasSuffix("/") ? $0 : $0 + "/") } == true
        if takesFiles, !lies, !isFolder(url) { return .document }
        return isLarge ? .inPlace : .name
    }

    /// Files as they lie on the disk, and pictures that come from an app without a file.
    static func read(_ providers: [NSItemProvider], then: @escaping @MainActor ([URL], [Data]) -> Void) {
        Task {
            var files: [URL] = []
            var pictures: [Data] = []
            for provider in providers {
                if provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
                    if let url = await url(provider) { files.append(url) }
                } else if let data = await picture(provider) {
                    pictures.append(data)
                }
            }
            await then(files, pictures)
        }
    }

    private static func url(_ provider: NSItemProvider) async -> URL? {
        await withCheckedContinuation { continuation in
            _ = provider.loadObject(ofClass: URL.self) { url, _ in
                continuation.resume(returning: url?.isFileURL == true ? url?.standardizedFileURL : nil)
            }
        }
    }

    private static func picture(_ provider: NSItemProvider) async -> Data? {
        await withCheckedContinuation { continuation in
            _ = provider.loadDataRepresentation(for: .image) { data, _ in continuation.resume(returning: data) }
        }
    }
}
