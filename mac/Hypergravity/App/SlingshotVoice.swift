import Foundation

/// Release and the final transcript can arrive in either order.
@MainActor
final class SlingshotHold {
    private let voice: VoiceControlsModel
    private var pending: Task<Void, Never>?
    private var generation = 0
    private var released = false
    private var words: String?
    private var send: ((String) -> Void)?

    init(_ voice: VoiceControlsModel) { self.voice = voice }

    func press(
        after delay: Duration = .seconds(MicGesture.holdThreshold), ready: @escaping () -> Bool,
        onHold: @escaping () -> Void = {}, send: @escaping (String) -> Void
    ) {
        guard pending == nil, !voice.isBusy else { return }
        generation &+= 1
        let ticket = generation
        words = nil
        released = false
        self.send = send
        pending = Task { [weak self] in
            try? await Task.sleep(for: delay)
            guard let self, !Task.isCancelled, ready(), !voice.isBusy else { return }
            pending = nil
            onHold()
            let began = await voice.startDictation(
                origin: .userDictateHold, source: .project(path: nil, workspaceName: nil), currentDraft: { "" }
            ) { [weak self] text in
                self?.words = text
                self?.finish()
            }
            if !began, generation == ticket { cancel() }
        }
    }

    func release() {
        guard send != nil, !released else { return }
        if let pending {
            pending.cancel()
            self.pending = nil
            send = nil
            return
        }
        released = true
        voice.stopDictation()
        finish()
    }

    private func finish() {
        guard released, let words, let send else { return }
        cancel()
        if !words.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { send(words) }
    }

    func cancel() {
        generation &+= 1
        pending?.cancel()
        pending = nil
        send = nil
        words = nil
        voice.cancelAll()
    }
}

/// Read a new answer once, only for the task sent from this panel.
@MainActor
struct SlingshotReader {
    private var waiting = false
    private var previous: String?

    mutating func begin(after previous: String?) {
        self.previous = previous
        waiting = true
    }

    mutating func cancel() { waiting = false }

    mutating func ended(_ outcome: RunOutcome, answer: ChatMessage, in session: String, enabled: Bool, playback: SpeechPlayback) {
        guard waiting, answer.sessionID == session, answer.id != previous else { return }
        waiting = false
        guard enabled, outcome == .completed, !playback.isActive, answer.role == .assistant,
              answer.toolCalls.isEmpty, !answer.content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        playback.toggleAnswer(answer.content, sessionID: session, onlyHere: true)
    }
}
