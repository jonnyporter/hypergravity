import AppKit
import Testing
@testable import HandsKit

/// A piece of what the test app says, or what was sent to the hands.
enum Value: Codable, Equatable, Sendable, ExpressibleByStringLiteral, ExpressibleByIntegerLiteral, ExpressibleByBooleanLiteral, ExpressibleByFloatLiteral, ExpressibleByArrayLiteral, ExpressibleByDictionaryLiteral {
    case text(String), number(Double), yes(Bool), list([Value]), map([String: Value])

    init(stringLiteral value: String) { self = .text(value) }
    init(integerLiteral value: Int) { self = .number(Double(value)) }
    init(floatLiteral value: Double) { self = .number(value) }
    init(booleanLiteral value: Bool) { self = .yes(value) }
    init(arrayLiteral elements: Value...) { self = .list(elements) }
    init(dictionaryLiteral elements: (String, Value)...) { self = .map(Dictionary(uniqueKeysWithValues: elements)) }

    init(from decoder: any Decoder) throws {
        let box = try decoder.singleValueContainer()
        // What comes in has yes and no as 1 and 0, because the test app writes them so.
        if let yes = try? box.decode(Bool.self) { self = .number(yes ? 1 : 0) }
        else if let number = try? box.decode(Double.self) { self = .number(number) }
        else if let text = try? box.decode(String.self) { self = .text(text) }
        else if let list = try? box.decode([Value].self) { self = .list(list) }
        else { self = .map(try box.decode([String: Value].self)) }
    }

    func encode(to encoder: any Encoder) throws {
        var box = encoder.singleValueContainer()
        switch self {
        case .text(let text): try box.encode(text)
        case .number(let number): if number == number.rounded() { try box.encode(Int(number)) } else { try box.encode(number) }
        case .yes(let yes): try box.encode(yes)
        case .list(let list): try box.encode(list)
        case .map(let map): try box.encode(map)
        }
    }

    subscript(_ name: String) -> Value? {
        if case .map(let map) = self { map[name] } else { nil }
    }

    var text: String { if case .text(let text) = self { text } else { "" } }
}

/// Lines that come from another process or thread.
final class Lines<Line: Sendable>: @unchecked Sendable {
    private let lock = NSLock()
    private var list: [Line] = []

    func add(_ line: Line) { lock.withLock { list.append(line) } }
    func takeAll() -> [Line] { lock.withLock { defer { list = [] }; return list } }

    /// Waits for the first one that fits and takes it out.
    func first(within seconds: Double = 10, where fits: (Line) -> Bool) async -> Line? {
        let end = ContinuousClock.now + .seconds(seconds)
        while true {
            if let line = lock.withLock({ list.firstIndex(where: fits).map { list.remove(at: $0) } }) { return line }
            guard ContinuousClock.now < end else { return nil }
            try? await Task.sleep(for: .milliseconds(5))
        }
    }
}

/// A program that speaks in lines.
final class Program: @unchecked Sendable {
    private let process = Process(), input = Pipe(), output = Pipe()
    private let lock = NSLock()
    private var rest = Data()
    let lines = Lines<Value>()

    var pid: pid_t { process.processIdentifier }
    var isRunning: Bool { process.isRunning }

    init(_ path: String, _ arguments: [String]) throws {
        process.executableURL = URL(fileURLWithPath: path)
        process.arguments = arguments
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        output.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            guard let self, !data.isEmpty else { return handle.readabilityHandler = nil }
            lock.withLock {
                rest.append(data)
                while let end = rest.firstIndex(of: 10) {
                    if let line = try? JSONDecoder().decode(Value.self, from: rest[rest.startIndex..<end]) { lines.add(line) }
                    rest = Data(rest[(end + 1)...])
                }
            }
        }
        try process.run()
    }

    func send(_ what: Value) throws { try input.fileHandleForWriting.write(contentsOf: JSONEncoder().encode(what) + Data([10])) }
    func send(raw: String) throws { try input.fileHandleForWriting.write(contentsOf: Data(raw.utf8)) }

    /// Ends the input, and the program if that is not enough.
    func end() async {
        try? input.fileHandleForWriting.close()
        for _ in 0..<200 where process.isRunning { try? await Task.sleep(for: .milliseconds(10)) }
        if process.isRunning { kill(process.processIdentifier, SIGKILL) }
    }
}

/// Where the built programs are.
enum Built {
    static let package = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    static let folder = package.appending(path: ".build/debug")
    static let hands = folder.appending(path: "hypergravity-hands").path

    /// The test app as a bundle, made once for all tests.
    static let testApp: String = {
        let process = Process(), output = Pipe()
        process.executableURL = package.appending(path: "TestApp/bundle.sh")
        process.arguments = [folder.path]
        process.standardOutput = output
        try? process.run()
        process.waitUntilExit()
        return String(decoding: output.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
    }()
}
