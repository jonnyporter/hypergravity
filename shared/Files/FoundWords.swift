import SwiftUI

/// What was found, with the letters that matched in full light.
extension FoundFile {
    private var cut: Int { (path as NSString).range(of: "/", options: .backwards).location }

    /// The last part of the path, which is what one looks for.
    var name: AttributedString {
        let start = cut == NSNotFound ? 0 : cut + 1
        return Self.text((path as NSString).substring(from: start), at.compactMap { $0 >= start ? $0 - start : nil }, plain: at.isEmpty ? HG.ink : HG.muted)
    }

    var folder: AttributedString {
        guard cut != NSNotFound else { return AttributedString() }
        return Self.text((path as NSString).substring(to: cut), at.filter { $0 < cut }, plain: HG.dim)
    }

    /// The whole path.
    var words: AttributedString { Self.text(path, at, plain: HG.muted) }

    private static func text(_ text: String, _ places: [Int], plain: Color) -> AttributedString {
        let letters = text as NSString, places = Set(places)
        var result = AttributedString(), start = 0
        while start < letters.length {
            // A letter can be made of several characters, and stays in one piece.
            let first = letters.rangeOfComposedCharacterSequence(at: start), isFound = places.contains(where: first.contains)
            var end = first.upperBound
            while end < letters.length {
                let next = letters.rangeOfComposedCharacterSequence(at: end)
                guard places.contains(where: next.contains) == isFound else { break }
                end = next.upperBound
            }
            var piece = AttributedString(letters.substring(with: NSRange(location: start, length: end - start)))
            piece.foregroundColor = isFound ? HG.ink : plain
            result += piece
            start = end
        }
        return result
    }
}

extension FoundLine {
    private var range: NSRange {
        let length = (text as NSString).length, start = min(max(at.first ?? 0, 0), length)
        return NSRange(location: start, length: min(max(at.count > 1 ? at[1] : 0, 0), length - start))
    }

    /// The letters that were found, as they stand in the file.
    var match: String { (text as NSString).substring(with: range) }

    /// The line without its indent. What was found is in sight, also far to the right.
    var shown: AttributedString {
        let letters = text as NSString, range = range
        var start = 0
        while start < range.location, [9, 32].contains(letters.character(at: start)) { start += 1 }
        let isCut = range.location - start > 60
        if isCut { start = letters.rangeOfComposedCharacterSequence(at: range.location - 30).location }
        func piece(_ from: Int, _ to: Int, _ color: Color) -> AttributedString {
            var piece = AttributedString(letters.substring(with: NSRange(location: from, length: max(to - from, 0))))
            piece.foregroundColor = color
            return piece
        }
        var found = piece(range.location, range.upperBound, HG.ink)
        found.backgroundColor = HG.accentSoft
        return (isCut ? piece(0, 0, HG.dim) + AttributedString("…") : AttributedString()) + piece(start, range.location, HG.muted) + found
            + piece(range.upperBound, letters.length, HG.muted)
    }
}
