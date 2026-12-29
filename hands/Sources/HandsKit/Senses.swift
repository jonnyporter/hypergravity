import AppKit
import Carbon.HIToolbox

/// What can be known about the person without reading what they do: that a key or a button was used, not which one, and
/// where the pointer is. Of the keyboard only Escape and Command are ever looked at.
protocol Senses: Sendable {
    /// Goes up with every key that the person presses. What the hands send is not in it.
    var keys: UInt32 { get }
    /// Goes up with every click of the person.
    var clicks: UInt32 { get }
    /// Goes up whenever the person moves the pointer. Where the hands put it is not in it.
    var moves: UInt32 { get }
    /// Seconds since the person pressed a key or clicked.
    var idle: Double { get }
    /// Seconds since the person clicked.
    var sinceClick: Double { get }
    var pointer: CGPoint { get }
    var isEscapeDown: Bool { get }
    var isCommandDown: Bool { get }
    /// The screen is locked, or somebody else is signed in.
    var isLocked: Bool { get }
    /// Somebody types a password somewhere.
    var isSecureInput: Bool { get }
    /// The app in front.
    var front: pid_t? { get }
    /// The app whose control currently holds keyboard focus (may differ from `front` when a non-activating panel is key).
    var focusedApp: pid_t? { get }
    /// The windows on the screen, from the front to the back.
    var windows: [ScreenWindow] { get }
    /// The app that a click at this place of the screen reaches. `nil` when macOS doesn't say.
    func app(at point: CGPoint) -> pid_t?
}

extension Senses {
    var focusedApp: pid_t? { front }
}

/// What the window server knows about a window. Its title and what is in it are never asked for.
struct ScreenWindow: Equatable, Sendable {
    var id: CGWindowID
    var pid: pid_t
    var level: Int
    var frame: CGRect
}

struct RealSenses: Senses {
    var keys: UInt32 { CGEventSource.counterForEventType(.hidSystemState, eventType: .keyDown) }

    var clicks: UInt32 {
        [CGEventType.leftMouseDown, .rightMouseDown, .otherMouseDown]
            .reduce(0) { $0 &+ CGEventSource.counterForEventType(.hidSystemState, eventType: $1) }
    }

    var moves: UInt32 {
        [CGEventType.mouseMoved, .leftMouseDragged].reduce(0) { $0 &+ CGEventSource.counterForEventType(.hidSystemState, eventType: $1) }
    }

    var idle: Double { min(sinceClick, CGEventSource.secondsSinceLastEventType(.hidSystemState, eventType: .keyDown)) }

    var sinceClick: Double {
        [CGEventType.leftMouseDown, .rightMouseDown, .otherMouseDown]
            .map { CGEventSource.secondsSinceLastEventType(.hidSystemState, eventType: $0) }.min() ?? 0
    }

    var pointer: CGPoint { CGEvent(source: nil)?.location ?? .zero }
    var isEscapeDown: Bool { CGEventSource.keyState(.hidSystemState, key: CGKeyCode(kVK_Escape)) }
    var isCommandDown: Bool { CGEventSource.flagsState(.hidSystemState).contains(.maskCommand) }

    var isLocked: Bool {
        guard let session = CGSessionCopyCurrentDictionary() as? [String: Any] else { return true }
        // Only the second name is documented. The first is there while the screen is locked, and not otherwise.
        return session["CGSSessionScreenIsLocked"] as? Bool == true || session[kCGSessionOnConsoleKey as String] as? Bool == false
    }

    var isSecureInput: Bool { IsSecureEventInputEnabled() }
    var front: pid_t? { NSWorkspace.shared.frontmostApplication?.processIdentifier }

    var focusedApp: pid_t? {
        guard let focused = Element(ref: AXUIElementCreateSystemWide()).element(kAXFocusedUIElementAttribute) else { return front }
        return focused.element(kAXWindowAttribute)?.pid ?? focused.pid ?? front
    }

    var windows: [ScreenWindow] {
        let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []
        return list.compactMap { window in
            guard let id = window[kCGWindowNumber as String] as? CGWindowID, let pid = window[kCGWindowOwnerPID as String] as? pid_t,
                  let bounds = window[kCGWindowBounds as String] as? NSDictionary, let frame = CGRect(dictionaryRepresentation: bounds),
                  // Some programs keep a clear window over everything.
                  (window[kCGWindowAlpha as String] as? Double ?? 1) > 0.01 else { return nil }
            let level = window[kCGWindowLayer as String] as? Int ?? 0
            // The transparent pointer panels receive no clicks and cover no part of a drag.
            if pid == getpid(), level == Pointer.level { return nil }
            return ScreenWindow(id: id, pid: pid, level: level, frame: frame)
        }
    }

    func app(at point: CGPoint) -> pid_t? {
        var found: AXUIElement?, window: CFTypeRef?, pid: pid_t = 0
        guard AXUIElementCopyElementAtPosition(AXUIElementCreateSystemWide(), Float(point.x), Float(point.y), &found) == .success,
              let found else { return nil }
        // A page in a window can be a program of its own, so its window says whose it is.
        let holder = AXUIElementCopyAttributeValue(found, kAXWindowAttribute as CFString, &window) == .success ? window : nil
        let owner = holder.map { $0 as! AXUIElement } ?? found
        return AXUIElementGetPid(owner, &pid) == .success ? pid : nil
    }
}
