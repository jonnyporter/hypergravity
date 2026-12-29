import SwiftUI

/// Code in the colours of its language, where one only reads it: in an answer and in a diff.
struct CodeText {
    let language: CodeLanguage?
    private let colors: [CodePart: Color]
    private var end: CodeLanguage.End = 0

    /// - Parameter isOnColor: on the green or red of a diff, where the quiet grey of a comment
    ///   is hard to read.
    @MainActor init(_ language: CodeLanguage?, isOnColor: Bool = false) {
        self.language = language
        let code = ColorStore.shared.palette.codeParts
        colors = [.comment: isOnColor ? HG.muted : code.comment.color, .string: code.string.color, .keyword: code.keyword.color, .number: code.number.color, .key: code.key.color]
    }

    /// The next line. A comment that began in one before goes on here.
    mutating func line(_ text: String, _ ink: Color) -> AttributedString {
        var result = AttributedString()
        func add(_ text: String, _ color: Color) {
            guard !text.isEmpty else { return }
            var piece = AttributedString(text)
            piece.foregroundColor = color
            result += piece
        }
        let letters = Array(text.utf16)
        // A line this long is data, and nobody reads it here.
        guard let language, letters.count < 4000 else {
            add(text, ink)
            return result
        }
        var parts: [(Range<Int>, CodePart)] = []
        letters.withUnsafeBufferPointer { language.read($0, &end) { parts.append(($0, $1)) } }
        var last = 0
        for (range, part) in parts where range.lowerBound >= last && !range.isEmpty {
            add(String(decoding: letters[last..<range.lowerBound], as: UTF16.self), ink)
            add(String(decoding: letters[range], as: UTF16.self), colors[part] ?? ink)
            last = range.upperBound
        }
        add(String(decoding: letters[last...], as: UTF16.self), ink)
        return result
    }

    private final class CacheEntry: NSObject {
        let value: AttributedString
        init(_ value: AttributedString) { self.value = value }
    }

    private static let maxCachedBytes = 256 * 1024
    private static let coloredCache: NSCache<NSString, CacheEntry> = {
        let cache = NSCache<NSString, CacheEntry>()
        cache.countLimit = 128
        cache.totalCostLimit = 8 * 1024 * 1024
        return cache
    }()

    @MainActor static var themeKey: String {
        let p = ColorStore.shared.palette
        let c = p.codeParts
        return "\(p.ink.hex)-\(p.muted.hex)-\(p.dim.hex)-\(c.keyword.hex)-\(c.string.hex)-\(c.number.hex)-\(c.key.hex)-\(c.comment.hex)"
    }

    #if DEBUG || HG_TESTING
    @MainActor static func resetCacheForTesting() {
        coloredCache.removeAllObjects()
    }
    #endif

    @MainActor static func colored(_ text: String, _ language: CodeLanguage?) -> AttributedString {
        let ink = HG.ink
        guard let language, text.utf16.count < 40_000 else {
            var plain = AttributedString(text)
            plain.foregroundColor = ink
            return plain
        }
        let byteCount = text.utf8.count
        let shouldCache = byteCount <= maxCachedBytes
        let cacheKey = shouldCache ? "\(language.name)\u{1F}\(themeKey)\u{1F}\(text)" as NSString : nil
        if let cacheKey, let cached = coloredCache.object(forKey: cacheKey) {
            return cached.value
        }
        var reader = CodeText(language), result = AttributedString()
        for (index, line) in text.split(separator: "\n", omittingEmptySubsequences: false).enumerated() {
            if index > 0 { result += AttributedString("\n") }
            result += reader.line(String(line), ink)
        }
        if let cacheKey {
            coloredCache.setObject(CacheEntry(result), forKey: cacheKey, cost: byteCount)
        }
        return result
    }
}
