import AppKit
import SwiftUI

/// Keep the bottom row still while the conversation grows above it.
final class SlingshotPanel: NSPanel {
    static let radius: CGFloat = 26

    convenience init(contentViewController: NSViewController) {
        self.init(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel, .fullSizeContentView], backing: .buffered, defer: true)
        self.contentViewController = contentViewController
        isFloatingPanel = true
        isReleasedWhenClosed = false
        isMovableByWindowBackground = true
        becomesKeyOnlyIfNeeded = true
        hidesOnDeactivate = false
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .transient]
        appearance = NSAppearance(named: .darkAqua)
        backgroundColor = .clear
        isOpaque = false
        hasShadow = true
        contentViewController.view.wantsLayer = true
        contentViewController.view.layer?.cornerRadius = Self.radius
        contentViewController.view.layer?.cornerCurve = .continuous
        contentViewController.view.layer?.masksToBounds = true
    }

    override var canBecomeKey: Bool { true }

    override func setFrame(_ frame: NSRect, display: Bool) {
        var new = frame
        let resizing = new.size != self.frame.size
        if isVisible, resizing, let screen {
            new.origin.y = self.frame.minY
            new.origin = Slingshot.fit(new.origin, size: new.size, in: screen.visibleFrame)
        }
        super.setFrame(new, display: display)
        if resizing { DispatchQueue.main.async { [weak self] in self?.invalidateShadow() } }
    }
}

struct SlingshotView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Bindable var sling: Slingshot
    /// The picture book draws the same content without AppKit's input and drag surfaces.
    var still = false
    @State private var fieldHeight: CGFloat = 22
    @State private var limit = 24

    private var large: Bool { typeSize.isAccessibilitySize }
    private var bodyStyle: TypeStyle { large ? .heading : .macBody }
    private var speaking: Bool { !sling.ear.partial.isEmpty }
    private var waiting: Bool { sling.approval != nil || sling.hasQuestion }
    private var status: String {
        if sling.paused { return Copy.Slingshot.paused }
        if speaking { return Copy.Slingshot.hearing }
        if waiting || sling.missing != nil || sling.isOff || sling.setup == .choose { return Copy.Slingshot.waiting }
        if sling.isWorking { return sling.action.isEmpty ? Copy.Slingshot.thinking : Copy.Slingshot.working }
        if sling.ear.isListening { return Copy.Slingshot.listening }
        return sling.ear.isOn ? Copy.Speaking.preparingSpeech : Copy.Slingshot.micOff
    }

    private var hole: BlackHoleState {
        if waiting { return .waiting }
        if sling.isWorking { return sling.action.isEmpty ? .thinking : .running }
        return sling.ear.isListening ? .opening : .idle
    }

    private var entries: [ChatMessage] {
        sling.messages.filter { ($0.role == .assistant || $0.isFromPerson) && !$0.content.isEmpty }
    }

    var body: some View {
        Group {
            if still { surface }
            else { surface.windowLife(isPanel: true) }
        }
        .macLook()
        .clipShape(RoundedRectangle(cornerRadius: SlingshotPanel.radius, style: .continuous))
        .onChange(of: sling.text) { sling.prepare() }
        .onChange(of: sling.setup) { _, setup in
            if setup == nil && sling.session.problem == Copy.FirstStart.noWorkerToStart { sling.session.problem = nil }
        }
        .onChange(of: sling.coming) { sling.prepare() }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Copy.Slingshot.name)
    }

    private var liveStatus: String? {
        guard sling.approval == nil, sling.isWorking || !sling.action.isEmpty else { return nil }
        if !sling.action.isEmpty { return sling.action }
        if !sling.thinking.isEmpty { return sling.thinking }
        // Avoid duplicating "Thinking…" when the header already shows it.
        if status == Copy.Slingshot.thinking { return nil }
        return Copy.Slingshot.thinking
    }

    private var surface: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            quickControls
            if let approval = sling.approval, let question = ComputerQuestion(approval), let socket = sling.conversation?.socket {
                let height = max(0, sling.maxHeight - 90 - max(44, fieldHeight) - 12)
                ComputerCard(approval: approval, question: question, socket: socket,
                             onDecide: { sling.decide(approval, $0) }, compact: true, still: still,
                             issue: issue ?? sling.ear.error?.message, isReady: still)
                    .id(approval.id + approval.argumentsJSON)
                    .disabled(!sling.ready)
                    .padding(.horizontal, Space.card).padding(.bottom, Space.card)
                    .frame(height: question.kind == .app && issue == nil ? nil : height)
                    .frame(maxHeight: height)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                history
            }
            if let liveStatus {
                HStack(spacing: 7) {
                    SlingshotPulseDot(animate: !still && !reduceMotion)
                    Text(verbatim: liveStatus)
                        .type(large ? .macBar : .macNote).foregroundStyle(HG.muted)
                        .lineLimit(1).truncationMode(.tail)
                }
                .padding(.bottom, 12).padding(.horizontal, 18)
                .accessibilityElement(children: .combine)
                .accessibilityLabel(liveStatus)
                .accessibilityIdentifier("slingshot.status")
            }
            controls
        }
        .frame(width: sling.width)
        .background(HG.raised)
    }

    private var header: some View {
        HStack(spacing: 9) {
            BlackHoleView(state: hole, size: 44, framing: .open)
                .frame(width: 44, height: 44)
                .accessibilityHidden(true)
            Text(status).type(large ? .heading : .macBar).foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
                .layoutPriority(1)
            Spacer(minLength: 0)
            if sling.session.id != nil || sling.conversation != nil {
                IconButton(.outside, Copy.Screen.labelOpenInWindow, size: 16, color: HG.muted, action: sling.openInWindow)
            } else if sling.ready && !sling.session.sending, let worker = sling.worker ?? app.suggestedWorker {
                WorkerChoice(worker: worker, effort: $sling.effort, context: $sling.context, isFast: $sling.isFast,
                             openModels: { Desk.shared.openMain().showMac(.downloadedModels) }) {
                    sling.worker = $0
                }
                .frame(minWidth: 86, alignment: .trailing)
                .help(worker.modelName(models: app.chooserModels, agents: app.agents))
            }
        }
        .padding(.leading, 10).padding(.trailing, 14).padding(.top, 8).padding(.bottom, 6)
        .background { if !still { PanelGrip() } }
    }

    private var quickControls: some View {
        HStack(spacing: 8) {
            Button(action: sling.toggleStrict) {
                HStack(spacing: 5) {
                    if sling.session.changingPermissions {
                        ProgressView().controlSize(.mini)
                    } else {
                        IconView(.lock, size: 12, color: sling.isStrict ? HG.accentText : HG.muted)
                    }
                    Text(sling.isStrict ? Copy.Slingshot.strict : Copy.Slingshot.proactive)
                        .type(.macNote)
                        .foregroundStyle(sling.isStrict ? HG.accentText : HG.muted)
                }
                .padding(.horizontal, 9)
                .frame(height: 24)
                .background(sling.isStrict ? HG.accentSoft : HG.background, in: Capsule())
            }
            .buttonStyle(.plain)
            .disabled(sling.session.changingPermissions)
            .help(sling.isStrict ? Copy.Slingshot.strictHelpOn : Copy.Slingshot.strictHelpOff)
            .accessibilityLabel(Copy.Slingshot.strictPermissions)
            .accessibilityValue(sling.isStrict ? Copy.Slingshot.strict : Copy.Slingshot.proactive)
            .accessibilityIdentifier("slingshot.strict")

            Spacer(minLength: 0)

            Button(action: sling.toggleMute) {
                HStack(spacing: 5) {
                    IconView(.speak, size: 13, color: sling.isMuted ? HG.muted : HG.accentText)
                        .overlay {
                            if sling.isMuted {
                                Capsule().fill(HG.muted).frame(width: 1.5, height: 15).rotationEffect(.degrees(-45))
                            }
                        }
                    Text(sling.isMuted ? Copy.Slingshot.muted : Copy.Slingshot.soundOn)
                        .type(.macNote)
                        .foregroundStyle(sling.isMuted ? HG.muted : HG.accentText)
                }
                .padding(.horizontal, 9)
                .frame(height: 24)
                .background(sling.isMuted ? HG.background : HG.accentSoft, in: Capsule())
            }
            .buttonStyle(.plain)
            .help(sling.isMuted ? Copy.Slingshot.unmuteVoice : Copy.Slingshot.muteVoice)
            .accessibilityLabel(sling.isMuted ? Copy.Slingshot.unmuteVoice : Copy.Slingshot.muteVoice)
            .accessibilityIdentifier("slingshot.mute")
        }
        .padding(.horizontal, 14)
        .padding(.bottom, 8)
    }

    private var history: some View {
        let rows = entries
        let height = max(64, sling.maxHeight - (large ? 206 : 184))
        return ViewThatFits(in: .vertical) {
            if rows.count < 8 {
                transcript(rows).fixedSize(horizontal: false, vertical: true)
            }
            Group {
                if still {
                    transcript(rows).fixedSize(horizontal: false, vertical: true)
                        .frame(height: height, alignment: .bottom).clipped()
                } else {
                    ScrollViewReader { proxy in
                        ScrollView {
                            transcript(rows)
                            Color.clear.frame(height: 1).id("end")
                        }
                        .defaultScrollAnchor(.bottom)
                        .frame(height: height)
                        .onAppear { proxy.scrollTo("end", anchor: .bottom) }
                        .onChange(of: rows.last?.content) { proxy.scrollTo("end", anchor: .bottom) }
                        .onChange(of: sling.ear.partial) { proxy.scrollTo("end", anchor: .bottom) }
                        .onChange(of: sling.approval) { proxy.scrollTo("end", anchor: .bottom) }
                        .onChange(of: sling.notice) { proxy.scrollTo("end", anchor: .bottom) }
                        .onChange(of: issue) { proxy.scrollTo("end", anchor: .bottom) }
                        .onChange(of: sling.drafts.count) { proxy.scrollTo("end", anchor: .bottom) }
                        .transaction { if reduceMotion { $0.disablesAnimations = true } }
                    }
                }
            }
            .mask(LinearGradient(stops: [.init(color: .clear, location: 0), .init(color: .black, location: 0.06),
                                         .init(color: .black, location: 0.98), .init(color: .clear, location: 1)],
                                  startPoint: .top, endPoint: .bottom))
        }
        .frame(maxHeight: height)
        .fixedSize(horizontal: false, vertical: true)
    }

    private func transcript(_ rows: [ChatMessage]) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            if rows.count > limit {
                Button(Copy.Slingshot.earlier) { limit += 24 }.buttonStyle(.macQuiet(HG.accentText))
            }
            ForEach(rows.suffix(limit)) { message in
                line(message.content, user: message.isFromPerson)
            }
            if !sling.session.pending.isEmpty {
                line(sling.session.pending, user: true)
            }
            if speaking {
                line(sling.ear.partial, user: true)
            } else if let setup = sling.setup {
                switch setup {
                case .choose:
                    Text(Copy.FirstStart.noWorkerToStart).type(bodyStyle).foregroundStyle(HG.muted)
                    HStack(spacing: 18) {
                        Button(Copy.Agents.name) { Desk.shared.openSettings(.agents) }
                        Button { Desk.shared.openMain().showMac(.getModel) } label: {
                            Label(Copy.Models.getAModel, systemImage: "magnifyingglass")
                                .frame(maxWidth: .infinity, minHeight: 36).contentShape(Rectangle())
                        }
                        .buttonStyle(.macPill(isFilled: false, height: 36))
                    }
                    .buttonStyle(.macQuiet(HG.accentText, .macRowStrong))
                case .loading(let model):
                    MacRowText(title: model.displayName, note: ModelRowWords.stateLine(for: model))
                case .checking:
                    Text(Copy.FirstStart.loadingWork).type(bodyStyle).foregroundStyle(HG.muted)
                }
            } else if rows.isEmpty && sling.drafts.isEmpty && sling.ready && !waiting && !sling.isWorking
                        && issue == nil && sling.notice == nil && sling.ear.error == nil {
                Text(Copy.Slingshot.example).type(bodyStyle).foregroundStyle(HG.muted)
            }
            if sling.isOff || sling.missing != nil { setup }
            if waiting {
                Button(Copy.Screen.labelOpenInWindow, .outside, action: sling.openInWindow).buttonStyle(.macPill())
            }
            if let error = sling.ear.error { microphoneProblem(error) }
            ForEach(sling.drafts, id: \.self) { words in
                VStack(alignment: .leading, spacing: 4) {
                    Text(Copy.Given.failed).type(.macRowStrong).foregroundStyle(HG.muted)
                    Text(verbatim: words).type(bodyStyle).foregroundStyle(HG.ink)
                        .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                    HStack {
                        Button(Copy.Screen.labelOpenAsDraft) { sling.openDraft(words) }
                            .buttonStyle(.macQuiet(HG.accentText, .macRowStrong))
                        Spacer()
                        IconButton(.close, Copy.Screen.labelDismiss, size: 16, color: HG.muted) { sling.dismissDraft(words) }
                    }
                }
            }
            if let issue {
                Text(verbatim: issue).type(large ? .bar : .macRow).foregroundStyle(HG.bad)
            } else if let notice = sling.notice {
                Text(verbatim: notice).type(bodyStyle).foregroundStyle(HG.muted)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 18).padding(.top, 4).padding(.bottom, 18)
    }

    private func line(_ words: String, user: Bool) -> some View {
        Group {
            // The agent writes as in any conversation, with bold words, lists and code.
            if user { Text(verbatim: words).type(bodyStyle).foregroundStyle(HG.ink) } else { MessageText(text: words).equatable() }
        }
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, user ? 12 : 0)
            .padding(.vertical, user ? 7 : 0)
            .background(user ? HG.accentSoft : .clear, in: RoundedRectangle(cornerRadius: 15, style: .continuous))
            .frame(maxWidth: .infinity, alignment: user ? .trailing : .leading)
            .accessibilityLabel(user ? Copy.Slingshot.you : Copy.Slingshot.name)
            .accessibilityValue(words)
    }

    private var issue: String? {
        if sling.offline { return Copy.Slingshot.disconnected }
        let problem = sling.session.problem ?? sling.failure
        if problem == Copy.FirstStart.noWorkerToStart, sling.setup != nil { return nil }
        return problem
    }

    private func microphoneProblem(_ error: VoiceControlError) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(verbatim: error.message).type(large ? .bar : .macRow).foregroundStyle(HG.bad)
            switch error.recoveryAction {
            case .openSettings:
                Button(Copy.Speaking.openSettings, action: sling.recoverMic).buttonStyle(.macQuiet(HG.accentText))
            case .downloadLanguage:
                Button(Copy.Speaking.downloadLanguage, action: sling.recoverMic).buttonStyle(.macQuiet(HG.accentText))
            case .dismiss, .none:
                if error == .offlineSpeechUnavailable {
                    Button(Copy.Screen.labelSettings) { Desk.shared.openSettings(.voice) }.buttonStyle(.macQuiet(HG.accentText))
                }
            }
        }
    }

    @ViewBuilder private var setup: some View {
        if let missing = sling.missing, !sling.isOff {
            MacRowText(title: missing.title, note: missing.text, noteLines: nil)
            Button(Copy.Computer.allow) { sling.allow(missing) }.buttonStyle(.macPill())
        } else {
            MacRowText(title: Copy.Computer.switchName, note: sling.about?.isThere == false ? sling.about?.text ?? "" : Copy.Computer.offHere, noteLines: nil)
            Button(Copy.Screen.labelSettings) { Desk.shared.openSettings(.computer) }.buttonStyle(.macPill())
        }
    }

    private var controls: some View {
        HStack(alignment: .bottom, spacing: 8) {
            if sling.isOff || sling.missing != nil {
                Spacer(minLength: 0)
            } else {
                HStack(spacing: 4) {
                    field
                    if sling.canSend {
                        IconButton(.send, Copy.Slingshot.start, size: 17, color: HG.accentText, action: sling.submit)
                    }
                }
                .padding(.leading, 13).padding(.trailing, 6)
                .frame(minHeight: 44)
                .background(HG.background, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
                .disabled(!sling.ready)
                microphone.disabled(!sling.ready)
            }
            Button(action: sling.stop) {
                HStack(spacing: 6) {
                    IconView(.stop, size: 16, color: HG.background)
                    if !large { Text(Copy.Computer.stop).type(.macRowStrong).foregroundStyle(HG.background) }
                }
                .padding(.horizontal, 13).frame(minWidth: 44, minHeight: 44)
                .background(HG.bad, in: Capsule())
            }
            .buttonStyle(.plain)
            .accessibilityLabel(Copy.Slingshot.stop)
            .accessibilityIdentifier("slingshot.stop")
        }
        .padding(.horizontal, 12).padding(.bottom, 12)
    }

    private var field: some View {
        Group {
            if still {
                Color.clear
            } else {
                MessageField(
                    text: $sling.text, height: $fieldHeight, maxHeight: 68, style: bodyStyle,
                    label: waiting ? Copy.Slingshot.draft : Copy.Slingshot.type,
                    focusRequest: -1, onSend: sling.submit, onPictures: { _ in },
                    onFiles: { sling.text += $0.map(\.path).joined(separator: " ") }
                )
            }
        }
        .frame(height: fieldHeight)
        .overlay(alignment: .leading) {
            if sling.text.isEmpty {
                Text(waiting ? Copy.Slingshot.draft : Copy.Slingshot.type).type(large ? .bar : .macRow)
                    .lineLimit(1).foregroundStyle(HG.dim).allowsHitTesting(false).accessibilityHidden(true)
            }
        }
    }

    private var microphone: some View {
        let on = sling.ear.isOn
        return Button(action: sling.toggleMic) {
            IconView(.dictate, size: 22, color: on ? HG.accentText : HG.muted)
                .overlay {
                    if !on { Capsule().fill(HG.muted).frame(width: 2, height: 24).rotationEffect(.degrees(-45)) }
                }
                .frame(width: 44, height: 44)
                .background(on ? HG.accentSoft : HG.background, in: Circle())
        }
        .buttonStyle(.plain)
        .help(on ? Copy.Slingshot.mute : Copy.Slingshot.micOn)
        .accessibilityLabel(on ? Copy.Slingshot.mute : Copy.Slingshot.micOn)
        .accessibilityIdentifier("slingshot.mic")
    }
}

private struct SlingshotPulseDot: View {
    let animate: Bool
    @State private var dim = false

    var body: some View {
        Circle()
            .fill(HG.accentText)
            .frame(width: 7, height: 7)
            .opacity(animate && dim ? 0.3 : 1)
            .accessibilityHidden(true)
            .onAppear {
                guard animate else { return }
                withAnimation(.easeInOut(duration: 0.9).repeatForever(autoreverses: true)) {
                    dim = true
                }
            }
    }
}

private struct PanelGrip: NSViewRepresentable {
    func makeNSView(context: Context) -> NSView { Grip() }
    func updateNSView(_ view: NSView, context: Context) {}
    private final class Grip: NSView {
        override var mouseDownCanMoveWindow: Bool { true }
        override func mouseDown(with event: NSEvent) { window?.performDrag(with: event) }
    }
}
