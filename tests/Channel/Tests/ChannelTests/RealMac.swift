import Foundation
import XCTest
@testable import Channel

/// The real side of the Mac in a process of its own, see mac.py.
final class RealMac: @unchecked Sendable {
    private let process = Process()
    private let toMac = Pipe(), fromMac = Pipe()
    private var rest = Data()

    init() throws {
        let root = URL(fileURLWithPath: #filePath).resolvingSymlinksInPath()
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let server = root.deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("server")
        let python = ProcessInfo.processInfo.environment["HYPERGRAVITY_PYTHON"] ?? server.path + "/.venv/bin/python"
        guard FileManager.default.isExecutableFile(atPath: python) else {
            throw XCTSkip("Set HYPERGRAVITY_PYTHON to a Python that has the packages of the helper")
        }
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = [root.appendingPathComponent("mac.py").path]
        process.currentDirectoryURL = server
        process.environment = ProcessInfo.processInfo.environment.merging(["PYTHONPATH": server.path]) { $1 }
        (process.standardInput, process.standardOutput) = (toMac, fromMac)
        try process.run()
        guard line() == "ready" else { throw LineEnded() }
    }

    func end() {
        try? toMac.fileHandleForWriting.close()
        process.waitUntilExit()
    }

    /// For a Mac that is gone from one moment to the next.
    func crash() {
        kill(process.processIdentifier, SIGKILL)
        process.waitUntilExit()
    }

    /// Still there, but it says nothing.
    func freeze(_ isFrozen: Bool) { kill(process.processIdentifier, isFrozen ? SIGSTOP : SIGCONT) }

    private func line() -> String {
        while true {
            if let end = rest.firstIndex(of: 10) {
                defer { rest = Data(rest[(end + 1)...]) }
                return String(decoding: rest[..<end], as: UTF8.self)
            }
            let more = fromMac.fileHandleForReading.availableData
            if more.isEmpty { return "" }
            rest.append(more)
        }
    }

    /// The address of something that says these words to everybody.
    func other(saying words: String) -> String {
        ask("say " + Data(words.utf8).hex) as! String
    }

    func ask(_ word: String) -> Any {
        toMac.fileHandleForWriting.write(Data((word + "\n").utf8))
        return try! JSONSerialization.jsonObject(with: Data(line().utf8), options: .fragmentsAllowed)
    }

    var phones: [[String: Any]] { ask("phones") as! [[String: Any]] }
    var seen: [String] { ask("seen") as! [String] }

    /// What a new code says.
    func code() -> [String: String] {
        let items = URLComponents(string: ask("code") as! String)!.queryItems!
        return Dictionary(uniqueKeysWithValues: items.map { ($0.name, $0.value ?? "") })
    }
}

/// How the phone gets there.
enum Way: String, CaseIterable, Sendable {
    case home, relay

    func line(_ code: [String: String]) -> (any MacLine)? {
        self == .home
            ? HomeLine(base: code["lan"]!)
            : RelayedLine(relay: code["relay"]!, room: code["place"]!, proof: code["proof"]!)
    }
}

extension RealMac {
    func phone(
        _ way: Way = .home, code: [String: String]? = nil, patience: MacChannel.Patience = .init(), maxReply: Int = .max,
        through: @escaping @Sendable (any MacLine) -> any MacLine = { $0 }
    ) -> MacChannel {
        let code = code ?? self.code()
        return MacChannel(
            keys: PhoneKeys.forCode(mac: code["mac"]!, invite: code["invite"]!)!,
            about: ["name": "Phone of a test", "model": "iPhone17,1", "app": "3.0"], patience: patience, maxReply: maxReply
        ) { way.line(code).map(through) }
    }
}

extension Data {
    var hex: String { map { String(format: "%02x", $0) }.joined() }
}

func pattern(_ count: Int) -> Data {
    let block = Data((0..<256).map { UInt8($0) })
    var data = Data(capacity: count + 256)
    while data.count < count { data.append(block) }
    return data.prefix(count)
}

/// What the process holds in memory, in bytes.
func memory() -> Int {
    var info = task_vm_info_data_t()
    var count = mach_msg_type_number_t(MemoryLayout<task_vm_info_data_t>.size / MemoryLayout<natural_t>.size)
    _ = withUnsafeMutablePointer(to: &info) {
        $0.withMemoryRebound(to: integer_t.self, capacity: Int(count)) {
            task_info(mach_task_self_, task_flavor_t(TASK_VM_INFO), $0, &count)
        }
    }
    return Int(info.phys_footprint)
}
