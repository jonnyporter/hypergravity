import AppKit

/// The windows on the screen. A step may not change what the person sees of theirs, and if an app lifts its window over
/// the one they work in, that one gets its place back.
struct Stage: Sendable {
    let watch: Watch
    /// Whether a window of this app may be lifted again. In tests that is only our own test app.
    let mayLift: @Sendable (pid_t) -> Bool

    struct Moment {
        var front: pid_t?
        /// The window that lies on top in the app in front.
        var top: ScreenWindow?
        var windows: [ScreenWindow]
        var takenCount: Int
    }

    func now() -> Moment {
        let front = watch.senses.front, windows = watch.senses.windows
        return Moment(front: front, top: windows.first { $0.pid == front && $0.level <= 0 }, windows: windows, takenCount: watch.takenCount)
    }

    /// Puts back what the app with this pid changed since `before`, and says what that was.
    func putBack(_ pid: pid_t, since before: Moment) -> [StepAnswer.Note] {
        guard before.front != pid else { return [] }
        let now = now()
        var notes: [StepAnswer.Note] = now.takenCount > before.takenCount ? [.cameToFront] : []
        if Self.isLifted(pid, before.windows, now.windows) {
            notes.append(.raised)
            if let top = before.top, Self.covers(pid, top, now.windows), mayLift(top.pid), now.front != pid || !watch.hasPersonSwitched {
                Element.app(top.pid).elements(kAXWindowsAttribute).first { $0.windowID == top.id }?.perform(kAXRaiseAction)
            }
        }
        return notes
    }

    /// Whether windows of this app lie over more windows of others than before. Each level counts for itself: what an app
    /// has in the menu bar, or a panel that floats over everything, says nothing about its other windows.
    static func isLifted(_ pid: pid_t, _ before: [ScreenWindow], _ now: [ScreenWindow]) -> Bool {
        func under(_ list: [ScreenWindow], _ level: Int) -> Set<CGWindowID> {
            guard let ours = list.firstIndex(where: { $0.pid == pid && $0.level == level }) else { return [] }
            return Set(list[ours...].filter { $0.pid != pid && $0.level == level }.map(\.id))
        }
        // Windows that are new were never over ours.
        let known = Set(before.map(\.id))
        return Set(now.filter { $0.pid == pid }.map(\.level)).contains { level in
            !under(now, level).intersection(known).isSubset(of: under(before, level))
        }
    }

    /// Whether a window of this app hides a part of the window of the person.
    static func covers(_ pid: pid_t, _ top: ScreenWindow, _ now: [ScreenWindow]) -> Bool {
        guard let place = now.firstIndex(where: { $0.id == top.id }) else { return false }
        return now[..<place].contains { $0.pid == pid && $0.frame.intersects(top.frame) }
    }

    /// Whether another app lies over this place of a window. Notification Center, the Dock and some programs keep a clear
    /// window over the whole screen, so when there is one, `app` tells which app a click there reaches. As long as that
    /// is not known, the place is covered.
    static func isCovered(_ window: CGWindowID, at point: CGPoint, in windows: [ScreenWindow], app: (CGPoint) -> pid_t? = { _ in nil }) -> Bool {
        guard let place = windows.firstIndex(where: { $0.id == window }) else { return true }
        let own = windows[place].pid
        return windows[..<place].contains { $0.pid != own && $0.frame.contains(point) } && app(point) != own
    }
}
