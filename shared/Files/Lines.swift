import Foundation

/// From `line` on, `count` lines go and `lines` come. Lines are what stands between two line
/// breaks, and they count from 1. A text that ends with a break has an empty last line.
struct LineChange: Codable, Equatable, Sendable {
    var line: Int
    var count: Int
    var lines: [String]
}

/// Texts as lines. They are compared by their bytes: two ways to write an é are two lines.
enum Lines {
    /// Without the indent that all of them share, for a place where they stand alone.
    static func outdented(_ lines: [String]) -> [String] {
        let indents = lines.filter { !$0.allSatisfy(\.isWhitespace) }.map { $0.prefix { $0 == " " || $0 == "\t" } }
        guard var shared = indents.first else { return lines }
        for indent in indents { shared = shared.prefix(zip(shared, indent).prefix { $0 == $1 }.count) }
        return lines.map { $0.hasPrefix(shared) ? String($0.dropFirst(shared.count)) : "" }
    }

    static func split(_ text: String) -> [String] {
        var text = text
        return text.withUTF8 { bytes in
            bytes.split(separator: 10, omittingEmptySubsequences: false).map { String(decoding: $0, as: UTF8.self) }
        }
    }

    static func join(_ lines: [String]) -> String { lines.joined(separator: "\n") }

    static func applying(_ changes: [LineChange], to lines: [String]) -> [String] {
        var lines = lines
        for change in changes.reversed() {
            let start = min(max(change.line - 1, 0), lines.count)
            lines.replaceSubrange(start..<min(start + max(change.count, 0), lines.count), with: change.lines)
        }
        return lines.isEmpty ? [""] : lines
    }

    static func changes(from old: [String], to new: [String]) -> [LineChange] {
        pieces(from: old, to: new).map { LineChange(line: $0.old.lowerBound + 1, count: $0.old.count, lines: Array(new[$0.new])) }
    }

    static func areSame(_ a: String, _ b: String) -> Bool {
        let (x, y) = (a.utf8, b.utf8)
        guard x.count == y.count else { return false }
        guard x.count > 0 else { return true }
        let quick = x.withContiguousStorageIfAvailable { p in
            y.withContiguousStorageIfAvailable { q in memcmp(p.baseAddress!, q.baseAddress!, p.count) == 0 }
        }
        return (quick ?? nil) ?? x.elementsEqual(y)
    }

    /// They say the same, only with other spaces and line breaks. A formatter was there.
    static func differOnlyInSpaces(_ a: some Collection<String>, _ b: some Collection<String>) -> Bool {
        func bare(_ lines: some Collection<String>) -> [Unicode.Scalar] {
            lines.flatMap { $0.unicodeScalars.filter { !$0.properties.isWhitespace } }
        }
        return bare(a) == bare(b)
    }

    // MARK: - What is different

    /// Lines `old` of one text stand where lines `new` of the other are. From 0.
    struct Piece: Equatable, Sendable {
        var old: Range<Int>
        var new: Range<Int>
    }

    /// From top to bottom, with at least one line between them that is the same.
    static func pieces(from old: [String], to new: [String]) -> [Piece] {
        var top = 0
        while top < old.count, top < new.count, areSame(old[top], new[top]) { top += 1 }
        var (a, b) = (old.count, new.count)
        while a > top, b > top, areSame(old[a - 1], new[b - 1]) { (a, b) = (a - 1, b - 1) }
        guard a > top || b > top else { return [] }
        guard a > top, b > top else { return [Piece(old: top..<a, new: top..<b)] }
        // Numbers in place of lines from here on.
        var names: [Bytes: Int] = [:]
        func name(_ line: String) -> Int {
            let key = Bytes(text: line)
            if let known = names[key] { return known }
            names[key] = names.count
            return names.count - 1
        }
        let comparing = Comparing(old: old[top..<a].map(name), new: new[top..<b].map(name))
        return comparing.pieces().map {
            Piece(old: $0.old.lowerBound + top..<$0.old.upperBound + top, new: $0.new.lowerBound + top..<$0.new.upperBound + top)
        }
    }

    private struct Bytes: Hashable {
        let text: String

        static func == (a: Bytes, b: Bytes) -> Bool { areSame(a.text, b.text) }

        func hash(into hasher: inout Hasher) {
            if text.utf8.withContiguousStorageIfAvailable({ hasher.combine(bytes: UnsafeRawBufferPointer($0)) }) == nil {
                for byte in text.utf8 { hasher.combine(byte) }
            }
        }
    }
}

/// Finds what differs. Lines that both have exactly once hold the two texts together, which puts
/// a moved function where a person would see it. Between them it looks for the shortest way.
private struct Comparing {
    let old: [Int]
    let new: [Int]

    /// Where more than this differs in one place, the place counts as a whole.
    private static let most = 400

    func pieces() -> [Lines.Piece] {
        var found: [Lines.Piece] = []
        compare(old.indices, new.indices, &found)
        return found
    }

    private func compare(_ a: Range<Int>, _ b: Range<Int>, _ found: inout [Lines.Piece]) {
        var (a0, a1, b0, b1) = (a.lowerBound, a.upperBound, b.lowerBound, b.upperBound)
        while a0 < a1, b0 < b1, old[a0] == new[b0] { (a0, b0) = (a0 + 1, b0 + 1) }
        while a0 < a1, b0 < b1, old[a1 - 1] == new[b1 - 1] { (a1, b1) = (a1 - 1, b1 - 1) }
        guard a0 < a1, b0 < b1 else {
            if a0 < a1 || b0 < b1 { found.append(Lines.Piece(old: a0..<a1, new: b0..<b1)) }
            return
        }
        let holds = holds(a0..<a1, b0..<b1)
        guard !holds.isEmpty else { return shortest(a0..<a1, b0..<b1, &found) }
        var (x, y) = (a0, b0)
        for (p, q) in holds {
            compare(x..<p, y..<q, &found)
            (x, y) = (p + 1, q + 1)
        }
        compare(x..<a1, y..<b1, &found)
    }

    /// Lines that are there once on both sides, as many of them as stand in the same order.
    private func holds(_ a: Range<Int>, _ b: Range<Int>) -> [(Int, Int)] {
        var places: [Int: (a: Int, b: Int, countA: Int, countB: Int)] = [:]
        for i in a { places[old[i], default: (i, 0, 0, 0)].countA += 1 }
        for j in b {
            guard var place = places[new[j]] else { continue }
            place.b = j
            place.countB += 1
            places[new[j]] = place
        }
        let pairs = places.values.filter { $0.countA == 1 && $0.countB == 1 }.sorted { $0.a < $1.a }
        // The longest row in which both go down.
        var ends: [Int] = [], before = [Int](repeating: -1, count: pairs.count)
        for (index, pair) in pairs.enumerated() {
            var (low, high) = (0, ends.count)
            while low < high {
                let middle = (low + high) / 2
                if pairs[ends[middle]].b < pair.b { low = middle + 1 } else { high = middle }
            }
            if low > 0 { before[index] = ends[low - 1] }
            if low == ends.count { ends.append(index) } else { ends[low] = index }
        }
        var row: [(Int, Int)] = []
        var at = ends.last ?? -1
        while at >= 0 {
            row.append((pairs[at].a, pairs[at].b))
            at = before[at]
        }
        return row.reversed()
    }

    /// Myers' way from one text to the other with the fewest lines taken out and put in.
    private func shortest(_ a: Range<Int>, _ b: Range<Int>, _ found: inout [Lines.Piece]) {
        let (n, m) = (a.count, b.count)
        let most = min(n + m, Self.most)
        let zero = most + 1
        var far = [Int](repeating: 0, count: 2 * most + 3)
        var steps: [[Int]] = []
        func isDown(_ k: Int, _ d: Int) -> Bool { k == -d || (k != d && far[zero + k - 1] < far[zero + k + 1]) }
        search: for d in 0...most {
            steps.append(far)
            for k in stride(from: -d, through: d, by: 2) {
                var x = isDown(k, d) ? far[zero + k + 1] : far[zero + k - 1] + 1
                defer { far[zero + k] = x }
                if x > n || x - k > m { continue }
                while x < n, x - k < m, old[a.lowerBound + x] == new[b.lowerBound + x - k] { x += 1 }
                if x >= n, x - k >= m { break search }
            }
            if d == most {
                found.append(Lines.Piece(old: a, new: b))
                return
            }
        }
        // Back the same way, to see which lines were the same.
        var same: [(Int, Int)] = []
        var (x, y) = (n, m)
        for d in stride(from: steps.count - 1, through: 0, by: -1) {
            far = steps[d]
            let k = x - y
            let from = d == 0 ? 0 : isDown(k, d) ? k + 1 : k - 1
            let startX = d == 0 ? 0 : far[zero + from]
            let startY = startX - from
            while x > startX, y > startY {
                (x, y) = (x - 1, y - 1)
                same.append((x, y))
            }
            (x, y) = (startX, startY)
        }
        var (i, j) = (0, 0)
        for (p, q) in same.reversed() + [(n, m)] {
            if p > i || q > j { found.append(Lines.Piece(old: a.lowerBound + i..<a.lowerBound + p, new: b.lowerBound + j..<b.lowerBound + q)) }
            (i, j) = (p + 1, q + 1)
        }
    }
}

// MARK: - Two edits of one text

/// Two edits of the same text, brought together line by line.
struct Merge: Sendable {
    enum Side: Sendable { case mine, theirs }

    /// Both changed the same lines here, or lines that touch, and not in the same way. From 0.
    struct Place: Equatable, Identifiable, Sendable {
        let id: Int
        let base: Range<Int>
        let mine: Range<Int>
        let theirs: Range<Int>
    }

    let base: [String]
    let mine: [String]
    let theirs: [String]
    private(set) var places: [Place] = []
    /// What only they changed, and the lines of my text it stands for.
    private var taken: [Lines.Piece] = []

    init(base: [String], mine: [String], theirs: [String]) {
        (self.base, self.mine, self.theirs) = (base, mine, theirs)
        var own = Lines.pieces(from: base, to: mine)[...]
        var other = Lines.pieces(from: base, to: theirs)[...]
        // How far a line of the base has moved on each side.
        var (ownShift, otherShift) = (0, 0)
        while let first = [own.first, other.first].compactMap({ $0 }).min(by: { $0.old.lowerBound < $1.old.lowerBound }) {
            let start = first.old.lowerBound
            var end = first.old.upperBound
            var (ownNow, otherNow, isOwn, isOther) = (ownShift, otherShift, false, false)
            while true {
                if let piece = own.first, piece.old.lowerBound <= end {
                    end = max(end, piece.old.upperBound)
                    ownNow += piece.new.count - piece.old.count
                    isOwn = true
                    own.removeFirst()
                } else if let piece = other.first, piece.old.lowerBound <= end {
                    end = max(end, piece.old.upperBound)
                    otherNow += piece.new.count - piece.old.count
                    isOther = true
                    other.removeFirst()
                } else {
                    break
                }
            }
            let inMine = start + ownShift..<end + ownNow
            let inTheirs = start + otherShift..<end + otherNow
            (ownShift, otherShift) = (ownNow, otherNow)
            guard isOther else { continue }
            if isOwn {
                let (a, b) = (self.mine[inMine], self.theirs[inTheirs])
                if a.count == b.count, zip(a, b).allSatisfy(Lines.areSame) { continue }
                if !Lines.differOnlyInSpaces(a, b) {
                    places.append(Place(id: places.count, base: start..<end, mine: inMine, theirs: inTheirs))
                    continue
                }
            }
            taken.append(Lines.Piece(old: inMine, new: inTheirs))
        }
    }

    var isClean: Bool { places.isEmpty }

    /// What has to change in my text so that theirs is in it too. A place where both did
    /// something else stays mine, unless theirs is chosen for it.
    func changes(_ choice: (Place) -> Side = { _ in .mine }) -> [LineChange] {
        let chosen = places.filter { choice($0) == .theirs }.map { Lines.Piece(old: $0.mine, new: $0.theirs) }
        return (taken + chosen).sorted { $0.old.lowerBound < $1.old.lowerBound }.map {
            LineChange(line: $0.old.lowerBound + 1, count: $0.old.count, lines: Array(theirs[$0.new]))
        }
    }
}
