import SwiftUI

/// Nothing is chosen: the black hole and one message box that starts a session.
struct StartView: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    var body: some View {
        @Bindable var window = window
        let folder = window.new.folder ?? app.suggestedFolder
        let worker = window.new.worker ?? app.suggestedWorker
        VStack(spacing: 0) {
            TopBar(hasRule: false) { Spacer() }
            GeometryReader { proxy in
                let size = min(620, max(160, min(proxy.size.height, proxy.size.width)))
                Group {
                    if app.isConnected || app.status != nil {
                        BlackHoleView(state: .opening, size: size, framing: .open, touch: .turnAndRipple)
                    } else {
                        QuietHole(size: size * 0.6)
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            VStack(alignment: .leading, spacing: 14) {
                if let notice = HelperNotice(app.supervisor.state) {
                    NoticeView(notice: notice)
                } else {
                    ReachHint()
                    if worker?.isLocal ?? true { ModelNotice() }
                    if let problem = app.problem {
                        ProblemLine(text: problem) { app.problem = nil }
                    } else if let news = app.news {
                        ProblemLine(text: news, isProblem: false) { app.news = nil }
                    }
                    if let folder, let files = app.files {
                        KeyNotice(text: $window.new.text, keys: window.keys, env: files.env(.project(folder))) { window.send(now: false, app) }
                    }
                    MessageBox(
                        prompt: "What should the agent do?",
                        text: $window.new.text,
                        pictures: $window.new.pictures,
                        folder: folder,
                        seesPictures: worker?.seesPictures(models: app.models) ?? true,
                        focusRequest: window.focusRequest,
                        onSend: { window.send(now: false, app) }
                    ) {
                        ModeChoice(mode: window.new.mode, approvesFiles: $window.new.approvesAll, sandbox: $window.new.sandbox) { mode in
                            if mode == .auto { window.ask = .auto(nil) } else { window.new.mode = mode }
                        }
                        WorkerChoice(worker: worker, effort: $window.new.effort, context: $window.new.contextLength) { window.new.worker = $0 }
                        FolderChoice(folder: folder, ownCopy: $window.new.ownCopy) { window.new.folder = $0 }
                    } actions: {
                        Button(window.isStarting ? "Starting" : "Start") { window.send(now: false, app) }
                            .buttonStyle(.macPill())
                            .disabled(!window.new.isReady || window.isStarting || !app.isConnected)
                    }
                }
            }
            .looksForKeys(in: window.new.text, window.keys)
            .frame(maxWidth: 720)
            .padding(.horizontal, 24)
            .padding(.bottom, 24)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .onAppear {
            if window.new.text.isEmpty { window.new.mode = app.preferences.lastMode }
            window.focus()
        }
    }
}

// MARK: - The helper

/// The helper is not there, and why. In words, with what can be done about it.
struct HelperNotice: Equatable {
    enum Action: Equatable {
        case tryAgain, usePort(Int), showSettings, showLog

        var title: String {
            switch self {
            case .tryAgain: return "Try again"
            case let .usePort(port): return "Use port \(port)"
            case .showSettings: return "Show in Finder"
            case .showLog: return "Show log"
            }
        }
    }

    let title: String
    let text: String
    let actions: [Action]

    /// `nil` while everything is as it should be, or will be in a moment.
    init?(_ state: HelperSupervisor.State) {
        switch state {
        case .starting, .running, .stopped:
            return nil
        case let .restarting(count):
            // One stumble is over before anyone has read about it.
            guard count > 1 else { return nil }
            title = "Hypergravity keeps stopping"
            text = "The background service stopped \(count) times and restarts each time. Check the log for details."
            actions = [.showLog]
        case let .portTaken(port, free):
            title = "Port \(port) is in use"
            text = free == nil
                ? "Another process is using this port. Stop it and try again."
                : "Another process is using this port. Switching ports works right away on this Mac, but paired phones will need to pair again."
            actions = [free.map(Action.usePort), .tryAgain].compactMap { $0 }
        case .damagedSettings:
            title = "Can’t read settings file"
            text = "The file wasn’t changed. Restore a backup, or move it aside to start fresh. If you start fresh, paired phones will need to pair again."
            actions = [.showSettings, .tryAgain]
        case let .failed(reason):
            title = "Hypergravity didn’t start"
            text = reason
            actions = [.tryAgain, .showLog]
        }
    }
}

struct NoticeView: View {
    @Environment(AppModel.self) private var app
    let notice: HelperNotice

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(notice.title).type(.macTitle).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader)
            Text(notice.text)
                .type(.macBody)
                .foregroundStyle(HG.muted)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 10) {
                ForEach(Array(notice.actions.enumerated()), id: \.offset) { index, action in
                    Button(action.title) { perform(action) }.buttonStyle(.macPill(isFilled: index == 0))
                }
            }
            .padding(.top, 8)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(20)
        .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.raised) }
    }

    private func perform(_ action: HelperNotice.Action) {
        switch action {
        case .tryAgain: app.supervisor.start()
        case let .usePort(port): app.supervisor.start(newPort: port)
        case .showSettings: Outside.showInFinder(app.supervisor.files.settings.path)
        case .showLog: Outside.showInFinder(app.supervisor.files.log.path)
        }
    }
}

// MARK: - LM Studio

/// One line when there is nothing to run a model with, and the button that helps.
struct ModelNotice: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        if app.isConnected, let words {
            HStack(spacing: 16) {
                Text(words.text)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                if let button = words.button {
                    Button(app.isStartingLMStudio ? "Starting" : button) { act() }
                        .buttonStyle(.macPill(isFilled: false))
                        .disabled(app.isStartingLMStudio)
                }
            }
            .padding(.horizontal, 4)
        }
    }

    private var words: (text: String, button: String?)? {
        guard app.usesLMStudio else { return nil }
        switch app.modelServer {
        case .unknown, .noneLoaded, .ready: return nil
        case .notInstalled: return ("LM Studio isn’t installed. Hypergravity uses it to run models on this Mac.", "Get LM Studio")
        case .closed: return ("LM Studio isn’t running. Hypergravity uses it to run models on this Mac.", "Start LM Studio")
        case let .farAway(host): return ("LM Studio on \(host) isn’t responding. Check its address in Settings.", nil)
        case .noModels: return ("No models on this Mac yet. Download one in LM Studio.", "Open LM Studio")
        }
    }

    private func act() {
        if app.modelServer == .noModels {
            LMStudio.open()
        } else {
            Task { await app.startLMStudio() }
        }
    }
}
