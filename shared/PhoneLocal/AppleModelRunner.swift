import Foundation

#if canImport(FoundationModels)
import FoundationModels
#endif

enum AppleModelAvailability: Equatable, Sendable {
    enum Reason: Equatable, Sendable {
        case unsupportedOS
        case deviceNotEligible
        case notEnabled
        case modelNotReady
        case unknown
    }

    case available
    case unavailable(reason: Reason)

    var isAvailable: Bool {
        if case .available = self { return true }
        return false
    }

    var message: String? {
        switch self {
        case .available:
            return nil
        case .unavailable(.deviceNotEligible):
            return Copy.PhoneLocal.appleModelNotEligible
        case .unavailable(.notEnabled):
            return Copy.PhoneLocal.appleModelDisabled
        case .unavailable(.modelNotReady):
            return Copy.PhoneLocal.appleModelPreparing
        case .unavailable(.unsupportedOS), .unavailable(.unknown):
            return Copy.PhoneLocal.appleModelUnavailable
        }
    }
}

enum AppleModelError: LocalizedError, Equatable, Sendable {
    case unavailable(AppleModelAvailability.Reason)
    case emptyReply
    case generationFailed

    var errorDescription: String? {
        switch self {
        case let .unavailable(reason):
            return AppleModelAvailability.unavailable(reason: reason).message
        case .emptyReply:
            return Copy.PhoneLocal.appleModelEmptyReply
        case .generationFailed:
            return Copy.PhoneLocal.appleModelFailed
        }
    }
}

protocol AppleModelRunning: Sendable {
    func availability() -> AppleModelAvailability
    func respond(to messages: [PhoneLocalMessage], systemPrompt: String?) async throws -> String
    func suggestTitle(for firstMessage: String) async throws -> String
}

/// Runs Apple's built-in model for short questions and titles when supported by hardware and OS.
struct AppleModelRunner: AppleModelRunning, Sendable {
    static let defaultInstructions =
        "Give brief, plain answers to short questions. Note clearly that you cannot edit code, read large files, or search current news."
    static let titleInstructions =
        "Write a short sentence-case title of at most five words with no quotes and no trailing period."

    init() {}

    func availability() -> AppleModelAvailability {
        #if canImport(FoundationModels)
        if #available(iOS 26, macOS 26, *) {
            return Self.currentAvailability()
        }
        return .unavailable(reason: .unsupportedOS)
        #else
        return .unavailable(reason: .unsupportedOS)
        #endif
    }

    func respond(to messages: [PhoneLocalMessage], systemPrompt: String? = nil) async throws -> String {
        let prompt = Self.formatPrompt(from: messages)
        guard !prompt.isEmpty else {
            throw AppleModelError.emptyReply
        }

        let status = availability()
        guard status.isAvailable else {
            if case let .unavailable(reason) = status {
                throw AppleModelError.unavailable(reason)
            }
            throw AppleModelError.unavailable(.unknown)
        }

        #if canImport(FoundationModels)
        if #available(iOS 26, macOS 26, *) {
            return try await Self.generate(
                prompt: prompt,
                instructions: systemPrompt ?? Self.defaultInstructions
            )
        }
        throw AppleModelError.unavailable(.unsupportedOS)
        #else
        throw AppleModelError.unavailable(.unsupportedOS)
        #endif
    }

    func suggestTitle(for firstMessage: String) async throws -> String {
        let trimmed = firstMessage.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            throw AppleModelError.emptyReply
        }

        let status = availability()
        guard status.isAvailable else {
            if case let .unavailable(reason) = status {
                throw AppleModelError.unavailable(reason)
            }
            throw AppleModelError.unavailable(.unknown)
        }

        #if canImport(FoundationModels)
        if #available(iOS 26, macOS 26, *) {
            let raw = try await Self.generate(
                prompt: String(trimmed.prefix(300)),
                instructions: Self.titleInstructions
            )
            let cleaned = Self.cleanTitle(raw)
            return cleaned.isEmpty ? PhoneLocalSession.fallbackTitle(from: trimmed) : cleaned
        }
        throw AppleModelError.unavailable(.unsupportedOS)
        #else
        throw AppleModelError.unavailable(.unsupportedOS)
        #endif
    }

    // MARK: - Formatting helpers

    static func formatPrompt(
        from messages: [PhoneLocalMessage],
        maxMessages: Int = 12,
        maxCharacters: Int = 6000
    ) -> String {
        let nonEmpty = messages.compactMap { message -> (PhoneLocalRole, String)? in
            let text = message.content.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !text.isEmpty else { return nil }
            return (message.role, text)
        }
        guard !nonEmpty.isEmpty else { return "" }

        let tail = nonEmpty.suffix(max(1, maxMessages))
        var lines: [String] = []
        var total = 0

        // Walk backward so the newest user question is always kept within the size limit.
        for (role, text) in tail.reversed() {
            let prefix = role == .user ? "User: " : "Assistant: "
            let line = prefix + text
            let added = line.count + (lines.isEmpty ? 0 : 1)
            if !lines.isEmpty && total + added > maxCharacters {
                break
            }
            if lines.isEmpty && line.count > maxCharacters {
                let keep = max(0, maxCharacters - prefix.count)
                lines.append(prefix + String(text.suffix(keep)))
                break
            }
            lines.append(line)
            total += added
        }

        return lines.reversed().joined(separator: "\n")
    }

    static func cleanTitle(_ raw: String) -> String {
        var title = raw
            .split(whereSeparator: { $0.isNewline })
            .first
            .map(String.init) ?? ""
        title = title.trimmingCharacters(in: .whitespacesAndNewlines)
        let quotes = CharacterSet(charactersIn: "\"'“”‘’")
        title = title.trimmingCharacters(in: quotes)
        while title.hasSuffix(".") {
            title.removeLast()
        }
        title = title.trimmingCharacters(in: .whitespacesAndNewlines)
        return title.cut(to: 48)
    }

    // MARK: - FoundationModels bridge

    #if canImport(FoundationModels)
    @available(iOS 26, macOS 26, *)
    private static func currentAvailability() -> AppleModelAvailability {
        switch SystemLanguageModel.default.availability {
        case .available:
            return .available
        case let .unavailable(reason):
            switch reason {
            case .deviceNotEligible:
                return .unavailable(reason: .deviceNotEligible)
            case .appleIntelligenceNotEnabled:
                return .unavailable(reason: .notEnabled)
            case .modelNotReady:
                return .unavailable(reason: .modelNotReady)
            @unknown default:
                return .unavailable(reason: .unknown)
            }
        @unknown default:
            return .unavailable(reason: .unknown)
        }
    }

    @available(iOS 26, macOS 26, *)
    private static func generate(prompt: String, instructions: String) async throws -> String {
        try Task.checkCancellation()
        let session = LanguageModelSession(instructions: instructions)
        do {
            let reply = try await session.respond(to: prompt)
            try Task.checkCancellation()
            let trimmed = reply.content.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else {
                throw AppleModelError.emptyReply
            }
            return trimmed
        } catch let error as AppleModelError {
            throw error
        } catch is CancellationError {
            throw CancellationError()
        } catch {
            if Task.isCancelled {
                throw CancellationError()
            }
            throw AppleModelError.generationFailed
        }
    }
    #endif
}
