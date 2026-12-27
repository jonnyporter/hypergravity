import Foundation
import UIKit
import WebKit

/// Carries what a previewed page asks for to the helper on the Mac: its files over `hg-preview://`, its
/// WebSockets over the same way as a session, and the element someone pointed at. The page is content from
/// outside, so only addresses of the project's own ports are answered and the key stays in the app.
@MainActor
final class PreviewBridge: NSObject, ObservableObject, WKURLSchemeHandler, WKScriptMessageHandler {
    let client: APIClient
    let sessionID: String
    var allowedPorts: [Int] = []
    var onError: (String) -> Void = { _ in }
    var onPointed: (Any) -> Void = { _ in }

    private var loads: [ObjectIdentifier: Task<Void, Never>] = [:]
    private var sockets: [Int: PreviewSocketLine] = [:]
    private weak var webView: WKWebView?

    init(client: APIClient, sessionID: String) {
        self.client = client
        self.sessionID = sessionID
    }

    func attach(_ view: WKWebView) { webView = view }

    func close() {
        loads.values.forEach { $0.cancel() }
        loads = [:]
        sockets.values.forEach { $0.close() }
        sockets = [:]
    }

    // MARK: Files

    func webView(_ webView: WKWebView, start task: any WKURLSchemeTask) {
        let key = ObjectIdentifier(task)
        let request = task.request
        guard let url = request.url,
              let target = PreviewAddress.helperTarget(sessionID: sessionID, url: url, allowedPorts: allowedPorts) else {
            task.didFailWithError(URLError(.unsupportedURL))
            return
        }
        let method = request.httpMethod ?? "GET"
        let headers = PreviewAddress.requestHeaders(request.allHTTPHeaderFields ?? [:])
        let body = request.httpBody
        let isDocument = request.mainDocumentURL == url
        loads[key] = Task { [weak self] in
            guard let self else { return }
            do {
                let answer = try await self.fetch(method: method, target: target, headers: headers, body: body, isDocument: isDocument)
                guard !Task.isCancelled, self.loads[key] != nil,
                      let response = HTTPURLResponse(
                        url: url, statusCode: answer.status, httpVersion: "HTTP/1.1", headerFields: answer.headers) else { return }
                task.didReceive(response)
                task.didReceive(answer.body)
                task.didFinish()
            } catch {
                guard !Task.isCancelled, self.loads[key] != nil else { return }
                task.didFailWithError(error)
            }
            self.loads[key] = nil
        }
    }

    func webView(_ webView: WKWebView, stop task: any WKURLSchemeTask) {
        loads.removeValue(forKey: ObjectIdentifier(task))?.cancel()
    }

    /// A web view can't be redirected from here: a page is sent on by itself, anything else is followed.
    private func fetch(
        method: String, target: String, headers: [String: String], body: Data?, isDocument: Bool
    ) async throws -> (status: Int, headers: [String: String], body: Data) {
        var target = target
        for _ in 0..<5 {
            let answer = try await client.previewExchange(method: method, target: target, headers: headers, body: body)
            guard (300...399).contains(answer.status), method == "GET",
                  let location = answer.headers["location"],
                  let next = PreviewAddress.address(forHelperLocation: location, sessionID: sessionID, allowedPorts: allowedPorts),
                  let nextTarget = PreviewAddress.helperTarget(sessionID: sessionID, url: next, allowedPorts: allowedPorts) else {
                return (answer.status, PreviewAddress.responseHeaders(answer.headers), answer.body)
            }
            if isDocument {
                let safe = next.absoluteString.replacingOccurrences(of: "&", with: "&amp;")
                    .replacingOccurrences(of: "\"", with: "&quot;")
                let page = "<meta http-equiv=\"refresh\" content=\"0;url=\(safe)\">"
                return (200, ["content-type": "text/html; charset=utf-8"], Data(page.utf8))
            }
            target = nextTarget
        }
        throw URLError(.httpTooManyRedirects)
    }

    // MARK: Sockets and pointing

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, message.frameInfo.securityOrigin.protocol == PreviewAddress.scheme else { return }
        if message.name == "hgPageError" {
            guard message.webView === webView, let url = message.frameInfo.request.url,
                  PreviewAddress.mayOpen(url, allowedPorts: allowedPorts),
                  let text = message.body as? String else { return }
            onError(text)
            return
        }
        if message.name == PreviewPointing.handlerName {
            onPointed(message.body)
            return
        }
        let origin = URL(string: "\(PreviewAddress.scheme)://\(message.frameInfo.securityOrigin.host)/")
        guard let port = origin.flatMap(PreviewAddress.port),
              let ask = PreviewSocket.ask(message.body, pagePort: port, allowedPorts: allowedPorts) else { return }
        switch ask {
        case let .open(id, port, pathAndQuery, protocols):
            guard sockets[id] == nil, sockets.count < PreviewSocket.maxOpen,
                  let path = PreviewAddress.socketPath(sessionID: sessionID, port: port, pathAndQuery: pathAndQuery) else {
                tell(id, "close", code: 1008)
                return
            }
            let line = PreviewSocketLine(
                client: client,
                path: path,
                protocols: protocols
            ) { [weak self] kind, value, code in
                if kind == "close" { self?.sockets[id] = nil }
                self?.tell(id, kind, value: value, code: code)
            }
            sockets[id] = line
            line.start()
        case let .text(id, text):
            sockets[id]?.send(.string(text))
        case let .binary(id, data):
            sockets[id]?.send(.data(data))
        case let .close(id):
            sockets.removeValue(forKey: id)?.close()
            tell(id, "close", code: 1000)
        }
    }

    private func tell(_ id: Int, _ kind: String, value: String = "", code: Int = 0) {
        webView?.evaluateJavaScript(PreviewSocket.answer(id: id, kind: kind, value: value, code: code), completionHandler: nil)
    }
}

/// One WebSocket to the Mac, directly or through the channel that carries the rest of the app.
@MainActor
final class PreviewSocketLine {
    private let client: APIClient
    private let path: String
    private let protocols: [String]
    /// Kind (`open`, `text`, `binary`, `close`), value, and close code.
    private let tell: (String, String, Int) -> Void
    var onBinary: ((Data) -> Void)?

    private let channelID = "preview-\(UUID().uuidString)"
    private var direct: URLSessionWebSocketTask?
    private var channel: MacChannel?
    private var work: Task<Void, Never>?
    private var isClosed = false

    init(client: APIClient, path: String, protocols: [String], tell: @escaping (String, String, Int) -> Void) {
        self.client = client
        self.path = path
        self.protocols = protocols
        self.tell = tell
    }

    func start() {
        work = Task { [weak self] in await self?.connect() }
    }

    private func connect() async {
        for route in await client.sessionFailoverRoutes() {
            guard !isClosed else { return }
            do {
                guard let target = try await client.prepareTransport(for: route, path: path) else { continue }
                switch target {
                case var .directWebSocket(request):
                    if !protocols.isEmpty {
                        request.setValue(protocols.joined(separator: ", "), forHTTPHeaderField: "Sec-WebSocket-Protocol")
                    }
                    let task = URLSession.shared.webSocketTask(with: request)
                    direct = task
                    task.resume()
                    tell("open", protocols.first ?? "", 0)
                    await read(task)
                case let .channel(found):
                    channel = found
                    try await found.openChannel(channelID: channelID, path: path, subprotocols: protocols, timeout: 10)
                    guard !isClosed else {
                        await found.closeChannel(channelID: channelID)
                        return
                    }
                    tell("open", protocols.first ?? "", 0)
                    await found.listen(
                        channelID: channelID,
                        onEvent: { [weak self] data in self?.tell("text", String(decoding: data, as: UTF8.self), 0) },
                        onBinary: { [weak self] data in self?.receive(data) },
                        onClose: { [weak self] code, reason in self?.tell("close", reason, code) }
                    )
                }
                return
            } catch {
                continue
            }
        }
        if !isClosed { tell("close", "", 1006) }
    }

    private func receive(_ data: Data) {
        if let onBinary {
            onBinary(data)
        } else {
            tell("binary", data.base64EncodedString(), 0)
        }
    }

    private func read(_ task: URLSessionWebSocketTask) async {
        do {
            while !isClosed {
                switch try await task.receive() {
                case let .string(text): tell("text", text, 0)
                case let .data(data): receive(data)
                @unknown default: break
                }
            }
        } catch {
            if !isClosed { tell("close", "", task.closeCode == .invalid ? 1006 : task.closeCode.rawValue) }
        }
    }

    func send(_ message: URLSessionWebSocketTask.Message) {
        if let direct {
            direct.send(message) { _ in }
        } else if let channel {
            let id = channelID
            Task {
                switch message {
                case let .string(text): try? await channel.sendChannelEvent(channelID: id, payloadData: Data(text.utf8))
                case let .data(data): try? await channel.sendChannelBinary(channelID: id, payloadData: data)
                @unknown default: break
                }
            }
        }
    }

    func close() {
        isClosed = true
        work?.cancel()
        direct?.cancel(with: .normalClosure, reason: nil)
        if let channel {
            let id = channelID
            Task { await channel.closeChannel(channelID: id) }
        }
    }
}
