import AVFAudio
import Combine
import Foundation

/// Records opt-in AAC `.m4a` clips (16 kHz mono, 4 MB raw / 5 min cap) for audio-capable models.
/// Temporary files are removed on completion, cancellation, or error, and audio bytes are never logged.
@MainActor
final class AudioRecorder: ObservableObject {
    nonisolated static let maxRawBytes = AudioPayload.maxRawBytes
    nonisolated static let maxDurationSeconds: TimeInterval = AudioPayload.maxDurationSeconds
    /// Leaves headroom below 4 MB so finalizing the `.m4a` container header does not exceed the cap.
    nonisolated static let autoStopSizeHeadroomBytes = 64 * 1024
    nonisolated static let autoStopSizeThresholdBytes = maxRawBytes - autoStopSizeHeadroomBytes

    nonisolated static var recordingSettings: [String: Any] {
        [
            AVFormatIDKey: Int(kAudioFormatMPEG4AAC),
            AVSampleRateKey: 16_000,
            AVNumberOfChannelsKey: 1,
            AVEncoderAudioQualityKey: AVAudioQuality.high.rawValue,
            AVEncoderBitRateKey: 48_000,
        ]
    }

    @Published private(set) var isRecording = false
    @Published private(set) var elapsedSeconds: TimeInterval = 0
    @Published private(set) var error: VoiceControlError?

    var onAutoStopped: ((AudioPayload) -> Void)?

    private var recorder: AVAudioRecorder?
    private var delegate: RecorderDelegate?
    private var currentURL: URL?
    private var startedAt: Date?
    private var lastRecorderTime: TimeInterval = 0
    private var pollTask: Task<Void, Never>?
    private var recordingGeneration = 0
    private var ownsAudioSession = false

    // MARK: - Pure payload builder

    /// Reads the live on-disk file size without Foundation's `NSURL` resource cache.
    nonisolated static func currentFileSize(at url: URL) -> Int? {
        guard let attrs = try? FileManager.default.attributesOfItem(atPath: url.path),
              let number = attrs[.size] as? NSNumber else {
            return nil
        }
        return number.intValue
    }

    nonisolated static func clampedAutoStopDuration(_ rawDuration: TimeInterval) -> TimeInterval {
        guard rawDuration.isFinite else { return maxDurationSeconds }
        return min(maxDurationSeconds, max(0, rawDuration))
    }

    nonisolated static func buildPayload(
        fromFileAt url: URL,
        durationSeconds: TimeInterval,
        id: String = UUID().uuidString.lowercased()
    ) throws -> AudioPayload {
        guard durationSeconds.isFinite, durationSeconds <= maxDurationSeconds else {
            throw ClientEventValidationError.audioClipTooLong
        }
        let fileSize = currentFileSize(at: url) ?? 0
        guard fileSize > 0 else {
            throw CocoaError(.fileReadUnknown)
        }
        guard fileSize <= maxRawBytes else {
            throw ClientEventValidationError.audioClipTooLarge
        }
        let data = try Data(contentsOf: url)
        guard data.count <= maxRawBytes else {
            throw ClientEventValidationError.audioClipTooLarge
        }
        return AudioPayload(
            id: id,
            mime: AudioPayload.defaultMIME,
            rawData: data,
            durationSeconds: max(0, durationSeconds)
        )
    }

    nonisolated static func deleteFileIfPresent(_ url: URL?) {
        guard let url else { return }
        try? FileManager.default.removeItem(at: url)
    }

    // MARK: - Recording lifecycle

    @discardableResult
    func startRecording() async -> Bool {
        if isRecording {
            cancelRecording()
        }
        error = nil
        elapsedSeconds = 0
        lastRecorderTime = 0
        recordingGeneration += 1
        let generation = recordingGeneration

        let micAllowed = await requestMicrophonePermission()
        guard generation == recordingGeneration, !Task.isCancelled else {
            return false
        }
        guard micAllowed else {
            error = .microphoneDenied
            return false
        }

        do {
            try activateAudioSession()
        } catch {
            self.error = .recordingFailed
            return false
        }

        let tempURL = FileManager.default.temporaryDirectory
            .appendingPathComponent("hg-audio-\(UUID().uuidString.lowercased()).m4a")

        do {
            let avRecorder = try AVAudioRecorder(url: tempURL, settings: Self.recordingSettings)
            let recDelegate = RecorderDelegate(generation: generation) { [weak self] callbackGeneration, success in
                Task { @MainActor [weak self] in
                    self?.handleRecorderEvent(generation: callbackGeneration, didFinishSuccessfully: success)
                }
            }
            avRecorder.delegate = recDelegate
            avRecorder.isMeteringEnabled = true
            guard avRecorder.prepareToRecord(), avRecorder.record(forDuration: Self.maxDurationSeconds) else {
                Self.deleteFileIfPresent(tempURL)
                deactivateAudioSession()
                error = .recordingFailed
                return false
            }

            recorder = avRecorder
            delegate = recDelegate
            currentURL = tempURL
            startedAt = Date()
            lastRecorderTime = 0
            isRecording = true
            startPolling(fileURL: tempURL, generation: generation)
            return true
        } catch {
            Self.deleteFileIfPresent(tempURL)
            deactivateAudioSession()
            self.error = .recordingFailed
            return false
        }
    }

    deinit {
        pollTask?.cancel()
        recorder?.delegate = nil
        recorder?.stop()
        Self.deleteFileIfPresent(currentURL)
        #if os(iOS)
        if ownsAudioSession {
            Task { @MainActor in
                SharedAudioSession.deactivate(owner: .audioRecorder)
            }
        }
        #endif
    }

    func stopRecording() -> AudioPayload? {
        // Clamp to the 5-minute recorder cap so stopping right at 300 s does not discard the clip.
        finishRecording(clampDurationToLimit: true)
    }

    private func finishRecording(clampDurationToLimit: Bool) -> AudioPayload? {
        guard isRecording else { return nil }
        let rawDuration = currentDuration()
        let duration = clampDurationToLimit ? Self.clampedAutoStopDuration(rawDuration) : rawDuration
        let url = currentURL
        recordingGeneration += 1
        tearDownRecorder()
        defer {
            Self.deleteFileIfPresent(url)
            deactivateAudioSession()
        }

        guard let url else {
            error = .recordingFailed
            return nil
        }

        do {
            let payload = try Self.buildPayload(fromFileAt: url, durationSeconds: duration)
            error = nil
            return payload
        } catch let validation as ClientEventValidationError {
            error = validation == .audioClipTooLong ? .audioTooLong : .audioTooLarge
            return nil
        } catch {
            self.error = .recordingFailed
            return nil
        }
    }

    func cancelRecording() {
        recordingGeneration += 1
        let url = currentURL
        tearDownRecorder()
        Self.deleteFileIfPresent(url)
        deactivateAudioSession()
        elapsedSeconds = 0
    }

    // MARK: - Helpers

    private func handleRecorderEvent(generation: Int, didFinishSuccessfully success: Bool) {
        guard generation == recordingGeneration, isRecording else { return }
        if !success {
            cancelRecording()
            error = .recordingFailed
            return
        }
        if let payload = finishRecording(clampDurationToLimit: true) {
            onAutoStopped?(payload)
        }
    }

    private func startPolling(fileURL: URL, generation: Int) {
        pollTask?.cancel()
        pollTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(250))
                guard !Task.isCancelled,
                      let self,
                      self.recordingGeneration == generation,
                      self.isRecording else { break }
                let duration = self.currentDuration()
                self.elapsedSeconds = duration
                if let recorder = self.recorder {
                    recorder.updateMeters()
                    VoiceLevel.shared.hear(decibels: recorder.averagePower(forChannel: 0))
                }
                let fileSize = Self.currentFileSize(at: fileURL) ?? 0
                let hitDurationCap = duration >= Self.maxDurationSeconds
                if fileSize >= Self.autoStopSizeThresholdBytes || hitDurationCap {
                    if let payload = self.finishRecording(clampDurationToLimit: true) {
                        self.onAutoStopped?(payload)
                    }
                    break
                }
            }
        }
    }

    private func currentDuration() -> TimeInterval {
        if let recorder, recorder.currentTime > 0 {
            lastRecorderTime = recorder.currentTime
            return recorder.currentTime
        }
        if lastRecorderTime > 0 {
            return lastRecorderTime
        }
        return startedAt.map { Date().timeIntervalSince($0) } ?? elapsedSeconds
    }

    private func tearDownRecorder() {
        pollTask?.cancel()
        pollTask = nil
        recorder?.delegate = nil
        recorder?.stop()
        recorder = nil
        delegate = nil
        currentURL = nil
        startedAt = nil
        lastRecorderTime = 0
        isRecording = false
    }

    private func requestMicrophonePermission() async -> Bool {
        switch AVAudioApplication.shared.recordPermission {
        case .granted:
            return true
        case .denied:
            return false
        case .undetermined:
            return await AVAudioApplication.requestRecordPermission()
        @unknown default:
            return false
        }
    }

    private func activateAudioSession() throws {
        #if os(iOS)
        try SharedAudioSession.activateForCapture(
            owner: .audioRecorder,
            mode: .default,
            options: [.defaultToSpeaker, .allowBluetoothHFP]
        )
        ownsAudioSession = true
        #endif
    }

    private func deactivateAudioSession() {
        #if os(iOS)
        guard ownsAudioSession else { return }
        ownsAudioSession = false
        SharedAudioSession.deactivate(owner: .audioRecorder)
        #endif
    }
}

private final class RecorderDelegate: NSObject, AVAudioRecorderDelegate {
    private let generation: Int
    private let onFinished: (Int, Bool) -> Void

    init(generation: Int, onFinished: @escaping (Int, Bool) -> Void) {
        self.generation = generation
        self.onFinished = onFinished
    }

    func audioRecorderDidFinishRecording(_ recorder: AVAudioRecorder, successfully flag: Bool) {
        onFinished(generation, flag)
    }

    func audioRecorderEncodeErrorDidOccur(_ recorder: AVAudioRecorder, error: Error?) {
        onFinished(generation, false)
    }
}
