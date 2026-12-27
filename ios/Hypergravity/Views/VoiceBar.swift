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
                    IconButton(.close, Copy.Speaking.removeClip, size: Sized.iconSmall) { voice.removeClip() }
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
                    IconButton(.stop, Copy.Speaking.stop, size: Sized.iconSmall) { voice.stopActiveCapture() }
                }
                if !voice.livePartialTranscript.isEmpty {
                    Text(verbatim: voice.livePartialTranscript).type(.label).foregroundStyle(HG.muted)
                        .lineLimit(2).truncationMode(.head)
                }
            } else if VoiceComposerPolicy.canUndoCleanup(receipt: voice.state.lastCleanup, currentDraft: draft) {
                Button(Copy.Speaking.undoCleanup, .undo) {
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
            MicView(records: recording, isListening: isListening)
                .modifier(IconPlace(isActive: voice.isBusy, isPressed: down, isRound: true))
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
                Chevron(direction: .down, width: 7, lineWidth: 1.5).foregroundStyle(HG.muted)
                    .frame(minWidth: 44, minHeight: 44)
                    .contentShape(Rectangle())
            }
            .disabled(voice.isBusy || down)
            .accessibilityLabel(Copy.Speaking.micMode)
            .accessibilityValue(voice.state.mode.title)
            }
        }
        .disabled(imported)
    }

    private var isListening: Bool {
        switch voice.state.phase {
        case .listening, .recording: return true
        default: return false
        }
    }

    /// A model that cannot hear leaves only speaking to type.
    private var hasModes: Bool { acceptsAudio || recording }

    private func choose(_ mode: MicMode) {
        voice.setMode(mode, acceptsAudio: acceptsAudio, isImportedPhoneSession: imported)
    }
}

struct ReadAloudControl: View {
    let target: SpeechPlayback.Target
    /// What it reads, where that is not what stands above it.
    var title: String?
    /// A conversation on this iPhone alone, which the voices of the Mac never read.
    var isLocal = false
    let action: () -> Void
    @EnvironmentObject private var navigator: Navigator
    private var playback: SpeechPlayback { .shared }

    var body: some View {
        let active = playback.isReading(target)
        HStack(spacing: 4) {
            Group {
                if let title {
                    Button(action: action) { IconLabel(icon: .speak, title: active ? Copy.Speaking.stopReading : title, size: Sized.iconSmall) }
                        .buttonStyle(.quiet(active ? HG.accentText : HG.muted, .label, alignment: .leading))
                } else {
                    IconButton(.speak, active ? Copy.Speaking.stopReading : Copy.Speaking.readAloud, isActive: active, action: action)
                }
            }
            .accessibilityHint(title == nil ? Copy.Speaking.readAloudHint : Copy.Speaking.readSummaryHint)
            if active, !isLocal, MacVoices.shared.isOffering {
                Button(Copy.Voices.better) { navigator.open(.voice) }.buttonStyle(.quiet(HG.muted, .label))
            }
        }
        .onDisappear { if playback.isReading(target) { playback.stop() } }
    }
}
