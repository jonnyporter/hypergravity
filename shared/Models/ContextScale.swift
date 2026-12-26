import Foundation

/// Bounds, stops and memory estimates for choosing a conversation length.
struct ContextScale: Equatable, Sendable {
    private static let minimum = 1024
    private static let kilo = 1024
    private static let mega = 1_048_576
    private static let sliderStart = 8192
    private static let defaultEnd = 1_048_576

    /// What the model was made for.
    let most: Int?
    /// What this Mac has room for.
    let possible: Int?
    /// What the model gets by itself.
    let automatic: Int?
    let memory: [ContextMemory]

    init(
        most: Int? = nil,
        possible: Int? = nil,
        automatic: Int? = nil,
        memory: [ContextMemory] = []
    ) {
        self.most = most.flatMap { $0 > 0 ? $0 : nil }
        self.possible = possible.flatMap { $0 > 0 ? $0 : nil }
        self.automatic = automatic.flatMap { $0 > 0 ? $0 : nil }
        self.memory = memory
    }

    init(_ model: ModelInfo?) {
        self.init(
            most: model?.contextMax,
            possible: model?.contextPossible,
            automatic: model?.contextAuto,
            memory: model?.contextMemory ?? []
        )
    }

    /// For places where no model is chosen yet: only the longest limit across all models.
    init(all models: [ModelInfo]) {
        let longest = models.compactMap(\.contextMax).filter { $0 > 0 }.max()
        self.init(most: longest)
    }

    var end: Int {
        most ?? Self.defaultEnd
    }

    private var ceiling: Int {
        if let possible { return min(possible, end) }
        return end
    }

    /// Quick buttons: the last five doublings from 8K below the end, and the end itself.
    var choices: [Int] {
        var doublings: [Int] = []
        var value = Self.sliderStart
        while value < end {
            doublings.append(value)
            if value > Int.max / 2 { break }
            value *= 2
        }
        return Array(doublings.suffix(5)) + [end]
    }

    /// Slider snap points: four even steps in each doubling from 8K, capped at what is possible.
    var stops: [Int] {
        let cap = ceiling
        var result: [Int] = []
        var base = Self.sliderStart
        outer: while base < cap {
            let step = base / 4
            for i in 0..<4 {
                let value = base + i * step
                if value >= cap { break outer }
                result.append(value)
            }
            if base > Int.max / 2 { break }
            base *= 2
        }
        result.append(cap)
        return result
    }

    func place(of tokens: Int) -> Double {
        let value = tokens == 0 ? (automatic ?? 0) : tokens
        guard end > Self.sliderStart, value > Self.sliderStart else { return 0 }
        guard value < end else { return 1 }
        return log2(Double(value) / Double(Self.sliderStart)) / log2(Double(end) / Double(Self.sliderStart))
    }

    func tokens(at position: Double) -> Int {
        let target = position.isNaN ? 0 : min(max(position, 0), 1)
        return stops.min { abs(place(of: $0) - target) < abs(place(of: $1) - target) } ?? ceiling
    }

    func settled(_ tokens: Int) -> Int {
        guard tokens != 0 else { return 0 }
        return min(max(tokens, Self.minimum), ceiling)
    }

    func fits(_ tokens: Int) -> Bool {
        tokens >= 0 && tokens <= ceiling
    }

    func bytes(for tokens: Int) -> Int64? {
        let target: Int
        if tokens == 0 {
            guard let automatic else { return nil }
            target = automatic
        } else if tokens > 0 {
            target = tokens
        } else {
            return nil
        }

        let points = memory.filter { $0.tokens > 0 }.sorted { $0.tokens < $1.tokens }
        guard let first = points.first, let last = points.last else { return nil }
        if target <= first.tokens { return first.bytes }
        if target >= last.tokens { return last.bytes }

        for index in 1..<points.count {
            let high = points[index]
            if target <= high.tokens {
                let low = points[index - 1]
                if target == high.tokens { return high.bytes }
                if target == low.tokens || high.tokens == low.tokens { return low.bytes }
                return interpolate(from: low, to: high, at: target)
            }
        }
        return last.bytes
    }

    static func label(_ tokens: Int, locale: Locale = .current) -> String {
        if tokens > 0 {
            if tokens % mega == 0 { return "\(tokens / mega)M" }
            if tokens % kilo == 0 { return "\(tokens / kilo)K" }
        }
        return tokens.formatted(IntegerFormatStyle<Int>(locale: locale))
    }

    static func read(_ text: String) -> Int? {
        var raw = stripTokensWord(text.trimmingCharacters(in: .whitespacesAndNewlines))
        guard !raw.isEmpty else { return nil }

        let multiplier: Int
        if let last = raw.last, last == "k" || last == "K" {
            multiplier = kilo
            raw = raw.dropLast().trimmingCharacters(in: .whitespacesAndNewlines)
        } else if let last = raw.last, last == "m" || last == "M" {
            multiplier = mega
            raw = raw.dropLast().trimmingCharacters(in: .whitespacesAndNewlines)
        } else {
            multiplier = 1
        }

        let body = String(raw.map(normalizeGrouping))
        guard let parts = parseNumber(body, allowDecimal: multiplier > 1),
              let whole = Int(parts.whole)
        else { return nil }

        let (wholeTokens, multiplyOverflow) = whole.multipliedReportingOverflow(by: multiplier)
        guard !multiplyOverflow else { return nil }

        guard !parts.fraction.isEmpty else {
            return wholeTokens > 0 ? wholeTokens : nil
        }

        guard let fraction = Double("0." + parts.fraction), fraction.isFinite else { return nil }
        let extra = Int((fraction * Double(multiplier)).rounded())
        let (total, addOverflow) = wholeTokens.addingReportingOverflow(extra)
        guard !addOverflow, total > 0 else { return nil }
        return total
    }

    private func interpolate(from low: ContextMemory, to high: ContextMemory, at target: Int) -> Int64 {
        let share = Double(target - low.tokens) / Double(high.tokens - low.tokens)
        let step = ((Double(high.bytes) - Double(low.bytes)) * share).rounded()
        guard let offset = Int64(exactly: step) else {
            return share < 0.5 ? low.bytes : high.bytes
        }
        let (sum, overflow) = low.bytes.addingReportingOverflow(offset)
        return overflow ? (offset > 0 ? Int64.max : Int64.min) : sum
    }

    private static func stripTokensWord(_ text: String) -> String {
        let lowered = text.lowercased()
        for suffix in ["tokens", "token"] where lowered.hasSuffix(suffix) {
            let prefix = text.dropLast(suffix.count)
            if let last = prefix.last, last.isWhitespace {
                return prefix.trimmingCharacters(in: .whitespacesAndNewlines)
            }
        }
        return text
    }

    private static func isAsciiDigit(_ ch: Character) -> Bool {
        ch.asciiValue.map { $0 >= 48 && $0 <= 57 } ?? false
    }

    private static func normalizeGrouping(_ ch: Character) -> Character {
        switch ch {
        case " ", "\u{00A0}", "\u{202F}", "\u{2009}":
            return " "
        case "'", "\u{2019}":
            return "'"
        default:
            return ch
        }
    }

    private static func groupedDigits(_ part: String, separator: Character) -> String? {
        let groups = part.split(separator: separator, omittingEmptySubsequences: false)
        guard groups.count >= 2,
              let first = groups.first,
              first.first != "0",
              groups.allSatisfy({ !$0.isEmpty && $0.allSatisfy(isAsciiDigit) })
        else { return nil }

        let standard = (1...3).contains(first.count)
            && groups.dropFirst().allSatisfy { $0.count == 3 }
        // Indian grouping uses 2-digit groups above the last three digits (for example 3,00,000).
        let indian = separator == ","
            && groups.count >= 3
            && (1...2).contains(first.count)
            && groups.dropFirst().dropLast().allSatisfy { $0.count == 2 }
            && groups.last?.count == 3
        guard standard || indian else { return nil }
        return groups.joined(separator: "")
    }

    private static func parseNumber(_ body: String, allowDecimal: Bool) -> (whole: String, fraction: String)? {
        guard !body.isEmpty,
              body.allSatisfy({ isAsciiDigit($0) || $0 == "." || $0 == "," || $0 == " " || $0 == "'" })
        else { return nil }

        let spaces = body.filter { $0 == " " }.count
        let apostrophes = body.filter { $0 == "'" }.count
        let dots = body.filter { $0 == "." }.count
        let commas = body.filter { $0 == "," }.count

        if spaces == 0 && apostrophes == 0 && dots == 0 && commas == 0 {
            return (body, "")
        }

        if spaces > 0 && apostrophes > 0 {
            return nil
        }

        if spaces > 0 || apostrophes > 0 {
            let groupSep: Character = spaces > 0 ? " " : "'"
            if dots == 0 && commas == 0 {
                guard let whole = groupedDigits(body, separator: groupSep) else { return nil }
                return (whole, "")
            }
            guard allowDecimal, dots + commas == 1 else { return nil }
            let sep: Character = dots == 1 ? "." : ","
            return splitDecimal(body, decimal: sep, grouping: groupSep)
        }

        if dots > 0 && commas > 0 {
            guard allowDecimal,
                  let lastDot = body.lastIndex(of: "."),
                  let lastComma = body.lastIndex(of: ",")
            else { return nil }
            if lastDot > lastComma, dots == 1 {
                return splitDecimal(body, decimal: ".", grouping: ",")
            }
            if lastComma > lastDot, commas == 1 {
                return splitDecimal(body, decimal: ",", grouping: ".")
            }
            return nil
        }

        let sep: Character = dots > 0 ? "." : ","
        if dots + commas > 1 {
            guard let whole = groupedDigits(body, separator: sep) else { return nil }
            return (whole, "")
        }
        if allowDecimal {
            return splitDecimal(body, decimal: sep, grouping: nil)
        }
        guard let whole = groupedDigits(body, separator: sep) else { return nil }
        return (whole, "")
    }

    private static func splitDecimal(
        _ body: String,
        decimal: Character,
        grouping: Character?
    ) -> (whole: String, fraction: String)? {
        let parts = body.split(separator: decimal, omittingEmptySubsequences: false)
        guard parts.count == 2,
              let left = parts.first, !left.isEmpty,
              let right = parts.last, !right.isEmpty,
              right.allSatisfy(isAsciiDigit)
        else { return nil }

        let whole: String
        if let grouping {
            guard let grouped = groupedDigits(String(left), separator: grouping) else { return nil }
            whole = grouped
        } else {
            guard left.allSatisfy(isAsciiDigit) else { return nil }
            whole = String(left)
        }
        return (whole, String(right))
    }
}
