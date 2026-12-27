import SwiftUI

/// Owned by one window for the lifetime of its current conversation.
@MainActor
@Observable
final class MacTerminal {
    var visible = false
    var height = TerminalDrawerLayout.defaultHeight
    var drawer = TerminalDrawerState(isReadOnly: true)
    var setup = SetupStripState()
    var actions: ProjectActionsResponse?
    var choice: ProjectAction?
    var notice: String?
    var busy = false
    var selection: String?
    private var requestedTab: String?
    /// The room the terminal has, so that a new shell starts at the size it is shown in.
    @ObservationIgnored var room = CGSize.zero
    private var socket: TerminalSocket?
    private var writer: AsyncStream<TerminalClientFrame>.Continuation?
    private(set) var loadKey = false

    func toggle() {
        visible.toggle()
        if !visible { detach() }
    }

    func openOutput(_ id: String) {
        requestedTab = id
        visible = true
        loadKey.toggle()
    }

    var entries: [ComposerSlashModel.ActionEntry] {
        ComposerSlashModel.actionEntries(from: actions?.actions ?? [],
                                         reservedWords: ["/side", "/term", "/diff", "/stop", "/mode", "/model"])
    }

    func pick(_ draft: String) -> Bool {
        guard draft.hasPrefix("/"), let actions else { return false }
        guard !busy, let match = entries.first(where: { $0.word == draft }),
              actions.actions.filter({ $0.id == match.action.id }).count == 1 else { return false }
        choice = match.action
        return true
    }

    private func request(_ session: String) -> TerminalCreateRequest {
        guard room.width > 0, room.height > 0 else { return .init(sessionID: session) }
        // As the view counts them: the font's cell, the sides left free, the tabs above.
        return .init(sessionID: session, cols: min(512, max(20, Int((room.width - 24) / 8))),
                     rows: min(256, max(4, Int((room.height - 46) / 19))))
    }

    func load(_ api: TerminalHelper, session: String) async {
        drawer.problem = nil
        let target = requestedTab
        requestedTab = nil
        drawer.isOpening = true
        defer { drawer.isOpening = false }
        do {
            let list = try await api.fetchTerminalList(sessionID: session)
            guard !Task.isCancelled, visible else { return }
            guard list.isSupported else {
                toggle()
                notice = Copy.Terminal.updateMac
                return
            }
            drawer.tabs.replace(with: list.terminals)
            // The view tells its size with the first layout; a shell must not start before it.
            for _ in 0..<20 where room == .zero { try await Task.sleep(for: .milliseconds(25)) }
            if let target {
                guard list.terminals.contains(where: { $0.id == target }) else {
                    drawer.problem = Copy.Terminal.empty
                    return
                }
                select(target)
            } else if !list.terminals.contains(where: \.isLive) {
                drawer.tabs.add(try await api.createTerminal(request(session)))
            }
        } catch { if !Task.isCancelled { drawer.problem = error.localizedDescription } }
    }

    func create(_ api: TerminalHelper, session: String) async {
        guard !drawer.isOpening else { return }
        drawer.isOpening = true
        defer { drawer.isOpening = false }
        do {
            let tab = try await api.createTerminal(request(session))
            detach()
            drawer.tabs.add(tab)
        } catch { drawer.problem = error.localizedDescription }
    }

    func close(_ id: String, api: TerminalHelper) async {
        guard drawer.isClosingID == nil else { return }
        drawer.isClosingID = id
        defer { drawer.isClosingID = nil }
        do {
            try await api.closeTerminal(id: id)
            if drawer.tabs.selectedID == id { detach() }
            drawer.tabs.remove(id: id)
        } catch {
            if !error.isCancellation { drawer.problem = error.localizedDescription }
        }
    }

    func select(_ id: String) {
        if id != drawer.tabs.selectedID {
            detach()
            drawer.tabs.select(id: id)
        }
        drawer.focusTrigger += 1
    }

    func detach() {
        writer?.finish()
        writer = nil
        socket = nil
        drawer.isLoadingSaved = false
        selection = nil
        drawer.isReadOnly = true
        drawer.output = Data()
        drawer.outputOffset = 0
    }

    func send(_ frame: TerminalClientFrame, tab: String?) {
        guard tab == socket?.terminalID, tab == drawer.tabs.selectedID,
              !drawer.isReadOnly, !drawer.isDisconnected else { return }
        writer?.yield(frame)
    }

    func attach(_ line: TerminalSocket) async {
        detach()
        socket = line
        drawer.isLoadingSaved = true
        drawer.isDisconnected = false
        drawer.problem = nil
        let (frames, sink) = AsyncStream<TerminalClientFrame>.makeStream()
        writer = sink
        let sending = Task {
            do {
                for await frame in frames {
                    guard socket === line, !Task.isCancelled else { break }
                    switch frame {
                    case .input(let data):
                        // The helper limits the base64 frame to one MiB.
                        for start in stride(from: 0, to: data.count, by: 64 * 1024) {
                            guard socket === line, !Task.isCancelled else { return }
                            try await line.sendInput(data.dropFirst(start).prefix(64 * 1024))
                        }
                    case let .resize(cols, rows): try await line.sendResize(cols: cols, rows: rows)
                    }
                }
            } catch {
                if socket === line {
                    drawer.problem = error.localizedDescription
                    drawer.isReadOnly = true
                    await line.disconnect()
                }
            }
        }
        let events = await line.events()
        await line.connect()
        for await event in events {
            guard socket === line, !Task.isCancelled else { break }
            receive(event, id: line.terminalID)
            switch event {
            case .exit, .state(.disconnected), .state(.failed), .state(.unavailable), .state(.phoneNotAllowed): break
            default: continue
            }
            break
        }
        sending.cancel()
        sink.finish()
        await line.disconnect()
        if socket === line {
            socket = nil
            drawer.isReadOnly = true
            drawer.isLoadingSaved = false
        }
    }

    func receive(_ event: TerminalSocketEvent, id: String) {
        guard drawer.tabs.selectedID == id else { return }
        switch event {
        case .ready(let history):
            drawer.isReadOnly = history
            drawer.isLoadingSaved = false
            drawer.focusTrigger += 1
        case .output(let data):
            drawer.output.append(data)
            let excess = drawer.output.count - 2 * 1024 * 1024
            if excess > 0 {
                drawer.output.removeFirst(excess)
                drawer.outputOffset += excess
            }
        case .exit(let code):
            drawer.isReadOnly = true
            drawer.tabs.markExited(id: id, code: code)
        case .state(let state):
            switch state {
            case .failed(let reason), .phoneNotAllowed(let reason): drawer.problem = reason
            case .unavailable: drawer.problem = Copy.Terminal.updateMac
            case .disconnected: drawer.isDisconnected = true
            default: return
            }
            drawer.isLoadingSaved = false
            drawer.isReadOnly = true
        }
    }

    func excerpt(_ api: TerminalHelper) async -> String? {
        guard let id = drawer.tabs.selectedID, !drawer.isPreparingExcerpt else { return nil }
        drawer.isPreparingExcerpt = true
        defer { drawer.isPreparingExcerpt = false }
        do {
            let request = TerminalExcerpt.requestBody(selection: selection, scrollback: "")
            return try await api.makeTerminalExcerpt(id: id, request: request)
        } catch {
            drawer.problem = error.localizedDescription
            return nil
        }
    }
}

struct TerminalPane: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Bindable var terminal: MacTerminal
    let conversation: Conversation
    let session: SessionSummary

    var body: some View {
        if terminal.visible {
            let tab = terminal.drawer.tabs.selectedID
            TerminalDrawer(
                state: terminal.drawer, showResizeHandle: true, height: $terminal.height,
                windowHeight: NSApp.keyWindow?.contentLayoutRect.height ?? 800,
                onSelectTab: terminal.select,
                onNewTab: create,
                onCloseTab: { id in
                    if let api = app.client { Task { await terminal.close(id, api: api) } }
                },
                onStartShell: create,
                onAskAbout: {
                    guard let api = app.client else { return }
                    Task {
                        guard let text = await terminal.excerpt(api), window.terminal === terminal else { return }
                        conversation.draft = TerminalExcerpt.insertIntoDraft(existing: conversation.draft, excerpt: text)
                        window.focus()
                    }
                },
                onDismissDrawer: { terminal.toggle(); window.focus() },
                onDismissProblem: { terminal.drawer.problem = nil },
                onInput: { terminal.send(.input($0), tab: tab) },
                onResize: { terminal.send(.resize(cols: $0, rows: $1), tab: tab) },
                onSelectionChange: { if tab == terminal.drawer.tabs.selectedID { terminal.selection = $0 } }
            )
            .onGeometryChange(for: CGSize.self, of: \.size) { terminal.room = $0 }
            #if canImport(GhosttyVt)
            .environment(\.terminalOpenFile) { path, line in window.openFile(path, FileTarget(line: line)) }
            #endif
            .task(id: "\(session.id):\(app.isConnected):\(terminal.loadKey)") {
                guard app.isConnected, let api = app.client else {
                    terminal.drawer.isDisconnected = true
                    return
                }
                terminal.drawer.isDisconnected = false
                await terminal.load(api, session: session.id)
            }
            .task(id: app.isConnected ? terminal.drawer.tabs.selectedID : nil) {
                guard app.isConnected, let api = app.client, let id = terminal.drawer.tabs.selectedID else { return }
                await terminal.attach(TerminalSocket(terminalID: id, api: api))
            }
        }
    }

    private func create() {
        if let api = app.client { Task { await terminal.create(api, session: session.id) } }
    }
}

private struct ReviewCommands: View {
    @Environment(\.dismiss) private var dismiss
    let title: String
    let folder: String
    let commands: [SetupStatus.Pending]
    let approve: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(verbatim: title).font(.headline)
            Text(Copy.Actions.trustNote)
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    Text(verbatim: folder)
                    ForEach(commands.indices, id: \.self) { i in
                        Rule()
                        Text(verbatim: commands[i].command).font(.body.monospaced())
                        if let url = commands[i].previewURL { Text(verbatim: url) }
                    }
                }.textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
            }
            HStack {
                Spacer()
                Button(Copy.Files.cancel) { dismiss() }.keyboardShortcut(.cancelAction)
                Button(Copy.Actions.trustRun) { dismiss(); approve() }
                    .disabled(commands.isEmpty || commands.contains { $0.command.isEmpty || $0.trustHash.isEmpty })
            }
        }.padding(20).frame(width: 520, height: 340)
    }
}

struct TerminalSetup: View {
    @Environment(\.scenePhase) private var scenePhase
    @Environment(AppModel.self) private var app
    @Bindable var terminal: MacTerminal
    let session: SessionSummary
    @State private var review: SetupStatus?
    @State private var retrying = false

    var body: some View {
        VStack(spacing: 0) {
            if let status = terminal.setup.status, terminal.setup.isVisible ||
                (status.pending?.isEmpty == false && status.dismissalKey != terminal.setup.dismissedKey) {
                HStack {
                    Text(terminal.setup.message.isEmpty ? Copy.Actions.needsApproval : terminal.setup.message)
                    Spacer()
                    if let id = status.terminalID { Button(Copy.Setup.openOutput) { terminal.openOutput(id) } }
                    if status.state != .running {
                        if status.pending?.isEmpty == false {
                            Button(Copy.Setup.open) { review = status }
                        } else if terminal.setup.canRetry {
                            Button(Copy.Setup.retry) { retry(nil) }
                        }
                    }
                    CloseButton(label: Copy.Setup.dismiss) { terminal.setup.dismiss() }
                }.padding(8).disabled(retrying || !app.isConnected)
                Rule()
            }
            if let notice = terminal.notice {
                HStack {
                    Text(verbatim: notice).lineLimit(4).textSelection(.enabled)
                    Spacer()
                    CloseButton(label: Copy.Setup.dismiss) { terminal.notice = nil }
                }.padding(8)
            }
        }
        .task(id: "\(session.id):\(app.isConnected):\(retrying):\(scenePhase == .active)") {
            guard scenePhase == .active, !retrying, app.isConnected, session.isInCopy else { return }
            await refresh()
        }
        .sheet(isPresented: Binding(get: { review != nil }, set: { if !$0 { review = nil } })) {
            if let review, let commands = review.pending {
                ReviewCommands(title: Copy.Actions.runsOnNewCopy, folder: review.copyPath ?? session.workspacePath,
                               commands: commands) { retry(commands.map(\.trustHash)) }
            }
        }
    }

    private func refresh() async {
        guard let api = app.client else { return }
        do {
            while !Task.isCancelled {
                let result = try await api.fetchSessionSetupStatus(sessionID: session.id)
                guard !Task.isCancelled else { return }
                terminal.setup.update(result.status)
                guard result.status?.state == .running else { return }
                try await Task.sleep(for: .seconds(2))
            }
        } catch { if !Task.isCancelled { terminal.notice = error.localizedDescription } }
    }

    private func retry(_ hashes: [String]?) {
        guard !retrying, let api = app.client else { return }
        retrying = true
        Task {
            defer { retrying = false }
            do {
                terminal.setup.update(try await api.retrySessionSetup(sessionID: session.id, trustHashes: hashes))
            } catch { terminal.notice = error.localizedDescription }
        }
    }
}

struct TerminalChoices: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    let terminal: MacTerminal
    let conversation: Conversation
    let session: SessionSummary

    private var choosing: Bool {
        conversation.draft.hasPrefix("/") && !conversation.draft.contains("\n")
    }

    var body: some View {
        VStack(spacing: 0) {
            if terminal.busy {
                ProgressView(Copy.Actions.starting).controlSize(.small)
            } else if choosing {
                let query = String(conversation.draft.dropFirst())
                let builtins = ["/side", "/diff", "/model", "/stop", "/mode ", "/term"].filter {
                    $0.hasPrefix(conversation.draft)
                }
                let matches = terminal.entries.filter { $0.word.hasPrefix(conversation.draft.lowercased()) ||
                    $0.action.name.localizedCaseInsensitiveContains(query) }
                if !builtins.isEmpty || !matches.isEmpty {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 6) {
                            ForEach(builtins, id: \.self) { word in
                                Button(word) { conversation.draft = word; window.focus() }
                            }
                            ForEach(matches) { entry in
                                let action = entry.action
                                Button {
                                    terminal.choice = action
                                } label: {
                                    HStack {
                                        Text(verbatim: entry.word)
                                        Spacer()
                                        if !action.trusted { Text(Copy.Actions.needsApproval) }
                                        if let url = action.previewURL { Text(verbatim: url) }
                                    }.contentShape(Rectangle())
                                }.disabled(action.trustHash.isEmpty)
                            }
                        }.buttonStyle(.plain).font(.body.monospaced()).padding(10)
                    }
                    .frame(height: min(148, CGFloat(builtins.count + matches.count) * 25 + 20))
                    .frame(maxWidth: ConversationView.column).background(HG.raised)
                }
            }
        }
        .task(id: "\(session.id):\(choosing):\(app.isConnected)") {
            terminal.actions = nil
            guard choosing, app.isConnected, let api = app.client else { return }
            do {
                let result = try await api.fetchProjectActionsStatus(path: session.effectiveProjectPath)
                if !Task.isCancelled { terminal.actions = result.response }
            } catch { if !Task.isCancelled { terminal.notice = error.localizedDescription } }
        }
        .onChange(of: terminal.choice) { _, action in
            guard let action, action.trustGate() == .runDirectly else { return }
            terminal.choice = nil
            run(action, approved: nil)
        }
        .sheet(item: Binding(get: {
            terminal.choice.flatMap { $0.requiresTrustConfirmation() ? $0 : nil }
        }, set: { terminal.choice = $0 })) { action in
            ReviewCommands(title: Copy.Actions.trustAsk(action.name), folder: session.workspacePath,
                           commands: [.init(command: action.command, trustHash: action.trustHash, previewURL: action.previewURL)]) {
                run(action, approved: action.trustHash)
            }
        }
    }

    private func run(_ action: ProjectAction, approved: String?) {
        guard !terminal.busy, app.isConnected, let api = app.client,
              action.trustGate(approvedHash: approved) == .runDirectly else { return }
        let request = action.runRequest(path: session.effectiveProjectPath, sessionID: session.id, approvedTrustHash: approved)
        terminal.busy = true
        conversation.draft = ""
        Task {
            defer { terminal.busy = false }
            do {
                let result = try await api.runProjectAction(id: action.id, request)
                if let id = result.terminalID {
                    terminal.openOutput(id)
                } else if let running = result.running {
                    terminal.notice = ([action.name, Copy.Screen.labelPid2("\(running.pid)")] + running.ports.map { ":\($0)" }).joined(separator: " ")
                } else if let code = result.exitCode {
                    terminal.notice = Copy.Screen.labelExitN("\(action.name)", "\(code)", "\(result.line)") // words: draft
                } else {
                    terminal.notice = result.line
                }
            } catch { terminal.notice = error.localizedDescription }
        }
    }
}
