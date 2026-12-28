import Foundation
import Observation

/// Count the pause from the later of the last change of words and the last audible syllable. In a room that is never quiet
/// the words alone decide: once they stand still for a while, the person is done.
enum SlingshotPause: Equatable {
    case ignore, listening, send, stop

    static let voice: Float = 0.018
    private static let noise: Set<String> = [
        "um", "uh", "umm", "uhh", "hmm", "hm", "erm", "cough", "coughing", "noise", "silence", "breathing",
        "äh", "ähm", "euh", "えー", "嗯", "음", "э"
    ]

    static func words(_ text: String) -> String {
        text.lowercased().split { !$0.isLetter && !$0.isNumber }.joined(separator: " ")
    }

    static func decide(
        _ text: String, pause: TimeInterval, rms: Float, language: String, still: TimeInterval = 0, final: Bool = false
    ) -> Self {
        let raw = text.trimmingCharacters(in: .whitespacesAndNewlines)
        let phrase = words(raw)
        guard !phrase.isEmpty, !phrase.split(separator: " ").allSatisfy({ noise.contains(String($0)) }),
              !(raw.first == "[" && raw.last == "]") else { return .ignore }
        let vocab = Copy.Slingshot.spoken[language]
        if vocab?.stop.contains(phrase) == true {
            // Do not cut off a partial "stop" in "stop by the mailbox".
            return final || still >= 0.5 || (pause >= 0.16 && rms < voice) ? .stop : .listening
        }
        let quiet = max(rms < voice ? pause : 0, still - 1.1)
        guard quiet >= 0.7 else { return .listening }
        if quiet >= 1.5 { return .send }
        let tail = String(phrase.split(separator: " ").last ?? "")
        let hanging = ["ja", "ko", "zh"].contains(language)
            ? vocab?.unfinished.contains(where: { tail.hasSuffix($0) })
            : vocab?.unfinished.contains(tail)
        if hanging == true || ",，、:：;…-".contains(raw.last ?? " ") || raw.hasSuffix("...") { return .listening }
        return .send
    }
}

@MainActor
protocol SlingshotInput: AnyObject {
    var isListening: Bool { get }
    var error: VoiceControlError? { get }
    var onFinal: ((String) -> Void)? { get set }
    var onSegment: ((String, Bool) -> Void)? { get set }
    var onLevel: ((Float) -> Void)? { get set }
    var onConfigurationChange: (() -> Void)? { get set }
    func startListening(origin: ListeningOrigin, locale: Locale, dictionary: DictationDictionary) async -> Bool
    func cancelListening()
    func endLiveInput()
    func finishSegment() async
    func downloadLanguagePack(for locale: Locale) async -> Bool
}

extension SpeechInput: SlingshotInput {}

/// A final can revise the same words long after a pause. Discard that prefix exactly once.
private struct LivePhrase {
    private var fixed = ""
    private var provisional = ""
    private var consumed = 0
    private(set) var overflow = false
    var text: String { [fixed, provisional].filter { !$0.isEmpty }.joined(separator: " ") }

    mutating func update(_ segment: String, final: Bool, language: String) {
        let raw = segment.trimmingCharacters(in: .whitespacesAndNewlines)
        let spaced = language != "zh" && language != "ja"
        if raw.utf8.count + fixed.utf8.count > 16_384 {
            overflow = true
        } else if consumed == 0 {
            provisional = raw
        } else if spaced {
            provisional = raw.split(whereSeparator: \.isWhitespace).dropFirst(consumed).joined(separator: " ")
        } else {
            provisional = String(raw.dropFirst(consumed))
        }
        if final {
            fixed = text
            provisional = ""
            consumed = 0
        }
    }

    mutating func take(language: String) {
        consumed += language == "zh" || language == "ja" ? provisional.count : provisional.split(whereSeparator: \.isWhitespace).count
        fixed = ""
        provisional = ""
    }

    mutating func newRequest() {
        fixed = text
        provisional = ""
        consumed = 0
    }
}

@Observable @MainActor
final class SlingshotEar {
    private(set) var partial = ""
    private(set) var isListening = false
    private(set) var isOn = false
    private(set) var error: VoiceControlError?
    @ObservationIgnored var began: () -> Void = {}
    @ObservationIgnored var sent: (String) -> Void = { _ in }
    @ObservationIgnored var stopped: () -> Void = {}
    /// New words of the person, not of the voice that reads aloud.
    @ObservationIgnored var talks: () -> Void = {}
    @ObservationIgnored var isEcho: (String) -> Bool = { _ in false }

    private let input: SlingshotInput
    private let now: () -> TimeInterval
    private var language = "en"
    @ObservationIgnored private var phrase = LivePhrase()
    @ObservationIgnored private var lastActivity = 0.0
    @ObservationIgnored private var lastWords = 0.0
    @ObservationIgnored private var lastBuffer = 0.0
    @ObservationIgnored private var started = 0.0
    @ObservationIgnored private var generation = 0
    @ObservationIgnored private var listening: Task<Void, Never>?
    @ObservationIgnored private var finishing: Task<Void, Never>?

    init(input: SlingshotInput, now: @escaping () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }) {
        self.input = input
        self.now = now
    }

    #if HG_TESTING
    func show(listening: Bool, words: String = "") {
        isListening = listening
        isOn = listening
        partial = words
    }
    #endif

    func start() {
        guard !isOn else { return }
        isOn = true
        language = AppLanguage.current
        error = nil
        listen()
    }

    func stop() {
        isOn = false
        reset()
        input.endLiveInput()
        error = nil
    }

    func recover() async {
        let ticket = generation
        if case let .missingLanguage(_, identifier) = error {
            guard await input.downloadLanguagePack(for: Locale(identifier: identifier)) else { return }
        }
        if ticket == generation, !Task.isCancelled { start() }
    }

    private func reset() {
        generation &+= 1
        listening?.cancel()
        listening = nil
        finishing?.cancel()
        finishing = nil
        isListening = false
        phrase = LivePhrase()
        partial = ""
    }

    private func listen(after delay: Duration = .zero, retry: Int = 0) {
        generation &+= 1
        let ticket = generation
        listening?.cancel()
        listening = Task { [weak self] in
            if delay > .zero { try? await Task.sleep(for: delay) }
            guard !Task.isCancelled, let input = self?.input else { return }
            input.onSegment = { [weak self] words, final in
                guard let self, generation == ticket else { return }
                heard(words, final: final)
            }
            // A legacy final ends the request. Rearm as soon as the callback unwinds.
            input.onFinal = { [weak self] _ in
                Task { @MainActor in
                    guard let self, self.generation == ticket else { return }
                    self.checkInput()
                }
            }
            input.onLevel = { [weak self] rms in
                guard let self, generation == ticket else { return }
                level(rms)
            }
            input.onConfigurationChange = { [weak self] in
                guard let self, generation == ticket else { return }
                restart()
            }
            let ok = await input.startListening(origin: .userSlingshot, locale: AppLanguage.locale, dictionary: .empty)
            guard !Task.isCancelled, self?.generation == ticket else { return }
            guard ok else {
                self?.failed(input.error ?? .dictationFailed, retry: retry)
                return
            }
            self?.ready()
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(1))
                guard self?.generation == ticket, !Task.isCancelled else { return }
                self?.checkInput()
            }
        }
    }

    private func ready() {
        started = now()
        lastBuffer = started
        isListening = true
        error = nil
    }

    private func failed(_ problem: VoiceControlError, retry: Int) {
        switch problem {
        case .speechUnavailable, .dictationFailed:
            let backoff = min(8, 1 << min(retry, 3))
            listen(after: .seconds(backoff), retry: retry + 1)
        default:
            stop()
        }
        error = problem
    }

    /// A changed device, a stalled tap or the time limit of a legacy request.
    func checkInput() {
        guard isListening else { return }
        let time = now()
        if !input.isListening {
            restart(keepWords: input.error == nil)
        } else if time - lastBuffer > 3 {
            restart()
        } else if !SpeechInput.prefersSpeechAnalyzer, partial.isEmpty, time - started > 45, time - lastActivity > 2 {
            restart()
        }
    }

    private func restart(keepWords: Bool = false) {
        guard isOn else { return }
        let previous = phrase
        let words = partial
        reset()
        if keepWords {
            phrase = previous
            phrase.newRequest()
            partial = words
        }
        input.cancelListening()
        listen(after: .milliseconds(150))
    }

    private func heard(_ segment: String, final: Bool) {
        phrase.update(segment, final: final, language: language)
        let words = phrase.text
        if phrase.overflow {
            error = .messageTooLarge
            partial = ""
            lastActivity = now()
            lastWords = lastActivity
            return
        }
        let decision = SlingshotPause.decide(words, pause: 0, rms: 0, language: language, final: final)
        if decision == .ignore || (decision != .stop && isEcho(words)) {
            partial = ""
            if final { phrase.take(language: language) }
            return
        }
        if SlingshotPause.words(words) != SlingshotPause.words(partial) {
            lastActivity = now()
            lastWords = lastActivity
            talks()
        }
        let first = partial.isEmpty
        partial = words
        if decision == .stop { finish(.stop) }
        else if first { began() }
    }

    private func level(_ rms: Float) {
        lastBuffer = now()
        // A sound alone never silences the reading: it can be the reading itself, a fan or the keyboard.
        if rms >= SlingshotPause.voice { lastActivity = lastBuffer }
        let pause = lastBuffer - lastActivity
        if phrase.overflow, max(pause, lastBuffer - lastWords - 1.1) >= 1.5 { return restart() }
        guard !partial.isEmpty else { return }
        let still = lastBuffer - lastWords
        let decision = SlingshotPause.decide(partial, pause: pause, rms: rms, language: language, still: still)
        if decision == .send || decision == .stop { finish(decision) }
    }

    /// Last detected activity, before the pause that triggered Send.
    var speechEnd: TimeInterval { Date().timeIntervalSince1970 - max(0, now() - lastActivity) }

    private func finish(_ decision: SlingshotPause) {
        let words = partial
        phrase.take(language: language)
        partial = ""
        finishing?.cancel()
        finishing = Task { [input] in
            if !Task.isCancelled { await input.finishSegment() }
        }
        if decision == .stop { stopped() }
        else { sent(words) }
    }

    deinit {
        listening?.cancel()
        finishing?.cancel()
    }
}
