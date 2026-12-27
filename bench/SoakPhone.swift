import Foundation

/// One pairing and private outbox per device. Only the synthetic home is writable.
@main
struct SoakPhone {
    enum Problem: Error { case pairing, delivery, missing, duplicate }

    @MainActor static func main() async throws {
        let file = URL(fileURLWithPath: FileManager.default.currentDirectoryPath).appendingPathComponent("pairs")
        var devices = (try? JSONDecoder().decode([ConnectionConfig].self, from: Data(contentsOf: file))) ?? []
        while let line = readLine() {
            if let config = ConnectionConfig.parsePairingURI(line) {
                guard config.keys != nil, !config.isThisMac,
                      let port = URL(string: config.lanURL)?.port, port > 10240,
                      config.lanURL == "http://127.0.0.1:\(port)",
                      config.tailscaleURL == nil, config.wormholeURL == nil else { throw Problem.pairing }
                let client = APIClient(config: config, urlSessionConfiguration: .ephemeral)
                let (_, health) = try await client.probeFastestRoute(timeout: 5)
                guard health.serverID == config.serverID else { throw Problem.pairing }
                devices.append(config)
                try JSONEncoder().encode(devices).write(to: file, options: .atomic)
                await client.disconnect()
            } else {
                let args = line.split(separator: " ", maxSplits: 3).map(String.init)
                guard args.count == 4, let index = Int(args[0]), devices.indices.contains(index)
                else { throw Problem.pairing }
                try await roundTrip(devices[index], folder: args[0], sid: args[1],
                                    day: args[2] == "day", text: args[3])
            }
            print("ok")
            fflush(stdout)
        }
    }

    @MainActor static func roundTrip(_ config: ConnectionConfig, folder: String, sid: String,
                                     day: Bool, text: String) async throws {
        let client = APIClient(config: config, urlSessionConfiguration: .ephemeral)
        func detailFrom(_ source: APIClient) async throws -> SessionDetail {
            let start = ProcessInfo.processInfo.systemUptime
            defer { print("GET sessions/:id", (ProcessInfo.processInfo.systemUptime - start) * 1000) }
            return try await source.fetchSessionDetail(id: sid)
        }
        let detail = try await detailFrom(client)
        guard let address = detail.delivery else { throw Problem.missing }
        await client.disconnect()
        let path = URL(fileURLWithPath: FileManager.default.currentDirectoryPath).appendingPathComponent(folder)
        let box = Outbox(folder: path)
        let when = Date().addingTimeInterval(day ? -86400 : 0)
        guard box.enqueue(text, in: sid, title: "Test", address: address,
                          lastID: detail.messages.last?.id, now: when) else { throw Problem.delivery }

        let back = APIClient(config: config, urlSessionConfiguration: .ephemeral)
        func send(_ id: String, _ request: WaitingMessage.Request) async throws -> WaitingMessage.Reply {
            let start = ProcessInfo.processInfo.systemUptime
            defer { print("POST sessions/:id/outbox", (ProcessInfo.processInfo.systemUptime - start) * 1000) }
            return try await back.deliver(sessionID: id, request: request)
        }
        if day {
            await box.deliver(on: address.serverID, send: send)
            guard let row = box.messages.first, row.state == .old,
                  box.approve(row, address: address, lastID: detail.messages.last?.id) else { throw Problem.delivery }
        }
        // In the network case tear down the live route between saving and acknowledging.
        let interrupt = ProcessInfo.processInfo.environment["SOAK_CASE"] == "network"
        var lost = false
        await box.deliver(on: address.serverID) { id, request in
            if interrupt, request.content != nil {
                let switchNetwork = Task {
                    let start = ProcessInfo.processInfo.systemUptime
                    while !FileManager.default.fileExists(atPath: "receipt") {
                        guard ProcessInfo.processInfo.systemUptime - start < 5 else { throw Problem.delivery }
                        try await Task.sleep(for: .milliseconds(10))
                    }
                    await back.invalidateVerifiedRoutes()
                    try FileManager.default.removeItem(atPath: "receipt")
                    lost = true
                }
                defer { switchNetwork.cancel() }
                do {
                    return try await send(id, request)
                } catch {
                    try await switchNetwork.value
                    throw error
                }
            }
            let reply = try await send(id, request)
            if reply.state == .sent {
                await back.disconnect()
                throw URLError(.networkConnectionLost)
            }
            return reply
        }
        guard !interrupt || lost else { throw Problem.delivery }
        let reopened = Outbox(folder: path)
        guard reopened.messages.first?.state == .checking else { throw Problem.delivery }
        await reopened.deliver(on: address.serverID, send: send)
        guard reopened.messages.isEmpty else { throw Problem.delivery }
        let final = try await detailFrom(back)
        guard final.messages.filter({ $0.role == .user && $0.content == text }).count == 1 else {
            throw Problem.duplicate
        }
        await back.disconnect()
    }
}
