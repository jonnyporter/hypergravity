import Foundation

/// The better voices, as the Mac tells about them. Contract: docs/plan/voices.md.
struct VoicesNow: Decodable, Equatable, Sendable {
    enum State: String, Sendable { case missing = "none", coming, ready, unavailable }

    struct Voice: Decodable, Equatable, Identifiable, Sendable {
        let id: String
        let name: String
        let english: String
        let person: String

        var isBritish: Bool { english == "british" }
        var isWoman: Bool { person == "woman" }
    }

    var state: State
    /// Why they are not here, in words for a person.
    var why: String?
    /// The chosen one. Empty for the voice of each device's own system.
    var voice: String
    var speed: Double
    /// Of the download, 0...1.
    var progress: Double
    var line: String?
    let downloadBytes: Int64
    let voices: [Voice]

    /// Whether the Mac reads aloud, and not each device with its own voice.
    var readsAloud: Bool { state == .ready && !voice.isEmpty }
    var readingVoice: String { readsAloud ? chosen?.name ?? Copy.Voices.system : Copy.Voices.system }
    var chosen: Voice? { voices.first { $0.id == voice } }

    enum CodingKeys: String, CodingKey {
        case state, why, voice, speed, progress, line, voices
        case downloadBytes = "download_bytes"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        state = State(rawValue: try c.decode(String.self, forKey: .state)) ?? .unavailable
        why = c.kindly(.why)
        voice = c.kindly(.voice) ?? ""
        speed = c.kindly(.speed) ?? 1
        progress = c.kindly(.progress) ?? 0
        line = c.kindly(.line)
        downloadBytes = c.kindly(.downloadBytes) ?? 0
        voices = try c.decode([Voice].self, forKey: .voices)
    }
}

/// What the helper on the Mac does with them. The page and the reading talk only through this, so that tests can
/// bring a made-up one.
protocol VoicesHelper: AnyObject, Sendable {
    func fetchVoices(patience: TimeInterval) async throws -> VoicesNow
    func chooseVoice(_ id: String, speed: Double) async throws -> VoicesNow
    func downloadVoices() async throws -> VoicesNow
    func stopVoiceDownload() async throws -> VoicesNow
    func removeVoices() async throws -> VoicesNow
    func fetchVoiceSample(_ id: String) async throws -> Data
    /// The sound of a few sentences. `small` for a phone that may be far away.
    func speak(_ text: String, small: Bool, patience: TimeInterval) async throws -> Data
}

private struct VoiceChoiceBody: Encodable {
    let voice: String
    let speed: Double
}

private struct SpeakBody: Encodable {
    let text: String
    let small: Bool
}

private struct Sound: BinaryResponse {
    let bytes: Data
}

extension APIClient: VoicesHelper {
    func fetchVoices(patience: TimeInterval = 10) async throws -> VoicesNow {
        try await send(method: "GET", path: "/api/voices", timeout: patience)
    }

    func chooseVoice(_ id: String, speed: Double) async throws -> VoicesNow {
        try await send(method: "PUT", path: "/api/voices/choice", body: VoiceChoiceBody(voice: id, speed: speed), timeout: 10)
    }

    func downloadVoices() async throws -> VoicesNow {
        try await send(method: "POST", path: "/api/voices/download", timeout: 20)
    }

    func stopVoiceDownload() async throws -> VoicesNow {
        try await send(method: "DELETE", path: "/api/voices/download", timeout: 20)
    }

    func removeVoices() async throws -> VoicesNow {
        try await send(method: "DELETE", path: "/api/voices", timeout: 20)
    }

    func fetchVoiceSample(_ id: String) async throws -> Data {
        let sound: Sound = try await send(method: "GET", path: "/api/voices/\(id)/sample", timeout: 10)
        return sound.bytes
    }

    func speak(_ text: String, small: Bool, patience: TimeInterval) async throws -> Data {
        let sound: Sound = try await send(
            method: "POST", path: "/api/voices/speak", body: SpeakBody(text: text, small: small), timeout: patience
        )
        return sound.bytes
    }
}
