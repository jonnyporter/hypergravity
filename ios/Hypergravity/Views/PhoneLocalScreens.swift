import SwiftUI

// MARK: - Copy to Mac banner

/// Reconnect banner shared by HomeScreen, PhoneLocalListScreen, and PhoneEndpointsScreen.
struct PhoneLocalCopyBanner: View {
    let banner: PhoneLocalViewState.CopyBanner
    let onCopy: () -> Void
    var onOpen: (() -> Void)?
    let onDismissError: () -> Void

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        switch banner {
        case .hidden:
            EmptyView()
        case let .ready(_, message, buttonTitle):
            let layout = typeSize.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 8))
                : AnyLayout(HStackLayout(alignment: .center, spacing: 12))
            layout {
                if let onOpen {
                    Button(action: onOpen) {
                        bannerText(message)
                    }
                    .buttonStyle(.row)
                } else {
                    bannerText(message)
                }
                Button(buttonTitle, action: onCopy)
                    .buttonStyle(.pill(.outlined, height: 44, fillsWidth: false))
                    .fixedSize()
            }
            .padding(.vertical, 6)
            .overlay(alignment: .bottom) { Rule() }
        case let .copying(_, message):
            HStack(spacing: 10) {
                StatusMark(kind: .working, size: 14)
                Text(message)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.vertical, 10)
            .frame(minHeight: 44)
            .overlay(alignment: .bottom) { Rule() }
            .accessibilityElement(children: .combine)
        case let .olderMac(_, message):
            if let onOpen {
                Button(action: onOpen) {
                    bannerText(message)
                        .padding(.vertical, 6)
                }
                .buttonStyle(.row)
                .overlay(alignment: .bottom) { Rule() }
            } else {
                bannerText(message)
                    .padding(.vertical, 6)
                    .overlay(alignment: .bottom) { Rule() }
            }
        case let .failed(_, message, buttonTitle):
            VStack(alignment: .leading, spacing: 8) {
                NoticeLine(text: message, isProblem: true, onClose: onDismissError)
                Button(buttonTitle, action: onCopy)
                    .buttonStyle(.pill(.outlined, height: 44, fillsWidth: false))
                    .fixedSize()
            }
            .padding(.vertical, 6)
            .overlay(alignment: .bottom) { Rule() }
        }
    }

    private func bannerText(_ message: String) -> some View {
        Text(message)
            .type(.small)
            .foregroundStyle(HG.muted)
            .multilineTextAlignment(.leading)
            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
    }
}

// MARK: - Standalone conversations entry

/// Holds the standalone conversation list and active conversation under `Route.phoneLocal`.
struct PhoneLocalScreen: View {
    @EnvironmentObject private var appState: AppState
    @Environment(\.scenePhase) private var scenePhase

    @State private var selection: ChatSelection?

    private struct ChatSelection: Equatable {
        let viewID: UUID
        var sessionID: String?
    }

    var body: some View {
        Group {
            if let selection {
                PhoneLocalChatScreen(
                    initialSessionID: selection.sessionID,
                    onCreated: { id in self.selection?.sessionID = id },
                    onBack: { self.selection = nil }
                )
                // Keep a stable view identity when a draft saves its first message so generation is not cancelled.
                .id(selection.viewID)
            } else {
                PhoneLocalListScreen(
                    onStart: { selection = ChatSelection(viewID: UUID(), sessionID: nil) },
                    onOpen: { id in selection = ChatSelection(viewID: UUID(), sessionID: id) }
                )
            }
        }
        .task { await appState.loadPhoneLocalIfNeeded() }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                Task { await appState.reloadPhoneLocal() }
            }
        }
    }
}

// MARK: - Conversation list

private struct PhoneLocalListScreen: View {
    let onStart: () -> Void
    let onOpen: (String) -> Void

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @State private var toDelete: PhoneLocalSession?

    private var viewState: PhoneLocalViewState { appState.phoneLocalViewState }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.PhoneLocal.screenTitle) {
                Button(PhoneLocalExtraCopy.addresses) { navigator.open(.phoneEndpoints) }
                    .buttonStyle(.quiet(HG.muted, .label, alignment: .trailing))
            }
            if viewState.copyBanner != .hidden {
                PhoneLocalCopyBanner(
                    banner: viewState.copyBanner,
                    onCopy: { Task { await appState.copyPhoneLocalToMac() } },
                    onDismissError: { appState.dismissPhoneLocalCopyError() }
                )
                .padding(.horizontal, Space.side)
                .frame(maxWidth: ScreenWidth.column)
            }
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    if let loadError = appState.phoneLocalLoadError {
                        ProblemText(loadError)
                            .padding(.bottom, 12)
                    }
                    if viewState.isEmpty {
                        emptyState
                    } else {
                        LazyVStack(spacing: 0) {
                            ForEach(Array(viewState.sessions.enumerated()), id: \.element.id) { index, session in
                                sessionRow(session, hasRule: index > 0)
                            }
                        }
                    }
                }
                .padding(.horizontal, Space.side)
                .padding(.top, 10)
            } bottom: {
                Button(PhoneLocalExtraCopy.start, action: onStart)
                    .buttonStyle(.pill())
            }
        }
        .screen()
        .sheet(item: $toDelete) { session in
            SureLocal(Sure(title: PhoneLocalExtraCopy.deleteConversationTitle, action: PhoneLocalExtraCopy.delete,
                           facts: [session.title, session.remoteSessionID != nil
                    ? PhoneLocalExtraCopy.deleteConversationSyncedNote : PhoneLocalExtraCopy.deleteConversationLocalNote],
                           undo: Copy.Sure.undo, reversible: false, destructive: true)) {
                Task { _ = await appState.deletePhoneLocalSession(id: session.clientSessionID) }
            }
        }
    }

    private var emptyState: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(viewState.emptyMessage)
                .type(.headline)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
            NoteBox(text: appleOrEndpointNote)
            if !appState.phoneLocalAppleAvailability.isAvailable {
                Button(PhoneLocalExtraCopy.manageAddresses) { navigator.open(.phoneEndpoints) }
                    .buttonStyle(.quiet(HG.accentText, .small, alignment: .leading))
            }
        }
        .padding(.top, 8)
    }

    private var appleOrEndpointNote: String {
        if appState.phoneLocalAppleAvailability.isAvailable {
            return Copy.PhoneLocal.appleModelLimitNote
        }
        return appState.phoneLocalAppleAvailability.message ?? Copy.PhoneLocal.appleModelUnavailable
    }

    private func sessionRow(_ session: PhoneLocalSession, hasRule: Bool) -> some View {
        let model = modelShortName(for: session)
        let status = viewState.statusLabel(for: session)
        let title = session.title.trimmingCharacters(in: .whitespacesAndNewlines)
        return Button { onOpen(session.clientSessionID) } label: {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(title.isEmpty ? Copy.PhoneLocal.screenTitle : title)
                        .type(.rowStrong)
                        .foregroundStyle(HG.ink)
                        .lineLimit(1)
                        .truncationMode(.tail)
                    Text("\(model), \(status)")
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .lineLimit(1)
                        .truncationMode(.tail)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                Text(TimestampFormatter.short(session.updatedAt))
                    .type(.monoSmall)
                    .foregroundStyle(HG.dim)
                    .fixedSize()
            }
            .padding(.vertical, 10)
            .frame(minHeight: 58)
            .overlay(alignment: .top) { if hasRule { Rule() } }
        }
        .buttonStyle(.row)
        .contextMenu {
            Button(PhoneLocalExtraCopy.delete, role: .destructive) { toDelete = session }
        }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
    }

    private func modelShortName(for session: PhoneLocalSession) -> String {
        if PhoneLocalBackendID.isAppleFoundation(session.backendID) {
            return Copy.PhoneLocal.appleModelShortName
        }
        if let endpoint = appState.phoneLocalEndpoints.first(where: { $0.id == session.backendID }) {
            return endpoint.name
        }
        if let label = session.modelLabel?.trimmingCharacters(in: .whitespacesAndNewlines), !label.isEmpty {
            return label
        }
        return session.modelID
    }
}

// MARK: - Conversation view

private struct PhoneLocalChatScreen: View {
    let initialSessionID: String?
    let onCreated: (String) -> Void
    let onBack: () -> Void

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.bottomSpace) private var bottomSpace
    @Environment(\.dynamicTypeSize) private var typeSize

    @State private var sessionID: String?
    @State private var selectedBackendID = PhoneLocalBackendID.appleFoundation
    @State private var hasPickedInitialBackend = false
    @State private var draft = ""
    @State private var isGenerating = false
    @State private var errorMessage: String?
    @State private var showsBackendPicker = false
    @State private var opensEndpointsAfterPicker = false
    @State private var generationTask: Task<Void, Never>?
    @State private var keys = KeyWatch()
    @State private var voice = VoiceControlsModel()
    @FocusState private var isTyping: Bool

    private var viewState: PhoneLocalViewState { appState.phoneLocalViewState }

    private var session: PhoneLocalSession? {
        guard let sessionID else { return nil }
        return appState.phoneLocalSessions.first { $0.clientSessionID == sessionID }
    }

    private var effectiveBackendID: String {
        if let session {
            return session.backendID
        }
        return selectedBackendID
    }

    private var selectedChoice: PhoneLocalViewState.BackendChoice? {
        viewState.backendChoices.first { $0.id == effectiveBackendID }
    }

    private var isAppleSelected: Bool {
        PhoneLocalBackendID.isAppleFoundation(effectiveBackendID)
    }

    private var canCopyThisSession: Bool {
        guard let session else { return false }
        return session.isPendingCopy
            && viewState.isPaired
            && viewState.isConnectedToMac
            && !viewState.macImportUnsupported
    }

    private var canSendNow: Bool {
        viewState.canSend(
            draft: draft,
            selectedBackendID: effectiveBackendID,
            isGenerating: isGenerating
        ) && !voice.isBusy
    }

    private var dictationSource: DictationSource { .project(path: nil, workspaceName: nil) }

    private var lastAnswerID: PhoneLocalMessage.ID? {
        session?.messages.last { $0.role == .assistant }?.id
    }

    var body: some View {
        VStack(spacing: 0) {
            head
            inlineCopyStatus
            transcript
            composer
                .layoutPriority(1)
        }
        .screen()
        .accessibilityAction(.escape) { close() }
        .looksForKeys(in: draft, keys)
        .onAppear {
            if sessionID == nil {
                sessionID = initialSessionID
            }
            syncInitialBackend()
        }
        .onChange(of: appState.phoneLocalEndpoints) { _, _ in
            reconcileDraftBackend()
        }
        .onChange(of: appState.phoneLocalAppleAvailability) { _, _ in
            reconcileDraftBackend()
        }
        .onDisappear {
            cancelGeneration()
            voice.detach()
        }
        .onChange(of: showsBackendPicker) { _, shown in
            if shown { voice.cancelAll() }
        }
        .sheet(isPresented: $showsBackendPicker, onDismiss: {
            if opensEndpointsAfterPicker {
                opensEndpointsAfterPicker = false
                navigator.open(.phoneEndpoints)
            }
        }) {
            backendPickerSheet
        }
    }

    private var head: some View {
        let title = session.flatMap {
            let trimmed = $0.title.trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty ? nil : trimmed
        } ?? Copy.PhoneLocal.screenTitle
        let subtitle = backendSubtitle
        return VStack(spacing: 0) {
            HStack(alignment: .center, spacing: 8) {
                BackButton(action: close)
                VStack(alignment: .leading, spacing: 1) {
                    Text(title)
                        .type(.bar)
                        .foregroundStyle(HG.ink)
                        .lineLimit(1)
                        .truncationMode(.tail)
                        .accessibilityAddTraits(.isHeader)
                    Text(subtitle)
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .lineLimit(1)
                        .truncationMode(.tail)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                if canCopyThisSession {
                    Button(Copy.PhoneLocal.copyToMacButton) {
                        Task { await appState.copyPhoneLocalToMac() }
                    }
                    .buttonStyle(.quiet(HG.accentText, .label, alignment: .trailing))
                    .disabled(appState.phoneLocalIsCopying)
                    .fixedSize()
                }
            }
            .frame(minHeight: 44)
            .padding(.top, 3)
            .padding(.leading, 12)
            .padding(.trailing, Space.side)
            .frame(maxWidth: ScreenWidth.column)
            .frame(maxWidth: .infinity)
            Rule()
        }
    }

    private var backendSubtitle: String {
        if isAppleSelected {
            return Copy.PhoneLocal.appleModelShortName
        }
        if let choice = selectedChoice {
            if let host = choice.host, !host.isEmpty {
                return "\(choice.title), \(host)"
            }
            return choice.title
        }
        if let label = session?.modelLabel, !label.isEmpty {
            return label
        }
        return session?.modelID ?? Copy.PhoneLocal.screenTitle
    }

    @ViewBuilder
    private var inlineCopyStatus: some View {
        if let session, session.isPendingCopy, viewState.isPaired, viewState.isConnectedToMac {
            if appState.phoneLocalIsCopying {
                HStack(spacing: 10) {
                    StatusMark(kind: .working, size: 14)
                    Text(Copy.PhoneLocal.copying(viewState.pendingCopyCount))
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .padding(.vertical, 8)
                .overlay(alignment: .bottom) { Rule() }
                .padding(.horizontal, Space.side)
                .frame(maxWidth: ScreenWidth.column)
            } else if viewState.macImportUnsupported {
                Text(Copy.PhoneLocal.olderMacCopyError)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.vertical, 8)
                    .overlay(alignment: .bottom) { Rule() }
                    .padding(.horizontal, Space.side)
                    .frame(maxWidth: ScreenWidth.column)
            } else if let copyError = appState.phoneLocalLastCopyError, !copyError.isEmpty {
                NoticeLine(text: copyError, isProblem: true) {
                    appState.dismissPhoneLocalCopyError()
                }
                .padding(.vertical, 4)
                .overlay(alignment: .bottom) { Rule() }
                .padding(.horizontal, Space.side)
                .frame(maxWidth: ScreenWidth.column)
            }
        }
    }

    private var transcript: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 18) {
                    contextNotes
                    if let messages = session?.messages {
                        ForEach(messages) { message in
                            messageRow(message)
                                .id(message.clientMessageID)
                        }
                    }
                    if isGenerating {
                        HStack(spacing: 10) {
                            StatusMark(kind: .working, size: 14)
                            Text(PhoneLocalExtraCopy.thinking)
                                .type(.small)
                                .foregroundStyle(HG.muted)
                        }
                        .padding(.top, 4)
                        .id("generating")
                    }
                    if let errorMessage {
                        ProblemText(errorMessage)
                            .id("error")
                    }
                }
                .padding(.horizontal, Space.side)
                .padding(.vertical, 16)
                .frame(maxWidth: ScreenWidth.column, alignment: .leading)
                .frame(maxWidth: .infinity)
            }
            .scrollBounceBehavior(.basedOnSize)
            .scrollDismissesKeyboard(.interactively)
            .onChange(of: session?.messages.count ?? 0) { _, _ in
                if let lastID = session?.messages.last?.clientMessageID {
                    proxy.scrollTo(lastID, anchor: .bottom)
                }
            }
            .onChange(of: isGenerating) { _, active in
                if active {
                    proxy.scrollTo("generating", anchor: .bottom)
                }
            }
        }
    }

    @ViewBuilder
    private var contextNotes: some View {
        if isAppleSelected {
            NoteBox(text: Copy.PhoneLocal.appleModelLimitNote)
            if let unavailable = appState.phoneLocalAppleAvailability.message {
                VStack(alignment: .leading, spacing: 6) {
                    ProblemText(unavailable)
                    Button(PhoneLocalExtraCopy.addAddress) { navigator.open(.phoneEndpoints) }
                        .buttonStyle(.quiet(HG.accentText, .small, alignment: .leading))
                }
            }
        } else if let choice = selectedChoice {
            if session?.messages.isEmpty != false {
                NoteBox(text: Copy.PhoneLocal.keyedAddressFormNote)
            }
            if !choice.isAvailable, let unavailable = choice.unavailableMessage {
                VStack(alignment: .leading, spacing: 6) {
                    ProblemText(unavailable)
                    Button(PhoneLocalExtraCopy.manageAddresses) { navigator.open(.phoneEndpoints) }
                        .buttonStyle(.quiet(HG.accentText, .small, alignment: .leading))
                }
            }
        } else if session != nil {
            VStack(alignment: .leading, spacing: 6) {
                ProblemText(Copy.PhoneLocal.endpointUnavailable)
                Button(PhoneLocalExtraCopy.manageAddresses) { navigator.open(.phoneEndpoints) }
                    .buttonStyle(.quiet(HG.accentText, .small, alignment: .leading))
            }
        }

        if session?.deletedOnMac == true {
            Text(PhoneLocalExtraCopy.deletedOnMacNote)
                .type(.small)
                .foregroundStyle(HG.muted)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func messageRow(_ message: PhoneLocalMessage) -> some View {
        let sender = message.role == .user
            ? PhoneLocalExtraCopy.you
            : (isAppleSelected ? Copy.PhoneLocal.appleModelShortName : (selectedChoice?.title ?? session?.modelLabel ?? Copy.PhoneLocal.screenTitle))
        return VStack(alignment: .leading, spacing: 6) {
            Text(sender)
                .type(.label)
                .foregroundStyle(HG.muted)
            Text(verbatim: message.content)
                .type(.body)
                .foregroundStyle(HG.ink)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.vertical, message.role == .user ? 10 : 0)
                .padding(.horizontal, message.role == .user ? 14 : 0)
                .background {
                    if message.role == .user {
                        RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.raised)
                    }
                }
            if message.role == .assistant, message.id == lastAnswerID, let sessionID {
                ReadAloudControl(target: .answer(sessionID: sessionID)) { readAloud(message.content, sessionID) }
                    .disabled(voice.isBusy)
            }
        }
    }

    private var composer: some View {
        VStack(alignment: .leading, spacing: 8) {
            if keys.found != nil {
                VStack(alignment: .leading, spacing: 4) {
                    Text(PhoneLocalExtraCopy.keyInMessageWarning)
                        .type(.small)
                        .foregroundStyle(HG.bad)
                        .fixedSize(horizontal: false, vertical: true)
                    HStack(spacing: 16) {
                        Button(PhoneLocalExtraCopy.sendAnyway) {
                            keys.leave(draft)
                            if keys.found == nil { send() }
                        }
                        .buttonStyle(.quiet(HG.accentText, .small, alignment: .leading))
                        Button(PhoneLocalExtraCopy.dismiss) {
                            keys.leave(draft)
                        }
                        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                    }
                }
            }
            VoiceStatusStrip(voice: voice, draft: $draft, acceptsAudio: false, source: dictationSource, local: true)
            VStack(alignment: .leading, spacing: 8) {
                TextField(
                    "",
                    text: $draft,
                    prompt: Text(PhoneLocalExtraCopy.askPrompt).foregroundStyle(HG.dim),
                    axis: .vertical
                )
                .type(.body)
                .foregroundStyle(HG.ink)
                .tint(HG.accent)
                .lineLimit(1...(typeSize.isAccessibilitySize ? 3 : 6))
                .focused($isTyping)
                .textFieldStyle(.plain)
                .accessibilityLabel(PhoneLocalExtraCopy.messageLabel)

                HStack(spacing: 8) {
                    backendFooterControl
                        .frame(maxWidth: .infinity, alignment: .leading)
                    VoiceMicControls(voice: voice, draft: $draft, acceptsAudio: false, source: dictationSource)
                    if isGenerating {
                        Button(PhoneLocalExtraCopy.stop) { cancelGeneration() }
                            .buttonStyle(.pill(.outlined, height: 44, fillsWidth: false))
                            .fixedSize()
                    } else {
                        Button(PhoneLocalExtraCopy.send) { send() }
                            .buttonStyle(.pill(canSendNow ? .filled : .outlined, height: 44, fillsWidth: false))
                            .fixedSize()
                            .disabled(!canSendNow)
                    }
                }
            }
            .padding(.horizontal, 16)
            .padding(.top, 14)
            .padding(.bottom, 12)
            .background { RoundedRectangle(cornerRadius: 18).fill(HG.raised) }
        }
        .padding(.horizontal, Space.side)
        .padding(.top, 10)
        .padding(.bottom, max(bottomSpace, 10))
        .frame(maxWidth: ScreenWidth.column)
        .frame(maxWidth: .infinity)
        .overlay(alignment: .top) { Rule() }
        .background(HG.background)
    }

    @ViewBuilder
    private var backendFooterControl: some View {
        let label = isAppleSelected ? Copy.PhoneLocal.appleModelShortName : (selectedChoice?.title ?? backendSubtitle)
        if sessionID == nil {
            Button {
                isTyping = false
                showsBackendPicker = true
            } label: {
                HStack(spacing: 6) {
                    Text(label).lineLimit(1)
                    Chevron(direction: .down, width: 7, lineWidth: 1.5)
                }
            }
            .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
            .accessibilityLabel("\(PhoneLocalExtraCopy.chooseModel), \(label)")
        } else {
            Text(label)
                .type(.small)
                .foregroundStyle(HG.dim)
                .lineLimit(1)
                .truncationMode(.tail)
        }
    }

    private var backendPickerSheet: some View {
        BottomSheet(title: PhoneLocalExtraCopy.chooseModel) {
            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array(viewState.backendChoices.enumerated()), id: \.element.id) { index, choice in
                    let note = choice.isAvailable
                        ? (choice.subtitle ?? choice.limitNote)
                        : (choice.unavailableMessage ?? choice.subtitle)
                    ChoiceRow(
                        title: choice.title,
                        note: note,
                        isOn: choice.id == selectedBackendID,
                        trailing: choice.host,
                        isTrailingMono: true,
                        hasRule: index > 0
                    ) {
                        selectedBackendID = choice.id
                        showsBackendPicker = false
                    }
                }
            }
            .padding(.top, 14)

            Button {
                opensEndpointsAfterPicker = true
                showsBackendPicker = false
            } label: {
                LinkRowLabel(title: PhoneLocalExtraCopy.manageAddresses)
            }
            .buttonStyle(.row)
            .padding(.top, 8)
        }
    }

    // MARK: - Actions

    private func syncInitialBackend() {
        guard sessionID == nil, !hasPickedInitialBackend else { return }
        hasPickedInitialBackend = true
        selectedBackendID = PhoneLocalCopyCoordinator.defaultBackendID(
            appleAvailability: appState.phoneLocalAppleAvailability,
            endpoints: appState.phoneLocalEndpoints,
            keyPresence: appState.phoneLocalKeyPresence
        )
    }

    private func reconcileDraftBackend() {
        guard sessionID == nil else { return }
        if !viewState.backendChoices.contains(where: { $0.id == selectedBackendID }) {
            selectedBackendID = PhoneLocalCopyCoordinator.defaultBackendID(
                appleAvailability: appState.phoneLocalAppleAvailability,
                endpoints: appState.phoneLocalEndpoints,
                keyPresence: appState.phoneLocalKeyPresence
            )
        }
    }

    private func readAloud(_ text: String, _ sessionID: String) {
        let playback = SpeechPlayback.shared
        if !playback.toggleAnswer(text, sessionID: sessionID), let error = playback.error {
            errorMessage = error.message
        }
    }

    private func close() {
        voice.cancelAll()
        SpeechPlayback.shared.stop()
        cancelGeneration()
        onBack()
    }

    private func cancelGeneration() {
        generationTask?.cancel()
        generationTask = nil
        isGenerating = false
    }

    private func send() {
        let trimmed = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, canSendNow else { return }
        guard keys.maySend(trimmed) else { return }

        let backendID = effectiveBackendID
        let endpoint = appState.phoneLocalEndpoints.first { $0.id == backendID }
        let modelID = isAppleSelected ? PhoneLocalBackendID.appleFoundation : (endpoint?.modelID ?? session?.modelID ?? "")
        let modelLabel = isAppleSelected ? Copy.PhoneLocal.appleModelName : (endpoint?.modelLabel ?? session?.modelLabel ?? modelID)

        if !isAppleSelected && endpoint == nil {
            errorMessage = Copy.PhoneLocal.endpointUnavailable
            return
        }

        draft = ""
        errorMessage = nil
        isTyping = false
        isGenerating = true

        let existingID = sessionID
        let useAppleModel = isAppleSelected
        let store = appState.phoneLocalStore
        let keyStore = appState.phoneEndpointKeychain

        generationTask = Task {
            let activeID: String
            let shouldSuggestTitle: Bool
            do {
                if let existingID {
                    activeID = existingID
                    shouldSuggestTitle = false
                } else {
                    let initialTitle = PhoneLocalSession.fallbackTitle(from: trimmed)
                    let created = try await store.createSession(
                        title: initialTitle,
                        backendID: backendID,
                        modelID: modelID,
                        modelLabel: modelLabel
                    )
                    activeID = created.clientSessionID
                    shouldSuggestTitle = true
                    sessionID = activeID
                    onCreated(activeID)
                }

                let updated = try await store.appendMessage(
                    sessionID: activeID,
                    role: .user,
                    content: trimmed
                )
                await appState.reloadPhoneLocal()

                let replyText: String
                if useAppleModel {
                    let runner = AppleModelRunner()
                    replyText = try await runner.respond(to: updated.messages, systemPrompt: nil)
                    if shouldSuggestTitle, !Task.isCancelled {
                        if let suggested = try? await runner.suggestTitle(for: trimmed), !suggested.isEmpty {
                            _ = try? await store.updateTitle(sessionID: activeID, title: suggested)
                        }
                    }
                } else if let endpoint {
                    let client = PhoneEndpointClient(keyStore: keyStore)
                    replyText = try await client.send(
                        endpoint: endpoint,
                        messages: updated.messages,
                        systemPrompt: nil
                    )
                } else {
                    throw PhoneEndpointError.invalidURL
                }

                guard !Task.isCancelled else { return }
                _ = try await store.appendMessage(
                    sessionID: activeID,
                    role: .assistant,
                    content: replyText
                )
                await appState.reloadPhoneLocal()
            } catch is CancellationError {
                await appState.reloadPhoneLocal()
            } catch {
                if !Task.isCancelled && !error.isCancellation {
                    errorMessage = error.localizedDescription
                }
                await appState.reloadPhoneLocal()
            }
            if !Task.isCancelled {
                isGenerating = false
                generationTask = nil
            }
        }
    }
}

// MARK: - Keyed addresses and local settings

/// Manages standalone HTTPS endpoints (Keychain `ThisDeviceOnly`), auto-copy, and daily usage.
struct PhoneEndpointsScreen: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase

    @State private var editorTarget: EditorTarget?
    @State private var endpointToDelete: PhoneLocalEndpoint?
    @State private var problem: String?

    private struct EditorTarget: Identifiable {
        let id = UUID()
        let endpoint: PhoneLocalEndpoint?
        let hasSavedKey: Bool
    }

    private var viewState: PhoneLocalViewState { appState.phoneLocalViewState }

    private var autoCopyBinding: Binding<Bool> {
        Binding(
            get: { appState.phoneLocalAutoCopy },
            set: { next in
                Task {
                    problem = await appState.setPhoneLocalAutoCopy(next)
                }
            }
        )
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.PhoneLocal.screenTitle)
            if viewState.copyBanner != .hidden {
                PhoneLocalCopyBanner(
                    banner: viewState.copyBanner,
                    onCopy: { Task { await appState.copyPhoneLocalToMac() } },
                    onOpen: { navigator.open(.phoneLocal) },
                    onDismissError: { appState.dismissPhoneLocalCopyError() }
                )
                .padding(.horizontal, Space.side)
                .frame(maxWidth: ScreenWidth.column)
            }
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    if let problem {
                        NoticeLine(text: problem, isProblem: true) { self.problem = nil }
                            .padding(.bottom, 10)
                    }
                    if let loadError = appState.phoneLocalLoadError {
                        ProblemText(loadError)
                            .padding(.bottom, 10)
                    }

                    Button {
                        if navigator.path.contains(.phoneLocal) {
                            navigator.back(to: { $0 == .phoneLocal })
                        } else {
                            navigator.open(.phoneLocal)
                        }
                    } label: {
                        LinkRowLabel(
                            title: Copy.PhoneLocal.entry,
                            note: viewState.dailyUsageLabel,
                            hasRule: false
                        )
                    }
                    .buttonStyle(.row)

                    SectionLabel(PhoneLocalExtraCopy.copySection)
                        .padding(.top, 20)
                        .padding(.bottom, 4)
                    Toggle(isOn: autoCopyBinding) {
                        RowText(
                            title: Copy.PhoneLocal.autoCopySwitch,
                            note: PhoneLocalExtraCopy.pendingCopyNote(
                                count: viewState.pendingCopyCount,
                                unsupported: viewState.macImportUnsupported
                            )
                        )
                    }
                    .toggleStyle(SwitchStyle())
                    .padding(.vertical, 8)
                    .overlay(alignment: .top) { Rule() }

                    SectionLabel(PhoneLocalExtraCopy.appleSection)
                        .padding(.top, 20)
                        .padding(.bottom, 4)
                    RowText(
                        title: Copy.PhoneLocal.appleModelName,
                        note: appState.phoneLocalAppleAvailability.isAvailable
                            ? Copy.PhoneLocal.appleModelLimitNote
                            : (appState.phoneLocalAppleAvailability.message ?? Copy.PhoneLocal.appleModelUnavailable)
                    )
                    .padding(.vertical, 10)
                    .overlay(alignment: .top) { Rule() }

                    SectionLabel(PhoneLocalExtraCopy.addressesSection)
                        .padding(.top, 20)
                        .padding(.bottom, 6)
                    Text(Copy.PhoneLocal.keyedAddressFormNote)
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.bottom, 10)

                    if appState.phoneLocalEndpoints.isEmpty {
                        Text(PhoneLocalExtraCopy.noAddressesYet)
                            .type(.small)
                            .foregroundStyle(HG.dim)
                            .padding(.vertical, 10)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .overlay(alignment: .top) { Rule() }
                    } else {
                        ForEach(appState.phoneLocalEndpoints) { endpoint in
                            endpointRow(endpoint)
                        }
                    }
                }
                .padding(.horizontal, Space.side)
                .padding(.top, 8)
            } bottom: {
                Button(PhoneLocalExtraCopy.addAddress) {
                    editorTarget = EditorTarget(endpoint: nil, hasSavedKey: false)
                }
                .buttonStyle(.pill())
            }
        }
        .screen()
        .task { await appState.loadPhoneLocalIfNeeded() }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                Task { await appState.reloadPhoneLocal() }
            }
        }
        .sheet(item: $editorTarget) { target in
            PhoneEndpointEditorSheet(
                initialEndpoint: target.endpoint,
                hasSavedKey: target.hasSavedKey
            )
            .environmentObject(appState)
        }
        .sheet(item: $endpointToDelete) { endpoint in
            SureLocal(Sure(title: PhoneLocalExtraCopy.deleteAddressTitle, action: PhoneLocalExtraCopy.delete,
                           facts: [endpoint.name, PhoneLocalExtraCopy.deleteAddressNote],
                           undo: Copy.Sure.undo, reversible: false, destructive: true)) {
                Task { problem = await appState.deletePhoneLocalEndpoint(id: endpoint.id) }
            }
        }
    }

    private func endpointRow(_ endpoint: PhoneLocalEndpoint) -> some View {
        let hasKey = appState.phoneLocalKeyPresence[endpoint.id] == true
        let note = PhoneLocalExtraCopy.endpointRowNote(
            protocolName: endpoint.endpointProtocol.displayName,
            host: endpoint.host,
            modelID: endpoint.modelID
        )
        return Button {
            editorTarget = EditorTarget(endpoint: endpoint, hasSavedKey: hasKey)
        } label: {
            HStack(spacing: 12) {
                RowText(title: endpoint.name, note: note)
                Text(hasKey ? Copy.PhoneLocal.keySaved : Copy.PhoneLocal.keyMissing)
                    .type(.label)
                    .foregroundStyle(hasKey ? HG.muted : HG.bad)
                    .fixedSize()
            }
            .padding(.vertical, 10)
            .frame(minHeight: 62)
            .overlay(alignment: .top) { Rule() }
        }
        .buttonStyle(.row)
        .contextMenu {
            Button(PhoneLocalExtraCopy.delete, role: .destructive) { endpointToDelete = endpoint }
        }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
    }
}

// MARK: - Keyed address form sheet

private struct PhoneEndpointEditorSheet: View {
    let initialEndpoint: PhoneLocalEndpoint?
    let hasSavedKey: Bool

    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss

    @State private var draft: PhoneEndpointDraft
    @State private var savedKeyPresent: Bool
    @State private var isSaving = false
    @State private var problem: String?
    @State private var confirmsDelete = false
    @State private var confirmsKeyRemoval = false
    @FocusState private var focus: Field?

    private enum Field { case name, url, model, key }

    init(initialEndpoint: PhoneLocalEndpoint?, hasSavedKey: Bool) {
        self.initialEndpoint = initialEndpoint
        self.hasSavedKey = hasSavedKey
        let initial = initialEndpoint.map {
            PhoneEndpointDraft(endpoint: $0, hasExistingKey: hasSavedKey)
        } ?? PhoneEndpointDraft()
        _draft = State(initialValue: initial)
        _savedKeyPresent = State(initialValue: hasSavedKey)
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                Button(PhoneLocalExtraCopy.cancel) { dismiss() }
                    .buttonStyle(.quiet(HG.muted, .body, alignment: .leading))
                Text(initialEndpoint == nil ? PhoneLocalExtraCopy.addAddress : PhoneLocalExtraCopy.editAddress)
                    .type(.bar)
                    .foregroundStyle(HG.ink)
                    .accessibilityAddTraits(.isHeader)
                Spacer(minLength: 8)
            }
            .frame(minHeight: 44)
            .padding(.top, 8)
            .padding(.horizontal, Space.side)

            ScreenPage {
                VStack(alignment: .leading, spacing: 18) {
                    Text(Copy.PhoneLocal.keyedAddressFormNote)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)

                    textField(
                        PhoneLocalExtraCopy.nameLabel,
                        text: $draft.name,
                        placeholder: PhoneLocalExtraCopy.namePlaceholder,
                        field: .name,
                        isMono: false,
                        isURL: false
                    )

                    VStack(alignment: .leading, spacing: 8) {
                        Text(PhoneLocalExtraCopy.formatLabel)
                            .type(.small)
                            .foregroundStyle(HG.ink)
                        SegmentRow(
                            label: PhoneLocalExtraCopy.formatLabel,
                            options: [AgentInfo.EndpointProtocol.openai, .anthropic],
                            selection: $draft.endpointProtocol
                        ) { $0.displayName }
                    }

                    textField(
                        PhoneLocalExtraCopy.urlLabel,
                        text: $draft.baseURL,
                        placeholder: PhoneLocalExtraCopy.urlPlaceholder,
                        field: .url,
                        isMono: true,
                        isURL: true
                    )

                    textField(
                        PhoneLocalExtraCopy.modelLabel,
                        text: $draft.modelID,
                        placeholder: PhoneLocalExtraCopy.modelPlaceholder,
                        field: .model,
                        isMono: true,
                        isURL: false
                    )

                    VStack(alignment: .leading, spacing: 8) {
                        Text(PhoneLocalExtraCopy.keyLabel)
                            .type(.small)
                            .foregroundStyle(HG.ink)
                        SecureField(
                            "",
                            text: $draft.apiKey,
                            prompt: Text(
                                savedKeyPresent
                                    ? PhoneLocalExtraCopy.keyKeepPlaceholder
                                    : PhoneLocalExtraCopy.keyNewPlaceholder
                            ).foregroundStyle(HG.dim)
                        )
                        .type(.mono)
                        .foregroundStyle(HG.ink)
                        .textFieldStyle(.plain)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .focused($focus, equals: .key)
                        .padding(.horizontal, 14)
                        .frame(minHeight: 48)
                        .overlay {
                            RoundedRectangle(cornerRadius: 12)
                                .strokeBorder(focus == .key ? HG.accent : HG.dim, lineWidth: 1)
                        }
                        .accessibilityLabel(PhoneLocalExtraCopy.keyLabel)

                        if initialEndpoint != nil && savedKeyPresent {
                            Button(PhoneLocalExtraCopy.removeSavedKey) {
                                confirmsKeyRemoval = true
                            }
                            .buttonStyle(.quiet(HG.bad, .small, alignment: .leading))
                            .disabled(isSaving)
                        }
                    }

                    if initialEndpoint != nil {
                        Button(PhoneLocalExtraCopy.delete) {
                            confirmsDelete = true
                        }
                        .buttonStyle(.quiet(HG.bad, .small, alignment: .leading))
                        .disabled(isSaving)
                        .padding(.top, 6)
                    }
                }
                .padding(.horizontal, Space.side)
                .padding(.top, 10)
            } bottom: {
                VStack(spacing: 12) {
                    if let problem {
                        ProblemText(problem)
                    }
                    Button(isSaving ? PhoneLocalExtraCopy.saving : PhoneLocalExtraCopy.save) {
                        save()
                    }
                    .buttonStyle(.pill())
                    .disabled(isSaving)
                }
            }
        }
        .background(HG.background.ignoresSafeArea())
        .preferredColorScheme(.dark)
        .sheet(isPresented: $confirmsKeyRemoval) {
            let action = PhoneLocalExtraCopy.removeSavedKey
            SureLocal(Sure(title: Copy.Sure.question(action), action: action,
                           facts: [initialEndpoint?.name].compactMap { $0 },
                           undo: Copy.Sure.undo, reversible: false, destructive: true)) {
                Task { await removeKey() }
            }
        }
        .sheet(isPresented: $confirmsDelete) {
            SureLocal(Sure(title: PhoneLocalExtraCopy.deleteAddressTitle, action: PhoneLocalExtraCopy.delete,
                           facts: [initialEndpoint?.name, PhoneLocalExtraCopy.deleteAddressNote].compactMap { $0 },
                           undo: Copy.Sure.undo, reversible: false, destructive: true)) {
                guard let id = initialEndpoint?.id else { return }
                Task {
                    isSaving = true
                    let error = await appState.deletePhoneLocalEndpoint(id: id)
                    isSaving = false
                    if let error {
                        problem = error
                    } else {
                        dismiss()
                    }
                }
            }
        }
    }

    private func textField(
        _ label: String,
        text: Binding<String>,
        placeholder: String,
        field: Field,
        isMono: Bool,
        isURL: Bool
    ) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(label)
                .type(.small)
                .foregroundStyle(HG.ink)
                .accessibilityHidden(true)
            TextField("", text: text, prompt: Text(placeholder).foregroundStyle(HG.dim))
                .type(isMono ? .mono : .body)
                .foregroundStyle(HG.ink)
                .textFieldStyle(.plain)
                .keyboardType(isURL ? .URL : .default)
                .textInputAutocapitalization(isMono || isURL ? .never : .sentences)
                .autocorrectionDisabled(isMono || isURL)
                .focused($focus, equals: field)
                .padding(.horizontal, 14)
                .frame(minHeight: 48)
                .overlay {
                    RoundedRectangle(cornerRadius: 12)
                        .strokeBorder(focus == field ? HG.accent : HG.dim, lineWidth: 1)
                }
                .contentShape(Rectangle())
                .onTapGesture { focus = field }
                .accessibilityLabel(label)
        }
    }

    private func removeKey() async {
        guard let id = initialEndpoint?.id else { return }
        isSaving = true
        let error = await appState.removePhoneLocalEndpointKey(id: id)
        isSaving = false
        if let error {
            problem = error
        } else {
            savedKeyPresent = false
            draft.hasExistingKey = false
        }
    }

    private func save() {
        focus = nil
        problem = nil
        draft.hasExistingKey = savedKeyPresent
        switch draft.validate() {
        case let .failure(validationError):
            problem = validationError.errorDescription
        case let .success(validated):
            isSaving = true
            Task {
                let error = await appState.savePhoneLocalEndpoint(
                    validated.endpoint,
                    isNew: initialEndpoint == nil,
                    newKey: validated.newKey
                )
                isSaving = false
                if let error {
                    problem = error
                } else {
                    dismiss()
                }
            }
        }
    }
}
