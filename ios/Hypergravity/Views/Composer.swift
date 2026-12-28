import SwiftUI

/// The commands that can be typed instead of a message.
enum ChatCommand: String, CaseIterable, Identifiable {
    case model, diff, mode, read, stop, term, side

    var id: String { rawValue }
    var word: String { "/" + rawValue }

    var note: String {
        switch self {
        case .side: return Copy.Screen.sideQuestion
        case .model: return Copy.Screen.labelSwitchAgentOrModel
        case .diff: return Copy.Screen.labelShowChanges
        case .mode: return Copy.Screen.labelChangeModeAndAccess
        case .read: return Copy.Speaking.readAloud
        case .stop: return Copy.Screen.labelStopRun
        case .term: return Copy.Terminal.openTermNote
        }
    }

    static var reservedWords: Set<String> {
        Set(allCases.map(\.word))
    }

    /// Those that begin like what was typed, or all of them if none does.
    static func matching(_ draft: String) -> [ChatCommand] {
        let word = draft.trimmingCharacters(in: .whitespacesAndNewlines).lowercased().split(separator: " ").first.map(String.init) ?? "/"
        let found = allCases.filter { $0.word.hasPrefix(word) }
        return found.isEmpty ? allCases : found
    }

    /// A built-in command, project action, or active skill offered in the `/` picker.
    enum SlashItem: Identifiable, Equatable {
        case command(ChatCommand)
        case action(ComposerSlashModel.ActionEntry)
        case skill(ToolSkill)

        var id: String {
            switch self {
            case let .command(command): return "cmd:\(command.rawValue)"
            case let .action(entry): return "action:\(entry.id)"
            case let .skill(skill): return "skill:\(skill.id)"
            }
        }

        var word: String {
            switch self {
            case let .command(command): return command.word
            case let .action(entry): return entry.word
            case let .skill(skill): return "/\(skill.name)"
            }
        }

        var note: String {
            switch self {
            case let .command(command): return command.note
            case let .action(entry): return entry.note
            case let .skill(skill):
                let trimmed = skill.description.trimmingCharacters(in: .whitespacesAndNewlines)
                return trimmed.isEmpty ? skill.source.label : trimmed
            }
        }
    }

    /// Filters built-in commands, project actions, and active skills while typing the first `/` token.
    static func matching(
        _ draft: String,
        skills: [ToolSkill],
        actions: [ProjectAction] = [],
        includesTerm: Bool = false
    ) -> [SlashItem] {
        let visibleCommands = allCases.filter { $0 != .term || includesTerm }
        let commandEntries = visibleCommands.map { ComposerSlashModel.CommandEntry(word: $0.word, note: $0.note) }
        return ComposerSlashModel.matching(
            draft,
            commands: commandEntries,
            reservedCommandWords: reservedWords,
            actions: actions,
            skills: skills
        ).compactMap { entry in
            switch entry {
            case let .command(word, _):
                return visibleCommands.first(where: { $0.word == word }).map(SlashItem.command)
            case let .action(actionEntry):
                return .action(actionEntry)
            case let .skill(skill):
                return .skill(skill)
            }
        }
    }
}

/// Read the insertion point without keeping a keyboard or its view alive.
@MainActor private final class PromptEditor {
    weak var input: (UIView & UITextInput)?

    func atStart(empty: Bool) -> Bool? {
        guard let input, input.isFirstResponder else { return empty ? true : nil }
        guard input.markedTextRange == nil, let range = input.selectedTextRange, range.isEmpty else { return nil }
        return input.offset(from: input.beginningOfDocument, to: range.start) == 0
    }
}

/// The field at the bottom of a session, with everything that belongs to a message.
struct ComposerBar: View {
    @ObservedObject var chat: ChatModel
    @Binding var showsReach: Bool
    @AppStorage(NextPrompt.key) private var suggests = true
    @State private var ignoredPrompt: String?
    let isTyping: FocusState<Bool>.Binding
    /// The keyboard leaves little room. What is not needed to write goes until it closes.
    let isTight: Bool

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.bottomSpace) private var bottomSpace
    @Environment(\.dynamicTypeSize) private var typeSize

    @State private var showsWho = false
    @State private var isResting = true
    /// So little of a name is enough before the buttons go below.
    @ScaledMetric(relativeTo: .subheadline) private var leastName: CGFloat = 84
    /// Looks for keys in the message that is being written.
    @State private var keys = KeyWatch()
    @State private var night = NightComposer()
    private var tonight: Bool { NightComposer.matches(chat.draft) }
    @State private var slashSkills: [ToolSkill] = []
    @State private var didLoadSkills = false
    @State private var isLoadingSkills = false
    @State private var loadedSkillsProject: String?
    @State private var skillsSupported = true
    @State private var skillsRequestGate = ToolsRequestGate()
    @State private var slashActions: [ProjectAction] = []
    @State private var didLoadActions = false
    @State private var isLoadingActions = false
    @State private var loadedActionsProject: String?
    @State private var actionsSupported = true
    @State private var actionsRequestGate = ToolsRequestGate()
    @State private var pendingTrustAction: ProjectAction?
    @State private var trustActionProblem: String?
    @State private var actionNotice: String?
    @State private var isRunningAction = false

    private var skillsProject: String { chat.session.copyOf ?? chat.session.workspacePath }

    private var source: DictationSource {
        .session(sessionID: chat.session.id, changedPaths: chat.changesResponse?.files.map(\.path) ?? [],
                 branch: chat.changesResponse?.branch ?? chat.session.branch, workspaceName: chat.session.workspaceName)
    }

    private var isCommand: Bool {
        chat.voice.state.attachedClip == nil && chat.pictures.isEmpty && chat.pins.isEmpty && PastedDraft(chat.draft).given.isEmpty
            && chat.draft.trimmingCharacters(in: .whitespacesAndNewlines).hasPrefix("/")
    }

    private var slashItems: [ChatCommand.SlashItem] {
        guard isCommand, !tonight else { return [] }
        return ChatCommand.matching(
            chat.draft,
            skills: slashSkills,
            actions: actionsSupported ? slashActions : [],
            includesTerm: appState.terminalSupport.showsEntry
        )
    }

    private var showsSlashMenu: Bool { !slashItems.isEmpty }

    /// Only the list of commands was opened, there is nothing to send yet.
    private var isBareSlash: Bool {
        isCommand && chat.draft.trimmingCharacters(in: .whitespacesAndNewlines) == "/"
    }

    /// Nobody writes and nothing was begun: the box is one line, and the conversation gets the rest.
    private var mayRest: Bool {
        !isTyping.wrappedValue && !typeSize.isAccessibilitySize && chat.draft.isEmpty && chat.pictures.isEmpty && !chat.isAddingPictures
            && chat.pins.isEmpty && chat.voice.state.attachedClip == nil && chat.socket.firstWords.inBox($chat.draft).wrappedValue.isEmpty
    }

    private var hasFooter: Bool { canSteer && !isTight }
    private var canSteer: Bool {
        chat.isWorking && chat.canSend && !tonight && !isCommand && chat.socket.connectionState.isConnected && chat.socket.waiting.isEmpty
    }

    var body: some View {
        let row = chat.row
        // There is one filled button on the screen, and the next step comes first.
        let isFilled = isTight || row?.filled == nil
        VStack(alignment: .leading, spacing: 0) {
            if let notice = night.notice {
                NoticeLine(text: notice, isProblem: night.failed) { night.notice = nil }
            }
            notices
            if !isTight, let row {
                WorkRowView(
                    row: row, running: chat.running, isInReach: chat.isInReach, subject: chat.need?.id,
                    stopsBelow: button == .stop,
                    onOpen: more.map { route in { navigator.open(route) } }, agents: appState.agents
                ) { choice in
                    switch choice {
                    case let .step(step):
                        if step.action == .answer, let only = chat.need?.question?.onlyAnswer {
                            chat.answerQuick(only)
                        } else {
                            navigator.take(step, in: chat)
                        }
                    case .look: look()
                    case .others:
                        isTyping.wrappedValue = false
                        showsWho = true
                    }
                }
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, typeSize.isAccessibilitySize ? 10 : 6)
            }
            VStack(alignment: .leading, spacing: 0) {
                if showsSlashMenu {
                    ViewThatFits(in: .vertical) {
                        commands
                        ScrollView { commands }.frame(minHeight: 46, maxHeight: 260)
                    }
                }
                Group {
                    ComposerReferences(client: chat.client, session: chat.session, draft: $chat.draft, socket: chat.socket)
                        .id(chat.session.id)
                }
                VStack(alignment: .leading, spacing: 0) {
                    VoiceStatusStrip(voice: chat.voice, draft: $chat.draft, acceptsAudio: chat.acceptsAudio,
                                     source: source, imported: chat.session.isImportedPhone)
                    if !chat.socket.firstWords.inBox($chat.pictures).wrappedValue.isEmpty || chat.isAddingPictures { pictures }
                    if !chat.pins.isEmpty {
                        PinLines(pins: chat.pins) { pin in chat.pins.removeAll { $0.id == pin.id } }
                            .padding(.bottom, 8)
                    }
                    PasteFiles(draft: chat.socket.firstWords.inBox($chat.draft))
                    if !isTight, let offered {
                        SuggestionLine(text: offered) { chat.draft = offered; isTyping.wrappedValue = true }
                            .padding(.bottom, 4)
                    }
                    // The field keeps its place in both, or the keyboard would go the moment it comes.
                    let layout = isResting
                        ? AnyLayout(HStackLayout(alignment: .center, spacing: 4)) : AnyLayout(VStackLayout(alignment: .leading, spacing: 10))
                    layout {
                        if isResting { attach }
                        field
                        if isResting {
                            HStack(spacing: 4) {
                                mic
                                sendButton(isFilled)
                            }
                            .fixedSize()
                        } else {
                            HStack(alignment: .bottom, spacing: 3) {
                                attach
                                buttons(isFilled)
                            }
                        }
                    }
                }
                .padding(.horizontal, isResting ? 6 : 16)
                .padding(.top, isResting ? 4 : 14)
                .padding(.bottom, isResting ? 4 : 12)
            }
            .clipShape(RoundedRectangle(cornerRadius: 18))
            .raisedCard(radius: 18, held: isTyping.wrappedValue)
            if hasFooter {
                Text(Copy.Screen.labelSteerNowInterruptsTheAgent)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 8)
            }
        }
        .modifier(SnippetMenu(client: chat.client, text: PastedDraft(chat.draft).said))
        .looksForKeys(in: chat.draft, keys)
        .getsModelReady(for: chat.isWorking ? nil : ComingMessage(in: chat.session), text: chat.draft, client: chat.client)
        .onChange(of: pendingTrustAction != nil) { _, covered in
            if covered { chat.voice.cancelAll() }
        }
        .task(id: chat.socket.agentState.isActive) {
            PhoneFiles.of(chat.client).runChanged(in: .session(chat.session.id), isWorking: chat.socket.agentState.isActive)
        }
        .keepsKeyboard()
        // While somebody speaks, the button under the finger stays where it is.
        .onChange(of: mayRest, initial: true) { _, rests in if !chat.voice.isBusy { isResting = rests } }
        .onChange(of: chat.voice.isBusy) { _, isBusy in if !isBusy { isResting = mayRest } }
        .padding(.horizontal, isResting ? 12 : Space.side)
        .padding(.top, 6)
        .padding(.bottom, isTyping.wrappedValue ? max(bottomSpace, 10) : 0)
        .frame(maxWidth: ScreenWidth.column)
        .frame(maxWidth: .infinity)
        .overlay(alignment: .top) { Rule() }
        .background(HG.background)
        .onChange(of: chat.wantsTyping) { _, wants in
            guard wants else { return }
            chat.wantsTyping = false
            isTyping.wrappedValue = true
        }
        .onChange(of: appState.pairingGeneration) { _, _ in
            resetSkills()
            resetActions()
        }
        .onChange(of: skillsProject) { _, _ in
            resetSkills()
            resetActions()
        }
        .onChange(of: appState.networkGeneration) { _, _ in
            resetActions()
        }
        .task(id: "\(isCommand)-\(skillsProject)-\(appState.pairingGeneration)-\(appState.networkGeneration)") {
            if isCommand {
                await loadSkillsIfNeeded(for: skillsProject)
                await loadActionsIfNeeded(for: skillsProject)
                if appState.terminalSupport == .unknown {
                    await appState.refreshTerminalSupport(sessionID: chat.session.id)
                }
            }
        }
        .sheet(isPresented: $showsWho) {
            ChooserSheet(
                appState: appState, worker: chat.session.worker,
                rules: ModelChoices.Rules(isWorking: chat.isWorking, takesTooLarge: true),
                effort: Binding(get: { chat.session.reasoningEffort }, set: { chat.choose(SessionChanges(effort: $0)) }),
                context: Binding(get: { chat.session.contextLength }, set: { chat.choose(SessionChanges(context: $0)) }),
                isFast: Binding(get: { chat.session.fast }, set: { chat.choose(SessionChanges(fast: $0)) }),
                onShowModels: { navigator.open(.mac) },
                onCleanHandOver: appState.workers == nil ? nil : { worker in Task { await chat.cleanHandOver(to: worker) } }
            ) { chat.choose(SessionChanges(worker: $0)) }
        }
        .sheet(item: $pendingTrustAction, onDismiss: { trustActionProblem = nil }) { action in
            ActionTrustSheet(
                action: action,
                projectPath: skillsProject,
                isBusy: isRunningAction,
                problem: trustActionProblem,
                onConfirm: {
                    Task {
                        let ok = await executeAction(action, approvedTrustHash: action.trustHash)
                        if ok { pendingTrustAction = nil }
                    }
                },
                onCancel: {
                    pendingTrustAction = nil
                }
            )
        }
    }

    private func resetSkills() {
        skillsRequestGate.invalidate()
        isLoadingSkills = false
        didLoadSkills = false
        loadedSkillsProject = nil
        skillsSupported = true
        slashSkills = []
    }

    private func resetActions() {
        actionsRequestGate.invalidate()
        isLoadingActions = false
        didLoadActions = false
        loadedActionsProject = nil
        actionsSupported = true
        slashActions = []
        pendingTrustAction = nil
        trustActionProblem = nil
        actionNotice = nil
    }

    private func loadActionsIfNeeded(for project: String) async {
        guard (!didLoadActions || loadedActionsProject != project),
              !isLoadingActions,
              actionsSupported,
              let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        let token = actionsRequestGate.begin()
        isLoadingActions = true
        defer {
            if actionsRequestGate.isCurrent(token) {
                isLoadingActions = false
            }
        }
        do {
            let result = try await client.fetchProjectActionsStatus(path: project)
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  skillsProject == project,
                  actionsRequestGate.isCurrent(token) else { return }
            if result.isSupported, let response = result.response {
                slashActions = response.actions
                actionsSupported = true
            } else {
                slashActions = []
                actionsSupported = false
            }
            loadedActionsProject = project
            didLoadActions = true
        } catch {
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  skillsProject == project,
                  actionsRequestGate.isCurrent(token) else { return }
            slashActions = []
            if (error as? APIError)?.isMissingRoute == true {
                actionsSupported = false
                loadedActionsProject = project
                didLoadActions = true
            }
        }
    }

    private func loadSkillsIfNeeded(for project: String) async {
        guard (!didLoadSkills || loadedSkillsProject != project),
              !isLoadingSkills,
              skillsSupported,
              let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        let token = skillsRequestGate.begin()
        isLoadingSkills = true
        defer {
            if skillsRequestGate.isCurrent(token) {
                isLoadingSkills = false
            }
        }
        do {
            let result = try await client.fetchToolsStatus(project: project)
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  skillsProject == project,
                  skillsRequestGate.isCurrent(token) else { return }
            if result.isSupported, let snapshot = result.snapshot {
                slashSkills = ToolsList.sortSkills(snapshot.skills.filter(\.isActive))
            } else {
                skillsSupported = false
                slashSkills = []
            }
            loadedSkillsProject = project
            didLoadSkills = true
        } catch {
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  skillsProject == project,
                  skillsRequestGate.isCurrent(token) else { return }
            if (error as? APIError)?.statusCode == 404 {
                loadedSkillsProject = project
                didLoadSkills = true
            }
        }
    }

    // MARK: The row above the field

    /// What a tap on its sentence shows, where there is more to see than the sentence.
    private var more: Route? {
        switch chat.need {
        case let .approval(approval): return .chatApproval(chat, approvalID: approval.id)
        case let .question(question): return .chatQuestion(chat, questionID: question.id)
        case nil: return chat.work?.opens.map { .page($0, of: chat) }
        }
    }

    /// All of an approval stands at the end of the conversation if it is not too long, and
    /// otherwise on a page of its own.
    private func look() {
        guard let approval = chat.need?.approval else { return }
        if !chat.isAtEnd, ComputerQuestion(approval)?.fitsInConversation ?? ApprovalBox.fits(approval) {
            chat.goToEnd()
        } else {
            navigator.open(.chatApproval(chat, approvalID: approval.id))
        }
    }

    // MARK: Lines above the field

    @ViewBuilder
    private var notices: some View {
        ComputerNotice(socket: chat.socket, onList: { navigator.open(.otherApps(chat)) }, onStop: chat.stop)
        if !chat.isInReach {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text(connectionText)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                Button(Copy.Screen.labelTryNow) { chat.socket.reconnectNow() }
                    .buttonStyle(.quiet(HG.accentText, .small))
            }
            .padding(.bottom, 8)
        }
        if let notice = chat.socket.notice {
            NoticeLine(text: notice.text, isProblem: notice.isProblem) { chat.socket.putAwayNotice() }
                .padding(.bottom, 8)
        }
        if let actionNotice, !actionNotice.isEmpty {
            NoticeLine(text: actionNotice, isProblem: false) { self.actionNotice = nil }
                .padding(.bottom, 8)
        }
        let files = PhoneFiles.of(chat.client), env = files.env(.session(chat.session.id))
        RunNotices(files: files, place: .session(chat.session.id)) { navigator.open(.chatFile(chat, path: $0)) }
        if let byHand = chat.work?.byHand, byHand.contains(where: { !$0.isEmpty }) {
            ByHandLine(paths: byHand)
                .padding(.bottom, 8)
        }
        if let secret = chat.socket.secret {
            SecretCard(secret: secret, env: env) { chat.socket.secret = nil }.id(secret.id).padding(.bottom, 10)
        }
        KeyNotice(text: $chat.draft, keys: keys, env: env) { send(nil) }
    }

    private var connectionText: String {
        let issue = chat.socket.connectionError.flatMap { appState.message(for: $0) } ?? Copy.Screen.labelYourMacIsnTResponding
        return chat.socket.needsManualRetry ? issue : issue + Copy.Screen.labelRetrying
    }

    // MARK: In the box

    private var commands: some View {
        LazyVStack(spacing: 0) {
            ForEach(slashItems) { item in
                Button { chooseSlashItem(item) } label: {
                    HStack(spacing: 14) {
                        Text(item.word)
                            .type(.mono)
                            .foregroundStyle(HG.ink)
                            .lineLimit(1)
                            .frame(minWidth: 66, alignment: .leading)
                            .fixedSize()
                        Text(item.note)
                            .type(.small)
                            .foregroundStyle(HG.muted)
                            .lineLimit(1)
                            .truncationMode(.tail)
                            .multilineTextAlignment(.leading)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .padding(.horizontal, 16)
                    .padding(.vertical, 6)
                    .frame(minHeight: 46)
                    .overlay(alignment: .bottom) { Rule() }
                }
                .buttonStyle(.row)
                .accessibilityElement(children: .combine)
            }
        }
    }

    private func chooseSlashItem(_ item: ChatCommand.SlashItem) {
        switch item {
        case let .command(command):
            run(command.word)
        case let .action(entry):
            triggerAction(entry.action)
        case let .skill(skill):
            chat.draft = "/\(skill.name) "
            isTyping.wrappedValue = true
        }
    }

    private var pictures: some View {
        ScrollView(.horizontal) {
            HStack(spacing: 10) {
                ForEach(chat.pictures, id: \.self) { picture in
                    OpenPicture(all: chat.pictures.map(PictureSource.dataURL), index: chat.pictures.firstIndex(of: picture) ?? 0) {
                        AttachedPicture(dataURL: picture, width: 72, height: 56)
                    }
                        .overlay(alignment: .topTrailing) {
                            Button { chat.pictures.removeAll { $0 == picture } } label: {
                                RemoveMark()
                                    .frame(width: 44, height: 44, alignment: .topTrailing)
                                    .padding(4)
                                    .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .accessibilityLabel(Copy.Screen.labelRemoveImage)
                        }
                }
                if chat.isAddingPictures {
                    StatusMark(kind: .working, size: 18).frame(width: 72, height: 56).accessibilityLabel(Copy.Box.addingPicture)
                }
            }
        }
        .scrollIndicators(.hidden)
        .padding(.bottom, 12)
    }

    @State private var editor = PromptEditor()

    /// What could be written next. It is only offered, and becomes text when it is tapped.
    private var offered: String? {
        let last = chat.socket.messages.last
        guard suggests, chat.draft.isEmpty, ignoredPrompt != last?.id,
              chat.pictures.isEmpty, chat.pins.isEmpty, chat.voice.state.attachedClip == nil else { return nil }
        return NextPrompt.make(message: last, work: chat.work,
                               plan: chat.socket.planSteps.isEmpty ? chat.session.planSteps : chat.socket.planSteps,
                               busy: chat.isWorking || chat.need != nil)
    }

    private var field: some View {
        TextField(
            "", text: PastedDraft.field(chat.socket.firstWords.inBox($chat.draft)),
            prompt: Text(ChoiceWords.prompt(isWorking: chat.isWorking, isWaiting: chat.need != nil)).foregroundStyle(HG.dim),
            axis: .vertical
        )
        .type(isCommand ? .mono : .body)
        .foregroundStyle(HG.ink)
        .tint(HG.accent)
        .lineLimit(1...(isResting ? 1 : typeSize.isAccessibilitySize || isTight ? 2 : 7))
        .fixedSize(horizontal: false, vertical: true)
        .focused(isTyping)
        .onChange(of: chat.draft) { _, draft in
            if !draft.isEmpty { ignoredPrompt = chat.socket.messages.last?.id }
        }
        .onReceive(NotificationCenter.default.publisher(for: UITextView.textDidBeginEditingNotification)) {
            editor.input = $0.object as? UITextView
        }
        .onReceive(NotificationCenter.default.publisher(for: UITextField.textDidBeginEditingNotification)) {
            editor.input = $0.object as? UITextField
        }
        .onKeyPress(keys: [.upArrow, .downArrow]) { press in
            guard isTyping.wrappedValue,
                  press.modifiers.intersection([.shift, .control, .command, .option]).isEmpty,
                  let start = editor.atStart(empty: chat.draft.isEmpty),
                  chat.recall(older: press.key == .upArrow, atStart: start) else { return .ignored }
            return .handled
        }
        .textFieldStyle(.plain)
        .accessibilityLabel(Copy.Screen.labelMessage)
    }

    @ViewBuilder
    private func buttons(_ isFilled: Bool) -> some View {
        // Two answers need the room while it works, and nobody else can take over then.
        let isSteering = canSteer
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 8) {
                reach
                Group { if isSteering { Color.clear.frame(height: 1) } else { who.padding(.leading, 6) } }
                    .frame(idealWidth: isSteering ? 4 : leastName, maxWidth: .infinity, alignment: .leading)
                mic
                if isSteering { steerButton }
                sendButton(isFilled)
            }
            // Two ways to send leave no room for the mode. One line is worth more then, and the empty box shows it again.
            if isSteering, !typeSize.isAccessibilitySize {
                HStack(spacing: 8) {
                    Spacer(minLength: 0)
                    mic
                    steerButton
                    sendButton(isFilled)
                }
            }
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 16) {
                    reach
                    if !isSteering { who }
                }
                HStack(spacing: 8) {
                    mic
                    if isSteering { steerButton }
                    sendButton(isFilled)
                }
                .frame(maxWidth: .infinity, alignment: .trailing)
            }
            // Very large type: what has words takes a line of its own, the icons stay together.
            VStack(alignment: .leading, spacing: 4) {
                if isSteering {
                    steerButton.frame(maxWidth: .infinity, alignment: .trailing)
                } else {
                    who.frame(idealWidth: leastName, maxWidth: .infinity, alignment: .leading)
                }
                HStack(spacing: 8) {
                    reach
                    Spacer(minLength: 8)
                    mic
                    sendButton(isFilled)
                }
            }
            VStack(alignment: .leading, spacing: 4) {
                reach
                if !isSteering { who }
                VStack(alignment: .trailing, spacing: 8) {
                    mic
                    if isSteering { steerButton }
                    sendButton(isFilled)
                }
                .frame(maxWidth: .infinity, alignment: .trailing)
            }
        }
    }

    private var mic: some View {
        VoiceMicControls(voice: chat.voice, draft: $chat.draft, acceptsAudio: chat.acceptsAudio,
                         source: source, imported: chat.session.isImportedPhone)
            .disabled(chat.sendingDraft)
    }

    private var reach: some View {
        Button {
            isTyping.wrappedValue = false
            showsReach = true
        } label: {
            PhoneModeLabel(mode: chat.session.agentMode)
        }
        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
        .accessibilityLabel(Copy.Screen.labelAgentMode("\(chat.session.agentMode.label)"))
    }

    private var who: some View {
        let worker = chat.session.worker
        return Button {
            isTyping.wrappedValue = false
            showsWho = true
        } label: {
            ChosenLabel(words: ChosenWords(
                model: worker.modelName(models: appState.chooserModels, agents: appState.agents),
                levels: worker.levels(models: appState.chooserModels, agents: appState.agents, localEfforts: appState.modelEfforts),
                effort: chat.session.reasoningEffort,
                isFast: chat.session.fast && worker.fastPrice(agents: appState.agents) != nil
            ))
        }
        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
        .accessibilityLabel(Copy.Phrase.workerName("\(Copy.Box.worker)", "\(appState.name(worker))"))
    }

    private var attach: some View {
        AttachButton(documents: appState.takesDocuments, draft: $chat.draft, pictures: $chat.pictures,
                     isAddingPictures: $chat.isAddingPictures, opens: { chat.voice.cancelAll() }) { chat.socket.lastError = $0 }
    }

    private var steerButton: some View {
        Button(Copy.Screen.labelSteerNow) { send(.interrupt) }
            .buttonStyle(.pill(.outlined, height: 36, fillsWidth: false))
            .frame(minHeight: 44)
            .contentShape(Rectangle())
            .fixedSize()
            .keyboardShortcut(.return, modifiers: .command)
            .accessibilityHint(Copy.Screen.labelInterruptsTheAgent)
    }

    private func sendButton(_ isFilled: Bool) -> some View {
        SendButton(does: button, isFilled: isFilled, isForTonight: tonight) {
            switch button {
            case .send: send(nil)
            case .queue: send(.queue)
            case .stop: chat.stop()
            }
        }
        .contextMenu {
            if button != .stop {
                Button(Copy.Night.queueForTonight, systemImage: "moon") { queueTonight() }
            }
        }
        .disabled(night.saving)
        // Keys that send must never stop anybody.
        .keyboardShortcut(button == .send ? KeyboardShortcut(.return, modifiers: .command) : nil)
        .accessibilityHint(button == .queue ? Copy.Screen.labelSendsAfterTheCurrentRunFinishes : "")
        .disabled(button == .stop ? !chat.isInReach || chat.running != nil : !chat.canSend || isBareSlash)
    }

    private var button: MessageButton {
        tonight ? .send : MessageButton(row: chat.row, hasDraft: chat.hasDraft, canSteer: canSteer)
    }

    // MARK: Actions

    private func queueTonight() {
        guard chat.canSend, !chat.session.isImportedPhone else { return }
        // A retry from the key warning must still go to the plan.
        let text = NightComposer.marked(chat.draft)
        if chat.draft != text { chat.draft = text }
        night.queue(text, project: chat.session.hasNoProject ? nil : chat.session.effectiveProjectPath,
                    worker: chat.session.worker,
                    attached: !chat.pictures.isEmpty || !chat.pins.isEmpty || chat.voice.state.attachedClip != nil,
                    keys: keys, client: chat.client) {
            if chat.draft == text { chat.draft = "" }
        }
    }

    private func send(_ steer: SteerMode?) {
        guard !night.saving, !chat.voice.isBusy, !chat.session.isImportedPhone else { return }
        if tonight { queueTonight(); return }
        if chat.draft.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == "/read" {
            _ = run("/read")
            return
        }
        // Keep attachments in the composer. A side question must never become a normal turn.
        let words = PastedDraft(chat.draft).said
        if isCommand || SideQuestion.command(words) != nil, run(words) { return }
        // A key belongs into a file and not into a conversation, so a message with one waits.
        guard chat.canSend, keys.maySend(chat.draft) else { return }
        isTyping.wrappedValue = false
        chat.send(steer)
    }

    @discardableResult
    private func run(_ typed: String) -> Bool {
        let parts = typed.split(whereSeparator: \.isWhitespace).map(String.init)
        guard let first = parts.first?.lowercased() else { return false }
        if let command = ChatCommand.allCases.first(where: { $0.word == first }) {
            chat.draft = PastedDraft(chat.draft).saying("")
            isTyping.wrappedValue = false
            switch command {
            case .side: chat.sideQuestion = SideQuestion.command(typed)
            case .model: showsWho = true
            case .diff: navigator.open(.chatChanges(chat))
            case .read: chat.readLastAnswer()
            case .stop: chat.stop()
            case .term:
                switch appState.terminalSupport.slashTermOutcome {
                case .open:
                    navigator.openTerminal(for: chat)
                case .showUpdateMac:
                    chat.socket.lastError = Copy.Terminal.updateMac
                case .probeFirst:
                    Task { await openTerminalAfterProbe() }
                }
            case .mode:
                // A word that is not a mode changes nothing.
                guard parts.count > 1 else {
                    showsReach = true
                    return true
                }
                let word = parts.dropFirst().joined(separator: " ")
                let bypass = appState.offersBypass && chat.session.isWritableHere
                guard let mode = AgentMode.typed(word), mode != .bypass || bypass else {
                    chat.socket.lastError = Copy.Freely.unknown(word, bypass: bypass)
                    return true
                }
                if mode != chat.session.agentMode {
                    chat.choose(SessionChanges(mode: mode))
                }
            }
            return true
        }
        if actionsSupported,
           let action = ComposerSlashModel.submittedAction(
               for: typed,
               actions: slashActions,
               reservedCommandWords: ChatCommand.reservedWords,
               skills: slashSkills
           ) {
            triggerAction(action)
            return true
        }
        return false
    }

    private func openTerminalAfterProbe() async {
        let expectedGeneration = appState.pairingGeneration
        let support = await appState.refreshTerminalSupport(sessionID: chat.session.id)
        guard appState.pairingGeneration == expectedGeneration else { return }
        switch support.slashTermOutcome {
        case .open:
            navigator.openTerminal(for: chat)
        case .showUpdateMac:
            chat.socket.lastError = Copy.Terminal.updateMac
        case .probeFirst:
            chat.socket.lastError = Copy.Terminal.disconnected
        }
    }

    private func triggerAction(_ action: ProjectAction) {
        chat.draft = ""
        isTyping.wrappedValue = false
        actionNotice = nil
        switch ActionRunDecision.evaluate(action) {
        case .runDirectly:
            Task { _ = await executeAction(action, approvedTrustHash: nil) }
        case .confirm:
            trustActionProblem = nil
            pendingTrustAction = action
        case .blockedMissingHash:
            chat.socket.lastError = Copy.Actions.needsApproval
        }
    }

    private func executeAction(_ action: ProjectAction, approvedTrustHash: String?) async -> Bool {
        guard !isRunningAction, let client = appState.apiClient else { return false }
        let expectedGeneration = appState.pairingGeneration
        let project = skillsProject
        isRunningAction = true
        trustActionProblem = nil
        actionNotice = nil
        defer { isRunningAction = false }
        do {
            let response = try await client.runProjectAction(
                id: action.id,
                action.runRequest(path: project, sessionID: chat.session.id, approvedTrustHash: approvedTrustHash)
            )
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else { return false }
            didLoadActions = false
            switch ActionRunOutcome.evaluate(response) {
            case let .succeeded(notice):
                actionNotice = notice
                return true
            case let .failed(message):
                if pendingTrustAction?.id == action.id { trustActionProblem = message }
                chat.socket.lastError = message
                return false
            }
        } catch let error as APIError where error.isMissingRoute {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else { return false }
            actionsSupported = false
            slashActions = []
            let message = Copy.Actions.empty
            if pendingTrustAction?.id == action.id { trustActionProblem = message }
            chat.socket.lastError = message
            return false
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else { return false }
            let message = appState.message(for: error) ?? error.localizedDescription
            if pendingTrustAction?.id == action.id { trustActionProblem = message }
            chat.socket.lastError = message
            return false
        }
    }
}
