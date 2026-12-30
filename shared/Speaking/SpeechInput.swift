import AVFAudio
import Combine
import Foundation
import Speech
#if os(macOS)
import CoreAudio

/// The default microphone can change without a change of sample rate or channel count.
private final class DefaultMicrophone {
    /// Inspect the route without changing either device or starting capture.
    static func builtInRoute() -> Bool {
        func property(_ device: AudioObjectID, _ key: AudioObjectPropertySelector) -> UInt32? {
            var address = AudioObjectPropertyAddress(mSelector: key, mScope: kAudioObjectPropertyScopeGlobal,
                                                     mElement: kAudioObjectPropertyElementMain)
            var value: UInt32 = 0
            var size = UInt32(MemoryLayout.size(ofValue: value))
            guard AudioObjectGetPropertyData(device, &address, 0, nil, &size, &value) == noErr else { return nil }
            return value
        }
        return [kAudioHardwarePropertyDefaultInputDevice, kAudioHardwarePropertyDefaultOutputDevice].allSatisfy {
            guard let device = property(AudioObjectID(kAudioObjectSystemObject), $0) else { return false }
            return property(device, kAudioDevicePropertyTransportType) == kAudioDeviceTransportTypeBuiltIn
        }
    }

    private let system = AudioObjectID(kAudioObjectSystemObject)
    private var address = AudioObjectPropertyAddress(
        mSelector: kAudioHardwarePropertyDefaultInputDevice, mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain
    )
    private let listener: AudioObjectPropertyListenerBlock

    init?(changed: @escaping @Sendable () -> Void) {
        listener = { _, _ in changed() }
        guard AudioObjectAddPropertyListenerBlock(system, &address, .main, listener) == noErr else { return nil }
    }

    deinit {
        AudioObjectRemovePropertyListenerBlock(system, &address, .main, listener)
    }
}
#endif

/// On-device dictation controller using `SpeechAnalyzer` on OS 26+ and `SFSpeechRecognizer`
/// with `requiresOnDeviceRecognition = true` on earlier OS versions.
/// Never falls back to remote recognition and never opens the microphone automatically.
@MainActor
final class SpeechInput: ObservableObject {
    @Published private(set) var isListening = false
    @Published private(set) var isPreparing = false
    @Published private(set) var partialTranscript = ""
    @Published private(set) var finalTranscript = ""
    @Published private(set) var error: VoiceControlError?
    @Published private(set) var activeOrigin: ListeningOrigin?

    var onPartial: ((String) -> Void)?
    var onFinal: ((String) -> Void)?
    /// Fires only when an explicit user-initiated listening session should stop active speech playback.
    var onBargeInDetected: (() -> Void)?

    /// Live dictation consumes individual revisions as they arrive.
    var onSegment: ((String, Bool) -> Void)?
    var onLevel: ((Float) -> Void)?
    var onConfigurationChange: (() -> Void)?
    /// When false (for example while Slingshot voice output is muted), skip Apple Voice Processing
    /// so Bluetooth headsets keep full bandwidth and soft consonants are not aggressively gated.
    var prefersVoiceProcessing = true
    private var liveEngine: AVAudioEngine?
    private var configurationObserver: NSObjectProtocol?
    #if os(macOS)
    private var microphone: DefaultMicrophone?
    private var offlineTask: Task<Void, Never>?
    private var offlineFinish: (() -> Void)?
    private var offlineWorker: DictationWorker?
    private(set) var usesDownloadedSpeech = false
    #endif
    private var levels: Task<Void, Never>?
    private var flush: (() async -> Void)?
    var canFinalizeSegment: Bool { flush != nil }

    private var bargeInGate = BargeInGate()
    private var audioEngine: AVAudioEngine?
    private var recognitionRequest: SFSpeechAudioBufferRecognitionRequest?
    private var recognitionTask: SFSpeechRecognitionTask?
    private var legacyFallbackTask: Task<Void, Never>?
    private var analyzerTask: Task<Void, Never>?
    private var analyzerResultsTask: Task<Void, Never>?
    private var analyzerFinalizeTask: Task<Void, Never>?
    private var analyzerInputFinish: (@Sendable () -> Void)?
    private var analyzerCancel: (@Sendable () async -> Void)?
    private var analyzerFinalize: (@Sendable () async -> Void)?
    private var transcriptAccumulator = SpeechTranscriptAccumulator()
    // The recognizer can finish after the microphone closes and activeOrigin clears.
    private var transcriptOrigin: ListeningOrigin = .userDictateTap
    private var emittedFinal = false
    private var isFinalizingStop = false
    private var ownsAudioSession = false
    private var sessionGeneration = 0

    private var hasActiveOrPendingSession: Bool {
        isListening
            || isPreparing
            || isFinalizingStop
            || recognitionTask != nil
            || analyzerResultsTask != nil
            || analyzerTask != nil
            || analyzerFinalizeTask != nil
            || analyzerCancel != nil
    }

    private nonisolated static let bargeInRMSThreshold: Float = 0.035

    // MARK: - Pure helpers

    nonisolated static var prefersSpeechAnalyzer: Bool {
        #if compiler(>=6.2)
        if #available(iOS 26.0, macOS 26.0, *) {
            return true
        }
        #endif
        return false
    }

    nonisolated static func canStartListening(origin: ListeningOrigin) -> Bool {
        origin.isUserInitiated
    }

    nonisolated static func onDeviceConfigurationError(
        supportsOnDevice: Bool,
        locale: Locale
    ) -> VoiceControlError? {
        guard !supportsOnDevice else { return nil }
        return .missingLanguage(
            name: localizedLanguageName(for: locale),
            identifier: locale.identifier
        )
    }

    nonisolated static func localizedLanguageName(for locale: Locale) -> String {
        let current = AppLanguage.locale
        if let name = current.localizedString(forIdentifier: locale.identifier), !name.isEmpty {
            return name
        }
        return locale.identifier
    }

    nonisolated static func resolvedFinalTranscript(
        callbackText: String, partialTranscript: String, origin: ListeningOrigin = .userDictateTap,
        failed: Bool = false
    ) -> String {
        let trimmed = callbackText.trimmingCharacters(in: .whitespacesAndNewlines)
        if origin == .userVoiceAnswer && (failed || trimmed.isEmpty) { return "" }
        return trimmed.isEmpty ? partialTranscript : callbackText
    }

    nonisolated static func buildContextualStrings(
        from dictionary: DictationDictionary,
        limit: Int
    ) -> [String] {
        dictionary.contextualStrings(limit: limit)
    }

    // MARK: - Playback coordination

    func noteSpeechPlaybackStarted() {
        _ = bargeInGate.beginSpeaking()
    }

    func noteSpeechPlaybackStopped() {
        bargeInGate.stopSpeaking()
    }

    // MARK: - Lifecycle

    @discardableResult
    func startListening(
        origin: ListeningOrigin,
        locale: Locale = AppLanguage.locale,
        dictionary: DictationDictionary = .empty
    ) async -> Bool {
        // Microphone capture and barge-in require an explicit user action.
        guard Self.canStartListening(origin: origin) else { return false }

        if isFinalizingStop {
            let genBeforeFlush = sessionGeneration
            isFinalizingStop = false
            finalizeFallbackTranscriptIfNeeded()
            if sessionGeneration != genBeforeFlush {
                return false
            }
            cancelListening()
        } else if hasActiveOrPendingSession {
            cancelListening()
        }

        if origin != .userSlingshot { liveEngine = nil }
        error = nil
        partialTranscript = ""
        finalTranscript = ""
        transcriptAccumulator.reset()
        transcriptOrigin = origin
        emittedFinal = false
        isPreparing = true
        sessionGeneration += 1
        let generation = sessionGeneration

        var needsAppleSpeech = true
        #if os(macOS)
        let model = DictationModel.selected(for: origin)
        usesDownloadedSpeech = model != nil
        needsAppleSpeech = model == nil
        let locale = origin == .userVoiceAnswer ? locale : DictationModel.locale(locale)
        let names = DictationModel.vocabulary(UserDefaults.standard.string(forKey: DictationModel.vocabularyKey) ?? "")
        var dictionary = dictionary
        if origin != .userVoiceAnswer { dictionary.terms.insert(contentsOf: names, at: 0) }
        #endif
        let permissionsOK = await requestPermissionsIfNeeded(speech: needsAppleSpeech)
        guard generation == sessionGeneration, !Task.isCancelled else {
            if generation == sessionGeneration { isPreparing = false }
            return false
        }
        guard permissionsOK else {
            isPreparing = false
            return false
        }

        #if os(macOS)
        if let model {
            return await startOffline(model, origin: origin, locale: locale, vocabulary: names, generation: generation)
        }
        #endif
        #if compiler(>=6.2)
        if #available(iOS 26.0, macOS 26.0, *) {
            let started = await startWithSpeechAnalyzer(
                origin: origin,
                locale: locale,
                dictionary: dictionary,
                generation: generation
            )
            if !started && generation == sessionGeneration {
                stopAudioEngine()
                bargeInGate.stopListening()
                activeOrigin = nil
                isPreparing = false
            }
            return started
        }
        #endif

        let started = startWithLegacyRecognizer(
            origin: origin,
            locale: locale,
            dictionary: dictionary,
            generation: generation
        )
        if !started && generation == sessionGeneration {
            stopAudioEngine()
            bargeInGate.stopListening()
            activeOrigin = nil
            isPreparing = false
        }
        return started
    }

    func stopListening() {
        guard isListening || isPreparing else { return }
        if isPreparing && recognitionTask == nil && analyzerResultsTask == nil {
            cancelListening()
            return
        }
        isPreparing = false
        isListening = false
        bargeInGate.stopListening()
        activeOrigin = nil

        stopAudioEngine()

        #if os(macOS)
        if let finish = offlineFinish {
            isFinalizingStop = true
            offlineFinish = nil
            finish()
            return
        }
        #endif
        if let request = recognitionRequest {
            request.endAudio()
            recognitionRequest = nil
        }

        if let finish = analyzerInputFinish {
            analyzerInputFinish = nil
            finish()
        }
        if let finalize = analyzerFinalize {
            analyzerFinalize = nil
            // Keep `analyzerCancel` intact so a quick restart can cancel the running analyzer.
            isFinalizingStop = true
            let generation = sessionGeneration
            let resultsTask = analyzerResultsTask
            analyzerFinalizeTask?.cancel()
            analyzerFinalizeTask = Task { [weak self] in
                await finalize()
                guard !Task.isCancelled else { return }
                await resultsTask?.value
                guard !Task.isCancelled else { return }
                await MainActor.run {
                    guard let self, self.sessionGeneration == generation else { return }
                    self.isFinalizingStop = false
                    self.analyzerFinalizeTask = nil
                    self.analyzerResultsTask = nil
                    self.analyzerTask = nil
                    self.analyzerCancel = nil
                    self.finalizeFallbackTranscriptIfNeeded()
                    self.deactivateAudioSessionIfNeeded()
                }
            }
            return
        }

        if recognitionTask == nil {
            isFinalizingStop = false
            legacyFallbackTask?.cancel()
            legacyFallbackTask = nil
            finalizeFallbackTranscriptIfNeeded()
            deactivateAudioSessionIfNeeded()
        } else {
            // Only editable drafts can use a partial result on timeout.
            let generation = sessionGeneration
            isFinalizingStop = true
            legacyFallbackTask?.cancel()
            legacyFallbackTask = Task { [weak self] in
                try? await Task.sleep(for: .milliseconds(600))
                await MainActor.run {
                    guard let self,
                          self.sessionGeneration == generation,
                          !Task.isCancelled,
                          self.recognitionTask != nil else { return }
                    self.isFinalizingStop = false
                    self.legacyFallbackTask = nil
                    self.recognitionTask?.cancel()
                    self.recognitionTask = nil
                    self.finalizeFallbackTranscriptIfNeeded()
                    self.deactivateAudioSessionIfNeeded()
                }
            }
        }
    }

    func finishSegment() async { await flush?() }

    func endLiveInput() {
        cancelListening()
        liveEngine = nil
        partialTranscript = ""
        finalTranscript = ""
        onFinal = nil
        onConfigurationChange = nil
        onSegment = nil
        onLevel = nil
        VoiceLevel.shared.rest()
    }

    func cancelListening() {
        sessionGeneration += 1
        isPreparing = false
        isListening = false
        isFinalizingStop = false
        bargeInGate.stopListening()
        activeOrigin = nil
        transcriptAccumulator.reset()
        emittedFinal = true

        stopAudioEngine()

        #if os(macOS)
        offlineFinish?()
        offlineFinish = nil
        offlineTask?.cancel()
        offlineTask = nil
        offlineWorker?.close()
        offlineWorker = nil
        #endif
        legacyFallbackTask?.cancel()
        legacyFallbackTask = nil
        recognitionRequest?.endAudio()
        recognitionRequest = nil
        recognitionTask?.cancel()
        recognitionTask = nil

        analyzerFinalizeTask?.cancel()
        analyzerFinalizeTask = nil
        analyzerTask?.cancel()
        analyzerTask = nil
        analyzerResultsTask?.cancel()
        analyzerResultsTask = nil
        analyzerInputFinish?()
        analyzerInputFinish = nil
        let cancel = analyzerCancel
        analyzerCancel = nil
        analyzerFinalize = nil
        if let cancel {
            Task { await cancel() }
        }
        deactivateAudioSessionIfNeeded()
    }

    deinit {
        #if os(macOS)
        offlineTask?.cancel()
        offlineWorker?.close()
        #endif
        levels?.cancel()
        if let configurationObserver { NotificationCenter.default.removeObserver(configurationObserver) }
        legacyFallbackTask?.cancel()
        recognitionRequest?.endAudio()
        recognitionTask?.cancel()
        analyzerInputFinish?()
        analyzerFinalizeTask?.cancel()
        analyzerResultsTask?.cancel()
        analyzerTask?.cancel()
        if let cancel = analyzerCancel {
            Task { await cancel() }
        }
        if let engine = audioEngine {
            engine.inputNode.removeTap(onBus: 0)
            engine.stop()
        }
        #if os(iOS)
        if ownsAudioSession {
            Task { @MainActor in
                SharedAudioSession.deactivate(owner: .speechInput)
            }
        }
        #endif
    }

    /// Downloads the on-device language pack on OS 26+ after the user taps `Download language`.
    /// Returns `false` on older OS versions, where the UI directs the user to Settings instead.
    func downloadLanguagePack(for locale: Locale) async -> Bool {
        #if compiler(>=6.2)
        if #available(iOS 26.0, macOS 26.0, *) {
            isPreparing = true
            defer { isPreparing = false }
            guard let equivalent = await DictationTranscriber.supportedLocale(equivalentTo: locale) else {
                error = .speechUnavailable
                return false
            }
            let transcriber = DictationTranscriber(locale: equivalent, preset: .progressiveLongDictation)
            do {
                if let request = try await AssetInventory.assetInstallationRequest(supporting: [transcriber]) {
                    try await request.downloadAndInstall()
                }
                error = nil
                return true
            } catch {
                self.error = .dictationFailed
                return false
            }
        }
        #endif
        return false
    }

    // MARK: - Permissions

    private func requestPermissionsIfNeeded(speech: Bool) async -> Bool {
        let micPermission = AVAudioApplication.shared.recordPermission
        switch micPermission {
        case .granted:
            break
        case .denied:
            error = .microphoneDenied
            return false
        case .undetermined:
            let granted = await AVAudioApplication.requestRecordPermission()
            guard granted else {
                error = .microphoneDenied
                return false
            }
        @unknown default:
            error = .microphoneDenied
            return false
        }

        guard !Task.isCancelled else { return false }
        guard speech else { return true }
        let speechStatus = SFSpeechRecognizer.authorizationStatus()
        switch speechStatus {
        case .authorized:
            return true
        case .denied, .restricted:
            error = .speechPermissionDenied
            return false
        case .notDetermined:
            let status = await Self.requestSpeechAuthorization()
            guard status == .authorized else {
                error = .speechPermissionDenied
                return false
            }
            return true
        @unknown default:
            error = .speechPermissionDenied
            return false
        }
    }

    private static func requestSpeechAuthorization() async -> SFSpeechRecognizerAuthorizationStatus {
        await withCheckedContinuation { continuation in
            SFSpeechRecognizer.requestAuthorization { status in
                continuation.resume(returning: status)
            }
        }
    }

    // MARK: - OS 26+ SpeechAnalyzer path

    #if compiler(>=6.2)
    @available(iOS 26.0, macOS 26.0, *)
    private func startWithSpeechAnalyzer(
        origin: ListeningOrigin,
        locale: Locale,
        dictionary: DictationDictionary,
        generation: Int
    ) async -> Bool {
        guard let equivalent = await DictationTranscriber.supportedLocale(equivalentTo: locale) else {
            guard generation == sessionGeneration, !Task.isCancelled else { return false }
            error = .missingLanguage(
                name: Self.localizedLanguageName(for: locale),
                identifier: locale.identifier
            )
            return false
        }
        guard generation == sessionGeneration, !Task.isCancelled else { return false }

        let transcriber = DictationTranscriber(locale: equivalent, preset: .progressiveLongDictation)
        let assetStatus = await AssetInventory.status(forModules: [transcriber])
        guard generation == sessionGeneration, !Task.isCancelled else { return false }
        // A system dictation pack can be installed for this locale even when
        // the inventory reports the requested preset as merely supported.
        var available = assetStatus == .installed
        if !available, assetStatus == .supported, origin == .userSlingshot {
            available = await DictationTranscriber.installedLocales.contains { $0.identifier == equivalent.identifier }
        }
        guard generation == sessionGeneration, !Task.isCancelled else { return false }
        guard available else {
            error = .missingLanguage(
                name: Self.localizedLanguageName(for: equivalent),
                identifier: equivalent.identifier
            )
            return false
        }

        let analyzer = SpeechAnalyzer(modules: [transcriber])
        let terms = Self.buildContextualStrings(from: dictionary, limit: DictationDictionary.speechAnalyzerLimit)
        if !terms.isEmpty {
            let context = AnalysisContext()
            context.contextualStrings = [.general: terms]
            try? await analyzer.setContext(context)
            guard generation == sessionGeneration, !Task.isCancelled else { return false }
        }

        guard let targetFormat = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [transcriber]) else {
            guard generation == sessionGeneration, !Task.isCancelled else { return false }
            error = .speechUnavailable
            return false
        }

        guard generation == sessionGeneration, !Task.isCancelled else { return false }

        do {
            try activateAudioSessionForDictation()
        } catch {
            self.error = .dictationFailed
            return false
        }

        guard let engine = makeEngine(origin) else { return false }
        let inputNode = engine.inputNode
        let inputFormat = inputNode.outputFormat(forBus: 0)
        guard inputFormat.sampleRate > 0, inputFormat.channelCount > 0 else {
            deactivateAudioSessionIfNeeded()
            error = .dictationFailed
            return false
        }

        let (inputSequence, inputContinuation) = AsyncStream.makeStream(
            of: AnalyzerInput.self, bufferingPolicy: .bufferingNewest(32)
        )
        guard Self.installAnalyzerTap(
            on: inputNode,
            inputFormat: inputFormat,
            targetFormat: targetFormat,
            continuation: inputContinuation,
            onEnergy: meter(generation: generation)
        ) else {
            inputContinuation.finish()
            deactivateAudioSessionIfNeeded()
            error = .dictationFailed
            return false
        }

        engine.prepare()
        do {
            try engine.start()
        } catch {
            inputNode.removeTap(onBus: 0)
            inputContinuation.finish()
            deactivateAudioSessionIfNeeded()
            self.error = .dictationFailed
            return false
        }

        began(engine, generation: generation)
        analyzerInputFinish = { inputContinuation.finish() }
        if origin == .userSlingshot { flush = { try? await analyzer.finalize(through: nil) } }
        analyzerFinalize = { try? await analyzer.finalizeAndFinishThroughEndOfInput() }
        analyzerCancel = { await analyzer.cancelAndFinishNow() }

        activeOrigin = origin
        if bargeInGate.beginListening(origin: origin) {
            onBargeInDetected?()
        }

        analyzerResultsTask = Task { [weak self] in
            do {
                for try await result in transcriber.results {
                    guard let self, self.sessionGeneration == generation else { break }
                    let text = String(result.text.characters)
                    if origin == .userSlingshot {
                        self.onSegment?(text, result.isFinal)
                        continue
                    }
                    self.transcriptAccumulator.record(segment: text, isFinal: result.isFinal)
                    let combined = self.transcriptAccumulator.combined
                    self.partialTranscript = combined
                    self.onPartial?(combined)
                }
                guard let self, self.sessionGeneration == generation, !Task.isCancelled else { return }
                self.recordFinalTranscript(self.transcriptAccumulator.transcript(for: origin))
                self.stopAudioEngine()
                self.isListening = false
                self.isFinalizingStop = false
                self.bargeInGate.stopListening()
                self.activeOrigin = nil
                self.analyzerInputFinish = nil
                self.analyzerFinalize = nil
                self.analyzerCancel = nil
                self.analyzerResultsTask = nil
                self.analyzerTask = nil
                self.deactivateAudioSessionIfNeeded()
            } catch {
                guard let self, self.sessionGeneration == generation, !Task.isCancelled else { return }
                self.failActiveAnalyzer(generation: generation, error: .dictationFailed)
            }
        }

        analyzerTask = Task { [weak self] in
            do {
                try await analyzer.start(inputSequence: inputSequence)
            } catch {
                guard let self, self.sessionGeneration == generation, !Task.isCancelled else { return }
                self.failActiveAnalyzer(generation: generation, error: .dictationFailed)
            }
        }

        isPreparing = false
        isListening = true
        return true
    }
    #endif

    // MARK: - OS 17 to 25 SFSpeechRecognizer path

    private func startWithLegacyRecognizer(
        origin: ListeningOrigin,
        locale: Locale,
        dictionary: DictationDictionary,
        generation: Int
    ) -> Bool {
        guard let recognizer = SFSpeechRecognizer(locale: locale), recognizer.isAvailable else {
            error = .speechUnavailable
            return false
        }

        if let configError = Self.onDeviceConfigurationError(
            supportsOnDevice: recognizer.supportsOnDeviceRecognition,
            locale: locale
        ) {
            error = configError
            return false
        }

        do {
            try activateAudioSessionForDictation()
        } catch {
            self.error = .dictationFailed
            return false
        }

        guard let engine = makeEngine(origin) else { return false }
        let inputNode = engine.inputNode
        let inputFormat = inputNode.outputFormat(forBus: 0)
        guard inputFormat.sampleRate > 0, inputFormat.channelCount > 0 else {
            deactivateAudioSessionIfNeeded()
            error = .dictationFailed
            return false
        }

        let request = SFSpeechAudioBufferRecognitionRequest()
        request.requiresOnDeviceRecognition = true
        request.shouldReportPartialResults = true
        request.contextualStrings = Self.buildContextualStrings(
            from: dictionary,
            limit: DictationDictionary.speechRecognizerLimit
        )

        Self.installLegacyTap(
            on: inputNode,
            format: inputFormat,
            request: request,
            onEnergy: meter(generation: generation)
        )

        engine.prepare()
        do {
            try engine.start()
        } catch {
            inputNode.removeTap(onBus: 0)
            deactivateAudioSessionIfNeeded()
            self.error = .dictationFailed
            return false
        }

        began(engine, generation: generation)
        recognitionRequest = request
        activeOrigin = origin
        if bargeInGate.beginListening(origin: origin) {
            onBargeInDetected?()
        }

        recognitionTask = recognizer.recognitionTask(with: request) { [weak self] result, err in
            let text = result?.bestTranscription.formattedString
            let isFinal = result?.isFinal ?? false
            let hasError = err != nil
            Task { @MainActor [weak self] in
                guard let self, self.sessionGeneration == generation else { return }
                if origin == .userSlingshot, let text, !hasError {
                    self.onSegment?(text, isFinal)
                    guard self.sessionGeneration == generation else { return }
                }
                if let text {
                    if isFinal {
                        self.isFinalizingStop = false
                        self.legacyFallbackTask?.cancel()
                        self.legacyFallbackTask = nil
                        let resolved = Self.resolvedFinalTranscript(
                            callbackText: text,
                            partialTranscript: self.partialTranscript,
                            origin: origin, failed: hasError
                        )
                        self.recordFinalTranscript(resolved)
                        self.recognitionTask = nil
                        self.recognitionRequest = nil
                        self.stopAudioEngine()
                        self.isListening = false
                        self.bargeInGate.stopListening()
                        self.activeOrigin = nil
                        self.deactivateAudioSessionIfNeeded()
                        return
                    } else if origin != .userSlingshot {
                        self.partialTranscript = text
                        self.onPartial?(text)
                    }
                }
                if hasError {
                    let wasActive = self.isListening
                    self.isFinalizingStop = false
                    self.legacyFallbackTask?.cancel()
                    self.legacyFallbackTask = nil
                    self.recognitionTask = nil
                    self.recognitionRequest = nil
                    self.stopAudioEngine()
                    self.isListening = false
                    self.bargeInGate.stopListening()
                    self.activeOrigin = nil
                    self.deactivateAudioSessionIfNeeded()
                    if !self.emittedFinal {
                        if wasActive && self.partialTranscript.isEmpty { self.error = .dictationFailed }
                        self.finalizeFallbackTranscriptIfNeeded()
                    }
                }
            }
        }

        isPreparing = false
        isListening = true
        return true
    }

    // MARK: - Finalization and audio helpers

    private func recordFinalTranscript(_ text: String) {
        guard !emittedFinal else { return }
        emittedFinal = true
        finalTranscript = text
        partialTranscript = text
        onFinal?(text)
    }

    private func finalizeFallbackTranscriptIfNeeded() {
        guard !emittedFinal else { return }
        recordFinalTranscript(Self.resolvedFinalTranscript(
            callbackText: finalTranscript, partialTranscript: partialTranscript, origin: transcriptOrigin
        ))
    }

    private func failActiveAnalyzer(generation: Int, error: VoiceControlError) {
        guard sessionGeneration == generation else { return }
        sessionGeneration += 1
        isPreparing = false
        isListening = false
        isFinalizingStop = false
        bargeInGate.stopListening()
        activeOrigin = nil
        stopAudioEngine()
        analyzerInputFinish?()
        analyzerInputFinish = nil
        analyzerFinalize = nil
        analyzerFinalizeTask?.cancel()
        analyzerFinalizeTask = nil
        analyzerResultsTask?.cancel()
        analyzerResultsTask = nil
        analyzerTask?.cancel()
        analyzerTask = nil
        let cancel = analyzerCancel
        analyzerCancel = nil
        if let cancel {
            Task { await cancel() }
        }
        self.error = error
        recordFinalTranscript("")
        deactivateAudioSessionIfNeeded()
    }

    private func makeEngine(_ origin: ListeningOrigin) -> AVAudioEngine? {
        guard origin == .userSlingshot else { return AVAudioEngine() }
        #if os(macOS)
        let wantVP = DictationModel.processing(whenReading: prefersVoiceProcessing,
                                                builtIn: DefaultMicrophone.builtInRoute())
        #else
        let wantVP = prefersVoiceProcessing
        #endif
        if let existing = liveEngine, existing.inputNode.isVoiceProcessingEnabled != wantVP {
            existing.stop()
            liveEngine = nil
        }
        let engine = liveEngine ?? AVAudioEngine()
        do {
            if wantVP && !engine.inputNode.isVoiceProcessingEnabled {
                try engine.inputNode.setVoiceProcessingEnabled(true)
                // The microphone stays open. Music and the reading keep their loudness.
                engine.inputNode.voiceProcessingOtherAudioDuckingConfiguration = .init(
                    enableAdvancedDucking: false, duckingLevel: .min
                )
            }
            liveEngine = engine
            return engine
        } catch {
            deactivateAudioSessionIfNeeded()
            self.error = .dictationFailed
            return nil
        }
    }

    private func began(_ engine: AVAudioEngine, generation: Int) {
        audioEngine = engine
        guard liveEngine != nil else { return }
        // Never tear down the engine on its own notification queue.
        let changed: @Sendable () -> Void = { [weak self] in
            Task { @MainActor in
                guard let self, self.sessionGeneration == generation else { return }
                self.onConfigurationChange?()
            }
        }
        configurationObserver = NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange, object: engine, queue: nil
        ) { _ in changed() }
        #if os(macOS)
        microphone = DefaultMicrophone(changed: changed)
        #endif
    }

    private func meter(generation: Int) -> @Sendable (Float) -> Void {
        let (stream, input) = AsyncStream.makeStream(of: Float.self, bufferingPolicy: .bufferingNewest(4))
        let live = liveEngine != nil
        levels?.cancel()
        levels = Task { [weak self] in
            for await rms in stream {
                guard let self, self.sessionGeneration == generation else { break }
                if live { self.onLevel?(rms) }
                else if self.bargeInGate.speechEnergyDetected() { self.onBargeInDetected?() }
            }
        }
        return { rms in
            VoiceLevel.shared.hear(rms: rms)
            if live || rms >= Self.bargeInRMSThreshold { input.yield(rms) }
        }
    }

    private func stopAudioEngine() {
        if let configurationObserver { NotificationCenter.default.removeObserver(configurationObserver) }
        configurationObserver = nil
        #if os(macOS)
        microphone = nil
        #endif
        flush = nil
        levels?.cancel()
        levels = nil
        guard let engine = audioEngine else { return }
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
        audioEngine = nil
    }

    private func activateAudioSessionForDictation() throws {
        #if os(iOS)
        try SharedAudioSession.activateForCapture(
            owner: .speechInput,
            mode: .voiceChat,
            options: [.defaultToSpeaker, .allowBluetoothHFP]
        )
        ownsAudioSession = true
        #endif
    }

    private func deactivateAudioSessionIfNeeded() {
        #if os(iOS)
        guard ownsAudioSession else { return }
        ownsAudioSession = false
        SharedAudioSession.deactivate(owner: .speechInput)
        #endif
    }

    // Nonisolated tap installers avoid @MainActor assertions on the real-time audio thread.
    private nonisolated static let tapBufferSize: AVAudioFrameCount = {
        #if os(macOS)
        return 4096
        #else
        return 1024
        #endif
    }()

    private nonisolated static func installLegacyTap(
        on inputNode: AVAudioInputNode,
        format: AVAudioFormat,
        request: SFSpeechAudioBufferRecognitionRequest,
        onEnergy: @escaping @Sendable (Float) -> Void
    ) {
        let one = inputNode.isVoiceProcessingEnabled ? voiceChannel(of: format) : nil
        inputNode.removeTap(onBus: 0)
        inputNode.installTap(onBus: 0, bufferSize: tapBufferSize, format: format) { buffer, _ in
            onEnergy(bufferRMS(buffer))
            guard let voice = one.map({ firstChannel(of: buffer, as: $0) }) ?? buffer else { return }
            request.append(voice)
        }
    }

    /// With voice processing a Mac hands over all its microphones side by side, and only the first channel is the cleaned voice.
    nonisolated static func voiceChannel(of format: AVAudioFormat) -> AVAudioFormat? {
        guard format.channelCount > 1 else { return nil }
        return AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: format.sampleRate, channels: 1, interleaved: false)
    }

    nonisolated static func firstChannel(of buffer: AVAudioPCMBuffer, as format: AVAudioFormat) -> AVAudioPCMBuffer? {
        guard let from = buffer.floatChannelData?[0],
              let one = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: buffer.frameLength),
              let to = one.floatChannelData?[0] else { return nil }
        for frame in 0..<Int(buffer.frameLength) { to[frame] = from[frame * buffer.stride] }
        one.frameLength = buffer.frameLength
        return one
    }

    #if compiler(>=6.2)
    @available(iOS 26.0, macOS 26.0, *)
    private nonisolated static func installAnalyzerTap(
        on inputNode: AVAudioInputNode,
        inputFormat: AVAudioFormat,
        targetFormat: AVAudioFormat,
        continuation: AsyncStream<AnalyzerInput>.Continuation,
        onEnergy: @escaping @Sendable (Float) -> Void
    ) -> Bool {
        let one = inputNode.isVoiceProcessingEnabled ? voiceChannel(of: inputFormat) : nil
        let heard = one ?? inputFormat
        let converter = heard == targetFormat ? nil : AVAudioConverter(from: heard, to: targetFormat)
        if heard != targetFormat && converter == nil {
            return false
        }
        inputNode.removeTap(onBus: 0)
        inputNode.installTap(onBus: 0, bufferSize: tapBufferSize, format: inputFormat) { buffer, _ in
            onEnergy(bufferRMS(buffer))
            guard let buffer = one.map({ firstChannel(of: buffer, as: $0) }) ?? buffer else { return }
            if let converter {
                guard let converted = convertBuffer(buffer, using: converter, to: targetFormat) else {
                    return
                }
                continuation.yield(AnalyzerInput(buffer: converted))
            } else {
                continuation.yield(AnalyzerInput(buffer: buffer))
            }
        }
        return true
    }

    #endif

    private nonisolated static func convertBuffer(
        _ input: AVAudioPCMBuffer,
        using converter: AVAudioConverter,
        to targetFormat: AVAudioFormat
    ) -> AVAudioPCMBuffer? {
        let ratio = targetFormat.sampleRate / max(1.0, input.format.sampleRate)
        let capacity = max(1024, AVAudioFrameCount(Double(input.frameLength) * ratio) + 16)
        guard let output = AVAudioPCMBuffer(pcmFormat: targetFormat, frameCapacity: capacity) else {
            return nil
        }
        var supplied = false
        var conversionError: NSError?
        let status = converter.convert(to: output, error: &conversionError) { _, outStatus in
            if supplied {
                outStatus.pointee = .noDataNow
                return nil
            }
            supplied = true
            outStatus.pointee = .haveData
            return input
        }
        guard status != .error, conversionError == nil, output.frameLength > 0 else {
            return nil
        }
        return output
    }
    private nonisolated static func bufferRMS(_ buffer: AVAudioPCMBuffer) -> Float {
        let frames = Int(buffer.frameLength)
        guard frames > 0, let channel = buffer.floatChannelData?[0] else { return 0 }
        var sum: Float = 0
        for index in 0..<frames {
            let sample = channel[index]
            sum += sample * sample
        }
        return sqrtf(sum / Float(frames))
    }
}

#if os(macOS)
extension SpeechInput {
    private func startOffline(
        _ model: DictationModel, origin: ListeningOrigin, locale: Locale, vocabulary: [String], generation: Int
    ) async -> Bool {
        guard model.accepts(locale), model.downloaded, let executable = DictationModel.executable,
              FileManager.default.isExecutableFile(atPath: executable.path),
              let code = locale.language.languageCode?.identifier else {
            isPreparing = false
            error = .offlineSpeechUnavailable
            return false
        }
        let hints = DictationModel.hints(vocabulary, origin: origin, language: code)
        let worker = DictationWorker(executable: executable, file: model.file, language: code, vocabulary: hints)
        offlineWorker = worker
        do {
            try Task.checkCancellation()
            guard sessionGeneration == generation else { return false }
            guard let engine = makeEngine(origin) else { throw DictationModel.Failure.unavailable }
            // Capture the first word while verifying the model and preparing Metal.
            // Even a slow startup has a bounded queue, never a file on disk.
            let (stream, frames) = AsyncThrowingStream.makeStream(of: [Float].self, bufferingPolicy: .bufferingOldest(192))
            let node = engine.inputNode
            try Self.installOfflineTap(node, frames: frames, meter: meter(generation: generation))
            do {
                engine.prepare()
                try engine.start()
            } catch {
                node.removeTap(onBus: 0)
                frames.finish()
                throw error
            }
            began(engine, generation: generation)
            activeOrigin = origin
            offlineFinish = { frames.finish() }
            isPreparing = false
            isListening = true
            if bargeInGate.beginListening(origin: origin) { onBargeInDetected?() }
            let live = origin == .userSlingshot
            offlineTask = Task { [weak self] in
                var phrase = DictationPhrase()
                var draft = ""
                do {
                    let check = Task.detached(priority: .userInitiated) { try model.verify(model.file) }
                    try await withTaskCancellationHandler { try await check.value } onCancel: { check.cancel() }
                    try Task.checkCancellation()
                    try await worker.start()
                } catch {
                    self?.endOffline(generation: generation, result: "", problem: .offlineSpeechUnavailable)
                    return
                }
                do {
                    for try await frame in stream {
                        guard !Task.isCancelled, self?.sessionGeneration == generation else { return }
                        let rms = sqrtf(frame.reduce(0) { $0 + $1 * $1 } / Float(frame.count))
                        guard let clip = try phrase.append(frame, rms: rms) else { continue }
                        let words = try await worker.transcribe(clip)
                        guard !Task.isCancelled, self?.sessionGeneration == generation, !words.isEmpty else { continue }
                        if live {
                            self?.onSegment?(words, true)
                        } else {
                            draft = [draft, words].filter { !$0.isEmpty }.joined(separator: " ")
                            self?.partialTranscript = draft
                            self?.onPartial?(draft)
                        }
                    }
                    if !live, let clip = phrase.finish() {
                        let words = try await worker.transcribe(clip)
                        draft = [draft, words].filter { !$0.isEmpty }.joined(separator: " ")
                    }
                    self?.endOffline(generation: generation, result: draft, problem: nil)
                } catch {
                    let tooLong = (error as? DictationModel.Failure) == .tooLong
                    self?.endOffline(generation: generation, result: "", problem: tooLong ? .offlinePhraseTooLong : .offlineSpeechInterrupted)
                }
            }
            return true
        } catch {
            worker.close()
            guard sessionGeneration == generation else { return false }
            cancelListening()
            self.error = .offlineSpeechInterrupted
            return false
        }
    }

    private func endOffline(generation: Int, result: String, problem: VoiceControlError?) {
        guard sessionGeneration == generation, !Task.isCancelled else { return }
        stopAudioEngine()
        bargeInGate.stopListening()
        offlineWorker?.close()
        offlineWorker = nil
        offlineTask = nil
        offlineFinish = nil
        activeOrigin = nil
        isListening = false
        isFinalizingStop = false
        error = problem
        recordFinalTranscript(result)
    }

    /// The real-time thread does no model work. Fail the phrase if conversion fails
    /// or the consumer cannot keep up, since a dropped word could change intent.
    private nonisolated static func installOfflineTap(
        _ node: AVAudioInputNode, frames: AsyncThrowingStream<[Float], Error>.Continuation,
        meter: @escaping @Sendable (Float) -> Void
    ) throws {
        let source = node.outputFormat(forBus: 0)
        let mono = node.isVoiceProcessingEnabled ? voiceChannel(of: source) : nil
        guard source.sampleRate > 0, source.channelCount > 0,
              let target = AVAudioFormat(standardFormatWithSampleRate: 16_000, channels: 1),
              let converter = AVAudioConverter(from: mono ?? source, to: target) else {
            throw DictationModel.Failure.unavailable
        }
        node.removeTap(onBus: 0)
        node.installTap(onBus: 0, bufferSize: 2048, format: source) { buffer, _ in
            let voice = mono.map { firstChannel(of: buffer, as: $0) } ?? buffer
            guard let voice, let pcm = convertBuffer(voice, using: converter, to: target),
                  let data = pcm.floatChannelData?[0] else {
                frames.finish(throwing: DictationModel.Failure.lostAudio)
                return
            }
            meter(bufferRMS(pcm))
            if case .dropped = frames.yield(Array(UnsafeBufferPointer(start: data, count: Int(pcm.frameLength)))) {
                frames.finish(throwing: DictationModel.Failure.lostAudio)
            }
        }
    }
}
#endif
