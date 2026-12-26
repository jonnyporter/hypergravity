import Foundation
import ImageIO

/// The helper uses simctl to capture only the requested device.
enum MacSimulatorFrames {
    static func checkedJPEG(_ data: Data) -> Bool {
        guard data.count < 8 * 1024 * 1024, data.starts(with: [255, 216, 255]),
              let source = CGImageSourceCreateWithData(data as CFData, nil),
              let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
              let width = properties[kCGImagePropertyPixelWidth] as? Int,
              let height = properties[kCGImagePropertyPixelHeight] as? Int,
              (1...8192).contains(width), (1...8192).contains(height) else { return false }
        return width * height <= 16_777_216
    }

    static func watch(api: APIClient, sessionID: String, udid: String,
                      show: @MainActor (Data) -> Void) async throws {
        guard UUID(uuidString: udid) != nil else { throw APIError.invalidURL(udid) }
        let path = "/ws/sessions/\(try ProjectPath.segment(sessionID))/preview/stream?udid=\(udid)"
        guard case let .directWebSocket(request) = try await api.prepareTransport(for: .lan, path: path, timeout: 8),
              let host = request.url?.host, ConnectionConfig.isLoopbackHost(host) else { throw APIError.notConfigured }
        let config = URLSessionConfiguration.ephemeral
        config.connectionProxyDictionary = [:]
        let session = URLSession(configuration: config, delegate: StrictRedirectDelegate(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        let task = session.webSocketTask(with: request)
        task.maximumMessageSize = 8 * 1024 * 1024
        task.resume()
        try await withTaskCancellationHandler {
            while !Task.isCancelled {
                switch try await task.receive() {
                case .data(let data):
                    guard checkedJPEG(data) else { throw URLError(.cannotDecodeContentData) }
                    try Task.checkCancellation()
                    await show(data)
                case .string(let text):
                    if let json = try? JSONSerialization.jsonObject(with: Data(text.utf8)) as? [String: Any],
                       let message = json["message"] as? String {
                        throw APIError.networkError(String(message.prefix(240)))
                    }
                @unknown default: throw URLError(.badServerResponse)
                }
            }
        } onCancel: { task.cancel(with: .goingAway, reason: nil) }
    }
}
