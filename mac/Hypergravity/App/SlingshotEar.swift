import Foundation
import Observation

/// Count the pause from the later of the last change of words and the last audible syllable. In a room that is never quiet
/// the words alone decide: once they stand still for a while, the person is done.
enum SlingshotPause: Equatable {
    case ignore, listening, send, stop

    static let voice: Float = 0.018
    // A conservative subset of the local viewport grammar. Check the original punctuation
    // so a question, a hanging comma or a third clause never takes the short pause.
    private static let viewport: NSRegularExpression = {
        let amount = "(?:a little(?: bit)?|a bit|half a page|(?:a|one|1) page|(?:two|three|2|3) pages)"
        let direction = "(?:up|down)"
        let distance = "(?:\(direction)(?: \(amount))?|\(amount) \(direction))"
        let edge = "to (?:the )?(?:top|bottom)"
        let scroll = "(?:scroll \(distance)|page \(direction)|(?:scroll|go) \(edge)|back to the top)"
        let zoom = "zoom (?:in|out)"
        let move = "(?:\(scroll)|\(zoom))"
        let repair = "(?:(?:no,? )?(?:actually|i mean|i meant)|no),? "
        let join = "(?:,? (?:and(?: then)?|then) |[,.]? \(repair))"
        let afterScroll = "\(scroll)\(join)(?:\(move)|\(direction)(?: \(amount))?|\(edge))"
        let afterZoom = "\(zoom)\(join)(?:\(move)|in|out)"
        let single = "(?:\(repair))?\(move)|next tab|previous tab|find on this page"
        return try! NSRegularExpression(pattern: "^(?:\(single)|\(afterScroll)|\(afterZoom))[.!]?$", options: .caseInsensitive)
    }()

    private static func awaitingCorrection(_ phrase: String) -> Bool {
        guard phrase.hasSuffix(" no") || phrase.hasSuffix(" i mean") || phrase.hasSuffix(" i meant") else { return false }
        return phrase.hasPrefix("scroll ") || phrase.hasPrefix("page ") || phrase.hasPrefix("zoom ")
            || phrase.hasPrefix("go to ") || phrase.hasPrefix("back to ")
    }
    private static let noise: Set<String> = [
        "um", "uh", "umm", "uhh", "hmm", "hm", "erm", "cough", "coughing", "noise", "silence", "breathing",
        "äh", "ähm", "euh", "えー", "嗯", "음", "э"
    ]

    static func words(_ text: String) -> String {
        text.lowercased().split { !$0.isLetter && !$0.isNumber }.joined(separator: " ")
    }

    private static let corrections: Set<String> = [
        "never mind", "nevermind", "cancel that", "cancel the task", "stop the task", "stop this task", "stop that"
    ]

    // A whole utterance only. Never treat "stop recording", quoted instructions,
    // or the name of another app as permission to end the conversation.
    private static let exitCommand: NSRegularExpression = {
        let name = "sling ?shot"
        let prefix = "(?:hey|ok|okay|please|just|actually|no|now|(?:can|could|will|would) you|\(name))"
        let named = "(?:close|exit|quit|dismiss|cancel|turn off|shut down|stop|end) (?:the )?\(name)(?: session| mode)?"
        let end = "(?:stop(?: listening| now)?|end(?: (?:this|the) session)?|stop stop|turn \(name) off|\(named))"
        return try! NSRegularExpression(pattern: "^(?:\(prefix) ){0,3}\(end)(?: (?:please|now|for me|thanks|thank you)){0,2}$")
    }()

    static func endsSession(_ phrase: String, spoken: Bool = false) -> Bool {
        guard phrase.utf8.count <= 132 else { return false }
        // A clipped "End" can sound like "And". Local speech also merges the
        // final s of "close" with "Slingshot". Only accept the whole spoken name.
        if spoken {
            switch phrase.replacingOccurrences(of: "sling shot", with: "slingshot") {
            case "and slingshot", "closlingshot", "clotheslingshot": return true
            default: break
            }
        }
        return exitCommand.firstMatch(in: phrase, range: NSRange(phrase.startIndex..., in: phrase)) != nil
    }

    static func isStop(_ phrase: String, language: String, spoken: Bool = true) -> Bool {
        endsSession(phrase, spoken: spoken) || Copy.Slingshot.spoken[language]?.stop.contains(phrase) == true
            || (language == "en" && corrections.contains(phrase))
    }

    static func decide(
        _ text: String, pause: TimeInterval, rms: Float, language: String,
        still: TimeInterval = 0, final: Bool = false, wordsPause: TimeInterval? = nil
    ) -> Self {
        let raw = text.trimmingCharacters(in: .whitespacesAndNewlines)
        let phrase = words(raw)
        guard !phrase.isEmpty, !phrase.split(separator: " ").allSatisfy({ noise.contains(String($0)) }),
              !(raw.first == "[" && raw.last == "]") else { return .ignore }
        let vocab = Copy.Slingshot.spoken[language]
        if isStop(phrase, language: language) {
            // Do not cut off a partial "stop" in "stop by the mailbox".
            return final || still >= 0.5 || (pause >= 0.16 && rms < voice) ? .stop : .listening
        }
        let quiet = max(rms < voice ? pause : 0, still - 1.1)
        let ready: Bool
        let short = wordsPause != nil && language == "en" && raw.utf8.count <= 80
            && viewport.firstMatch(in: raw, range: NSRange(raw.startIndex..., in: raw)) != nil
        if let wordsPause {
            let voiceQuiet = rms < voice ? pause : 0
            let settled = voiceQuiet >= (short ? 0.40 : 0.65) && wordsPause >= 0.25
            let finalized = final && voiceQuiet >= (short ? 0.22 : 0.35)
            ready = settled || finalized || (still - 1.1) >= 0.7
        } else {
            ready = quiet >= 0.7
        }
        guard ready else { return .listening }
        if quiet >= 1.5 { return .send }
        if language == "en", awaitingCorrection(phrase) { return .listening }
        let tail = String(phrase.split(separator: " ").last ?? "")
        let hanging = ["ja", "ko", "zh"].contains(language)
            ? vocab?.unfinished.contains(where: { tail.hasSuffix($0) })
            : vocab?.unfinished.contains(tail)
        // “Zoom in” is complete even though “in” normally starts a new clause.
        if (hanging == true && !short) || ",，、:：;…-".contains(raw.last ?? " ") || raw.hasSuffix("...") { return .listening }
        return .send
    }
}

@MainActor
protocol SlingshotInput: AnyObject {
    var isListening: Bool { get }
    var canFinalizeSegment: Bool { get }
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

/// A final can revise the same words long after a pause. Discard that prefix reliably even if
/// the recognizer splits or merges earlier words.
private struct LivePhrase {
    private var fixed = ""
    private var provisional = ""
    private var consumed = 0
    private var consumedWords: [String] = []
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
            let tokens = raw.split(whereSeparator: \.isWhitespace)
            let drop = Self.prefixDropCount(tokens: tokens, consumedWords: consumedWords, fallbackCount: consumed)
            provisional = tokens.dropFirst(drop).joined(separator: " ")
        } else {
            provisional = String(raw.dropFirst(consumed))
        }
        if final {
            fixed = text
            provisional = ""
            consumed = 0
            consumedWords.removeAll()
        }
    }

    mutating func take(language: String) {
        if language == "zh" || language == "ja" {
            consumed += provisional.count
        } else {
            let tokens = provisional.split(whereSeparator: \.isWhitespace)
            consumed += tokens.count
            consumedWords.append(contentsOf: tokens.map { SlingshotPause.words(String($0)) }.filter { !$0.isEmpty })
        }
        fixed = ""
        provisional = ""
    }

    mutating func newRequest() {
        fixed = text
        provisional = ""
        consumed = 0
        consumedWords.removeAll()
    }

    private static func prefixDropCount(tokens: [Substring], consumedWords: [String], fallbackCount: Int) -> Int {
        guard !consumedWords.isEmpty, !tokens.isEmpty else { return min(fallbackCount, tokens.count) }
        let normalized = tokens.map { SlingshotPause.words(String($0)) }
        // Fast exact prefix match.
        if normalized.count >= consumedWords.count,
           zip(normalized, consumedWords).allSatisfy({ $0 == $1 }) {
            return consumedWords.count
        }
        // Handle compound splits/merges (e.g., "hyper gravity" <-> "hypergravity") at the end of the consumed prefix.
        let targetCompact = consumedWords.joined()
        if !targetCompact.isEmpty {
            var built = ""
            for idx in normalized.indices {
                built += normalized[idx]
                if built == targetCompact {
                    return idx + 1
                }
                if built.count > targetCompact.count + 4 { break }
            }
        }
        return min(fallbackCount, tokens.count)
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
    /// A visible phrase lost to the microphone or recognizer needs manual review.
    @ObservationIgnored var interrupted: (String) -> Void = { _ in }
    @ObservationIgnored var recognized: (String) -> Void = { _ in }
    var requiresManualApproval: Bool { (input as? SpeechInput)?.usesDownloadedSpeech == true }
    @ObservationIgnored var stopped: (_ endSession: Bool) -> Void = { _ in }
    /// New words of the person, not of the voice that reads aloud.
    @ObservationIgnored var talks: () -> Void = {}
    @ObservationIgnored var isEcho: (String) -> Bool = { _ in false }
    @ObservationIgnored var dictionaryProvider: () -> DictationDictionary = { .empty }
    @ObservationIgnored var voiceProcessingProvider: () -> Bool = { true }

    private let input: SlingshotInput
    private let now: () -> TimeInterval
    private var language = "en"
    @ObservationIgnored private var phrase = LivePhrase()
    @ObservationIgnored private var lastVoice = 0.0
    @ObservationIgnored private var lastWords = 0.0
    @ObservationIgnored private var lastBuffer = 0.0
    @ObservationIgnored private var lastRms: Float = 0
    @ObservationIgnored private var hasVoice = false
    @ObservationIgnored private var isFinal = false
    @ObservationIgnored private var started = 0.0
    @ObservationIgnored private var generation = 0
    @ObservationIgnored private var listening: Task<Void, Never>?
    @ObservationIgnored private var finishing: Task<Void, Never>?
    @ObservationIgnored private var requestedFinalAt: TimeInterval?
    @ObservationIgnored private var submittedDraft: (words: String, time: TimeInterval)?
    @ObservationIgnored private var withdrawnAt: TimeInterval?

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

    /// Rebuilds the audio engine when speaker playback is muted or unmuted so Bluetooth/wideband quality updates cleanly.
    func refreshAudioMode() {
        guard isOn else { return }
        restart(keepWords: false)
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
        requestedFinalAt = nil
        submittedDraft = nil
        withdrawnAt = nil
        isListening = false
        phrase = LivePhrase()
        partial = ""
        hasVoice = false
        isFinal = false
        lastRms = 0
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
            if let speech = input as? SpeechInput {
                speech.prefersVoiceProcessing = self?.voiceProcessingProvider() ?? true
            }
            let dictionary = self?.dictionaryProvider() ?? .empty
            let ok = await input.startListening(origin: .userSlingshot, locale: AppLanguage.locale, dictionary: dictionary)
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
            if requiresManualApproval, let problem = input.error {
                offerDraft()
                stop()
                error = problem
                return
            }
            restart(keepWords: input.error == nil && withdrawnAt == nil && isFinal)
        } else if time - lastBuffer > 3 {
            restart()
        } else if !SpeechInput.prefersSpeechAnalyzer, partial.isEmpty, time - started > 45, time - max(lastVoice, lastWords) > 2 {
            restart()
        }
    }

    private func restart(keepWords: Bool = false) {
        guard isOn else { return }
        if !keepWords { offerDraft() }
        let previous = phrase
        let words = partial
        let wasFinal = isFinal
        let hadVoice = hasVoice
        reset()
        if keepWords {
            phrase = previous
            phrase.newRequest()
            partial = words
            isFinal = wasFinal
            hasVoice = hadVoice
        }
        input.cancelListening()
        listen(after: .milliseconds(150))
    }

    private func offerDraft() {
        if !partial.isEmpty { interrupted(partial) }
    }

    /// An empty final retracts the recognition. Display the previous text as an
    /// unsent draft, but never issue an action based on retracted speech.
    private func withdraw() {
        offerDraft()
        phrase = LivePhrase()
        partial = ""
        withdrawnAt = nil
        requestedFinalAt = nil
        hasVoice = false
        isFinal = false
        finishing?.cancel()
        finishing = nil
    }

    private func heard(_ segment: String, final: Bool) {
        if final { requestedFinalAt = nil }
        // A forced boundary may produce a longer final after the timeout, or
        // no final at all. Never drop a word count from a fresh utterance.
        if let submittedDraft {
            let next = SlingshotPause.words(segment)
            let old = submittedDraft.words
            let parts = next.split(separator: " ")
            let prior = old.split(separator: " ")
            // A quiet "open Maps" after "open Notes" may never cross the RMS
            // threshold. A shared verb alone does not make it a revision.
            let expanded = prior.count > 1 && parts.count > prior.count
                && parts.first == prior.first && parts.last == prior.last
            let revision = !hasVoice && now() - submittedDraft.time < 1
                && (next == old || next.hasPrefix(old + " ") || expanded)
            if final || !revision { self.submittedDraft = nil }
            if revision { return }
        }
        // A replacement sometimes goes blank for a moment before the next
        // revision. Keep the bubble visible, with sending disabled until the
        // recognizer supplies words again or the phrase becomes a draft.
        if !partial.isEmpty && !isFinal,
           SlingshotPause.decide(segment, pause: 0, rms: 0, language: language, final: final) == .ignore {
            if final { withdraw() }
            else if withdrawnAt == nil { withdrawnAt = now() }
            return
        }
        withdrawnAt = nil
        phrase.update(segment, final: final, language: language)
        let words = phrase.text
        if phrase.overflow {
            error = .messageTooLarge
            partial = ""
            let current = now()
            lastVoice = current
            lastWords = current
            return
        }
        let decision = SlingshotPause.decide(words, pause: 0, rms: 0, language: language, final: final)
        if decision == .ignore || (decision != .stop && isEcho(words)) {
            // Never submit a suspected echo. If the recognizer replaced a
            // different visible phrase, keep that phrase available for review.
            if !partial.isEmpty && !isEcho(partial) { offerDraft() }
            partial = ""
            isFinal = false
            if final { phrase.take(language: language) }
            return
        }
        let first = partial.isEmpty
        let current = now()
        if first, current - lastVoice > 1.5 {
            hasVoice = false
        }
        if SlingshotPause.words(words) != SlingshotPause.words(partial) {
            lastWords = current
            talks()
        }
        partial = words
        isFinal = final
        if decision == .stop {
            finish(.stop)
            return
        }
        if first { began() }
        if final, hasVoice, lastRms < SlingshotPause.voice {
            let voicePause = current - lastVoice
            let wordsPause = current - lastWords
            if SlingshotPause.decide(
                words, pause: voicePause, rms: lastRms, language: language,
                still: wordsPause, final: true, wordsPause: wordsPause
            ) == .send {
                finish(.send)
            }
        }
    }

    private func level(_ rms: Float) {
        lastBuffer = now()
        // A sound alone never silences the reading: it can be the reading itself, a fan or the keyboard.
        if rms >= SlingshotPause.voice {
            lastVoice = lastBuffer
            hasVoice = true
            // A new syllable after a quiet pause belongs to the same request.
            if lastRms < SlingshotPause.voice { requestedFinalAt = nil }
        }
        lastRms = rms
        let activity = hasVoice ? max(lastVoice, lastWords) : lastWords
        if phrase.overflow, max(lastBuffer - activity, lastBuffer - lastWords - 1.1) >= 1.5 { return restart() }
        guard !partial.isEmpty else { return }
        if let withdrawnAt {
            if lastBuffer - withdrawnAt >= 0.9 { withdraw() }
            return
        }
        let wordsPause = lastBuffer - lastWords
        let voicePause = hasVoice ? (lastBuffer - lastVoice) : wordsPause
        let decision = SlingshotPause.decide(
            partial, pause: voicePause, rms: rms, language: language,
            still: wordsPause, final: isFinal, wordsPause: wordsPause
        )
        if decision == .stop { return finish(.stop) }
        guard decision == .send else { return }
        if !isFinal, input.canFinalizeSegment {
            // Let the recognizer correct the last words before dispatch. Never
            // force a segment boundary during a pause in an unfinished clause.
            if requestedFinalAt == nil {
                requestedFinalAt = lastBuffer
                requestFinal()
            }
            if let requestedFinalAt, lastBuffer - requestedFinalAt < 0.18 { return }
        }
        finish(.send)
    }

    /// Last detected activity, before the pause that triggered Send.
    var speechEnd: TimeInterval {
        let last = hasVoice ? lastVoice : lastWords
        return Date().timeIntervalSince1970 - max(0, now() - last)
    }

    private func requestFinal() {
        finishing?.cancel()
        finishing = Task { [input] in
            if !Task.isCancelled { await input.finishSegment() }
        }
    }

    private func finish(_ decision: SlingshotPause) {
        let raw = partial
        recognized(raw)
        // App names are recognition hints. Formatting them as project symbols
        // would wrap names like Google Chrome in backticks and break app lookup.
        let cleaned = decision == .send ? DictationCleaner.clean(raw).cleaned : raw
        let words = cleaned.isEmpty ? raw : cleaned
        if requestedFinalAt != nil {
            submittedDraft = (SlingshotPause.words(raw), now())
            phrase = LivePhrase()
        } else {
            if !isFinal { requestFinal() }
            phrase.take(language: language)
        }
        requestedFinalAt = nil
        partial = ""
        isFinal = false
        if decision == .stop { stopped(SlingshotPause.endsSession(SlingshotPause.words(raw), spoken: true)) }
        else { sent(words) }
        hasVoice = false
    }

    deinit {
        listening?.cancel()
        finishing?.cancel()
    }
}
