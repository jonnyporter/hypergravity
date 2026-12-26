import SwiftUI

/// The same status and recovery controls in both message boxes.
struct VoiceStatusStrip: View {
    let voice: VoiceControlsModel
    @Binding var draft: String
    let acceptsAudio: Bool
    let source: DictationSource
    var imported = false
    /// A conversation on this iPhone alone: no words are asked from the Mac.
    var local = false

    @EnvironmentObject private var app: AppState
    @Environment(\.scenePhase) private var phase

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            if imported {
                Text(Copy.Speaking.importedPhoneNote).type(.label).foregroundStyle(HG.muted)
            }
            if let clip = voice.state.attachedClip {
                HStack {
                    Text(Copy.Phrase.audioClip("\(Copy.Speaking.audioClipNote)", "\(VoiceControlState.formattedDuration(clip.durationSeconds))"))
                        .type(.label).foregroundStyle(HG.muted)
                    Spacer()
                    Button(Copy.Speaking.removeClip) { voice.removeClip() }.buttonStyle(.quiet(HG.muted, .label))
                }
                if !acceptsAudio { WorkProblem(text: Copy.Speaking.audioUnsupported) }
            }
            if let error = voice.state.error {
                NoticeLine(text: error.message, isProblem: true) { voice.dismissError() }
                if error.recoveryAction == .openSettings || isMissingLanguage {
                    HStack(spacing: 16) {
                        if isMissingLanguage && voice.supportsLanguageDownload {
                            Button(Copy.Speaking.downloadLanguage) { Task { await voice.downloadMissingLanguage() } }
                        }
                        Button(Copy.Speaking.openSettings) { voice.openRecoverySettings() }
                    }
                    .buttonStyle(.quiet(HG.muted, .label))
                }
            } else if let status = voice.state.phase.statusText {
                HStack {
                    StatusMark(kind: .working, size: 12)
                    Text(status).type(.label).foregroundStyle(HG.ink)
                    Spacer()
                    Button(Copy.Speaking.stop) { voice.stopActiveCapture() }
                        .buttonStyle(.quiet(HG.bad, .label))
                }
                if !voice.livePartialTranscript.isEmpty {
                    Text(verbatim: voice.livePartialTranscript).type(.label).foregroundStyle(HG.muted)
                        .lineLimit(2).truncationMode(.head)
                }
            } else if VoiceComposerPolicy.canUndoCleanup(receipt: voice.state.lastCleanup, currentDraft: draft) {
                Button(Copy.Speaking.undoCleanup) {
                    _ = voice.undoCleanup(currentDraft: draft) { draft = $0 }
                }.buttonStyle(.quiet(HG.muted, .label))
            }
        }
        .onAppear {
            voice.attachPlaybackListener()
            sync()
        }
        .onChange(of: draft) { _, value in voice.syncDraftChange(value) }
        .onChange(of: acceptsAudio) { _, _ in sync() }
        .onChange(of: imported) { _, _ in sync() }
        .onChange(of: source.identityKey) { _, _ in voice.cancelAll() }
        .onChange(of: phase) { _, value in if value != .active { voice.cancelAll() } }
        .onDisappear { voice.detach() }
        .onChange(of: app.pairingGeneration) { _, _ in voice.cancelAll() }
        .task(id: "\(app.pairingGeneration)|\(source.fallbackKey)") {
            voice.updateSystem(.live(client: local ? nil : app.apiClient))
            if !imported && !local { await voice.loadDictionary(for: source) }
        }
    }

    private var isMissingLanguage: Bool {
        if case .missingLanguage = voice.state.error { return true }
        return false
    }

    private func sync() {
        voice.syncCapabilities(acceptsAudio: acceptsAudio, isImportedPhoneSession: imported)
    }
}

struct VoiceMicControls: View {
    let voice: VoiceControlsModel
    @Binding var draft: String
    let acceptsAudio: Bool
    let source: DictationSource
    var imported = false
    @State private var down = false
    @GestureState private var pressing = false

    private var recording: Bool { voice.state.mode == .recordAudio }

    var body: some View {
        HStack(spacing: 0) {
            MicMark()
                .stroke(voice.isBusy ? HG.bad : HG.muted, style: StrokeStyle(lineWidth: 1.5, lineCap: .round))
                .frame(width: 14, height: 18)
                .frame(width: 44, height: 44)
                .contentShape(Rectangle())
                .gesture(DragGesture(minimumDistance: 0)
                    .updating($pressing) { _, value, _ in value = true }
                    .onChanged { _ in
                        guard !down else { return }
                        down = true
                        voice.micPressDown(source: source, currentDraft: { draft }, onDraftChange: { draft = $0 },
                                           acceptsAudio: acceptsAudio, isImportedPhoneSession: imported)
                    }
                    .onEnded { _ in
                        down = false
                        voice.micPressUp(source: source, currentDraft: { draft }, onDraftChange: { draft = $0 },
                                         acceptsAudio: acceptsAudio, isImportedPhoneSession: imported)
                    })
                .onChange(of: pressing) { _, active in
                    if !active && down {
                        down = false
                        voice.cancelAll()
                    }
                }
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(voice.isBusy ? Copy.Speaking.stop : recording ? Copy.Speaking.modeRecordAudio : Copy.Speaking.dictate)
                .accessibilityAddTraits(.isButton)
                .accessibilityHint(recording ? Copy.Speaking.audioClipNote : Copy.Speaking.holdHint)
                .accessibilityAction {
                    voice.toggleMic(source: source, currentDraft: { draft }, onDraftChange: { draft = $0 },
                                    acceptsAudio: acceptsAudio, isImportedPhoneSession: imported)
                }
                .disabled(recording && voice.state.attachedClip != nil)
                .accessibilityActions {
                    if hasModes {
                        ForEach(MicMode.allCases, id: \.rawValue) { mode in
                            Button(mode.title) { choose(mode) }
                        }
                    }
                }

            // Holding the microphone speaks, so the choice keeps its own arrow, where there is one.
            if hasModes { Menu {
                ForEach(MicMode.allCases, id: \.rawValue) { mode in
                    Button(mode.title) { choose(mode) }
                    .disabled(mode == .recordAudio && !acceptsAudio)
                }
            } label: {
                Group {
                    if recording {
                        Text(Copy.Speaking.modeRecordAudio).type(.label).foregroundStyle(HG.ink)
                    } else {
                        Chevron(direction: .down, width: 7, lineWidth: 1.5).foregroundStyle(HG.muted)
                    }
                }.frame(minWidth: 44, minHeight: 44)
            }
            .disabled(voice.isBusy || down)
            .accessibilityLabel(Copy.Speaking.micMode)
            .accessibilityValue(voice.state.mode.title)
            }
        }
        .disabled(imported)
    }

    /// A model that cannot hear leaves only speaking to type.
    private var hasModes: Bool { acceptsAudio || recording }

    private func choose(_ mode: MicMode) {
        voice.setMode(mode, acceptsAudio: acceptsAudio, isImportedPhoneSession: imported)
    }
}

struct ReadAloudControl: View {
    let target: SpeechPlayback.Target
    var title = Copy.Speaking.readAloud
    let action: () -> Void
    private var playback: SpeechPlayback { .shared }

    var body: some View {
        let active = playback.isReading(target)
        Button(active ? Copy.Speaking.stopReading : title, action: action)
            .buttonStyle(.quiet(active ? HG.accentText : HG.muted, .label, alignment: .leading))
            .accessibilityHint(title == Copy.Speaking.readSummary ? Copy.Speaking.readSummaryHint : Copy.Speaking.readAloudHint)
            .onDisappear { if playback.isReading(target) { playback.stop() } }
    }
}

private struct MicMark: Shape {
    func path(in rect: CGRect) -> Path {
        let w = rect.width, h = rect.height
        var path = Path()
        let capsule = CGRect(x: w * 0.28, y: h * 0.04, width: w * 0.44, height: h * 0.54)
        path.addRoundedRect(in: capsule, cornerSize: CGSize(width: capsule.width / 2, height: capsule.width / 2))
        var arc = Path()
        arc.addArc(
            center: CGPoint(x: w * 0.5, y: h * 0.44),
            radius: w * 0.36,
            startAngle: .degrees(10),
            endAngle: .degrees(170),
            clockwise: false
        )
        path.addPath(arc)
        let stemTop = h * 0.44 + w * 0.36
        path.move(to: CGPoint(x: w * 0.5, y: stemTop))
        path.addLine(to: CGPoint(x: w * 0.5, y: h * 0.96))
        path.move(to: CGPoint(x: w * 0.28, y: h * 0.96))
        path.addLine(to: CGPoint(x: w * 0.72, y: h * 0.96))
        return path
    }
}
