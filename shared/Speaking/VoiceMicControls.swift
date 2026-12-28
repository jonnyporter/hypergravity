import SwiftUI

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
