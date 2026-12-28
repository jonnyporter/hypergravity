#if os(macOS)
import AppKit
#elseif os(iOS)
import UIKit
#endif
import Combine
import Foundation
import Observation

/// Where project vocabulary for on-device dictation comes from.
enum DictationSource: Equatable, Sendable {
    case session(sessionID: String, changedPaths: [String], branch: String?, workspaceName: String?)
    case project(path: String?, workspaceName: String?)

    var identityKey: String {
        switch self {
        case let .session(sessionID, _, _, _):
            return "session:\(sessionID)"
        case let .project(path, _):
            return "project:\(path ?? "")"
        }
    }

    var fallbackKey: String {
        switch self {
        case let .session(sessionID, changedPaths, branch, workspaceName):
            return "session:\(sessionID)|\(branch ?? "")|\(workspaceName ?? "")|\(changedPaths.joined(separator: "\u{1F}"))"
        case let .project(path, workspaceName):
            return "project:\(path ?? "")|\(workspaceName ?? "")"
        }
    }

    var fallbackDictionary: DictationDictionary {
        switch self {
        case let .session(_, changedPaths, branch, workspaceName):
            return .fallback(changedPaths: changedPaths, branch: branch, workspaceName: workspaceName)
        case let .project(_, workspaceName):
            return .fallback(changedPaths: [], branch: nil, workspaceName: workspaceName)
        }
    }
}

@MainActor
protocol DictationRecognizing: AnyObject {
    var isListening: Bool { get }
    var isPreparing: Bool { get }
    var error: VoiceControlError? { get }
    var onPartial: ((String) -> Void)? { get set }
    var onFinal: ((String) -> Void)? { get set }
    var onBargeInDetected: (() -> Void)? { get set }

    func noteSpeechPlaybackStarted()
    func noteSpeechPlaybackStopped()
    @discardableResult
    func startListening(
        origin: ListeningOrigin,
        locale: Locale,
        dictionary: DictationDictionary
    ) async -> Bool
    func stopListening()
    func cancelListening()
    func downloadLanguagePack(for locale: Locale) async -> Bool
}

extension SpeechInput: DictationRecognizing {}

@MainActor
protocol AudioClipRecording: AnyObject {
    var isRecording: Bool { get }
    var elapsedSeconds: TimeInterval { get }
    var error: VoiceControlError? { get }
    var onAutoStopped: ((AudioPayload) -> Void)? { get set }

    @discardableResult
    func startRecording() async -> Bool
    func stopRecording() -> AudioPayload?
    func cancelRecording()
}

extension AudioRecorder: AudioClipRecording {}

@MainActor
protocol SpeechSpeaking: AnyObject {
    var isSpeaking: Bool { get }
    var isPreparing: Bool { get }
    var currentText: String? { get }
    var error: VoiceControlError? { get }
    var onFinished: ((Bool) -> Void)? { get set }

    @discardableResult
    func speakAnswer(_ markdown: String, language: String?, onlyHere: Bool) -> Bool
    @discardableResult
    func speakDiff(_ rawDiff: String, language: String?) -> Bool
    @discardableResult
    func speakChanges(_ files: [SpeechScript.FileChange], language: String?) -> Bool
    @discardableResult
    func speakMorningReport(_ report: SpeechScript.MorningReport, language: String?) -> Bool
    @discardableResult
    func speakPlain(_ rawText: String, language: String?) -> Bool
    func stop(immediate: Bool)
}

extension SpeechOutput: SpeechSpeaking {}

/// External lookups and system settings actions injected into `VoiceControlsModel`.
struct VoiceSystem: Sendable {
    var fetchSessionDictionary: @Sendable (String) async -> DictationDictionary?
    var fetchProjectDictionary: @Sendable (String) async -> DictationDictionary?
    var fetchMorningReport: @Sendable () async -> SpeechScript.MorningReport?
    var openSettings: @MainActor @Sendable (VoiceControlError) -> Void
    var now: @Sendable () -> Date
    var defaultLocale: @Sendable () -> Locale

    static func live(client: APIClient?) -> VoiceSystem {
        VoiceSystem(
            fetchSessionDictionary: { sessionID in
                try? await client?.fetchSessionDictionary(sessionID: sessionID)
            },
            fetchProjectDictionary: { path in
                try? await client?.fetchProjectDictionary(path: path)
            },
            fetchMorningReport: {
                try? await client?.fetchMorningReportSummary()
            },
            openSettings: { error in
                openPrivacySettings(for: error)
            },
            now: { Date() },
            defaultLocale: { AppLanguage.locale }
        )
    }

    @MainActor
    static func openPrivacySettings(for error: VoiceControlError) {
        #if os(iOS)
        if let url = URL(string: UIApplication.openSettingsURLString) {
            UIApplication.shared.open(url)
        }
        #elseif !HG_TESTING
        let pane: String
        switch error {
        case .microphoneDenied:
            pane = "Privacy_Microphone"
        case .speechPermissionDenied, .missingLanguage:
            pane = "Privacy_SpeechRecognition"
        default:
            return
        }
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?\(pane)") {
            NSWorkspace.shared.open(url)
        }
        #else
        _ = error
        #endif
    }
}

/// Shared spoken playback controller so answer, change summary, morning report, and `/read`
/// playback never overlap.
@MainActor
@Observable
final class SpeechPlayback {
    enum Target: Equatable, Sendable {
        case answer(sessionID: String)
        case changes(sessionID: String)
        case morningReport
    }

    static let shared = SpeechPlayback()
    @ObservationIgnored weak var capture: VoiceControlsModel?

    func claimCapture(_ model: VoiceControlsModel) {
        if capture !== model { capture?.cancelAll() }
        capture = model
        if isActive { stop() }
    }

    private(set) var activeTarget: Target?
    private(set) var isSpeaking = false
    private(set) var isPreparing = false
    private(set) var error: VoiceControlError?

    @ObservationIgnored private var sentenceEnded: ((Bool) -> Void)?
    @ObservationIgnored private let output: any SpeechSpeaking
    @ObservationIgnored private var cancellables: Set<AnyCancellable> = []
    @ObservationIgnored private var playbackListeners: [UUID: (Bool) -> Void] = [:]
    @ObservationIgnored private var outsideStops: [NSObjectProtocol] = []
    @ObservationIgnored private var answerProviders: [String: (token: UUID, read: () -> String?)] = [:]

    init(output: (any SpeechSpeaking)? = nil) {
        defer {
            outsideStops = AudioStops.observe { [weak self] in
                self?.capture?.cancelAll()
                self?.stop()
            }
        }
        let resolvedOutput = output ?? SpeechOutput()
        self.output = resolvedOutput
        resolvedOutput.onFinished = { [weak self] finished in
            self?.handlePlaybackFinished(finished)
        }
        if let concrete = resolvedOutput as? SpeechOutput {
            concrete.$isSpeaking
                .sink { [weak self] value in
                    guard let self else { return }
                    self.isSpeaking = value
                    self.notifyPlaybackListeners()
                }
                .store(in: &cancellables)
            concrete.$isPreparing
                .sink { [weak self] value in
                    guard let self else { return }
                    self.isPreparing = value
                    self.notifyPlaybackListeners()
                }
                .store(in: &cancellables)
            concrete.$error
                .sink { [weak self] value in
                    self?.error = value
                }
                .store(in: &cancellables)
        }
    }

    var isActive: Bool { isSpeaking || isPreparing }

    func isReading(_ target: Target) -> Bool {
        activeTarget == target && isActive
    }

    @discardableResult
    func addPlaybackListener(_ listener: @escaping (Bool) -> Void) -> UUID {
        let id = UUID()
        playbackListeners[id] = listener
        listener(isActive)
        return id
    }

    func removePlaybackListener(_ id: UUID) {
        playbackListeners.removeValue(forKey: id)
    }

    @discardableResult
    func registerAnswerProvider(sessionID: String, read: @escaping () -> String?) -> UUID {
        let token = UUID()
        answerProviders[sessionID] = (token, read)
        return token
    }

    func unregisterAnswerProvider(sessionID: String, token: UUID) {
        guard answerProviders[sessionID]?.token == token else { return }
        answerProviders.removeValue(forKey: sessionID)
    }

    /// Reads the latest assistant answer for `/read` without sending text to the agent.
    @discardableResult
    func readLastAnswer(for sessionID: String, fallbackMessages: [ChatMessage] = []) -> Bool {
        let text = answerProviders[sessionID]?.read()
            ?? VoiceControlsModel.lastAssistantAnswer(in: fallbackMessages)
        guard let text, !text.isEmpty else { return false }
        return toggleAnswer(text, sessionID: sessionID)
    }

    /// `onlyHere` for a conversation that never leaves this device.
    @discardableResult
    func toggleAnswer(_ markdown: String, sessionID: String, language: String? = nil, onlyHere: Bool = false) -> Bool {
        let target = Target.answer(sessionID: sessionID)
        if isReading(target) {
            stop()
            return false
        }
        return start(target: target) { output.speakAnswer(markdown, language: language, onlyHere: onlyHere) }
    }

    @discardableResult
    func toggleChanges(
        files: [SpeechScript.FileChange],
        sessionID: String,
        language: String? = nil
    ) -> Bool {
        let target = Target.changes(sessionID: sessionID)
        if isReading(target) {
            stop()
            return false
        }
        return start(target: target) { output.speakChanges(files, language: language) }
    }

    @discardableResult
    func toggleMorningReport(
        _ report: SpeechScript.MorningReport,
        language: String? = nil
    ) -> Bool {
        if isReading(.morningReport) {
            stop()
            return false
        }
        return start(target: .morningReport) { output.speakMorningReport(report, language: language) }
    }

    /// Plain text has already passed through the live speech filter.
    func playSentence(_ text: String, in session: String, ended: @escaping (Bool) -> Void) -> Bool {
        guard !isActive, start(target: .answer(sessionID: session), invoke: {
            output.speakPlain(text, language: nil)
        }) else { return false }
        sentenceEnded = ended
        return true
    }

    func stop() {
        let ended = sentenceEnded
        sentenceEnded = nil
        let hadTarget = activeTarget != nil || isActive
        output.stop(immediate: true)
        activeTarget = nil
        isSpeaking = output.isSpeaking
        isPreparing = output.isPreparing
        if hadTarget {
            notifyPlaybackListeners()
        }
        ended?(false)
    }

    func clearError() {
        error = nil
    }

    private func start(target: Target, invoke: () -> Bool) -> Bool {
        guard capture?.isBusy != true else { return false }
        if isActive { stop() }
        error = nil
        activeTarget = target
        let started = invoke()
        isPreparing = output.isPreparing
        isSpeaking = output.isSpeaking
        if !started {
            activeTarget = nil
            isPreparing = false
            isSpeaking = false
            error = output.error
            notifyPlaybackListeners()
            return false
        }
        error = output.error
        notifyPlaybackListeners()
        return true
    }

    private func handlePlaybackFinished(_ finished: Bool) {
        let ended = sentenceEnded
        sentenceEnded = nil
        activeTarget = nil
        isSpeaking = output.isSpeaking
        isPreparing = output.isPreparing
        error = output.error
        notifyPlaybackListeners()
        ended?(finished)
    }

    private func notifyPlaybackListeners() {
        let active = isActive
        for listener in playbackListeners.values {
            listener(active)
        }
    }
}

/// Optional morning-report playback state reused by `MacView` and later `g7`.
/// Stays hidden when `GET /api/night/report` returns `nil` on older helpers.
@MainActor
@Observable
final class MorningReportAudioModel {
    private(set) var report: SpeechScript.MorningReport?
    private(set) var hasChecked = false
    private(set) var error: VoiceControlError?

    @ObservationIgnored private let playback: SpeechPlayback
    @ObservationIgnored private var loadGeneration: UInt64 = 0

    init(playback: SpeechPlayback? = nil) {
        self.playback = playback ?? .shared
    }

    var canReadAloud: Bool { VoiceComposerPolicy.hasMorningReportContent(report) }
    var isReading: Bool { playback.isReading(.morningReport) }
    var isPreparing: Bool { playback.activeTarget == .morningReport && playback.isPreparing }

    func setInjectedReport(_ report: SpeechScript.MorningReport?) {
        loadGeneration &+= 1
        self.report = report
        hasChecked = true
        if report == nil, playback.activeTarget == .morningReport {
            playback.stop()
        }
    }

    func load(using fetch: @Sendable () async -> SpeechScript.MorningReport?) async {
        loadGeneration &+= 1
        let generation = loadGeneration
        let loaded = await fetch()
        guard generation == loadGeneration, !Task.isCancelled else { return }
        report = loaded
        hasChecked = true
        if loaded == nil, playback.activeTarget == .morningReport {
            playback.stop()
        }
    }

    @discardableResult
    func toggleReadAloud() -> Bool {
        guard canReadAloud, let report else { return false }
        let started = playback.toggleMorningReport(report)
        error = started ? nil : playback.error
        return started
    }

    func clearError() {
        error = nil
        if playback.activeTarget == nil {
            playback.clearError()
        }
    }
}

/// Coordinates on-device dictation, guarded audio clip recording, project dictionary lookup,
/// and read-aloud integration for a `MessageBox`.
@MainActor
@Observable
final class VoiceControlsModel {
    var state = VoiceControlState()
    private(set) var dictionary: DictationDictionary = .empty
    private(set) var isUsingFallbackDictionary = false
    private(set) var livePartialTranscript = ""
    private(set) var elapsedSeconds: TimeInterval = 0
    private(set) var isHolding = false

    @ObservationIgnored private let speechInput: any DictationRecognizing
    @ObservationIgnored private let recorder: any AudioClipRecording
    @ObservationIgnored private let playback: SpeechPlayback
    @ObservationIgnored private var system: VoiceSystem
    @ObservationIgnored private var playbackListenerID: UUID?

    @ObservationIgnored private var dictionaryGeneration: UInt64 = 0
    @ObservationIgnored private var loadedIdentityKey: String?
    @ObservationIgnored private var loadedFallbackKey: String?
    @ObservationIgnored private var hasServerDictionary = false

    @ObservationIgnored private var pressStartedAt: Date?
    @ObservationIgnored private var holdStartedListening = false
    @ObservationIgnored private var stoppingExistingOnRelease = false
    @ObservationIgnored private var holdStartTask: Task<Void, Never>?
    @ObservationIgnored private var elapsedPollTask: Task<Void, Never>?
    @ObservationIgnored private var generation = 0
    @ObservationIgnored private var startTask: Task<Void, Never>?
    @ObservationIgnored private var finishingTask: Task<Void, Never>?
    @ObservationIgnored private var preparingClip = false

    @ObservationIgnored private var lastAcceptsAudio = false
    @ObservationIgnored private var lastIsImportedPhone = false

    init(
        speechInput: (any DictationRecognizing)? = nil,
        recorder: (any AudioClipRecording)? = nil,
        playback: SpeechPlayback? = nil,
        system: VoiceSystem = .live(client: nil)
    ) {
        let resolvedInput = speechInput ?? SpeechInput()
        let resolvedRecorder = recorder ?? AudioRecorder()
        let resolvedPlayback = playback ?? .shared
        self.speechInput = resolvedInput
        self.recorder = resolvedRecorder
        self.playback = resolvedPlayback
        self.system = system

        resolvedInput.onBargeInDetected = { [weak self] in
            self?.playback.stop()
        }
        resolvedRecorder.onAutoStopped = { [weak self] payload in
            self?.handleAutoStoppedRecording(payload)
        }
        if playback != nil { attachPlaybackListener() }
    }

    deinit {
        startTask?.cancel()
        finishingTask?.cancel()
        holdStartTask?.cancel()
        elapsedPollTask?.cancel()
    }

    var isListening: Bool {
        if case .listening = state.phase { return true }
        return false
    }

    var isPreparing: Bool {
        if case .preparing = state.phase { return true }
        return false
    }

    var isRecording: Bool {
        if case .recording = state.phase { return true }
        return false
    }

    var isBusy: Bool { isListening || isPreparing || isRecording }

    var hasDictionary: Bool {
        !dictionary.files.isEmpty
            || !dictionary.terms.isEmpty
            || (dictionary.branch?.isEmpty == false)
    }

    var supportsLanguageDownload: Bool {
        SpeechInput.prefersSpeechAnalyzer
    }

    func updateSystem(_ system: VoiceSystem) {
        self.system = system
    }

    func attachPlaybackListener() {
        guard playbackListenerID == nil else { return }
        playbackListenerID = playback.addPlaybackListener { [weak self] active in
            guard let self else { return }
            if active {
                self.speechInput.noteSpeechPlaybackStarted()
            } else {
                self.speechInput.noteSpeechPlaybackStopped()
            }
        }
    }

    func detach() {
        cancelAll()
        if let id = playbackListenerID {
            playback.removePlaybackListener(id)
            playbackListenerID = nil
        }
    }

    // MARK: - Pure helpers

    static func lastAssistantAnswer(in messages: [ChatMessage]) -> String? {
        VoiceComposerPolicy.lastReadableMessage(in: messages)?.content.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    static func fileChanges(from changes: WorkspaceChangesResponse?) -> [SpeechScript.FileChange] {
        guard let files = changes?.files else { return [] }
        return files.map { file in
            let diff = FileDiff.cached(file.diff)
            return SpeechScript.FileChange(path: file.path, added: diff.added, removed: diff.removed)
        }
    }

    func canSend(
        hasTextOrImages: Bool,
        isConnected: Bool,
        agentID: String,
        acceptsAudio: Bool
    ) -> Bool {
        guard !isBusy, isConnected else { return false }
        return VoiceComposerPolicy.canSend(hasTextOrImages: hasTextOrImages, hasAudioClip: state.attachedClip != nil,
                                           acceptsAudio: acceptsAudio, agentID: agentID)
    }

    func sendRefusalMessage(
        content: String,
        images: [String],
        agentID: String,
        acceptsAudio: Bool
    ) -> String? {
        if let phoneMessage = VoiceControlState.sendBlockMessage(for: agentID) {
            return phoneMessage
        }
        if let error = state.validateBeforeSend(
            content: content,
            images: images,
            acceptsAudio: acceptsAudio
        ) {
            state.phase = .failed(error)
            return error.message
        }
        return nil
    }

    // MARK: - Dictionary loading

    func loadDictionary(for source: DictationSource, force: Bool = false) async {
        let identityKey = source.identityKey
        let fallbackKey = source.fallbackKey

        if !force, loadedIdentityKey == identityKey {
            if hasServerDictionary { return }
            if isUsingFallbackDictionary, loadedFallbackKey == fallbackKey { return }
        }

        dictionaryGeneration &+= 1
        let generation = dictionaryGeneration

        if loadedIdentityKey != identityKey {
            loadedIdentityKey = nil
            dictionary = source.fallbackDictionary
        }
        let fetched: DictationDictionary?
        switch source {
        case let .session(sessionID, _, _, _):
            fetched = await system.fetchSessionDictionary(sessionID)
        case let .project(path, _):
            if let path, !path.isEmpty {
                fetched = await system.fetchProjectDictionary(path)
            } else {
                fetched = nil
            }
        }

        guard generation == dictionaryGeneration, !Task.isCancelled else { return }

        loadedIdentityKey = identityKey
        loadedFallbackKey = fallbackKey
        if let fetched {
            dictionary = fetched
            hasServerDictionary = true
            isUsingFallbackDictionary = false
        } else {
            dictionary = source.fallbackDictionary
            hasServerDictionary = false
            isUsingFallbackDictionary = true
        }
    }

    // MARK: - Capabilities and mode

    func syncCapabilities(acceptsAudio: Bool, isImportedPhoneSession: Bool) {
        lastAcceptsAudio = acceptsAudio
        lastIsImportedPhone = isImportedPhoneSession
        state.syncCapabilities(acceptsAudio: acceptsAudio, isImportedPhoneSession: isImportedPhoneSession)
        if isImportedPhoneSession || ((isRecording || preparingClip || pressStartedAt != nil) && !acceptsAudio) {
            cancelAll()
        }
    }

    @discardableResult
    func setMode(
        _ newMode: MicMode,
        acceptsAudio: Bool,
        isImportedPhoneSession: Bool
    ) -> Bool {
        lastAcceptsAudio = acceptsAudio
        lastIsImportedPhone = isImportedPhoneSession
        if isBusy || pressStartedAt != nil { cancelAll() }
        return state.setMode(
            newMode,
            acceptsAudio: acceptsAudio,
            isImportedPhoneSession: isImportedPhoneSession
        )
    }

    // MARK: - Press-and-hold vs tap-to-toggle

    func micPressDown(
        source: DictationSource?,
        currentDraft: @escaping () -> String,
        onDraftChange: @escaping (String) -> Void,
        acceptsAudio: Bool,
        isImportedPhoneSession: Bool
    ) {
        lastAcceptsAudio = acceptsAudio
        lastIsImportedPhone = isImportedPhoneSession
        guard !isImportedPhoneSession else { return }
        guard pressStartedAt == nil else { return }
        if isBusy {
            stoppingExistingOnRelease = true
            return
        }

        stoppingExistingOnRelease = false
        holdStartedListening = false
        pressStartedAt = system.now()

        guard state.mode == .dictate else { return }
        holdStartTask?.cancel()
        let thresholdNanos = UInt64((MicGesture.holdThreshold * 1_000_000_000.0).rounded(.up)) + 10_000_000
        holdStartTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: thresholdNanos)
            guard !Task.isCancelled, let self, self.pressStartedAt != nil, !self.isBusy else { return }
            self.isHolding = true
            self.holdStartedListening = true
            _ = await self.startDictation(
                origin: .userDictateHold,
                source: source,
                currentDraft: currentDraft,
                onDraftChange: onDraftChange
            )
        }
    }

    func micPressUp(
        source: DictationSource?,
        currentDraft: @escaping () -> String,
        onDraftChange: @escaping (String) -> Void,
        acceptsAudio: Bool,
        isImportedPhoneSession: Bool
    ) {
        lastAcceptsAudio = acceptsAudio
        lastIsImportedPhone = isImportedPhoneSession
        holdStartTask?.cancel()
        holdStartTask = nil

        if stoppingExistingOnRelease {
            stoppingExistingOnRelease = false
            stopActiveCapture(acceptsAudio: acceptsAudio)
            return
        }

        guard let pressed = pressStartedAt, !isImportedPhoneSession else { return }
        let duration = system.now().timeIntervalSince(pressed)
        pressStartedAt = nil
        isHolding = false

        if holdStartedListening {
            holdStartedListening = false
            stopDictation()
            return
        }

        guard state.mode == .recordAudio || MicGesture.releaseAction(pressDuration: duration) == .toggle else { return }
        toggleMic(source: source, currentDraft: currentDraft, onDraftChange: onDraftChange,
                  acceptsAudio: acceptsAudio, isImportedPhoneSession: isImportedPhoneSession)
    }

    func toggleMic(
        source: DictationSource?,
        currentDraft: @escaping () -> String,
        onDraftChange: @escaping (String) -> Void,
        acceptsAudio: Bool,
        isImportedPhoneSession: Bool
    ) {
        if isBusy {
            stopActiveCapture(acceptsAudio: acceptsAudio)
            return
        }
        guard !isImportedPhoneSession else { return }
        startTask?.cancel()
        startTask = Task { [weak self] in
            guard let self, !Task.isCancelled else { return }
            if state.mode == .recordAudio {
                await startRecording(acceptsAudio: acceptsAudio, isImportedPhoneSession: isImportedPhoneSession)
            } else {
                await startDictation(origin: .userDictateTap, source: source,
                                     currentDraft: currentDraft, onDraftChange: onDraftChange)
            }
        }
    }

    func stopActiveCapture(acceptsAudio: Bool? = nil) {
        if isRecording {
            stopRecording(acceptsAudio: acceptsAudio ?? lastAcceptsAudio)
        } else if isPreparing {
            cancelAll()
        } else if isListening {
            stopDictation()
        }
    }

    @discardableResult
    func startDictation(
        origin: ListeningOrigin,
        source: DictationSource?,
        currentDraft: @escaping () -> String,
        onDraftChange: @escaping (String) -> Void
    ) async -> Bool {
        guard !isBusy, !lastIsImportedPhone, !Task.isCancelled,
              VoiceControlState.mayOpenMicrophone(origin: origin, isReadingAloud: playback.isActive) else { return false }
        playback.claimCapture(self)
        generation &+= 1
        let ticket = generation
        state.phase = .preparing(Copy.Speaking.preparingSpeech)
        if let source, loadedIdentityKey != source.identityKey {
            await loadDictionary(for: source)
        }
        guard ticket == generation, !Task.isCancelled else { return false }
        let vocabulary = dictionary
        speechInput.onPartial = { [weak self] text in
            guard let self, ticket == generation else { return }
            livePartialTranscript = text
        }
        speechInput.onFinal = { [weak self] raw in
            guard let self, ticket == generation else { return }
            finishingTask?.cancel()
            livePartialTranscript = ""
            if let error = speechInput.error {
                state.phase = .failed(error)
                return
            }
            state.phase = .idle
            guard !raw.isEmpty else { return }
            onDraftChange(state.applyDictationTranscript(raw, baseDraft: currentDraft(), dictionary: vocabulary))
        }
        let started = await speechInput.startListening(
            origin: origin, locale: system.defaultLocale(), dictionary: vocabulary
        )
        guard ticket == generation, !Task.isCancelled else {
            if started && !isBusy { speechInput.cancelListening() }
            return false
        }
        if started {
            state.phase = .listening(holdTriggered: origin == .userDictateHold, dictionaryActive: hasDictionary)
        } else {
            state.phase = .failed(speechInput.error ?? .dictationFailed)
        }
        return started
    }

    func stopDictation() {
        isHolding = false
        if isPreparing {
            cancelAll()
            return
        }
        guard isListening else { return }
        state.phase = .preparing(Copy.Speaking.preparingSpeech)
        speechInput.stopListening()
        guard isPreparing else { return }
        // Bound the wait for a final result even when the recognizer returns no speech.
        finishingTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(3))
            guard let self, !Task.isCancelled, isPreparing else { return }
            cancelAll()
            state.phase = .failed(.dictationFailed)
        }
    }

    func cancelAll() {
        generation &+= 1
        startTask?.cancel()
        finishingTask?.cancel()
        holdStartTask?.cancel()
        holdStartTask = nil
        pressStartedAt = nil
        holdStartedListening = false
        stoppingExistingOnRelease = false
        isHolding = false
        livePartialTranscript = ""
        speechInput.onPartial = nil
        speechInput.onFinal = nil
        if speechInput.isListening || speechInput.isPreparing || finishingTask != nil {
            speechInput.cancelListening()
        }
        finishingTask = nil
        cancelRecording()
        if isBusy { state.phase = .idle }
    }

    @discardableResult
    func undoCleanup(currentDraft: String, onDraftChange: (String) -> Void) -> Bool {
        guard let restored = state.undoLastCleanup(currentDraft: currentDraft) else {
            return false
        }
        onDraftChange(restored)
        return true
    }

    func syncDraftChange(_ newDraft: String) {
        if let receipt = state.lastCleanup, newDraft != receipt.appliedDraft {
            state.clearCleanupUndo()
        }
    }

    // MARK: - Audio clip recording

    @discardableResult
    func startRecording(acceptsAudio: Bool, isImportedPhoneSession: Bool) async -> Bool {
        lastAcceptsAudio = acceptsAudio
        lastIsImportedPhone = isImportedPhoneSession
        guard VoiceControlState.canRecordAudio(
            acceptsAudio: acceptsAudio,
            isImportedPhoneSession: isImportedPhoneSession
        ) else {
            state.phase = .failed(.audioUnsupported)
            return false
        }

        guard !isBusy, !Task.isCancelled, state.attachedClip == nil else { return false }
        playback.claimCapture(self)
        generation &+= 1
        let ticket = generation
        preparingClip = true
        state.phase = .preparing(Copy.Speaking.modeRecordAudio)
        let started = await recorder.startRecording()
        guard generation == ticket, !Task.isCancelled else {
            if started && !isBusy { recorder.cancelRecording() }
            return false
        }
        preparingClip = false
        guard started else {
            state.phase = .failed(recorder.error ?? .recordingFailed)
            return false
        }

        let startedAt = system.now()
        elapsedSeconds = 0
        state.phase = .recording(startedAt: startedAt, durationSeconds: 0)
        startElapsedPolling(startedAt: startedAt)
        return true
    }

    func stopRecording(acceptsAudio: Bool) {
        stopElapsedPolling()
        elapsedSeconds = recorder.elapsedSeconds
        if let payload = recorder.stopRecording() {
            _ = state.attachClip(payload, acceptsAudio: acceptsAudio)
        } else {
            state.phase = .failed(recorder.error ?? .recordingFailed)
        }
    }

    func cancelRecording() {
        stopElapsedPolling()
        if recorder.isRecording || preparingClip {
            preparingClip = false
            recorder.cancelRecording()
        }
        elapsedSeconds = 0
        if case .recording = state.phase {
            state.phase = .idle
        }
    }

    func removeClip() {
        state.removeClip()
    }

    private func handleAutoStoppedRecording(_ payload: AudioPayload) {
        stopElapsedPolling()
        guard isRecording else { return }
        elapsedSeconds = payload.durationSeconds
        _ = state.attachClip(payload, acceptsAudio: lastAcceptsAudio)
    }

    private func startElapsedPolling(startedAt: Date) {
        stopElapsedPolling()
        elapsedPollTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(250))
                guard !Task.isCancelled, let self else { break }
                guard self.recorder.isRecording else {
                    self.state.phase = .failed(self.recorder.error ?? .recordingFailed)
                    break
                }
                let elapsed = self.recorder.elapsedSeconds
                self.elapsedSeconds = elapsed
                self.state.phase = .recording(startedAt: startedAt, durationSeconds: elapsed)
            }
        }
    }

    private func stopElapsedPolling() {
        elapsedPollTask?.cancel()
        elapsedPollTask = nil
    }

    // MARK: - Error recovery

    func dismissError() {
        state.clearError()
        playback.clearError()
    }

    func openRecoverySettings() {
        guard let error = state.error else { return }
        system.openSettings(error)
    }

    @discardableResult
    func downloadMissingLanguage() async -> Bool {
        guard case let .missingLanguage(name, identifier) = state.error else {
            return false
        }
        state.phase = .preparing(Copy.Speaking.preparingSpeech)
        let ticket = generation
        let ok = await speechInput.downloadLanguagePack(for: Locale(identifier: identifier))
        guard ticket == generation, !Task.isCancelled else { return false }
        if ok {
            state.phase = .idle
            return true
        }
        if let err = speechInput.error {
            state.phase = .failed(err)
        } else {
            let fallback = VoiceControlError.missingLanguage(
                name: name,
                identifier: identifier
            )
            state.phase = .failed(fallback)
            system.openSettings(fallback)
        }
        return false
    }
}
