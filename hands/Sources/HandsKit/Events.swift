import AppKit
import Carbon.HIToolbox

/// Keys and clicks for one window of one app. They go to that app only: the pointer, the keyboard and the window in
/// front of the person stay as they are.
struct Events {
    let pid: pid_t
    let window: CGWindowID
    /// Where the window is on the screen, counted from the top left.
    let frame: CGRect
    /// Waits some milliseconds, and throws when the work was stopped in the meantime.
    var pause: (Int) throws -> Void

    /// Written into every event, so that nobody takes one of ours for one of the person's.
    static let mark: Int64 = 0x4879_7065
    nonisolated(unsafe) private static let source = CGEventSource(stateID: .privateState)

    // MARK: In use

    /// An app that is not in front counts none of its windows as in use. Then menus keep commands such as Save switched
    /// off, and command keys do nothing. This tells the app, and nobody else, that it is active with this window, for as
    /// long as `work` takes. macOS keeps the same app in front the whole time. `takesKeyboard`: another window of the app
    /// had it, or none. Known from yabai and Cua (both MIT).
    func inUse<Result>(isStillBehind: () -> Bool, takesKeyboard: Bool = true, _ work: () throws -> Result) throws -> Result {
        tell(isActive: true)
        // If the person went to this app in the meantime, it really is active now and has to stay so.
        defer { if isStillBehind() { tell(isActive: false) } }
        try pause(60)
        if takesKeyboard { try takeKeyboard() }
        return try work()
    }

    /// A click far outside gives a window the keyboard inside its app, touches nothing, and does not lift it.
    func takeKeyboard() throws {
        clickNowhere(in: window)
        try pause(50)
    }

    /// Another window of the app had the keyboard before, and gets it back.
    func giveKeyboard(to other: CGWindowID) {
        clickNowhere(in: other)
        usleep(40_000)
    }

    private static let nowhere = CGPoint(x: -10_000, y: -10_000)

    private func clickNowhere(in window: CGWindowID) {
        for kind in [CGEventType.leftMouseDown, .leftMouseUp] {
            send(kind, at: CGPoint(x: -1, y: -1), local: Self.nowhere, to: window)
            usleep(12_000)
        }
    }

    func tell(isActive: Bool) {
        let note = NSEvent.otherEvent(
            with: .appKitDefined, location: .zero, modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime,
            windowNumber: Int(window), context: nil,
            subtype: isActive ? NSEvent.EventSubtype.applicationActivated.rawValue : NSEvent.EventSubtype.applicationDeactivated.rawValue,
            data1: 0, data2: 0
        )
        note?.cgEvent?.postToPid(pid)
    }

    // MARK: The pointer

    /// Without this private call a click has no place in the window, and lands in its corner.
    private typealias Place = @convention(c) (CGEvent, CGPoint) -> Void
    private static let place = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "CGEventSetWindowLocation").map { unsafeBitCast($0, to: Place.self) }
    static var canPoint: Bool { place != nil }

    private func send(_ kind: CGEventType, at point: CGPoint, local: CGPoint? = nil, clicks: Int64 = 1, to window: CGWindowID? = nil) {
        let isRight = [.rightMouseDown, .rightMouseUp].contains(kind)
        guard let event = CGEvent(mouseEventSource: Self.source, mouseType: kind, mouseCursorPosition: point, mouseButton: isRight ? .right : .left) else { return }
        event.setIntegerValueField(.mouseEventClickState, value: clicks)
        address(event, at: point, local: local, window: window ?? self.window)
        event.postToPid(pid)
    }

    private func address(_ event: CGEvent, at point: CGPoint, local: CGPoint? = nil, window: CGWindowID) {
        event.flags = []
        event.setIntegerValueField(.eventSourceUserData, value: Self.mark)
        // The window it is meant for: its number, and the two fields that say what lies under the pointer.
        for field in [51, 91, 92] as [UInt32] { event.setIntegerValueField(CGEventField(rawValue: field)!, value: Int64(window)) }
        Self.place?(event, local ?? CGPoint(x: point.x - frame.minX, y: point.y - frame.minY))
    }

    func click(at point: CGPoint, times: Int = 1, isRight: Bool = false) throws {
        send(.mouseMoved, at: point, clicks: 0)
        try pause(15)
        for time in 1...max(times, 1) {
            send(isRight ? .rightMouseDown : .leftMouseDown, at: point, clicks: Int64(time))
            // Not interrupted between down and up, so that no button stays pressed.
            usleep(20_000)
            send(isRight ? .rightMouseUp : .leftMouseUp, at: point, clicks: Int64(time))
            if time < times { try pause(70) }
        }
    }

    /// Turns the wheel, in points. Up and left are positive.
    func scroll(at point: CGPoint, across: Double, down: Double) throws {
        let steps = max(1, Int((max(abs(across), abs(down)) / 60).rounded(.up)))
        for _ in 0..<min(steps, 200) {
            guard let event = CGEvent(
                scrollWheelEvent2Source: Self.source, units: .pixel, wheelCount: 2,
                wheel1: Int32((down / Double(steps)).rounded()), wheel2: Int32((across / Double(steps)).rounded()), wheel3: 0
            ) else { return }
            event.location = point
            address(event, at: point, window: window)
            event.postToPid(pid)
            try pause(8)
        }
    }

    /// Whether the app gave the drag to the system, as with files and rows. Such a drag ends when it wants to, and lands
    /// where it was last.
    func drag(from start: CGPoint, to end: CGPoint, follow: (CGPoint) throws -> Void) throws -> Bool {
        let board = NSPasteboard(name: .drag), before = board.changeCount
        send(.mouseMoved, at: start, clicks: 0)
        try pause(15)
        var last = start, isDone = false
        send(.leftMouseDown, at: start)
        defer {
            // Whoever stops this wants nothing dropped anywhere. Back where it came from is the only place that changes nothing.
            if !isDone {
                try? follow(start)
                for _ in 0..<4 {
                    send(.leftMouseDragged, at: start)
                    usleep(16_000)
                }
                last = start
            }
            send(.leftMouseUp, at: last)
        }
        try pause(30)
        let steps = max(8, min(40, Int(hypot(end.x - start.x, end.y - start.y) / 12)))
        for step in 1...steps {
            let part = CGFloat(step) / CGFloat(steps)
            last = CGPoint(x: start.x + (end.x - start.x) * part, y: start.y + (end.y - start.y) * part)
            try follow(last)
            send(.leftMouseDragged, at: last)
            try pause(12)
            if board.changeCount != before { break }
        }
        let isSystem = board.changeCount != before
        last = end
        try follow(end)
        for _ in 0..<(isSystem ? 60 : 3) {
            send(.leftMouseDragged, at: end)
            try pause(16)
        }
        isDone = true
        return isSystem
    }

    // MARK: Keys

    func press(_ key: Key) throws {
        for isDown in [true, false] {
            guard let event = CGEvent(keyboardEventSource: Self.source, virtualKey: key.code, keyDown: isDown) else { continue }
            event.flags = key.flags
            event.setIntegerValueField(.eventSourceUserData, value: Self.mark)
            event.postToPid(pid)
            usleep(8_000)
        }
        try pause(12)
    }

    /// Where a text goes. In a large field Return often sends a message, so a new line is written in another way there: with
    /// Option, and in a page with Shift. In a page a tab leaves the field, so there it is written as spaces.
    enum Field {
        case line, large, page

        init(_ role: String, isWeb: Bool) { self = role != "textarea" ? .line : isWeb ? .page : .large }
        var newLine: CGEventFlags { self == .line ? [] : self == .large ? .maskAlternate : .maskShift }
    }

    /// One letter at a time, because browsers take only the first one of a longer text.
    /// `moved` is called whenever another field may be in use.
    func type(_ text: String, in field: Field = .line, moved: () throws -> Void = {}) throws {
        for letter in field == .page ? text.replacingOccurrences(of: "\t", with: "    ") : text {
            switch letter {
            case "\n", "\t":
                try press(letter == "\t" ? Key(code: CGKeyCode(kVK_Tab)) : Key(code: CGKeyCode(kVK_Return), flags: field.newLine))
                try moved()
            default:
                let units = Array(String(letter).utf16)
                for isDown in [true, false] {
                    guard let event = CGEvent(keyboardEventSource: Self.source, virtualKey: 0, keyDown: isDown) else { continue }
                    event.flags = []
                    event.keyboardSetUnicodeString(stringLength: units.count, unicodeString: units)
                    event.setIntegerValueField(.eventSourceUserData, value: Self.mark)
                    event.postToPid(pid)
                }
                try pause(6)
            }
        }
    }
}
