import Foundation

enum PhoneEndpointError: LocalizedError, Equatable, Sendable {
    case invalidURL
    case missingKey
    case keychain(PhoneEndpointKeychainError)
    case redirectBlocked
    case httpStatus(Int)
    case emptyReply
    case badResponse
    case network

    var errorDescription: String? {
        switch self {
        case .invalidURL:
            return Copy.PhoneLocal.addressURLError
        case .missingKey:
            return Copy.PhoneLocal.endpointKeyMissingError
        case let .keychain(error):
            return error.errorDescription
        case .redirectBlocked:
            return Copy.PhoneLocal.endpointRedirectBlocked
        case let .httpStatus(code):
            return Copy.PhoneLocal.endpointHTTPStatus(code)
        case .emptyReply:
            return Copy.PhoneLocal.endpointEmptyReply
        case .badResponse:
            return Copy.PhoneLocal.endpointBadResponse
        case .network:
            return Copy.PhoneLocal.endpointNetworkError
        }
    }
}

/// Blocks all redirects so endpoint API keys never leave the configured HTTPS origin.
private final class NoRedirectDelegate: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        completionHandler(nil)
    }
}

/// Sends standalone iPhone conversations directly to a user-configured HTTPS endpoint
/// using a key read from `PhoneEndpointKeychain`.
final class PhoneEndpointClient: @unchecked Sendable {
    typealias Transport = @Sendable (URLRequest) async throws -> (Data, URLResponse)

    static let anthropicVersion = "2023-06-01"

    private let keyStore: any PhoneEndpointKeyStoring
    private let session: URLSession?
    private let transport: Transport

    init(
        keyStore: any PhoneEndpointKeyStoring = PhoneEndpointKeychain.shared,
        urlSessionConfiguration: URLSessionConfiguration = .ephemeral
    ) {
        self.keyStore = keyStore
        let configuration = (urlSessionConfiguration.copy() as? URLSessionConfiguration) ?? .ephemeral
        configuration.timeoutIntervalForRequest = 45
        configuration.timeoutIntervalForResource = 120
        configuration.urlCache = nil
        configuration.httpCookieStorage = nil
        configuration.httpShouldSetCookies = false
        let session = URLSession(configuration: configuration, delegate: NoRedirectDelegate(), delegateQueue: nil)
        self.session = session
        self.transport = { request in
            try await session.data(for: request)
        }
    }

    init(
        keyStore: any PhoneEndpointKeyStoring,
        transport: @escaping Transport
    ) {
        self.keyStore = keyStore
        self.session = nil
        self.transport = transport
    }

    deinit {
        session?.invalidateAndCancel()
    }

    func send(
        endpoint: PhoneLocalEndpoint,
        messages: [PhoneLocalMessage],
        systemPrompt: String? = nil
    ) async throws -> String {
        guard PhoneEndpointURL.requestURL(baseURL: endpoint.baseURL, protocol: endpoint.endpointProtocol) != nil else {
            throw PhoneEndpointError.invalidURL
        }

        let apiKey: String
        do {
            guard let loaded = try keyStore.loadKey(for: endpoint.keyAccount) else {
                throw PhoneEndpointError.missingKey
            }
            apiKey = loaded
        } catch let error as PhoneEndpointError {
            throw error
        } catch let error as PhoneEndpointKeychainError {
            throw PhoneEndpointError.keychain(error)
        } catch {
            throw PhoneEndpointError.missingKey
        }

        let request = try Self.buildRequest(
            endpoint: endpoint,
            apiKey: apiKey,
            messages: messages,
            systemPrompt: systemPrompt
        )

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await transport(request)
        } catch is CancellationError {
            throw CancellationError()
        } catch let urlError as URLError {
            if urlError.code == .cancelled || Task.isCancelled {
                throw CancellationError()
            }
            throw PhoneEndpointError.network
        } catch {
            if Task.isCancelled {
                throw CancellationError()
            }
            throw PhoneEndpointError.network
        }

        guard let http = response as? HTTPURLResponse else {
            throw PhoneEndpointError.badResponse
        }
        if (300...399).contains(http.statusCode) {
            throw PhoneEndpointError.redirectBlocked
        }
        // Never surface raw HTTP error bodies because providers may echo request keys.
        guard (200...299).contains(http.statusCode) else {
            throw PhoneEndpointError.httpStatus(http.statusCode)
        }

        return try Self.parseReply(data: data, protocol: endpoint.endpointProtocol, apiKey: apiKey)
    }

    // MARK: - Request and reply helpers

    static func buildRequest(
        endpoint: PhoneLocalEndpoint,
        apiKey: String,
        messages: [PhoneLocalMessage],
        systemPrompt: String? = nil
    ) throws -> URLRequest {
        guard let url = PhoneEndpointURL.requestURL(baseURL: endpoint.baseURL, protocol: endpoint.endpointProtocol) else {
            throw PhoneEndpointError.invalidURL
        }
        let cleanKey = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanKey.isEmpty else {
            throw PhoneEndpointError.missingKey
        }

        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("application/json", forHTTPHeaderField: "Accept")

        let cleanSystem = systemPrompt?.trimmingCharacters(in: .whitespacesAndNewlines)
        let filteredMessages = messages.compactMap { message -> WireMessage? in
            let trimmed = message.content.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else { return nil }
            return WireMessage(role: message.role.rawValue, content: trimmed)
        }

        let encoder = JSONEncoder()
        switch endpoint.endpointProtocol {
        case .openai:
            request.setValue("Bearer \(cleanKey)", forHTTPHeaderField: "Authorization")
            var wire: [WireMessage] = []
            if let cleanSystem, !cleanSystem.isEmpty {
                wire.append(WireMessage(role: "system", content: cleanSystem))
            }
            wire.append(contentsOf: filteredMessages)
            request.httpBody = try encoder.encode(
                OpenAIRequest(model: endpoint.modelID, messages: wire, stream: false)
            )
        case .anthropic:
            request.setValue(cleanKey, forHTTPHeaderField: "x-api-key")
            request.setValue(anthropicVersion, forHTTPHeaderField: "anthropic-version")
            request.httpBody = try encoder.encode(
                AnthropicRequest(
                    model: endpoint.modelID,
                    maxTokens: 1024,
                    system: (cleanSystem?.isEmpty == false) ? cleanSystem : nil,
                    messages: filteredMessages
                )
            )
        }
        return request
    }

    static func parseReply(
        data: Data,
        protocol endpointProtocol: AgentInfo.EndpointProtocol,
        apiKey: String
    ) throws -> String {
        let rawText: String
        switch endpointProtocol {
        case .openai:
            guard let decoded = try? JSONDecoder().decode(OpenAIResponse.self, from: data),
                  let first = decoded.choices.first else {
                throw PhoneEndpointError.badResponse
            }
            rawText = first.message.text
        case .anthropic:
            guard let decoded = try? JSONDecoder().decode(AnthropicResponse.self, from: data) else {
                throw PhoneEndpointError.badResponse
            }
            rawText = decoded.content
                .filter { $0.type == "text" }
                .compactMap(\.text)
                .joined()
        }

        let trimmed = rawText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            throw PhoneEndpointError.emptyReply
        }
        return scrub(trimmed, secret: apiKey)
    }

    private static let rfc3986Unreserved = CharacterSet(
        charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
    )

    static func secretVariants(for secret: String) -> [String] {
        var candidates: [String] = []
        let trimmed = secret.trimmingCharacters(in: .whitespacesAndNewlines)
        if !secret.isEmpty {
            candidates.append(secret)
        }
        if !trimmed.isEmpty && trimmed != secret {
            candidates.append(trimmed)
        }
        if secret.contains("\n") {
            for line in secret.split(whereSeparator: \.isNewline) where !line.isEmpty {
                candidates.append(String(line))
            }
        }

        var variants: [String] = []
        var seen: Set<String> = []
        func append(_ value: String) {
            guard !value.isEmpty, seen.insert(value).inserted else { return }
            variants.append(value)
        }

        for item in candidates {
            append(item)
            if let encoded = item.addingPercentEncoding(withAllowedCharacters: rfc3986Unreserved) {
                append(encoded)
                append(lowercasePercentEscapes(encoded))
            }
            if item.contains("/") {
                append(item.replacingOccurrences(of: "/", with: "\\/"))
            }
        }

        return variants.sorted { $0.count > $1.count }
    }

    static func scrub(_ text: String, secret: String) -> String {
        guard !text.isEmpty else { return text }
        let variants = secretVariants(for: secret)
        guard !variants.isEmpty else { return text }
        var output = text
        for variant in variants where output.contains(variant) {
            output = output.replacingOccurrences(of: variant, with: "[redacted]")
        }
        return output
    }

    private static func lowercasePercentEscapes(_ encoded: String) -> String {
        var result = String()
        result.reserveCapacity(encoded.count)
        let bytes = Array(encoded.utf8)
        var i = 0
        while i < bytes.count {
            if bytes[i] == UInt8(ascii: "%"), i + 2 < bytes.count {
                result.append("%")
                result.append(Character(UnicodeScalar(bytes[i + 1])).lowercased())
                result.append(Character(UnicodeScalar(bytes[i + 2])).lowercased())
                i += 3
            } else {
                result.append(Character(UnicodeScalar(bytes[i])))
                i += 1
            }
        }
        return result
    }

    // MARK: - Wire formats

    private struct WireMessage: Encodable {
        let role: String
        let content: String
    }

    private struct OpenAIRequest: Encodable {
        let model: String
        let messages: [WireMessage]
        let stream: Bool
    }

    private struct AnthropicRequest: Encodable {
        let model: String
        let maxTokens: Int
        let system: String?
        let messages: [WireMessage]

        enum CodingKeys: String, CodingKey {
            case model
            case maxTokens = "max_tokens"
            case system
            case messages
        }
    }

    private struct OpenAIResponse: Decodable {
        struct Choice: Decodable {
            struct Message: Decodable {
                let text: String

                enum CodingKeys: String, CodingKey {
                    case content
                }

                init(from decoder: Decoder) throws {
                    let c = try decoder.container(keyedBy: CodingKeys.self)
                    if let string = try? c.decode(String.self, forKey: .content) {
                        text = string
                        return
                    }
                    struct Part: Decodable {
                        let type: String?
                        let text: String?
                    }
                    if let parts = try? c.decode([Part].self, forKey: .content) {
                        text = parts
                            .filter { $0.type == nil || $0.type == "text" }
                            .compactMap(\.text)
                            .joined()
                        return
                    }
                    text = ""
                }
            }

            let message: Message
        }

        let choices: [Choice]
    }

    private struct AnthropicResponse: Decodable {
        struct Block: Decodable {
            let type: String
            let text: String?
        }

        let content: [Block]
    }
}
