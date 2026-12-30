#if os(macOS)
import CryptoKit
import Foundation

/// All supported engines run on the Mac. The choice is read once per microphone start.
enum DictationModel: String, CaseIterable, Identifiable, Sendable {
    case base = "base.en"
    case small = "small.en"
    case turbo = "large-v3-turbo-q5_0"

    static let choiceKey = "DictationModel"
    static let languageKey = "DictationLocale"
    static let processingKey = "DictationProcessing"
    static let vocabularyKey = "DictationNames"
    static let languages = ["en-US", "en-GB", "en-AU", "en-CA", "en-IN", "de-DE", "es-ES", "es-MX", "fr-FR", "ja-JP", "ko-KR", "pl-PL", "pt-BR", "ru-RU", "sv-SE", "zh-CN"]
    static let executable = Bundle.main.resourceURL?.appendingPathComponent("helper/engines/hypergravity-speech")
    static let folder = URL.applicationSupportDirectory.appending(path: "Hypergravity/Dictation", directoryHint: .isDirectory)
    static let revision = "5359861c739e955e79d9a303bcbc70fb988958b1"
    var id: String { rawValue }
    var name: String {
        switch self {
        case .base: "Whisper Base.en"
        case .small: "Whisper Small.en"
        case .turbo: "Whisper Large v3 Turbo"
        }
    }
    var bytes: Int64 {
        switch self {
        case .base: 147964211
        case .small: 487614201
        case .turbo: 574041195
        }
    }
    var digest: String {
        switch self {
        case .base: "a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002"
        case .small: "c6138d6d58ecc8322097e0f987c32f1be8bb0a18532a3f88f734d1bbf9c41e5d"
        case .turbo: "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2"
        }
    }
    var filename: String { "ggml-\(rawValue).bin" }
    var url: URL { URL(string: "https://huggingface.co/ggerganov/whisper.cpp/resolve/\(Self.revision)/\(filename)")! }
    var file: URL { Self.folder.appendingPathComponent(filename) }
    var downloaded: Bool { FileManager.default.fileExists(atPath: file.path) }

    static func selected(for origin: ListeningOrigin, defaults: UserDefaults = .standard) -> Self? {
        guard origin.isUserInitiated, origin != .userVoiceAnswer else { return nil }
        return Self(rawValue: defaults.string(forKey: choiceKey) ?? "")
    }

    static func locale(_ original: Locale, defaults: UserDefaults = .standard) -> Locale {
        guard let id = defaults.string(forKey: languageKey), languages.contains(id) else { return original }
        return Locale(identifier: id)
    }

    static func processing(
        whenReading reading: Bool, defaults: UserDefaults = .standard,
        system: OperatingSystemVersion = ProcessInfo.processInfo.operatingSystemVersion,
        builtIn: @autoclosure () -> Bool = false
    ) -> Bool {
        switch defaults.string(forKey: processingKey) {
        case "on": return true
        case "off": return false
        default:
            // On the built-in route on macOS 27.2.1 the voice processor can
            // start but then fault on every downlink buffer. Automatic uses
            // direct input there. The transcript echo filter remains active.
            let affected = system.majorVersion == 27 && system.minorVersion == 2 && system.patchVersion == 1
            return reading && !(affected && builtIn())
        }
    }

    static func vocabulary(_ text: String) -> [String] {
        var seen = Set<String>()
        return text.prefix(2048).split { $0.isNewline || $0 == "," }.compactMap {
            let name = $0.trimmingCharacters(in: .whitespaces)
            return (2...48).contains(name.count) && seen.insert(name.lowercased()).inserted ? name : nil
        }.prefix(32).map { $0 }
    }

    /// Keep the live stop command in the prompt even with a long vocabulary.
    /// Never rewrite a transcript into a command after recognition.
    static func hints(_ names: [String], origin: ListeningOrigin, language: String) -> [String] {
        let live = origin == .userSlingshot
        let includeStop = live && language == "en"
        var result = live ? ["Hypergravity", "Slingshot"] : []
        var used = Set(result.map { $0.lowercased() })
        if includeStop { used.insert("stop") }
        for name in names where used.insert(name.lowercased()).inserted {
            let next = (result + [name]).joined(separator: ", ")
            guard next.count <= 470, next.utf8.count <= 2020 else { break }
            result.append(name)
        }
        if includeStop { result.append("Stop") }
        return result
    }

    func accepts(_ locale: Locale) -> Bool {
        let code = locale.language.languageCode?.identifier
        return code == "en" || (self == .turbo && code != nil)
    }

    func verify(_ url: URL) throws {
        let meta = try url.resourceValues(forKeys: [.isRegularFileKey, .fileSizeKey, .isSymbolicLinkKey])
        guard meta.isRegularFile == true, meta.isSymbolicLink != true, meta.fileSize == Int(bytes) else { throw Failure.invalid }
        let handle = try FileHandle(forReadingFrom: url)
        defer { try? handle.close() }
        var hash = SHA256()
        while let block = try handle.read(upToCount: 1024 * 1024), !block.isEmpty {
            try Task.checkCancellation()
            hash.update(data: block)
        }
        guard hash.finalize().map({ String(format: "%02x", $0) }).joined() == digest else { throw Failure.invalid }
    }
    enum Failure: Error { case invalid, unavailable, tooLong, lostAudio }
}

/// PCM at 16 kHz. Keep the beginning of a soft word. Reject clicks, don't hand off
/// half a command at the duration limit, and never send a recording of silence.
struct DictationPhrase {
    static let rate = 16_000
    private var samples: [Float] = []
    private var voiced = 0
    private var quiet = 0
    private var floor: Float = 0.002
    var active: Bool { voiced > 0 }

    mutating func append(_ frame: [Float], rms: Float) throws -> [Float]? {
        guard !frame.isEmpty else { return nil }
        guard rms.isFinite else { throw DictationModel.Failure.lostAudio }
        let threshold = max(0.007, min(0.018, floor * 3))
        if rms >= threshold {
            voiced += frame.count
            quiet = 0
        } else if active {
            quiet += frame.count
        } else {
            floor = floor * 0.95 + rms * 0.05
            if samples.count > 4800 { samples.removeFirst(samples.count - 4800) }
        }
        samples.append(contentsOf: frame)
        if samples.count > 29 * Self.rate { throw DictationModel.Failure.tooLong }
        return quiet >= 8000 ? finish() : nil
    }

    mutating func finish() -> [Float]? {
        defer { samples = []; voiced = 0; quiet = 0 }
        return voiced >= 1920 ? samples : nil
    }
}

/// One serial exchange at a time. Keep blocking pipe I/O off the main actor and
/// the audio thread. Cancel and timeouts terminate the child even during a read.
final class DictationWorker: @unchecked Sendable {
    private let queue = DispatchQueue(label: "net.oovra.hypergravity.dictation")
    private let process = Process()
    private let input = Pipe()
    private let output = Pipe()
    private let names: Data
    private let lock = NSLock()
    private var closed = false

    init(executable: URL, file: URL, language: String, vocabulary: [String] = []) {
        names = Data(vocabulary.joined(separator: ", ").prefix(480).utf8.prefix(2048))
        process.executableURL = executable
        process.arguments = [file.path, language]
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
    }

    func close() {
        lock.withLock {
            closed = true
            if process.isRunning { process.terminate() }
        }
    }

    deinit { close() }

    func start() async throws {
        let message = try await exchange(nil)
        guard message == "ready" else { throw DictationModel.Failure.unavailable }
    }

    func transcribe(_ samples: [Float]) async throws -> String {
        guard (1...480_000).contains(samples.count) else { throw DictationModel.Failure.invalid }
        return try await exchange(samples).trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private func exchange(_ samples: [Float]?) async throws -> String {
        try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                queue.async { [self] in
                    let timeout = DispatchWorkItem { [weak self] in self?.close() }
                    DispatchQueue.global().asyncAfter(deadline: .now() + 15, execute: timeout)
                    defer { timeout.cancel() }
                    do {
                        try lock.withLock {
                            guard !closed else { throw CancellationError() }
                            if samples == nil {
                                try process.run()
                                _ = fcntl(input.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)
                                var size = UInt32(names.count).littleEndian
                                try input.fileHandleForWriting.write(contentsOf: Data(bytes: &size, count: 4) + names)
                            }
                        }
                        if let samples {
                            var size = UInt32(samples.count).littleEndian
                            try input.fileHandleForWriting.write(contentsOf: Data(bytes: &size, count: 4))
                            try samples.withUnsafeBytes { try input.fileHandleForWriting.write(contentsOf: Data($0)) }
                        }
                        let length = try read(4).withUnsafeBytes { $0.loadUnaligned(as: UInt32.self).littleEndian }
                        guard length <= 16_384, let text = String(data: try read(Int(length)), encoding: .utf8) else {
                            throw DictationModel.Failure.invalid
                        }
                        continuation.resume(returning: text)
                    } catch {
                        close()
                        continuation.resume(throwing: error)
                    }
                }
            }
        } onCancel: { close() }
    }

    private func read(_ count: Int) throws -> Data {
        var data = Data()
        while data.count < count {
            guard let part = try output.fileHandleForReading.read(upToCount: count - data.count), !part.isEmpty else {
                throw DictationModel.Failure.unavailable
            }
            data.append(part)
        }
        return data
    }
}
#endif
