import Foundation
import UIKit
import VideoToolbox

/// A new id, decoder and signed challenge on every start, even after a brief loss of contact.
@MainActor @Observable final class ScreenViewer {
    private(set) var id: String?
    private(set) var image: CGImage?
    private(set) var live = false
    private(set) var controlling = false
    var notice: String?
    private var channel: MacChannel?
    private var decoder: ScreenDecoder?
    private var count = 0
    private var pending: Task<Void, Never>?
    private var heartbeat: Task<Void, Never>?
    private var writer: Task<Void, Never>?
    private var outgoing: [(data: Data, move: Bool)] = []
    private var useHEVC = VTIsHardwareDecodeSupported(kCMVideoCodecType_HEVC)

    func start(client: APIClient, device: String, mode: String = "see") {
        guard id == nil else { return }
        let token = UUID().uuidString
        id = token
        controlling = mode == "control"
        notice = nil
        count = 0
        decoder = ScreenDecoder()
        pending = Task { [self] in
            do {
                let line = try await client.openScreen(token)
                guard id == token else { return await line.closeChannel(channelID: token) }
                channel = line
                await line.listen(channelID: token, onEvent: { [weak self] data in
                    guard let self, self.id == token else { return }
                    self.event(data, device: device, mode: mode, token: token)
                }, onBinary: { [weak self] data in
                    guard let self, self.id == token else { return }
                    self.frame(data)
                }, onClose: { [weak self] code, _ in
                    guard let self, self.id == token else { return }
                    self.stop(code == 4409 ? ScreenWords.busyScreen : ScreenWords.failed)
                })
            } catch {
                guard id == token else { return }
                if case MacChannelError.closed(4409, _) = error { stop(ScreenWords.busyScreen) }
                else { stop(ScreenWords.failed) }
            }
        }
    }

    private func event(_ data: Data, device: String, mode: String, token: String) {
        guard let value = try? JSONDecoder().decode([String: String].self, from: data) else { return stop(ScreenWords.failed) }
        if let refused = value["refused"], live {
            notice = refused == "secure" ? ScreenWords.secure : ScreenWords.unresponsive
            return
        }
        if let end = value["end"] {
            let reasons = ["locked": ScreenWords.locked, "stopped": ScreenWords.stopped, "hour": ScreenWords.expired,
                           "permission": ScreenWords.permissions, "away": ScreenWords.away, "secure": ScreenWords.secure]
            return stop(reasons[end] ?? ScreenWords.failed)
        }
        guard let challenge = value["challenge"], let channel, !live else { return stop(ScreenWords.failed) }
        pending = Task { [self] in
            do {
                let proof = try await ScreenProof.sign(challenge, device: device, mode: mode, codec: useHEVC ? "hevc" : "h264")
                while UIApplication.shared.applicationState == .inactive {
                    try await Task.sleep(for: .milliseconds(50))
                }
                guard id == token, UIApplication.shared.applicationState == .active else { throw CancellationError() }
                live = true
                try await channel.sendChannelEvent(channelID: token, payloadData: proof)
                guard id == token else { return }
                heartbeat = Task { [weak self] in
                    while !Task.isCancelled {
                        try? await Task.sleep(for: .seconds(10))
                        guard self?.id == token else { return }
                        self?.send(["ping": true])
                    }
                }
            } catch {
                if id == token { stop(ScreenWords.failed) }
            }
        }
    }

    private func frame(_ data: Data) {
        guard live, let decoder, UIApplication.shared.applicationState == .active else { return stop() }
        do {
            image = try decoder.picture(data)
            count += 1
            send(["ack": count])
        } catch {
            useHEVC = false
            stop(ScreenWords.failed)
        }
    }

    func input(_ value: PhoneInput) {
        guard controlling, image != nil, UIApplication.shared.applicationState == .active else { return }
        if value.kind != "dragMove" && value.kind != "dragEnd" { notice = nil }
        send(["input": value], move: value.kind == "dragMove")
    }

    private func send<T: Encodable>(_ message: T, move: Bool = false) {
        guard live, let channel, let token = id, let data = try? JSONEncoder().encode(message) else { return }
        if move, outgoing.last?.move == true { outgoing.removeLast() }
        guard outgoing.count < 16 else { return stop(ScreenWords.away) }
        outgoing.append((data, move))
        guard writer == nil else { return }
        writer = Task {
            defer { if id == token { writer = nil } }
            do {
                while id == token, !outgoing.isEmpty {
                    try await channel.sendChannelEvent(channelID: token, payloadData: outgoing.removeFirst().data)
                }
            } catch {
                if id == token { stop(ScreenWords.away) }
            }
        }
    }

    func stop(_ message: String? = nil) {
        guard let token = id else { return }
        id = nil
        live = false
        controlling = false
        image = nil
        decoder = nil
        notice = message
        outgoing.removeAll()
        writer?.cancel()
        writer = nil
        heartbeat?.cancel()
        pending?.cancel()
        heartbeat = nil
        pending = nil
        if let channel { Task { await channel.closeChannel(channelID: token) } }
        channel = nil
    }
}
