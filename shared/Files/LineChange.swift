extension LineChange {
    /// The range that differs in each of two lines, by common start and common end.
    /// Boundaries stay on whole characters so emoji and accented letters are never cut.
    static func difference(_ first: String, _ second: String) -> (Range<String.Index>, Range<String.Index>) {
        func commonStart(_ a: String.UTF8View, _ b: String.UTF8View) -> Int {
            let fast = a.withContiguousStorageIfAvailable { p in
                b.withContiguousStorageIfAvailable { q in
                    let limit = min(p.count, q.count)
                    var offset = 0
                    while offset < limit, p[offset] == q[offset] { offset += 1 }
                    return offset
                }
            }
            if let fast = fast ?? nil { return fast }
            var i = a.startIndex, j = b.startIndex, offset = 0
            while i < a.endIndex, j < b.endIndex, a[i] == b[j] {
                a.formIndex(after: &i)
                b.formIndex(after: &j)
                offset += 1
            }
            return offset
        }

        func commonEnd(_ a: String.UTF8View, _ b: String.UTF8View, limit: Int) -> Int {
            guard limit > 0 else { return 0 }
            let fast = a.withContiguousStorageIfAvailable { p in
                b.withContiguousStorageIfAvailable { q in
                    var offset = 0
                    while offset < limit, p[p.count - 1 - offset] == q[q.count - 1 - offset] { offset += 1 }
                    return offset
                }
            }
            if let fast = fast ?? nil { return fast }
            var i = a.endIndex, j = b.endIndex, offset = 0
            while offset < limit {
                a.formIndex(before: &i)
                b.formIndex(before: &j)
                guard a[i] == b[j] else { break }
                offset += 1
            }
            return offset
        }

        let (a, b) = (first.utf8, second.utf8)
        let (countA, countB) = (a.count, b.count)
        var start = commonStart(a, b)
        if start == countA, start == countB {
            return (first.endIndex..<first.endIndex, second.endIndex..<second.endIndex)
        }
        var firstStart = a.index(a.startIndex, offsetBy: start)
        var secondStart = b.index(b.startIndex, offsetBy: start)
        while start > 0, String.Index(firstStart, within: first) == nil || String.Index(secondStart, within: second) == nil {
            a.formIndex(before: &firstStart)
            b.formIndex(before: &secondStart)
            start -= 1
        }
        var end = commonEnd(a, b, limit: min(countA, countB) - start)
        var firstEnd = a.index(a.endIndex, offsetBy: -end)
        var secondEnd = b.index(b.endIndex, offsetBy: -end)
        while end > 0, String.Index(firstEnd, within: first) == nil || String.Index(secondEnd, within: second) == nil {
            a.formIndex(after: &firstEnd)
            b.formIndex(after: &secondEnd)
            end -= 1
        }
        return (
            (String.Index(firstStart, within: first) ?? first.startIndex)..<(String.Index(firstEnd, within: first) ?? first.endIndex),
            (String.Index(secondStart, within: second) ?? second.startIndex)..<(String.Index(secondEnd, within: second) ?? second.endIndex)
        )
    }
}
