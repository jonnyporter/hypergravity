import Foundation

enum StrictJSON {
    // Bound nesting before Foundation sees the bytes. JSONDecoder otherwise silently
    // keeps one value when an object repeats a name, including an escaped name.
    static func read<T: Decodable>(_ type: T.Type, from data: Data) throws -> T {
        guard data.count <= UpdateList.limit, !data.contains(0), String(data: data, encoding: .utf8) != nil else {
            throw ListError.invalid
        }
        let bytes = Array(data)
        var stack = [Set<String>]()
        var i = 0
        let decoder = JSONDecoder()
        while i < bytes.count {
            let start = i
            switch bytes[i] {
            case 123, 91:
                guard stack.count < 32 else { throw ListError.invalid }
                stack.append([])
            case 125, 93:
                guard stack.popLast() != nil else { throw ListError.invalid }
            case 34:
                i += 1
                while i < bytes.count, bytes[i] != 34 {
                    if bytes[i] == 92 { i += 1 }
                    i += 1
                }
                guard i < bytes.count else { throw ListError.invalid }
                var next = i + 1
                while next < bytes.count, [32, 9, 10, 13].contains(bytes[next]) { next += 1 }
                if next < bytes.count, bytes[next] == 58 {
                    let name = try decoder.decode(String.self, from: Data(bytes[start...i]))
                    guard !stack.isEmpty, stack[stack.count - 1].insert(name).inserted else { throw ListError.invalid }
                }
            case 44:
                var next = i + 1
                while next < bytes.count, [32, 9, 10, 13].contains(bytes[next]) { next += 1 }
                guard next < bytes.count, ![125, 93].contains(bytes[next]) else { throw ListError.invalid }
            default: break
            }
            i += 1
        }
        guard stack.isEmpty else { throw ListError.invalid }
        return try decoder.decode(type, from: data)
    }
}
