import AppKit
import Observation
import SwiftUI

/// One question from any app. It runs as an ordinary session in the mode Ask, which reads
/// files and changes nothing.
@MainActor
@Observable
final class QuickQuestion {
    let app: AppModel
    var text = MessageDrafts.shared["quick:question"]?.text ?? "" {
        didSet { MessageDrafts.shared.put("quick:question", text) }
    }
    private(set) var sessionID: String?
    private(set) var isStarting = false
    private(set) var focusRequest = 0

    @ObservationIgnored private var panel: NSPanel?
    @ObservationIgnored private lazy var key = HotKey { [weak self] in self?.toggle() }

    init(app: AppModel) { self.app = app }

    /// Follows the setting.
    func follow() {
        let choice = withObservationTracking {
            app.preferences.hasQuickQuestion ? app.preferences.quickQuestionKey : nil
        } onChange: { [weak self] in
            Task { @MainActor in self?.follow() }
        }
        #if HG_TESTING
        _ = choice
        #else
        if !key.set(choice) { app.problem = Copy.Screen.labelAnotherAppUsesChooseAnotherShortcutFor("\(choice?.text ?? "this shortcut")") }
        #endif
    }

    func toggle() { panel?.isVisible == true ? close() : open() }

    func open() {
        // An answer that is still being written stays. Otherwise it starts over.
        if let id = sessionID, app.session(id)?.isActive != true { sessionID = nil }
        let panel = panel ?? makePanel()
        self.panel = panel
        if let screen = NSScreen.main?.visibleFrame {
            panel.setFrameTopLeftPoint(NSPoint(x: screen.midX - panel.frame.width / 2, y: screen.maxY - screen.height * 0.2))
        }
        #if HG_TESTING
        Driver.show(panel)
        #else
        panel.makeKeyAndOrderFront(nil)
        #endif
        focusRequest += 1
    }

    func close() { panel?.orderOut(nil) }

    private func makePanel() -> NSPanel {
        let host = NSHostingController(rootView: QuickView(quick: self).environment(app).appLanguage())
        host.sizingOptions = [.preferredContentSize]
        host.safeAreaRegions = []
        let panel = FloatingPanel(contentViewController: host)
        panel.level = .floating
        panel.setContentSize(host.view.fittingSize)
        return panel
    }

    func send() {
        let question = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !question.isEmpty, !isStarting else { return }
        if let sessionID, let conversation = app.conversation(sessionID) {
            text = ""
            conversation.draft = question
            Task { await conversation.send() }
            return
        }
        isStarting = true
        Task {
            defer { isStarting = false }
            var new = NewSession()
            new.text = question
            new.folder = ConversationDisplay.questionFolder
            new.mode = .ask
            new.sandbox = .readOnly
            new.effort = .low
            guard let id = await app.startSession(new, isQuick: true) else { return }
            if text.trimmingCharacters(in: .whitespacesAndNewlines) == question { text = "" }
            sessionID = id
        }
    }

    func openInWindow() {
        guard let sessionID else { return }
        close()
        Desk.shared.show(sessionID)
    }
}

struct QuickView: View {
    @Environment(AppModel.self) private var app
    let quick: QuickQuestion
    @State private var fieldHeight: CGFloat = 20

    private var prompt: String { quick.sessionID == nil ? Copy.Screen.labelAskAQuestion : Copy.Screen.labelFollowUp }

    var body: some View {
        @Bindable var quick = quick
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 14) {
                MessageField(
                    text: $quick.text,
                    height: $fieldHeight,
                    maxHeight: 120,
                    label: prompt,
                    focusRequest: quick.focusRequest,
                    onSend: quick.send,
                    onPictures: { _ in },
                    onFiles: { files in
                        quick.text += files.map { DroppedFiles.name($0.path, in: quick.sessionID.flatMap(app.session)?.workspacePath) }.joined(separator: " ") + " "
                    }
                )
                .frame(height: fieldHeight)
                .overlay(alignment: .topLeading) {
                    if quick.text.isEmpty {
                        Text(prompt).type(.macBody).foregroundStyle(HG.dim).allowsHitTesting(false).accessibilityHidden(true)
                    }
                }
                if quick.isStarting { StatusMark(kind: .working, size: 14) }
            }
            .padding(.horizontal, 22)
            .padding(.vertical, 18)
            if let problem = app.problem {
                ProblemLine(text: problem) { app.problem = nil }.padding(.horizontal, 22).padding(.bottom, 16)
            }
            if let id = quick.sessionID, let conversation = app.conversation(id) {
                Rule()
                QuickAnswer(conversation: conversation, socket: conversation.socket)
                Rule()
            }
            HStack {
                if let folder = quick.sessionID.flatMap(app.session)?.workspacePath {
                    Text(Copy.Screen.labelInMakesNoChanges("\(PathWords.name(folder))")).type(.macNote).foregroundStyle(HG.dim)
                } else {
                    Text(Copy.Screen.labelMakesNoChanges).type(.macNote).foregroundStyle(HG.dim)
                }
                Spacer()
                if quick.sessionID != nil {
                    Button(Copy.Screen.labelOpenInWindow, .outside, action: quick.openInWindow).buttonStyle(.macQuiet())
                }
            }
            .padding(.horizontal, 22)
            .frame(height: 38)
        }
        .frame(width: 620)
        .background(HG.raised)
        .windowLife(isPanel: true)
        .macLook()
        .onExitCommand(perform: quick.close)
    }
}

/// The last answer, as it is written.
private struct QuickAnswer: View {
    @Environment(AppModel.self) private var app
    let conversation: Conversation
    @ObservedObject var socket: SessionSocket
    @State private var height: CGFloat = 0

    private var answer: String { socket.messages.last { $0.role == .assistant && !$0.content.isEmpty }?.content ?? "" }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                if answer.isEmpty || socket.agentState != .streaming, socket.agentState.isActive {
                    HStack(spacing: 10) {
                        StatusMark(kind: .working, size: 14)
                        Text(Copy.Screen.labelWorking).type(.macRow).foregroundStyle(HG.muted)
                    }
                }
                if !answer.isEmpty { MessageText(text: answer).equatable().opensFiles(nil) }
                if let error = socket.problem ?? socket.lastRun?.detail { Text(error).type(.macRow).foregroundStyle(HG.bad) }
            }
            .padding(22)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background {
                GeometryReader { proxy in
                    Color.clear.preference(key: AnswerHeight.self, value: proxy.size.height)
                }
            }
        }
        .frame(height: min(max(height, 60), 420))
        .defaultScrollAnchor(.bottom)
        .onPreferenceChange(AnswerHeight.self) { height = $0 }
        .onAppear { app.hold(conversation) }
        .onDisappear { app.letGo(conversation) }
    }
}

private struct AnswerHeight: PreferenceKey {
    static let defaultValue: CGFloat = 0
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) { value = max(value, nextValue()) }
}
