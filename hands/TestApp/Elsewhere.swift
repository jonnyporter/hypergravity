import AppKit

/// Puts a window of ours on a Space that is not shown. macOS has no public way to do that.
@MainActor
enum Elsewhere {
    private typealias Connection = @convention(c) () -> Int32
    private typealias Spaces = @convention(c) (Int32) -> Unmanaged<CFArray>?
    private typealias Move = @convention(c) (Int32, CFArray, UInt64) -> Void

    static func move(_ window: NSWindow) -> Bool {
        let here = UnsafeMutableRawPointer(bitPattern: -2)
        guard let connect = dlsym(here, "CGSMainConnectionID"), let ask = dlsym(here, "CGSCopyManagedDisplaySpaces"),
              let move = dlsym(here, "CGSMoveWindowsToManagedSpace") else { return false }
        let connection = unsafeBitCast(connect, to: Connection.self)()
        let displays = unsafeBitCast(ask, to: Spaces.self)(connection)?.takeRetainedValue() as? [[String: Any]] ?? []
        for display in displays {
            let shown = (display["Current Space"] as? [String: Any])?["ManagedSpaceID"] as? UInt64
            // Type 0 is a usual Space. An app in full screen has one of its own, which is not ours to use.
            let other = (display["Spaces"] as? [[String: Any]] ?? []).first { $0["type"] as? Int == 0 && $0["ManagedSpaceID"] as? UInt64 != shown }
            guard let id = other?["ManagedSpaceID"] as? UInt64 else { continue }
            unsafeBitCast(move, to: Move.self)(connection, [window.windowNumber] as CFArray, id)
            return true
        }
        return false
    }
}
