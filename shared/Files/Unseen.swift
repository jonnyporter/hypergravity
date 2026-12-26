import Foundation

/// Characters that nobody sees, or that turn the text around them. In code they can make a line
/// say something else than it seems to.
enum Unseen {
    /// Places in UTF-16, from left to right.
    static func places(in text: NSString, _ range: NSRange) -> [Int] {
        guard range.length > 0 else { return [] }
        var letters = [unichar](repeating: 0, count: range.length)
        text.getCharacters(&letters, range: range)
        var found: [Int] = []
        for (index, letter) in letters.enumerated() where letter < 32 || letter > 126 {
            let before = index > 0 ? letters[index - 1] : range.location > 0 ? text.character(at: range.location - 1) : 0
            if isUnseen(letter, after: before, isAfterFlag: { isFlag(letters, index) }) { found.append(range.location + index) }
        }
        return found
    }

    static func turnsAround(_ letter: unichar) -> Bool {
        (0x202A...0x202E).contains(letter) || (0x2066...0x2069).contains(letter) || letter == 0x200E || letter == 0x200F || letter == 0x061C
    }

    private static func isUnseen(_ letter: unichar, after before: unichar, isAfterFlag: () -> Bool) -> Bool {
        switch letter {
        case 9, 10: return false
        case 0..<32, 0x7F...0xA0, 0xAD, 0x034F, 0x061C, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B...0x180E: return true
        // Joins or parts letters in scripts and emoji that need it. In anything else it hides.
        case 0x200C, 0x200D: return before < 0x0600 || (0x2000...0x206F).contains(before)
        case 0x2000...0x200F, 0x2028...0x202F, 0x205F...0x206F, 0x3000, 0x3164, 0xFEFF, 0xFFA0, 0xFFF9...0xFFFB: return true
        case 0xFE00...0xFE0F: return (0xFE00...0xFE0F).contains(before) || before < 0x23
        // The second half of a tag or of a rare way to choose a form. Flags of regions use them.
        case 0xDC00...0xDFFF: return before == 0xDB40 && !isAfterFlag()
        default: return false
        }
    }

    /// Tags behind a black flag make the flag of a region.
    private static func isFlag(_ letters: [unichar], _ index: Int) -> Bool {
        var at = index
        while at >= 1, letters[at - 1] == 0xDB40 { at -= 2 }
        return at >= 1 && letters[at] == 0xDFF4 && letters[at - 1] == 0xD83C
    }

    static func name(_ letter: unichar) -> String { String(format: "U+%04X", letter) }
}
