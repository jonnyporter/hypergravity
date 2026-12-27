import Foundation
import NaturalLanguage

/// A text for the voice, in parts: the first one is short so that the voice begins at once, and the others are asked
/// for while it speaks.
enum SpeechParts {
    /// The first part ends with the first sentence that reaches this many letters. A shorter one sounds torn off.
    static let first = 30
    static let most = 300
    /// The Mac takes no more letters at once. A sentence this long is cut between two words.
    static let longest = 1_500

    /// A part that ends a paragraph ends with a line break, and the voice pauses there for longer.
    static func of(_ script: String) -> [String] {
        var parts: [String] = []
        var part = ""
        for paragraph in script.split(whereSeparator: \.isNewline) {
            for sentence in sentences(of: String(paragraph)) {
                let isFull = parts.isEmpty ? part.count >= first : part.count + sentence.count > most
                if isFull, !part.isEmpty {
                    parts.append(part)
                    part = ""
                }
                part += (part.isEmpty ? "" : " ") + sentence
            }
            // A heading alone is too short to be spoken alone, so it goes with what it stands above.
            if part.count >= first {
                parts.append(part + "\n")
                part = ""
            }
        }
        if !part.isEmpty { parts.append(part) }
        return parts
    }

    private static func sentences(of paragraph: String) -> [String] {
        let tokenizer = NLTokenizer(unit: .sentence)
        tokenizer.string = paragraph
        return tokenizer.tokens(for: paragraph.startIndex..<paragraph.endIndex)
            .map { paragraph[$0].trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
            .flatMap(cut)
    }

    private static func cut(_ sentence: String) -> [String] {
        var rest = Substring(sentence)
        var pieces: [String] = []
        while rest.count > longest {
            let end = rest.prefix(longest).lastIndex(of: " ") ?? rest.index(rest.startIndex, offsetBy: longest)
            pieces.append(String(rest[..<end]))
            rest = rest[end...].drop { $0 == " " }
        }
        return pieces + (rest.isEmpty ? [] : [String(rest)])
    }

    /// The language a text is written in, such as "de". `nil` when it is too short to tell.
    static func language(of script: String) -> String? {
        let recognizer = NLLanguageRecognizer()
        recognizer.processString(String(script.prefix(800)))
        guard let (language, share) = recognizer.languageHypotheses(withMaximum: 1).first, share > 0.9 else { return nil }
        // A few Latin letters look alike in many languages. Other letters tell more.
        let isLatin = script.unicodeScalars.prefix(80).allSatisfy { !$0.properties.isAlphabetic || $0.value < 0x250 }
        guard !isLatin || script.split(separator: " ").count >= 5 else { return nil }
        return language.rawValue
    }
}
