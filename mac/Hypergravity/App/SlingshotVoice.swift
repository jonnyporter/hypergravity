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

/// The wire sends revisions of one message. Only enqueue newly completed sentences.
@MainActor
final class SlingshotReader {
    private let now: () -> TimeInterval
    private var waiting = false
    private var asking = false
    private var previous: String?
    private var message: String?
    private var spoken = 0
    private var lastContent = ""
    private var queue: [String] = []
    private var playing: SpeechPlayback?
    private var recent = ""
    private var endedAt = -Double.infinity

    init(now: @escaping () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }) {
        self.now = now
    }

    func connect(_ ear: SlingshotEar) {
        ear.talks = { [weak self] in self?.interrupt() }
        ear.isEcho = { [weak self] words in self?.repeats(words) == true }
    }

    func begin(after previous: String?) {
        cancel()
        self.previous = previous
        waiting = true
    }

    func cancel() {
        asking = false
        waiting = false
        message = nil
        lastContent = ""
        queue.removeAll()
        playing?.stop()
    }

    func interrupt() {
        guard let playing else { return }
        if asking { playing.stop() }
        else { cancel() }
    }

    func repeats(_ transcript: String) -> Bool {
        guard playing != nil || now() - endedAt < 2 else { return false }
        let words = SlingshotPause.words(transcript)
        guard !words.isEmpty else { return false }
        if ["zh", "ja"].contains(AppLanguage.current) { return recent.contains(words) }
        return " \(recent) ".contains(" \(words) ") || isMisheard(words)
    }

    /// The microphone can hear the reading a little wrong. Three words out of four in the same order are still the reading.
    private func isMisheard(_ words: String) -> Bool {
        let heard = words.split(separator: " "), said = recent.split(separator: " ").suffix(30)
        guard heard.count >= 4, heard.count <= said.count + 4 else { return false }
        var row = Array(repeating: 0, count: heard.count + 1)
        for word in said {
            var before = 0
            for i in heard.indices {
                let above = row[i + 1]
                row[i + 1] = word == heard[i] ? before + 1 : max(above, row[i])
                before = above
            }
        }
        return row[heard.count] * 4 >= heard.count * 3
    }

    func forget() {
        cancel()
        recent = ""
        endedAt = -.infinity
    }

    func update(_ answer: ChatMessage, in session: String, enabled: Bool, playback: SpeechPlayback, final: Bool = false) {
        guard waiting, answer.sessionID == session, answer.id != previous, answer.role == .assistant,
              answer.toolCalls.isEmpty else { return }
        if final { waiting = false }
        guard enabled else { return }
        let content = String(answer.content.prefix(4096))
        if message != answer.id {
            spoken = 0
            message = answer.id
        } else if !final, content == lastContent {
            return
        }
        lastContent = content
        let sentences = SpeechScript.liveSentences(answer.content, final: final)
        guard sentences.count > spoken else { return }
        queue.append(contentsOf: sentences.dropFirst(spoken).prefix(max(0, 12 - queue.count)))
        spoken = sentences.count
        next(in: session, playback: playback)
    }

    func ended(_ outcome: RunOutcome, answer: ChatMessage, in session: String, enabled: Bool, playback: SpeechPlayback) {
        guard outcome == .completed else { return cancel() }
        update(answer, in: session, enabled: enabled, playback: playback, final: true)
    }

    func question(_ words: String, in session: String, playback: SpeechPlayback) {
        queue.removeAll()
        playing?.stop()
        queue = SpeechScript.liveSentences(words, final: true)
        asking = !queue.isEmpty
        next(in: session, playback: playback)
    }

    private func next(in session: String, playback: SpeechPlayback) {
        guard playing == nil, !queue.isEmpty else { return }
        let sentence = queue.removeFirst()
        guard playback.playSentence(sentence, in: session, ended: { [weak self, weak playback] finished in
            guard let self, let playback else { return }
            self.playing = nil
            self.endedAt = self.now()
            if !finished { self.queue.removeAll() }
            if self.queue.isEmpty { self.asking = false }
            else { self.next(in: session, playback: playback) }
        }) else {
            asking = false
            queue.removeAll()
            return
        }
        playing = playback
        let last = now() - endedAt < 2 ? recent + " " : ""
        recent = String((last + SlingshotPause.words(sentence)).suffix(3000))
    }
}
