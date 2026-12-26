import CoreGraphics
import os

/// Hands out numbers, each only once, to everybody who asks.
final class Counter: Sendable {
    private let last = OSAllocatedUnfairLock(initialState: 0)
    func next() -> Int { last.withLock { $0 += 1; return $0 } }
}

/// Gives every thing in a window a number, and the same one again as long as it is there. With one counter for all
/// windows of all apps, a number never means two things.
struct Numbers {
    let counter: Counter
    private var known: [Element: Int] = [:]
    /// What the last reading saw under each number.
    private var seen: [Int: Sign] = [:]

    init(_ counter: Counter = Counter()) { self.counter = counter }

    /// What a thing looks like. Pages that draw themselves again put a new thing in the place of an old one.
    struct Sign: Equatable {
        var role: String
        var name: String
        var section: String?
        var frame: CGRect

        func isProbably(_ other: Sign) -> Bool {
            role == other.role && name == other.name && section == other.section
                && abs(frame.minX - other.frame.minX) < 4 && abs(frame.minY - other.frame.minY) < 4
        }
    }

    /// `isWhole`: these are all things that are there now, and not only some that were searched for.
    mutating func number(_ things: [(element: Element, sign: Sign)], isWhole: Bool = true) -> [Int] {
        guard isWhole else {
            return things.map { thing in
                if let old = known[thing.element] { return old }
                let new = counter.next()
                known[thing.element] = new
                return new
            }
        }
        // Long lists would fill the memory over time.
        if known.count > 4_000 { known = known.filter { seen[$0.value] != nil } }
        let here = Set(things.map(\.element))
        // Numbers whose thing is gone. One that looks the same in the same place gets it.
        var free = known.filter { !here.contains($0.key) && seen[$0.value] != nil }
        var now: [Int: Sign] = [:]
        let numbers = things.map { thing -> Int in
            let number: Int
            if let old = known[thing.element] {
                number = old
            } else if let old = free.first(where: { seen[$0.value]?.isProbably(thing.sign) == true }) {
                free[old.key] = nil
                known[old.key] = nil
                number = old.value
            } else {
                number = counter.next()
            }
            known[thing.element] = number
            now[number] = thing.sign
            return number
        }
        seen = now
        return numbers
    }
}
