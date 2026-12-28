import Foundation
import Observation

/// The better voices. The Mac keeps them and speaks for every device, so the phone stores nothing.
@MainActor
@Observable
final class MacVoices {
    static let shared = MacVoices()

    private(set) var now: VoicesNow?
    private(set) var problem: String?
    /// The voice that somebody tapped and hears right now.
    private(set) var sampling: String?
    private(set) var sampleFailed = false
    private var saving: Task<Void, Never>?
    var isSaving: Bool { saving != nil }

    @ObservationIgnored private var helper: (any VoicesHelper)?
    /// Whether the Mac answers at the moment. Without it each device reads with its own voice.
    @ObservationIgnored var isReachable: () -> Bool = { true }
    @ObservationIgnored private let player: any SoundPlaying
    @ObservationIgnored private var sample: Task<Void, Never>?
    /// Counts what a person changed, so that an older answer never undoes it on the screen.
    @ObservationIgnored private var changes = 0

    #if os(macOS)
    private static let isFar = false
    #else
    private static let isFar = true
    #endif

    init(player: (any SoundPlaying)? = nil) {
        self.player = player ?? SoundPlayer()
    }

    func connect(_ helper: (any VoicesHelper)?) {
        if helper != nil, helper === self.helper {
            Task { await look() }
            return
        }
        saving?.cancel()
        saving = nil
        self.helper = helper
        changes += 1
        now = nil
        problem = nil
        stopSample()
        if helper != nil { Task { await look() } }
    }

    // MARK: - Reading aloud

    /// Whether the Mac reads aloud now. What this device remembers may be old when it says no, so that is asked again.
    func readsAloud() async -> Bool {
        guard helper != nil, isReachable() else { return false }
        if now?.readsAloud != true { await look(patience: 1) }
        return now?.readsAloud == true
    }

    func sound(of text: String, patience: TimeInterval) async throws -> Data {
        guard let helper, isReachable() else { throw APIError.notConfigured }
        do {
            return try await helper.speak(text, small: Self.isFar, patience: patience)
        } catch {
            if (error as? APIError)?.statusCode != nil { Task { await look() } }
            throw error
        }
    }

    /// How fast the voice of this device itself should read.
    var speed: Double { now?.speed ?? 1 }

    /// Better voices could be had, and nobody has said no to them.
    var isOffering: Bool { now.map { $0.state == .missing && !$0.voice.isEmpty } ?? false }

    // MARK: - The page

    func look(patience: TimeInterval = 10) async {
        guard let helper else { problem = Copy.Screen.labelNotConnected; return }
        guard !isSaving else { return }
        let before = changes
        do {
            let answer = try await helper.fetchVoices(patience: patience)
            guard before == changes else { return }
            now = answer
            problem = nil
        } catch {
            guard before == changes, now == nil, !Task.isCancelled else { return }
            problem = (error as? APIError)?.isMissingRoute == true ? Copy.Voices.update : error.localizedDescription
        }
    }

    /// Chooses a voice, and lets a person hear it. An empty name is the voice of each device's own system.
    func choose(_ id: String) {
        guard now?.state != .unavailable else { return }
        change(playing: id) { $0.voice = id }
    }

    func choose(speed: Double) {
        change(playing: now?.state == .unavailable ? "" : (now?.voice ?? "")) { $0.speed = speed }
    }

    private func change(playing id: String, _ apply: (inout VoicesNow) -> Void) {
        guard var next = now else { return }
        apply(&next)
        now = next
        play(id)
        let (voice, speed) = (next.voice, next.speed)
        send { try await $0.chooseVoice(voice, speed: speed) }
    }

    func download() { send { try await $0.downloadVoices() } }
    func stopDownload() { send { try await $0.stopVoiceDownload() } }
    func remove() { send { try await $0.removeVoices() } }

    private func send(_ call: @escaping @Sendable (any VoicesHelper) async throws -> VoicesNow) {
        guard let helper else { return }
        changes += 1
        let mine = changes
        problem = nil
        // The last tap should win on the Mac as well as on this screen.
        let earlier = saving
        saving = Task {
            await earlier?.value
            guard !Task.isCancelled, helper === self.helper else { return }
            do {
                let answer = try await call(helper)
                guard mine == changes else { return }
                saving = nil
                now = answer
            } catch {
                guard mine == changes else { return }
                saving = nil
                await look()
                if mine == changes && !error.isCancellation { problem = error.localizedDescription }
            }
        }
    }

    // MARK: - A few words of a voice

    private func play(_ id: String) {
        stopSample()
        guard let helper, !id.isEmpty else { return }
        SpeechPlayback.shared.stop()
        sampling = id
        sample = Task {
            defer { if !Task.isCancelled { sampling = nil } }
            do {
                let sound = try await helper.fetchVoiceSample(id)
                guard !Task.isCancelled else { return }
                #if os(iOS)
                guard SharedAudioSession.activateForPlayback() else { sampleFailed = true; return }
                defer { if !Task.isCancelled { SharedAudioSession.deactivate(owner: .speechOutput) } }
                #endif
                try await player.play(sound, speed: speed)
            } catch {
                if !Task.isCancelled && !error.isCancellation { sampleFailed = true }
            }
        }
    }

    func stopSample() {
        sampleFailed = false
        sample?.cancel()
        sample = nil
        guard sampling != nil else { return }
        sampling = nil
        player.stop()
        #if os(iOS)
        SharedAudioSession.deactivate(owner: .speechOutput)
        #endif
    }
}
