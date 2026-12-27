import SwiftUI

/// Reads an answer, the summary of the changes or the morning report aloud. It stays lit while it does.
struct ReadAloudButton: View {
    let title: String
    let isReading: Bool
    let isPreparing: Bool
    let action: () -> Void

    var body: some View {
        let active = isReading || isPreparing
        HStack(spacing: 4) {
            IconButton(.speak, active ? Copy.Speaking.stopReading : title, isActive: active, action: action)
            if active, MacVoices.shared.isOffering {
                Button(Copy.Voices.better) { Desk.shared.openSettings(.voice) }.buttonStyle(.macQuiet())
            }
        }
    }
}

/// Reusable morning-report `Read aloud` hook for `MacView` (and later `g7`).
/// Renders nothing when no report is available yet.
struct MorningReportReadAloudButton: View {
    let model: MorningReportAudioModel

    var body: some View {
        if model.canReadAloud {
            ReadAloudButton(
                title: Copy.Speaking.readAloud,
                isReading: model.isReading,
                isPreparing: model.isPreparing
            ) {
                model.toggleReadAloud()
            }
        }
    }
}

/// Hold-to-speak or tap-to-toggle dictation control with an optional mode switcher
/// keeping `Record audio` disabled whenever the active model cannot listen to audio.
struct VoiceMicControl: View {
    @Bindable var voice: VoiceControlsModel
    let source: DictationSource?
    @Binding var currentDraft: String
    let acceptsAudio: Bool
    let isImportedPhoneSession: Bool
    var showModeMenu = true
    /// Behind something else it only waits, so it does not turn gray.
    var isInFront = true

    @State private var isPressed = false
    @GestureState private var pressing = false

    private var canRecordAudio: Bool {
        VoiceControlState.canRecordAudio(
            acceptsAudio: acceptsAudio,
            isImportedPhoneSession: isImportedPhoneSession
        )
    }

    private var activeLabel: String {
        if voice.isBusy { return Copy.Speaking.stop }
        return voice.state.mode == .recordAudio ? Copy.Speaking.modeRecordAudio : Copy.Speaking.dictate
    }

    /// While it takes words in, not while it gets ready.
    private var isListening: Bool {
        switch voice.state.phase {
        case .listening, .recording: return true
        default: return false
        }
    }

    /// Its name and keys, then how it is used.
    private var pointerNote: String {
        let name = voice.isBusy || voice.state.mode == .recordAudio ? activeLabel : "\(activeLabel) (\(AppCommand.dictate.keys))"
        return name + "\n" + (voice.state.mode == .recordAudio ? Copy.Speaking.audioClipNote : Copy.Speaking.holdHint)
    }

    var body: some View {
        HStack(spacing: 0) {
            MicView(records: voice.state.mode == .recordAudio, isListening: isListening)
                .modifier(IconPlace(isActive: voice.isBusy, isPressed: isPressed, isRound: true))
                .gesture(
                    DragGesture(minimumDistance: 0)
                        .updating($pressing) { _, pressed, _ in pressed = true }
                        .onChanged { _ in
                            guard !isPressed else { return }
                            isPressed = true
                            voice.micPressDown(
                                source: source,
                                currentDraft: { currentDraft },
                                onDraftChange: { currentDraft = $0 },
                                acceptsAudio: acceptsAudio,
                                isImportedPhoneSession: isImportedPhoneSession
                            )
                        }
                        .onEnded { _ in
                            isPressed = false
                            voice.micPressUp(
                                source: source,
                                currentDraft: { currentDraft },
                                onDraftChange: { currentDraft = $0 },
                                acceptsAudio: acceptsAudio,
                                isImportedPhoneSession: isImportedPhoneSession
                            )
                        }
                )
                .onChange(of: pressing) { _, down in
                    if !down && isPressed {
                        isPressed = false
                        voice.cancelAll()
                    }
                }
                .tip(pointerNote)
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(activeLabel)
                .accessibilityHint(voice.state.mode == .recordAudio ? Copy.Speaking.audioClipNote : Copy.Speaking.holdHint)
                .accessibilityAddTraits(.isButton)
                .accessibilityAction {
                    guard isInFront else { return }
                    voice.toggleMic(
                        source: source,
                        currentDraft: { currentDraft },
                        onDraftChange: { currentDraft = $0 },
                        acceptsAudio: acceptsAudio,
                        isImportedPhoneSession: isImportedPhoneSession
                    )
                }

            if showModeMenu {
                Menu {
                    Toggle(
                        Copy.Speaking.modeDictate,
                        isOn: Binding(
                            get: { voice.state.mode == .dictate },
                            set: { on in
                                guard on else { return }
                                _ = voice.setMode(
                                    .dictate,
                                    acceptsAudio: acceptsAudio,
                                    isImportedPhoneSession: isImportedPhoneSession
                                )
                            }
                        )
                    )
                    Toggle(
                        Copy.Speaking.modeRecordAudio,
                        isOn: Binding(
                            get: { voice.state.mode == .recordAudio },
                            set: { on in
                                guard on else { return }
                                _ = voice.setMode(
                                    .recordAudio,
                                    acceptsAudio: acceptsAudio,
                                    isImportedPhoneSession: isImportedPhoneSession
                                )
                            }
                        )
                    )
                    .disabled(!canRecordAudio)
                    if !canRecordAudio {
                        Text(isImportedPhoneSession ? Copy.Speaking.importedPhoneNote : Copy.Speaking.audioUnsupported)
                    }
                } label: {
                    Chevron(direction: .down, width: 7, lineWidth: 1.3)
                        .foregroundStyle(HG.dim)
                        .frame(width: 18, height: 28)
                        .contentShape(Rectangle())
                        .menuName(Copy.Speaking.micMode)
                }
                .disabled(voice.isBusy || isPressed)
                .menuStyle(.button)
                .buttonStyle(.plain)
                .menuIndicator(.hidden)
                .fixedSize()
                .help(canRecordAudio ? Copy.Speaking.modeRecordAudio : Copy.Speaking.audioUnsupported)
                .accessibilityLabel(Copy.Speaking.micMode)
                .accessibilityValue(voice.state.mode == .dictate ? Copy.Speaking.modeDictate : Copy.Speaking.modeRecordAudio)
            }
        }
        .fixedSize()
        .allowsHitTesting(isInFront)
    }
}

/// Inline status, live draft preview, error recovery, and `Undo cleanup` row inside `MessageBox`.
struct VoiceStatusRow: View {
    @Bindable var voice: VoiceControlsModel
    @Binding var currentDraft: String
    let acceptsAudio: Bool

    var body: some View {
        switch voice.state.phase {
        case let .preparing(text):
            HStack(spacing: 10) {
                StatusMark(kind: .working, size: 12)
                Text(text)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .frame(maxWidth: .infinity, alignment: .leading)
                IconButton(.close, Copy.Docs.cancel, size: Sized.iconSmall) { voice.cancelAll() }
            }
        case .listening:
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 10) {
                    StatusMark(kind: .working, size: 12)
                    Text(voice.state.phase.statusText ?? Copy.Speaking.listening)
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    stop
                }
                if !voice.livePartialTranscript.isEmpty {
                    Text(verbatim: voice.livePartialTranscript)
                        .type(.macNote)
                        .foregroundStyle(HG.dim)
                        .lineLimit(2)
                        .truncationMode(.head)
                }
            }
        case .recording:
            HStack(spacing: 10) {
                StatusMark(kind: .working, size: 12)
                Text(voice.state.phase.statusText ?? Copy.Speaking.recordingAudio)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .frame(maxWidth: .infinity, alignment: .leading)
                stop
            }
        case let .failed(error):
            errorRow(error)
        case .reading:
            HStack(spacing: 10) {
                StatusMark(kind: .working, size: 12)
                Text(Copy.Speaking.readingAloud)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        case .idle:
            if voice.state.canUndoCleanup {
                HStack(spacing: 12) {
                    Spacer(minLength: 0)
                    Button(Copy.Speaking.undoCleanup, .undo) {
                        _ = voice.undoCleanup(currentDraft: currentDraft) { currentDraft = $0 }
                    }
                    .buttonStyle(.macQuiet(HG.accentText, .macNote, height: 22))
                }
            }
        }
    }

    private var stop: some View {
        IconButton(.stop, Copy.Speaking.stop, size: Sized.iconSmall) { voice.stopActiveCapture(acceptsAudio: acceptsAudio) }
    }

    @ViewBuilder
    private func errorRow(_ error: VoiceControlError) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            ProblemLine(text: error.message) { voice.dismissError() }
            switch error.recoveryAction {
            case .openSettings:
                Button(Copy.Speaking.openSettings) { voice.openRecoverySettings() }
                    .buttonStyle(.macQuiet(HG.accentText, .macNote, height: 22))
            case .downloadLanguage:
                HStack(spacing: 14) {
                    if voice.supportsLanguageDownload {
                        Button(Copy.Speaking.downloadLanguage) {
                            Task { await voice.downloadMissingLanguage() }
                        }
                        .buttonStyle(.macQuiet(HG.accentText, .macNote, height: 22))
                    }
                    Button(Copy.Speaking.openSettings) { voice.openRecoverySettings() }
                        .buttonStyle(.macQuiet(HG.muted, .macNote, height: 22))
                }
            case .dismiss, nil:
                EmptyView()
            }
        }
    }
}

/// Quiet row displaying an attached recorded audio clip inside `MessageBox`.
struct AudioClipRow: View {
    @Bindable var voice: VoiceControlsModel
    let acceptsAudio: Bool

    var body: some View {
        if let clip = voice.state.attachedClip {
            let unsupported = voice.state.isAttachedClipUnsupported(acceptsAudio: acceptsAudio)
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 10) {
                    Text(
                        "\(Copy.Speaking.audioClipNote), \(VoiceControlState.formattedDuration(clip.durationSeconds)), \(WindowCapturePolicy.formatByteCount(clip.sizeBytes))"
                    )
                    .type(.macNote)
                    .foregroundStyle(unsupported ? HG.bad : HG.muted)
                    .lineLimit(2)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    IconButton(.close, Copy.Speaking.removeClip, size: Sized.iconSmall) { voice.removeClip() }
                        .accessibilityHint(Copy.Speaking.removeClipHint)
                }
                if unsupported {
                    Text(Copy.Speaking.audioUnsupported)
                        .type(.macNote)
                        .foregroundStyle(HG.bad)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .padding(.bottom, 4)
            .overlay(alignment: .bottom) { Rule() }
        }
    }
}
