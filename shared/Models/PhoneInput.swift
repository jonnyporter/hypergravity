import Foundation

struct PhoneInput: Encodable, Equatable {
    let kind: String
    var at: [Double]?
    var dy: Int?
    var key: String?
    var text: String?
    var modifiers: [String]?

    func taking(_ keys: inout Set<String>) -> Self {
        guard !keys.isEmpty, ["tap", "double", "right"].contains(kind) else { return self }
        var tap = self
        tap.modifiers = keys.sorted()
        keys.removeAll()
        return tap
    }
}

/// A stationary hold is a right click. A drag sends only the latest point at each tick.
struct PhoneHold {
    let start: [Double]
    private(set) var last: [Double]?
    private var sent: [Double]?

    init(start: [Double]) { self.start = start }

    mutating func change(_ at: [Double], moved: Bool) -> PhoneInput? {
        if last != nil {
            last = at
            return nil
        }
        guard moved else { return nil }
        last = at
        return PhoneInput(kind: "dragStart", at: start)
    }

    mutating func tick(keepAlive: Bool) -> PhoneInput? {
        guard let last, sent != last || keepAlive else { return nil }
        sent = last
        return PhoneInput(kind: "dragMove", at: last)
    }

    func finish(at: [Double]?, cancelled: Bool) -> PhoneInput? {
        if let last { return PhoneInput(kind: "dragEnd", at: cancelled ? last : at ?? last) }
        return cancelled || at == nil ? nil : PhoneInput(kind: "right", at: start)
    }
}

/// The phone positions a crosshair without sending hover events. Taps, scrolls
/// and drags use the same normalized coordinates as direct touch.
struct RemotePointer: Equatable {
    private(set) var x = 0.5
    private(set) var y = 0.5
    var point: [Double] { [x, y] }

    mutating func move(dx: Double, dy: Double, width: Double, height: Double) {
        guard width > 0, height > 0, [dx, dy, width, height].allSatisfy(\.isFinite) else { return }
        // Slow strokes make small adjustments. A long swipe can cross the desktop.
        let gain = min(1.7, 0.42 + hypot(dx, dy) / 10)
        x = min(1, max(0, x + dx * gain / width))
        y = min(1, max(0, y + dy * gain / height))
    }
}
