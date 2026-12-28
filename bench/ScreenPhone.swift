// Concatenate after the shared channel sources. Only synthetic pictures from fake_screen.py.
import zlib

@MainActor final class PhoneProbe {
    let key: P256.Signing.PrivateKey
    let line: MacChannel
    var times: [Double] = []
    var ended = false
    private var pixels = [UInt8](repeating: 0, count: 1280 * 720 * 4)

    init(_ test: [String: String]) throws {
        guard let port = test["port"].flatMap(UInt16.init), port > 1024, port != 1234, port != 8765,
              let keys = PhoneKeys(token: test["pairing"] ?? ""), let bytes = Data(base64Encoded: test["signer"] ?? "")
        else { throw NoiseError() }
        key = try P256.Signing.PrivateKey(rawRepresentation: bytes)
        let base = "http://127.0.0.1:\(port)"
        line = MacChannel(keys: keys, about: ["name": "Probe"]) {
            if let room = test["room"], let proof = test["proof"] {
                return RelayedLine(relay: base, room: room, proof: proof)
            }
            return HomeLine(base: base)
        }
    }

    func send<T: Encodable>(_ message: T) {
        let data = try! JSONEncoder().encode(message)
        Task { try await line.sendChannelEvent(channelID: "test", payloadData: data) }
    }

    func event(_ data: Data) {
        let event = try! JSONDecoder().decode([String: String].self, from: data)
        if let challenge = event["challenge"] {
            let request = Data("screen/1|\(challenge)|see|h264".utf8)
            let proof = try! key.signature(for: request).derRepresentation
            send(["mode": "see", "codec": "h264", "signature": proof.base64EncodedString()])
        } else {
            precondition(event["end"] == "stopped")
            ended = true
        }
    }

    func picture(_ packet: Data) {
        let start = packet.prefix(8).reduce(UInt64.zero) { $0 << 8 | UInt64($1) }
        var length = uLong(pixels.count)
        let result = packet.dropFirst(8).withUnsafeBytes {
            uncompress(&pixels, &length, $0.bindMemory(to: Bytef.self).baseAddress, uLong($0.count))
        }
        let elapsed = DispatchTime.now().uptimeNanoseconds - start
        let at = (180 * 1280 + times.count * 24) * 4
        precondition(result == Z_OK && length == pixels.count && pixels[at] == 40 && pixels[at - 4] == 254)
        times.append(Double(elapsed) / 1_000_000)
        if times.count < 40 { send(["ack": times.count]) }
        else { send(["stop": true]) }
    }

    func run() async throws {
        try await line.openChannel(channelID: "test", path: "/ws/screen", usesBF: true, timeout: 4)
        await line.listen(channelID: "test", onEvent: { self.event($0) }, onBinary: { self.picture($0) },
                          onClose: { _, _ in self.ended = true })
        let until = ContinuousClock.now + .seconds(10)
        while !ended && ContinuousClock.now < until { try await Task.sleep(for: .milliseconds(10)) }
        await line.disconnect()
        precondition(ended && times.count == 40)
        print(String(decoding: try JSONEncoder().encode(times), as: UTF8.self))
    }
}

let fixture = try JSONDecoder().decode([String: String].self, from: Data(readLine()!.utf8))
try await PhoneProbe(fixture).run()
