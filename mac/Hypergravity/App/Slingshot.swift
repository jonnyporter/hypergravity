import AppKit
import Observation
import SwiftUI

/// A task for the whole Mac, from any app. The agent works in front of the person, with their pointer, until it is done or
/// until they move the mouse. It is an ordinary session without a project, so it also stands in the list.
@MainActor
@Observable
final class Slingshot {
    let app: AppModel
    /// For the list of models, which belongs to a window.
    let window: WindowModel
    let voice = VoiceControlsModel()
    var text = ""
    var worker: Worker?
    var effort = ReasoningEffort.low
    var context = 0
    var isFast = false
    private(set) var sessionID: String?
    private(set) var isStarting = false
    private(set) var focusRequest = 0

    /// What this Mac allows. `nil` until it is known, and then nothing stands in the way.
    fileprivate(set) var about: ComputerAbout?

    /// macOS asks once by itself. After that the same button leads to its settings.
    @ObservationIgnored private var hasAsked = false
    @ObservationIgnored private var looking: Task<Void, Never>?
    @ObservationIgnored private var panel: NSPanel?
    @ObservationIgnored private var pointedAt: String?
    @ObservationIgnored private let preparation = MessagePreparation()
    @ObservationIgnored private var readyID = UUID().uuidString
    @ObservationIgnored private lazy var hold = SlingshotHold(voice)
    @ObservationIgnored fileprivate let reader = SlingshotReader()
    @ObservationIgnored private lazy var key = HotKey(onRelease: { [weak self] in self?.hold.release() }) { [weak self] in
        self?.pressed()
    }

    init(app: AppModel) {
        self.app = app
        window = WindowModel()
    }

    /// What the person has in front. This window leaves it there.
    private var front: String {
        guard let other = NSWorkspace.shared.frontmostApplication, other != .current else { return "" }
        return other.bundleIdentifier ?? ""
    }

    /// The permission of macOS that is still missing.
    var missing: ComputerPermission? { about?.permissions.first { $0.isNeeded && !$0.isGiven } }
    var isOff: Bool { about.map { !$0.isThere || $0.isOn == false } ?? false }
    var isReady: Bool { !isOff && missing == nil }

    var isWorking: Bool { isStarting || sessionID.flatMap(app.session)?.isActive == true }

    /// Follows the setting.
    func follow() {
        let choice = withObservationTracking {
            app.preferences.hasSlingshot ? app.preferences.slingshotKey : nil
        } onChange: { [weak self] in
            Task { @MainActor in self?.follow() }
        }
        #if HG_TESTING
        _ = choice
        #else
        hold.cancel()
        if !key.set(choice) { app.problem = Copy.Screen.labelAnotherAppUsesChooseAnotherShortcutFor("\(choice?.text ?? "this shortcut")") }
        #endif
    }

    /// The same keys bring it, and stop it while it works.
    private func pressed() {
        guard panel?.isVisible != true else { return toggle() }
        open()
        guard canDictate else { return }
        hold.press(ready: { [weak self] in self?.canDictate == true }, onHold: { [weak self] in
            self?.prepare(speaking: true)
        }) { [weak self] words in
            guard let self, canDictate else { return }
            text = words
            send()
        }
    }

    private var canDictate: Bool { panel?.isVisible == true && isReady && !isWorking && text.isEmpty }

    func toggle() {
        guard panel?.isVisible == true else { return open() }
        if isWorking { stop() } else { close() }
    }

    fileprivate var coming: ComingMessage? {
        ComingMessage(
            worker: worker ?? app.suggestedWorker, folder: WithoutProject.folder, mode: .auto, effort: effort,
            contextLength: context, readyID: app.status?.startsAgentsEarly == true ? readyID : nil, fast: isFast
        )
    }

    fileprivate func prepare(speaking: Bool = false) {
        guard panel?.isVisible == true, sessionID == nil, isReady, !isStarting else { return }
        preparation.tell(coming, text: text, speaking: speaking || voice.isListening, client: app.client)
    }

    func open() {
        readyID = UUID().uuidString
        pointedAt = front
        voice.updateSystem(.live(client: app.client))
        voice.attachPlaybackListener()
        if !isWorking { sessionID = nil }
        let panel = panel ?? makePanel()
        self.panel = panel
        place(panel)
        #if HG_TESTING
        Driver.show(panel)
        #else
        panel.makeKeyAndOrderFront(nil)
        #endif
        focusRequest += 1
        looking?.cancel()
        looking = Task { [weak self] in await self?.lookUntilReady() }
    }

    /// A yes in the settings of macOS shows here by itself.
    private func lookUntilReady() async {
        while !Task.isCancelled, panel?.isVisible == true {
            if let found = try? await app.client?.fetchComputerAbout() { about = found }
            if isReady { return }
            try? await Task.sleep(for: .seconds(1))
        }
    }

    func allow(_ permission: ComputerPermission) {
        guard !hasAsked else { return Outside.openComputerPermission(permission.name) }
        hasAsked = true
        Task {
            do { about = try await app.client?.askForComputerPermission(permission.name) ?? about } catch { app.say(error) }
        }
    }

    /// At the bottom, where it covers the least. It grows upwards.
    private func place(_ panel: NSPanel) {
        guard let screen = (NSScreen.main ?? NSScreen.screens.first)?.visibleFrame else { return }
        panel.setFrameOrigin(NSPoint(x: screen.midX - panel.frame.width / 2, y: screen.minY + 28))
    }

    func close() {
        preparation.close()
        hold.cancel()
        voice.detach()
        reader.cancel()
        if let sessionID, SpeechPlayback.shared.isReading(.answer(sessionID: sessionID)) { SpeechPlayback.shared.stop() }
        looking?.cancel()
        panel?.orderOut(nil)
    }

    func stop() {
        reader.cancel()
        guard let sessionID, let conversation = app.conversation(sessionID) else { return }
        Task { await conversation.socket.stopGeneration() }
    }

    private func makePanel() -> NSPanel {
        let host = NSHostingController(rootView: SlingshotView(sling: self).environment(app).environment(window).appLanguage())
        host.sizingOptions = [.preferredContentSize]
        host.safeAreaRegions = []
        let panel = SlingshotPanel(contentViewController: host)
        panel.level = .floating
        panel.setContentSize(host.view.fittingSize)
        return panel
    }

    func send() {
        let task = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !task.isEmpty, !isStarting, isReady else { return }
        hold.cancel()
        reader.begin(after: sessionID.flatMap(app.conversation)?.socket.messages.last?.id)
        // A follow-up typed in the panel has no new shortcut press.
        let front = pointedAt ?? ""
        pointedAt = nil
        let readyID = readyID
        preparation.sendingMessage()
        isStarting = true
        Task {
            defer {
                isStarting = false
                if self.readyID == readyID { preparation.close() }
            }
            if let sessionID, let conversation = app.conversation(sessionID) {
                await app.takeOver(sessionID, from: front)?.value
                text = ""
                conversation.draft = task
                await conversation.send()
                return
            }
            var new = NewSession()
            new.text = task
            new.folder = WithoutProject.folder
            new.worker = worker
            new.effort = effort
            new.contextLength = context
            new.isFast = isFast
            new.mode = .auto
            guard let id = await app.startSession(new, isQuick: true, readyID: readyID, before: { [app] id in await app.takeOver(id, from: front)?.value }) else { return }
            if text.trimmingCharacters(in: .whitespacesAndNewlines) == task { text = "" }
            sessionID = id
        }
    }

    func openInWindow() {
        guard let sessionID else { return }
        close()
        Desk.shared.show(sessionID)
    }
}

/// It keeps its lower edge where it is when it grows.
final class SlingshotPanel: NSPanel {
    convenience init(contentViewController: NSViewController) {
        self.init(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel, .fullSizeContentView], backing: .buffered, defer: true)
        self.contentViewController = contentViewController
        isFloatingPanel = true
        isReleasedWhenClosed = false
        hidesOnDeactivate = false
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .transient]
        appearance = NSAppearance(named: .darkAqua)
        backgroundColor = .clear
        isOpaque = false
        hasShadow = true
        contentViewController.view.wantsLayer = true
        contentViewController.view.layer?.cornerRadius = 26
        contentViewController.view.layer?.cornerCurve = .continuous
        contentViewController.view.layer?.masksToBounds = true
    }

    override var canBecomeKey: Bool { true }

    override func setFrame(_ new: NSRect, display: Bool) {
        var new = new
        let isOther = new.size != frame.size
        if isVisible, isOther { new.origin.y = frame.minY }
        super.setFrame(new, display: display)
        // The shadow follows the round corners at the new size.
        if isOther { DispatchQueue.main.async { [weak self] in self?.invalidateShadow() } }
    }
}

#if HG_TESTING
extension Slingshot {
    func show(_ about: ComputerAbout?, isStarting: Bool = false) { (self.about, self.isStarting) = (about, isStarting) }
}
#endif

struct SlingshotView: View {
    @Environment(AppModel.self) private var app
    @Bindable var sling: Slingshot
    @State private var fieldHeight: CGFloat = 20

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let problem = app.problem {
                ProblemLine(text: problem) { app.problem = nil }.padding(.horizontal, 20).padding(.top, 14)
            }
            if let id = sling.sessionID, let conversation = app.conversation(id) {
                SlingshotWork(sling: sling, conversation: conversation, socket: conversation.socket)
            }
            HStack(alignment: .center, spacing: 14) {
                BlackHoleView(state: sling.isWorking ? .running : .opening, size: 54, framing: .open)
                    .frame(width: 54, height: 54)
                    .accessibilityHidden(true)
                if sling.isWorking { working } else if sling.isReady { asking } else { setUp }
            }
            .padding(.leading, 12)
            .padding(.trailing, 16)
            .padding(.vertical, 8)
        }
        .frame(width: 540)
        .background(HG.raised)
        .windowLife(isPanel: true)
        .macLook()
        .onChange(of: sling.text) { sling.prepare() }
        .onChange(of: sling.coming) { sling.prepare() }
        .onChange(of: sling.voice.isListening) { sling.prepare() }
        .onExitCommand(perform: sling.close)
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Copy.Slingshot.name)
    }

    /// The one thing that is still to do before the first task.
    private var setUp: some View {
        HStack(spacing: 12) {
            if let missing = sling.missing, !sling.isOff {
                MacRowText(title: missing.title, note: missing.text, noteLines: nil)
                Button(Copy.Computer.allow) { sling.allow(missing) }.buttonStyle(.macPill(isFilled: true))
            } else {
                MacRowText(title: Copy.Computer.switchName, note: sling.about?.isThere == false ? sling.about?.text ?? "" : Copy.Computer.offHere, noteLines: nil)
                Button(Copy.Screen.labelSettings) { Desk.shared.openSettings(.computer) }.buttonStyle(.macPill(isFilled: true))
            }
        }
    }

    private var asking: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 10) {
                MessageField(
                    text: $sling.text,
                    height: $fieldHeight,
                    maxHeight: 96,
                    label: prompt,
                    focusRequest: sling.focusRequest,
                    onSend: sling.send,
                    onPictures: { _ in },
                    onFiles: { sling.text += $0.map(\.path).joined(separator: " ") + " " }
                )
                .frame(height: fieldHeight)
                .overlay(alignment: .topLeading) {
                    if sling.text.isEmpty {
                        Text(prompt).type(.macBody).foregroundStyle(HG.dim).allowsHitTesting(false).accessibilityHidden(true)
                    }
                }
                VoiceMicControl(
                    voice: sling.voice, source: .project(path: nil, workspaceName: nil), currentDraft: $sling.text,
                    acceptsAudio: false, isImportedPhoneSession: false, showModeMenu: false
                )
                if !sling.text.isEmpty { IconButton(.send, Copy.Slingshot.start, color: HG.accent, action: sling.send) }
            }
            if sling.sessionID == nil {
                WorkerChoice(worker: sling.worker ?? app.suggestedWorker, effort: $sling.effort, context: $sling.context, isFast: $sling.isFast) {
                    sling.worker = $0
                }
            }
        }
    }

    private var prompt: String { sling.sessionID == nil ? Copy.Slingshot.ask : Copy.Slingshot.askMore }

    private var working: some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: now).type(.macRow).foregroundStyle(HG.ink).lineLimit(1).truncationMode(.middle)
                Text(Copy.Slingshot.takeBack).type(.macNote).foregroundStyle(HG.dim).lineLimit(1)
            }
            Spacer(minLength: 0)
            IconButton(.stop, Copy.Computer.stop, color: HG.ink, action: sling.stop)
        }
    }

    private var now: String {
        let line = sling.sessionID.flatMap(app.conversation)?.socket.computer.state?.now ?? ""
        return line.isEmpty ? Copy.Slingshot.thinking : line
    }
}

/// What it asks, and what it says in the end.
private struct SlingshotWork: View {
    @Environment(AppModel.self) private var app
    let sling: Slingshot
    let conversation: Conversation
    @ObservedObject var socket: SessionSocket

    private var answer: String { socket.messages.last.flatMap { $0.role == .assistant ? $0.content : nil } ?? "" }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let approval = socket.pendingApprovals.first {
                if let question = ComputerQuestion(approval) {
                    ComputerCard(approval: approval, question: question, socket: socket) { decision in
                        Task { await app.decide(approval, decision) }
                    }
                    .id(approval.id)
                } else {
                    asksInWindow
                }
            } else if !socket.pendingQuestions.isEmpty {
                asksInWindow
            } else if !sling.isWorking {
                if !answer.isEmpty {
                    ScrollView { MessageText(text: answer).equatable().opensFiles(nil).frame(maxWidth: .infinity, alignment: .leading) }
                        .frame(maxHeight: 220)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let error = socket.problem ?? socket.lastRun?.detail { Text(error).type(.macRow).foregroundStyle(HG.bad) }
                Button(Copy.Screen.labelOpenInWindow, .outside, action: sling.openInWindow).buttonStyle(.macQuiet())
            }
        }
        .padding(.horizontal, 20)
        .padding(.top, 16)
        .onAppear { app.hold(conversation) }
        .onChange(of: socket.messages.last) { _, message in
            guard socket.agentState.isActive, let message, let id = sling.sessionID else { return }
            sling.reader.update(message, in: id, enabled: app.preferences.readsSlingshot, playback: .shared)
        }
        .onChange(of: socket.lastRun, initial: true) { _, run in
            guard let run, let id = sling.sessionID, let last = socket.messages.last, !socket.agentState.isActive else { return }
            sling.reader.ended(run.outcome, answer: last, in: id, enabled: app.preferences.readsSlingshot, playback: .shared)
        }
        .onChange(of: app.preferences.readsSlingshot) { _, enabled in
            if !enabled { sling.reader.cancel() }
        }
        .onDisappear { app.letGo(conversation) }
    }

    /// Questions about files and commands have their place in the conversation.
    private var asksInWindow: some View {
        HStack(spacing: 10) {
            Text(Copy.Screen.labelWaitingForYourAnswer).type(.macRow).foregroundStyle(HG.ink)
            Spacer(minLength: 0)
            Button(Copy.Screen.labelOpenInWindow, .outside, action: sling.openInWindow).buttonStyle(.macPill(isFilled: true))
        }
    }
}
