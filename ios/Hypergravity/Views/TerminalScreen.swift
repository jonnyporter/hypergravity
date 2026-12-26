import Combine
import SwiftUI
import UIKit

/// Full-screen terminal for one session on the iPhone, backed by `TerminalEmulatorView`
/// (`PlainTerminalView` stand-in until `SwiftTerm` is installed) and `TerminalKeyBar`.
struct TerminalScreen: View {
    @ObservedObject var chat: ChatModel
    var initialTabID: String?

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.dynamicTypeSize) private var typeSize

    @State private var screen = TerminalScreenState()
    @State private var buffer = TerminalOutputBuffer()
    @State private var keyBarModel = TerminalKeyBarModel()
    @State private var showAllHistory = false
    @State private var pendingCloseTab: TerminalTab?
    @State private var focusTrigger = 0
    @State private var isKeyboardVisible = false
    @State private var latestGrid = TerminalGridSize(cols: TerminalGrid.defaultCols, rows: TerminalGrid.defaultRows)
    @State private var activeSocket: TerminalSocket?
    @State private var connectedSocketTabID: String?
    @State private var socketTask: Task<Void, Never>?
    @State private var logTask: Task<Void, Never>?
    @State private var actionGeneration: UInt64 = 0
    @State private var didApplyInitialTab = false
    @State private var offlineIssue: ConnectionIssue?

    private var selectedTab: TerminalTab? { screen.selectedTab }
    private var currentOutput: Data { selectedTab.map { buffer.data(for: $0.id) } ?? Data() }

    var body: some View {
        VStack(spacing: 0) {
            header
            Rule()
            content
        }
        .screen()
        .task(id: "\(appState.pairingGeneration)-\(appState.networkGeneration)") {
            await loadTerminals()
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                Task { await loadTerminals() }
            }
        }
        .onChange(of: appState.pairingGeneration) { _, _ in
            tearDown()
            buffer.clear()
            screen = TerminalScreenState()
            closeScreen()
        }
        .onChange(of: screen.isDisconnected) { _, isDisconnected in
            if isDisconnected { pendingCloseTab = nil }
        }
        .onChange(of: screen.tabs.tabs) { _, _ in
            if let pending = pendingCloseTab, !screen.needsCloseConfirmation(tabID: pending.id) {
                pendingCloseTab = nil
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillShowNotification)) { _ in
            isKeyboardVisible = true
        }
        .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillHideNotification)) { _ in
            isKeyboardVisible = false
        }
        .onDisappear {
            // Leaving the screen keeps the PTY and its saved log alive on the Mac.
            tearDown()
        }
        .confirmationDialog(
            Copy.Terminal.endShellAsk,
            isPresented: Binding(
                get: { pendingCloseTab != nil },
                set: { if !$0 { pendingCloseTab = nil } }
            ),
            titleVisibility: .visible,
            presenting: pendingCloseTab
        ) { tab in
            Button(Copy.Terminal.endShell, role: .destructive) {
                pendingCloseTab = nil
                guard screen.needsCloseConfirmation(tabID: tab.id) else { return }
                Task { await closeTab(id: tab.id) }
            }
            Button(Copy.Files.cancel, role: .cancel) {
                pendingCloseTab = nil
            }
        }
    }

    // MARK: - Header

    @ViewBuilder
    private var header: some View {
        let content = Group {
            if typeSize.isAccessibilitySize {
                ScrollView(.horizontal) {
                    HStack(spacing: 8) {
                        BackButton { closeScreen() }
                        titleText
                        askButton
                        newTabButton
                        closeButton
                    }
                    .padding(.leading, 8)
                    .padding(.trailing, Space.side)
                }
                .scrollIndicators(.hidden)
            } else {
                HStack(spacing: 4) {
                    BackButton { closeScreen() }
                    titleText
                        .frame(maxWidth: .infinity, alignment: .leading)
                    askButton
                    newTabButton
                    closeButton
                }
                .padding(.leading, 8)
                .padding(.trailing, Space.side)
            }
        }
        content
            .frame(minHeight: 48)
            .padding(.top, 2)
    }

    private var titleText: some View {
        Text(chat.session.title)
            .type(.bar)
            .foregroundStyle(HG.ink)
            .lineLimit(1)
            .truncationMode(.tail)
            .accessibilityAddTraits(.isHeader)
    }

    private var askButton: some View {
        Button {
            Task { await askAboutThis() }
        } label: {
            Text(screen.isPreparingExcerpt ? Copy.Terminal.preparingExcerpt : Copy.Terminal.askShort)
                .type(.label)
                .foregroundStyle(screen.canAskAbout ? HG.muted : HG.dim)
                .padding(.horizontal, 6)
                .frame(minWidth: 44, minHeight: 44)
                .contentShape(Rectangle())
        }
        .buttonStyle(.row)
        .disabled(!screen.canAskAbout)
        .fixedSize()
        .accessibilityLabel(screen.isPreparingExcerpt ? Copy.Terminal.preparingExcerpt : Copy.Terminal.askAbout)
    }

    private var newTabButton: some View {
        Button {
            Task { await createNewTab() }
        } label: {
            TerminalPlusMark()
                .frame(width: 44, height: 44)
                .contentShape(Rectangle())
        }
        .buttonStyle(.row)
        .foregroundStyle(screen.canCreateTab ? HG.muted : HG.dim)
        .disabled(!screen.canCreateTab)
        .accessibilityLabel(Copy.Terminal.newTab)
    }

    private var closeButton: some View {
        Button {
            closeScreen()
        } label: {
            TerminalCrossMark(size: 11)
                .frame(width: 44, height: 44)
                .contentShape(Rectangle())
        }
        .buttonStyle(.row)
        .foregroundStyle(HG.muted)
        .accessibilityLabel(Copy.Terminal.close)
    }

    // MARK: - Body states

    @ViewBuilder
    private var content: some View {
        switch screen.phase {
        case .unsupported:
            messageState(text: Copy.Terminal.updateMac)
        case let .phoneNotAllowed(reason):
            messageState(text: reason)
        case .offlineUncached:
            if let issue = offlineIssue ?? appState.connectionIssue {
                OutOfReach(issue: issue)
                    .environmentObject(appState)
                    .environmentObject(navigator)
            } else {
                messageState(text: Copy.Terminal.disconnected)
            }
        case .loading:
            loadingState(Copy.Terminal.connecting)
        case .empty:
            emptyState
        case .ready:
            readyState
        }
    }

    private func messageState(text: String) -> some View {
        ScreenPage {
            VStack(spacing: 12) {
                Text(text)
                    .type(.body)
                    .foregroundStyle(HG.muted)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(.horizontal, Space.side)
            .padding(.top, 48)
        } bottom: {
            Button(Copy.Terminal.close) { closeScreen() }
                .buttonStyle(.pill(.outlined))
        }
    }

    private func loadingState(_ text: String) -> some View {
        HStack(spacing: 10) {
            OrbitRing(size: 16, dotSize: 5)
            Text(text)
                .type(Sized.row)
                .foregroundStyle(HG.muted)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .accessibilityElement(children: .combine)
    }

    private var emptyState: some View {
        VStack(spacing: 16) {
            if let problem = screen.problem, !problem.isEmpty {
                WorkProblem(text: problem)
                    .padding(.horizontal, Space.side)
            }
            Text(Copy.Terminal.empty)
                .type(.body)
                .foregroundStyle(HG.muted)
                .multilineTextAlignment(.center)
            Button(screen.isCreatingTab ? Copy.Terminal.opening : Copy.Terminal.newTab) {
                Task { await createNewTab() }
            }
            .mainButton(isFilled: false)
            .disabled(!screen.canCreateTab)
        }
        .padding(.horizontal, Space.side)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var readyState: some View {
        VStack(spacing: 0) {
            tabBar
            Rule()
            statusBanners
            canvas
            if screen.showsKeyBar {
                TerminalKeyBar(
                    model: $keyBarModel,
                    isInputEnabled: screen.isInputEnabled
                ) { action in
                    handleKeyBarAction(action)
                }
            }
        }
    }

    // MARK: - Tabs and banners

    private var tabBar: some View {
        let visible = screen.tabs.visibleTabs(showAllHistory: showAllHistory)
        let hiddenCount = screen.tabs.hiddenHistoryCount(showAllHistory: showAllHistory)
        let canCollapse = showAllHistory && screen.tabs.tabs.count > TerminalTabs.foldThreshold

        return ScrollView(.horizontal) {
            LazyHStack(spacing: 6) {
                ForEach(visible) { tab in
                    tabChip(tab)
                }
                if hiddenCount > 0 {
                    Button(Copy.List.all(screen.tabs.tabs.count)) {
                        showAllHistory = true
                    }
                    .plainButton(HG.dim)
                    .fixedSize()
                } else if canCollapse {
                    Button(Copy.List.fewer) {
                        showAllHistory = false
                    }
                    .plainButton(HG.dim)
                    .fixedSize()
                }
            }
            .padding(.horizontal, Space.side)
        }
        .scrollIndicators(.hidden)
        .frame(minHeight: 46)
    }

    private func tabChip(_ tab: TerminalTab) -> some View {
        let isSelected = tab.id == screen.tabs.selectedID
        let isClosing = screen.closingTabID == tab.id
        let position = screen.tabs.tabs.firstIndex(where: { $0.id == tab.id }).map { $0 + 1 }
        let label = tab.tabLabel(index: position)

        return HStack(spacing: 2) {
            Button {
                selectTab(id: tab.id)
            } label: {
                Text(verbatim: label)
                    .type(Sized.mono)
                    .lineLimit(1)
                    .foregroundStyle(isSelected ? HG.ink : HG.muted)
                    .padding(.leading, 8)
                    .padding(.trailing, 2)
                    .frame(minHeight: 44)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.row)
            .accessibilityAddTraits(isSelected ? .isSelected : [])
            .accessibilityHint(tab.cwd.isEmpty ? "" : PathWords.short(tab.cwd))

            Button {
                if screen.needsCloseConfirmation(tabID: tab.id) {
                    pendingCloseTab = tab
                } else {
                    Task { await closeTab(id: tab.id) }
                }
            } label: {
                TerminalCrossMark(size: 8)
                    .frame(width: 36, height: 44)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.row)
            .foregroundStyle(HG.dim)
            .disabled(isClosing || screen.isDisconnected)
            .accessibilityLabel(isClosing ? Copy.Terminal.closing : Copy.Terminal.closeTab)
            .accessibilityValue(label)
        }
        .background {
            if isSelected {
                RoundedRectangle(cornerRadius: 6).fill(HG.accentSoft)
            }
        }
    }

    @ViewBuilder
    private var statusBanners: some View {
        if let message = screen.disconnectedBannerMessage {
            bannerRow {
                Text(verbatim: message)
                    .type(Sized.note)
                    .foregroundStyle(HG.bad)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                Button(Copy.Files.tryAgain) {
                    Task { await loadTerminals() }
                }
                .plainButton(HG.accentText)
                .fixedSize()
            }
        }
        if screen.showsProblemBanner, let problem = screen.problem {
            bannerRow {
                WorkProblem(text: problem)
                Button {
                    screen.problem = nil
                } label: {
                    TerminalCrossMark(size: 8)
                        .frame(width: 44, height: 44)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.row)
                .foregroundStyle(HG.dim)
                .accessibilityLabel(Copy.Changes.dismiss)
            }
        }
        if screen.showsEndedBanner {
            bannerRow {
                let startButton = Button(Copy.Terminal.startShell) {
                    Task { await createNewTab() }
                }
                .plainButton(HG.accentText, isStrong: true)
                .disabled(!screen.canCreateTab)
                .fixedSize()

                if typeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 0) {
                        Text(Copy.Terminal.previousOutput)
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                        startButton
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                } else {
                    Text(Copy.Terminal.previousOutput)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    startButton
                }
            }
        }
    }

    private func bannerRow<Content: View>(@ViewBuilder content: () -> Content) -> some View {
        HStack(alignment: .center, spacing: 12) {
            content()
        }
        .padding(.horizontal, Space.side)
        .padding(.vertical, 4)
        .overlay(alignment: .bottom) { Rule() }
    }

    @ViewBuilder
    private var canvas: some View {
        if screen.isCreatingTab, selectedTab == nil {
            loadingState(Copy.Terminal.opening)
        } else if screen.isLoadingSavedLog, currentOutput.isEmpty {
            loadingState(Copy.Terminal.loadingSaved)
        } else if let tab = selectedTab {
            TerminalEmulatorView(
                output: currentOutput,
                sessionKey: tab.id,
                isEditable: screen.isInputEnabled,
                accessibilityLabel: tab.displayTitle(),
                focusTrigger: focusTrigger,
                onInput: { handleInput($0) },
                onResize: { handleResize(cols: $0, rows: $1) },
                onSelectionChange: { screen.selection = $0 }
            )
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    // MARK: - Actions

    private func closeScreen() {
        navigator.closeTerminal()
        dismiss()
    }

    private func tearDown() {
        actionGeneration &+= 1
        disconnectSocket()
        logTask?.cancel()
        logTask = nil
    }

    private func disconnectSocket() {
        socketTask?.cancel()
        socketTask = nil
        let existing = activeSocket
        activeSocket = nil
        connectedSocketTabID = nil
        if let existing {
            Task { await existing.disconnect() }
        }
    }

    private func loadTerminals() async {
        let expectedGeneration = appState.pairingGeneration
        let client = chat.client
        actionGeneration &+= 1
        let token = actionGeneration
        do {
            let result = try await client.fetchTerminalList(sessionID: chat.session.id)
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  actionGeneration == token else { return }
            if !result.isSupported {
                disconnectSocket()
                buffer.clear()
                screen.applyUnsupported()
                appState.setTerminalSupport(.unsupported)
                return
            }
            offlineIssue = nil
            appState.setTerminalSupport(.supported)
            let preferred = didApplyInitialTab ? screen.tabs.selectedID : (initialTabID ?? screen.tabs.selectedID)
            didApplyInitialTab = true
            screen.applyList(result.terminals, preferredTabID: preferred)
            let validIDs = Set(result.terminals.map(\.id))
            for id in Array(buffer.byTabID.keys) where !validIDs.contains(id) {
                buffer.remove(id: id)
            }
            syncConnectionForSelectedTab()
        } catch {
            guard !Task.isCancelled,
                  !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  actionGeneration == token else { return }
            let support = TerminalRouteSupport.classify(error)
            switch support {
            case .unsupported:
                disconnectSocket()
                buffer.clear()
                screen.applyUnsupported()
                appState.setTerminalSupport(.unsupported)
            case let .phoneNotAllowed(reason):
                disconnectSocket()
                buffer.clear()
                screen.applyPhoneNotAllowed(reason)
                appState.setTerminalSupport(.phoneNotAllowed(reason))
            case .unknown, .supported, .unavailable:
                disconnectSocket()
                offlineIssue = appState.connectionIssue(for: error)
                screen.applyDisconnected(message: appState.message(for: error))
            }
        }
    }

    private func selectTab(id: String) {
        guard id != screen.tabs.selectedID else { return }
        screen.tabs.select(id: id)
        screen.selection = nil
        screen.problem = nil
        keyBarModel.resetModifiers()
        syncConnectionForSelectedTab()
    }

    private func syncConnectionForSelectedTab() {
        logTask?.cancel()
        logTask = nil
        guard screen.phase == .ready, let tab = screen.selectedTab else {
            disconnectSocket()
            return
        }
        if tab.isLive {
            if screen.shouldKeepLiveConnection(
                for: tab.id,
                connectedTabID: connectedSocketTabID,
                hasActiveSocket: activeSocket != nil
            ) {
                return
            }
            connectLiveTab(tab)
        } else {
            disconnectSocket()
            loadSavedLog(for: tab)
        }
    }

    private func connectLiveTab(_ tab: TerminalTab) {
        disconnectSocket()
        let expectedGeneration = appState.pairingGeneration
        let client = chat.client
        let tabID = tab.id
        let socket = TerminalSocket(terminalID: tabID, api: client)
        activeSocket = socket
        connectedSocketTabID = tabID

        socketTask = Task { @MainActor in
            let stream = await socket.events()
            let connectTask = Task { await socket.connect() }
            await withTaskCancellationHandler {
                for await event in stream {
                    guard !Task.isCancelled,
                          appState.pairingGeneration == expectedGeneration,
                          appState.apiClient === client,
                          connectedSocketTabID == tabID else { break }
                    switch event {
                    case let .output(bytes):
                        buffer.append(bytes, for: tabID)
                    case let .ready(isHistory):
                        screen.isDisconnected = false
                        screen.problem = nil
                        if isHistory {
                            if let index = screen.tabs.tabs.firstIndex(where: { $0.id == tabID }) {
                                screen.tabs.tabs[index].isHistory = true
                                screen.tabs.tabs[index].status = .history
                            }
                        } else {
                            try? await socket.sendResize(cols: latestGrid.cols, rows: latestGrid.rows)
                        }
                    case let .exit(code):
                        screen.tabs.markExited(id: tabID, code: code)
                        disconnectSocket()
                        return
                    case let .state(socketState):
                        switch socketState {
                        case .connected:
                            screen.isDisconnected = false
                        case let .exited(code):
                            screen.tabs.markExited(id: tabID, code: code)
                            disconnectSocket()
                            return
                        case let .phoneNotAllowed(reason):
                            disconnectSocket()
                            buffer.clear()
                            screen.applyPhoneNotAllowed(reason)
                            appState.setTerminalSupport(.phoneNotAllowed(reason))
                            return
                        case .unavailable:
                            disconnectSocket()
                            buffer.clear()
                            screen.applyUnsupported()
                            appState.setTerminalSupport(.unsupported)
                            return
                        case let .failed(message):
                            screen.applyDisconnected(message: message)
                            disconnectSocket()
                            return
                        case .disconnected:
                            screen.applyDisconnected(message: nil)
                            disconnectSocket()
                            return
                        case .connecting:
                            break
                        }
                    }
                }
            } onCancel: {
                connectTask.cancel()
            }
            connectTask.cancel()
        }
    }

    private func loadSavedLog(for tab: TerminalTab) {
        let expectedGeneration = appState.pairingGeneration
        let client = chat.client
        let tabID = tab.id
        screen.isLoadingSavedLog = true
        logTask = Task { @MainActor in
            defer {
                if screen.selectedTab?.id == tabID {
                    screen.isLoadingSavedLog = false
                }
            }
            do {
                let log = try await client.fetchTerminalLog(id: tabID, tailBytes: TerminalANSI.maxDisplayBytes)
                guard !Task.isCancelled,
                      appState.pairingGeneration == expectedGeneration,
                      appState.apiClient === client,
                      screen.selectedTab?.id == tabID else { return }
                buffer.set(log.decodedData, for: tabID)
                screen.problem = nil
            } catch {
                guard !Task.isCancelled,
                      !error.isCancellation,
                      appState.pairingGeneration == expectedGeneration,
                      appState.apiClient === client,
                      screen.selectedTab?.id == tabID else { return }
                let support = TerminalRouteSupport.classify(error)
                switch support {
                case .unsupported:
                    buffer.clear()
                    screen.applyUnsupported()
                    appState.setTerminalSupport(.unsupported)
                case let .phoneNotAllowed(reason):
                    buffer.clear()
                    screen.applyPhoneNotAllowed(reason)
                    appState.setTerminalSupport(.phoneNotAllowed(reason))
                case .unknown, .supported, .unavailable:
                    screen.problem = appState.message(for: error)
                }
            }
        }
    }

    private func createNewTab() async {
        guard screen.canCreateTab else { return }
        let expectedGeneration = appState.pairingGeneration
        let client = chat.client
        let token = actionGeneration
        screen.isCreatingTab = true
        screen.problem = nil
        defer { screen.isCreatingTab = false }
        let request = TerminalCreateRequest(
            sessionID: chat.session.id,
            cols: latestGrid.cols,
            rows: latestGrid.rows
        )
        do {
            let created = try await client.createTerminal(request)
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  actionGeneration == token else { return }
            screen.hasLoadedList = true
            screen.support = .supported
            screen.tabs.add(created, select: true)
            screen.selection = nil
            syncConnectionForSelectedTab()
        } catch {
            guard !Task.isCancelled,
                  !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  actionGeneration == token else { return }
            let support = TerminalRouteSupport.classify(error)
            switch support {
            case .unsupported:
                disconnectSocket()
                buffer.clear()
                screen.applyUnsupported()
                appState.setTerminalSupport(.unsupported)
            case let .phoneNotAllowed(reason):
                disconnectSocket()
                buffer.clear()
                screen.applyPhoneNotAllowed(reason)
                appState.setTerminalSupport(.phoneNotAllowed(reason))
            case .unknown, .supported, .unavailable:
                screen.problem = appState.message(for: error)
            }
        }
    }

    private func closeTab(id: String) async {
        guard screen.closingTabID == nil else { return }
        let expectedGeneration = appState.pairingGeneration
        let client = chat.client
        let token = actionGeneration
        screen.closingTabID = id
        screen.problem = nil
        defer {
            if screen.closingTabID == id { screen.closingTabID = nil }
        }
        do {
            try await client.closeTerminal(id: id, keepLog: false)
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  actionGeneration == token else { return }
            if connectedSocketTabID == id {
                disconnectSocket()
            }
            buffer.remove(id: id)
            screen.tabs.remove(id: id)
            screen.selection = nil
            syncConnectionForSelectedTab()
        } catch {
            guard !Task.isCancelled,
                  !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  actionGeneration == token else { return }
            let support = TerminalRouteSupport.classify(error)
            switch support {
            case .unsupported:
                disconnectSocket()
                buffer.clear()
                screen.applyUnsupported()
                appState.setTerminalSupport(.unsupported)
            case let .phoneNotAllowed(reason):
                disconnectSocket()
                buffer.clear()
                screen.applyPhoneNotAllowed(reason)
                appState.setTerminalSupport(.phoneNotAllowed(reason))
            case .unknown, .supported, .unavailable:
                screen.problem = appState.message(for: error)
            }
        }
    }

    private func askAboutThis() async {
        guard screen.canAskAbout, let tab = screen.selectedTab else { return }
        let expectedGeneration = appState.pairingGeneration
        let client = chat.client
        let token = actionGeneration
        screen.isPreparingExcerpt = true
        screen.problem = nil
        defer { screen.isPreparingExcerpt = false }
        let scrollback = TerminalANSI.strip(buffer.data(for: tab.id))
        let request = TerminalExcerpt.requestBody(
            selection: screen.selection,
            scrollback: scrollback,
            lines: TerminalExcerpt.defaultLines
        )
        do {
            let scrubbed = try await client.makeTerminalExcerpt(id: tab.id, request: request)
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  actionGeneration == token else { return }
            if !scrubbed.isEmpty {
                // Insert into draft without sending so the person reviews what reaches the agent.
                chat.draft = TerminalExcerpt.insertIntoDraft(existing: chat.draft, excerpt: scrubbed)
                chat.wantsTyping = true
            }
            closeScreen()
        } catch {
            guard !Task.isCancelled,
                  !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  actionGeneration == token else { return }
            let support = TerminalRouteSupport.classify(error)
            switch support {
            case .unsupported:
                screen.problem = Copy.Terminal.updateMac
            case let .phoneNotAllowed(reason):
                disconnectSocket()
                buffer.clear()
                screen.applyPhoneNotAllowed(reason)
                appState.setTerminalSupport(.phoneNotAllowed(reason))
            case .unknown, .supported, .unavailable:
                screen.problem = appState.message(for: error)
            }
        }
    }

    private func handleInput(_ raw: Data) {
        guard screen.isInputEnabled,
              let socket = activeSocket,
              connectedSocketTabID == screen.selectedTab?.id else { return }
        let bytes = TerminalInputBridge.encode(raw, keyBar: &keyBarModel)
        guard !bytes.isEmpty else { return }
        sendBytes(bytes, over: socket)
    }

    private func handleKeyBarAction(_ action: TerminalKeyBarModel.Action) {
        switch action {
        case .none:
            break
        case .toggleKeyboard:
            if isKeyboardVisible {
                UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
            } else {
                focusTrigger += 1
            }
        case let .send(bytes):
            guard screen.isInputEnabled,
                  let socket = activeSocket,
                  connectedSocketTabID == screen.selectedTab?.id else { return }
            sendBytes(bytes, over: socket)
        }
    }

    private func sendBytes(_ bytes: Data, over socket: TerminalSocket) {
        Task {
            do {
                try await socket.sendInput(bytes)
            } catch {
                guard !error.isCancellation else { return }
                if case let .forbidden(reason) = error as? APIError {
                    disconnectSocket()
                    buffer.clear()
                    let message = reason.isEmpty ? Copy.Terminal.phoneOff : reason
                    screen.applyPhoneNotAllowed(message)
                    appState.setTerminalSupport(.phoneNotAllowed(message))
                } else {
                    screen.problem = appState.message(for: error)
                }
            }
        }
    }

    private func handleResize(cols: Int, rows: Int) {
        let next = TerminalGridSize(cols: cols, rows: rows)
        guard next != latestGrid else { return }
        latestGrid = next
        guard screen.isInputEnabled,
              let socket = activeSocket,
              connectedSocketTabID == screen.selectedTab?.id else { return }
        Task {
            try? await socket.sendResize(cols: cols, rows: rows)
        }
    }
}

// MARK: - Trust confirmation sheet (shared by Composer and ProjectScreen)

/// Explicit confirmation before running an untrusted or changed project action.
struct ActionTrustSheet: View {
    let action: ProjectAction
    let projectPath: String
    var isBusy = false
    var problem: String?
    let onConfirm: () -> Void
    let onCancel: () -> Void

    @Environment(\.dismiss) private var dismiss

    var body: some View {
        BottomSheet(title: Copy.Actions.trustAsk(action.name)) {
            SheetText(Copy.Actions.trustNote)
            VStack(alignment: .leading, spacing: 12) {
                detailBlock(title: Copy.Actions.commandLabel, value: action.command, isMono: true)
                detailBlock(
                    title: Copy.Project.folder,
                    value: PathWords.short(projectPath),
                    spokenValue: projectPath,
                    isMono: true
                )
                if let url = action.safePreviewURL {
                    detailBlock(title: Copy.Actions.previewURLLabel, value: url.absoluteString, isMono: true)
                }
            }
            .padding(.top, 14)

            if let problem, !problem.isEmpty {
                WorkProblem(text: problem)
                    .padding(.top, 14)
            }

            VStack(spacing: 12) {
                Button(isBusy ? Copy.Actions.starting : Copy.Actions.trustRun) {
                    onConfirm()
                }
                .buttonStyle(.pill(.filled))
                .disabled(isBusy)

                Button(Copy.Files.cancel) {
                    onCancel()
                    dismiss()
                }
                .buttonStyle(.pill(.outlined))
                .disabled(isBusy)
            }
            .padding(.top, 22)
        }
    }

    private func detailBlock(
        title: String,
        value: String,
        spokenValue: String? = nil,
        isMono: Bool
    ) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            SectionLabel(title)
            Text(verbatim: value)
                .type(isMono ? .monoSmall : .small)
                .foregroundStyle(HG.ink)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .frame(maxWidth: .infinity, alignment: .leading)
                .codeSurface()
                .accessibilityValue(spokenValue ?? value)
        }
    }
}

private struct TerminalPlusMark: View {
    var body: some View {
        Path { path in
            path.move(to: CGPoint(x: 6, y: 0))
            path.addLine(to: CGPoint(x: 6, y: 12))
            path.move(to: CGPoint(x: 0, y: 6))
            path.addLine(to: CGPoint(x: 12, y: 6))
        }
        .stroke(style: StrokeStyle(lineWidth: 1.6, lineCap: .round))
        .frame(width: 12, height: 12)
        .accessibilityHidden(true)
    }
}

private struct TerminalCrossMark: View {
    let size: CGFloat

    var body: some View {
        Path { path in
            path.move(to: .zero)
            path.addLine(to: CGPoint(x: size, y: size))
            path.move(to: CGPoint(x: size, y: 0))
            path.addLine(to: CGPoint(x: 0, y: size))
        }
        .stroke(style: StrokeStyle(lineWidth: 1.5, lineCap: .round))
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }
}
