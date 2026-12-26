import AVFAudio
import Combine
import Foundation
#if os(iOS)
import MediaPlayer
#endif

/// Tracks active speech utterances by monotonic token so late callbacks from superseded
/// utterances never clear state or deactivate audio for newer playback.
struct SpeechPlaybackTracker: Equatable, Sendable {
    private(set) var activeToken: Int?
    private(set) var isStoppingAtWord = false
    private var nextToken = 0

    mutating func begin() -> Int {
        nextToken &+= 1
        if nextToken == 0 { nextToken = 1 }
        let token = nextToken
        activeToken = token
        isStoppingAtWord = false
        return token
    }

    func matches(_ token: Int) -> Bool {
        activeToken == token
    }

    mutating func beginStop(
        immediate: Bool,
        synthesizerAcceptedWordStop: Bool
    ) -> (shouldDeactivateNow: Bool, stoppedToken: Int?) {
        guard let current = activeToken else {
            isStoppingAtWord = false
            return (true, nil)
        }
        if !immediate && synthesizerAcceptedWordStop {
            isStoppingAtWord = true
            return (false, nil)
        }
        activeToken = nil
        isStoppingAtWord = false
        return (true, current)
    }

    mutating func finish(token: Int, finishedNaturally: Bool) -> (matched: Bool, reportedFinished: Bool) {
        guard activeToken == token else {
            return (false, false)
        }
        let reported = finishedNaturally && !isStoppingAtWord
        activeToken = nil
        isStoppingAtWord = false
        return (true, reported)
    }
}

/// Speaks plain-word scripts through `AVSpeechSynthesizer` without ever opening the microphone.
@MainActor
final class SpeechOutput: ObservableObject {
    @Published private(set) var isSpeaking = false
    @Published private(set) var isPreparing = false
    @Published private(set) var currentText: String?
    @Published private(set) var error: VoiceControlError?

    /// Called with `true` when playback ends naturally, or `false` when stopped or interrupted.
    var onFinished: ((Bool) -> Void)?

    private let synthesizer = AVSpeechSynthesizer()
    private var delegate: SynthesizerDelegate?
    private var tracker = SpeechPlaybackTracker()
    private var ownsAudioSession = false

    init() {
        let synthDelegate = SynthesizerDelegate(
            onStart: { [weak self] token in
                Task { @MainActor [weak self] in
                    self?.handleDidStart(token)
                }
            },
            onFinish: { [weak self] token, finished in
                Task { @MainActor [weak self] in
                    self?.handleDidEnd(token, finishedNaturally: finished)
                }
            }
        )
        delegate = synthDelegate
        synthesizer.delegate = synthDelegate
    }

    // MARK: - Playback entry points

    @discardableResult
    func speakAnswer(_ markdown: String, language: String? = nil) -> Bool {
        let script = SpeechScript.answer(markdown)
        return speakPlain(script, language: language)
    }

    @discardableResult
    func speakDiff(_ rawDiff: String, language: String? = nil) -> Bool {
        let script = SpeechScript.diff(rawDiff)
        return speakPlain(script, language: language)
    }

    @discardableResult
    func speakChanges(_ files: [SpeechScript.FileChange], language: String? = nil) -> Bool {
        let script = SpeechScript.changes(files)
        return speakPlain(script, language: language)
    }

    @discardableResult
    func speakMorningReport(_ report: SpeechScript.MorningReport, language: String? = nil) -> Bool {
        let script = SpeechScript.morningReport(report)
        return speakPlain(script, language: language)
    }

    @discardableResult
    func toggleAnswer(_ markdown: String, language: String? = nil) -> Bool {
        if isSpeaking || isPreparing {
            stop()
            return false
        }
        return speakAnswer(markdown, language: language)
    }

    @discardableResult
    func speakPlain(_ rawText: String, language: String? = nil) -> Bool {
        let text = rawText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return false }

        guard let voice = Self.resolveVoice(language: language) else {
            error = .noVoiceAvailable
            return false
        }

        if synthesizer.isSpeaking || isSpeaking || isPreparing {
            _ = synthesizer.stopSpeaking(at: .immediate)
        }

        error = nil
        isPreparing = true
        isSpeaking = false
        currentText = text
        activatePlaybackSessionIfNeeded()

        let utterance = AVSpeechUtterance(string: text)
        utterance.voice = voice
        utterance.rate = AVSpeechUtteranceDefaultSpeechRate
        let token = tracker.begin()
        delegate?.register(utterance, token: token)
        synthesizer.speak(utterance)
        return true
    }

    func stop(immediate: Bool = true) {
        if !immediate && tracker.isStoppingAtWord {
            return
        }
        let wasActive = isSpeaking || isPreparing || synthesizer.isSpeaking
        let acceptedWordStop: Bool
        if !immediate && synthesizer.isSpeaking {
            acceptedWordStop = synthesizer.stopSpeaking(at: .word)
        } else {
            acceptedWordStop = false
            if synthesizer.isSpeaking || wasActive {
                _ = synthesizer.stopSpeaking(at: .immediate)
            }
        }
        let outcome = tracker.beginStop(
            immediate: immediate,
            synthesizerAcceptedWordStop: acceptedWordStop
        )
        guard outcome.shouldDeactivateNow else { return }
        isPreparing = false
        isSpeaking = false
        currentText = nil
        deactivatePlaybackSessionIfNeeded()
        if wasActive && outcome.stoppedToken != nil {
            onFinished?(false)
        }
    }

    // MARK: - Delegate forwarding

    private func handleDidStart(_ token: Int) {
        guard tracker.matches(token) else { return }
        isPreparing = false
        isSpeaking = true
    }

    private func handleDidEnd(_ token: Int, finishedNaturally: Bool) {
        // Ignore late cancellation callbacks from utterances superseded by a newer speak request.
        let outcome = tracker.finish(token: token, finishedNaturally: finishedNaturally)
        guard outcome.matched else { return }
        isPreparing = false
        isSpeaking = false
        currentText = nil
        deactivatePlaybackSessionIfNeeded()
        onFinished?(outcome.reportedFinished)
    }

    private static func resolveVoice(language: String?) -> AVSpeechSynthesisVoice? {
        let preferred = language ?? AppLanguage.locale.identifier
        if let exact = AVSpeechSynthesisVoice(language: preferred) {
            return exact
        }
        let prefix = preferred.split(whereSeparator: { $0 == "-" || $0 == "_" }).first.map(String.init)
        let voices = AVSpeechSynthesisVoice.speechVoices()
        if let prefix, let matched = voices.first(where: { $0.language.lowercased().hasPrefix(prefix.lowercased()) }) {
            return matched
        }
        return voices.first
    }

    private func activatePlaybackSessionIfNeeded() {
        #if os(iOS)
        if SharedAudioSession.activateForPlayback() {
            ownsAudioSession = true
        }
        #endif
    }

    private func deactivatePlaybackSessionIfNeeded() {
        #if os(iOS)
        guard ownsAudioSession else { return }
        ownsAudioSession = false
        SharedAudioSession.deactivate(owner: .speechOutput)
        #endif
    }
}

private final class SynthesizerDelegate: NSObject, AVSpeechSynthesizerDelegate {
    private let lock = NSLock()
    // Weak pointer-identity keys prevent reused addresses from matching a superseded utterance.
    private let tokens = NSMapTable<AVSpeechUtterance, NSNumber>(
        keyOptions: [.objectPointerPersonality, .weakMemory],
        valueOptions: [.strongMemory]
    )
    private let onStart: (Int) -> Void
    private let onFinish: (Int, Bool) -> Void

    init(
        onStart: @escaping (Int) -> Void,
        onFinish: @escaping (Int, Bool) -> Void
    ) {
        self.onStart = onStart
        self.onFinish = onFinish
    }

    func register(_ utterance: AVSpeechUtterance, token: Int) {
        lock.lock()
        tokens.setObject(NSNumber(value: token), forKey: utterance)
        lock.unlock()
    }

    private func lookup(_ utterance: AVSpeechUtterance, remove: Bool) -> Int? {
        lock.lock()
        defer { lock.unlock() }
        let token = tokens.object(forKey: utterance)?.intValue
        if remove, token != nil {
            tokens.removeObject(forKey: utterance)
        }
        return token
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didStart utterance: AVSpeechUtterance) {
        guard let token = lookup(utterance, remove: false) else { return }
        onStart(token)
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) {
        guard let token = lookup(utterance, remove: true) else { return }
        onFinish(token, true)
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didCancel utterance: AVSpeechUtterance) {
        guard let token = lookup(utterance, remove: true) else { return }
        onFinish(token, false)
    }
}

#if os(iOS)
/// Coordinates shared `AVAudioSession` activation across capture and playback components.
@MainActor
enum SharedAudioSession {
    private static var arbitrator = AudioSessionArbitrator()

    static func activateForCapture(
        owner: AudioSessionArbitrator.Owner,
        mode: AVAudioSession.Mode,
        options: AVAudioSession.CategoryOptions
    ) throws {
        let session = AVAudioSession.sharedInstance()
        do {
            if arbitrator.shouldConfigureCaptureCategory(for: owner) {
                try session.setCategory(.playAndRecord, mode: mode, options: options)
            }
            try session.setActive(true, options: .notifyOthersOnDeactivation)
            _ = arbitrator.acquire(owner)
        } catch {
            if !arbitrator.needsCaptureCategory && arbitrator.activeOwners.contains(.speechOutput) {
                try? session.setCategory(.playback, mode: .spokenAudio, options: [.duckOthers])
            }
            throw error
        }
    }

    @discardableResult
    static func activateForPlayback() -> Bool {
        let session = AVAudioSession.sharedInstance()
        do {
            if !arbitrator.needsCaptureCategory {
                try session.setCategory(.playback, mode: .spokenAudio, options: [.duckOthers])
            }
            try session.setActive(true, options: .notifyOthersOnDeactivation)
            _ = arbitrator.acquire(.speechOutput)
            return true
        } catch {
            return false
        }
    }

    static func deactivate(owner: AudioSessionArbitrator.Owner) {
        let session = AVAudioSession.sharedInstance()
        switch arbitrator.releaseAction(for: owner) {
        case .none:
            break
        case .switchToPlayback:
            try? session.setCategory(.playback, mode: .spokenAudio, options: [.duckOthers])
        case .deactivate:
            try? session.setActive(false, options: .notifyOthersOnDeactivation)
        }
    }
}

/// Opt-in iOS headphone playback command binding. Never approves any decision.
@MainActor
final class SpeechRemoteBinding {
    private var toggleTarget: Any?
    private var playTarget: Any?
    private var pauseTarget: Any?

    func attach(
        onPlayPause: @escaping @MainActor () -> Void,
        onPlay: (@MainActor () -> Void)? = nil,
        onPause: (@MainActor () -> Void)? = nil
    ) {
        detach()
        let center = MPRemoteCommandCenter.shared()
        toggleTarget = center.togglePlayPauseCommand.addTarget { _ in
            Task { @MainActor in onPlayPause() }
            return .success
        }
        playTarget = center.playCommand.addTarget { _ in
            Task { @MainActor in (onPlay ?? onPlayPause)() }
            return .success
        }
        pauseTarget = center.pauseCommand.addTarget { _ in
            Task { @MainActor in (onPause ?? onPlayPause)() }
            return .success
        }
    }

    func detach() {
        let center = MPRemoteCommandCenter.shared()
        if let toggleTarget { center.togglePlayPauseCommand.removeTarget(toggleTarget) }
        if let playTarget { center.playCommand.removeTarget(playTarget) }
        if let pauseTarget { center.pauseCommand.removeTarget(pauseTarget) }
        toggleTarget = nil
        playTarget = nil
        pauseTarget = nil
    }

    deinit {
        let center = MPRemoteCommandCenter.shared()
        if let toggleTarget { center.togglePlayPauseCommand.removeTarget(toggleTarget) }
        if let playTarget { center.playCommand.removeTarget(playTarget) }
        if let pauseTarget { center.pauseCommand.removeTarget(pauseTarget) }
    }
}
#endif
