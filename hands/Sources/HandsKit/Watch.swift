import ApplicationServices
import os

/// Looks after the person while the hands work: stops everything when they say so, stops the work in a window when they
/// use this window themselves, and gives them the front back when an app takes it.
final class Watch: Sendable {
    enum Way: Sendable {
        case background, shortcut, live

        var worksInFront: Bool { self != .background }

        func point(legacy: () throws -> Void, live: () throws -> Void) rethrows {
            switch self {
            case .background: break
            case .shortcut: try legacy()
            case .live: try live()
            }
        }
    }

    /// Something the helper is told without having asked.
    enum Event: Equatable, Sendable {
        case stopped(by: String, sessions: [String])
        /// The person used a window that a session works in.
        case person(session: String, app: String, window: Int)
        /// An app that somebody works in came to the front by itself. The person has theirs back.
        case cameToFront(app: String)
        case locked, unlocked
    }

    /// A window that a session works in.
    struct Place: Equatable, Sendable {
        var session: String
        var app: String
        var pid: pid_t
        var window: Int
        /// The window and what lies over it, such as a sheet, by the numbers of the window server.
        var ids: Set<CGWindowID>
    }

    private struct State {
        /// Sessions that work. Before that they may only look.
        var watched: Set<String> = []
        var handedOver: Set<String> = []
        var places: [String: Place] = [:]
        /// Sessions that took over the Mac: they work in front, until the person takes it back.
        var inFront: Set<String> = []
        var live: Set<String> = []
        var idle: Set<String> = []
        var lastInput: [String: Double] = [:]
        var moves: UInt32 = 0
        var pointer = CGPoint.zero
        /// How far the person moved the pointer just now, and since when.
        var way = 0.0
        var wayBegan = -Double.infinity
        /// After "Go on" the person first takes their hand off the mouse. Only what comes after that rest counts.
        var isArmed = false
        var restBegan: Double?
        var armingBegan: Double?
        /// Sessions that were stopped.
        var halted: Set<String> = []
        /// A live session goes on after a pause. Other sessions need a word from the person.
        var touched: Set<String> = []
        /// Sessions whose step nobody waits for any more. The next one goes on as always.
        var interrupted: Set<String> = []
        var keys: UInt32 = 0
        var clicks: UInt32 = 0
        var wasEscapeDown = false
        var escapes: [Double] = []
        /// When Command was last down.
        var command = -Double.infinity
        var isLocked = false
        /// The app in front that is none of those somebody works in, and whether the one in front now took its place.
        var front: pid_t?
        var isTaken = false
        var takenCount = 0
        /// How many apps are being opened, whose process nobody knows yet.
        var openings = 0
        var timer: (any DispatchSourceTimer)?
    }

    /// Escape three times within this many seconds ends everything.
    static let escapeTime = 1.5
    /// So far, in points, the person moves the pointer within `wayTime` seconds to have the Mac back. Less can be a bump
    /// against the table.
    static let wayBack = 24.0
    static let wayTime = 0.6
    static let rest = 0.4
    /// A hand that moves for so long without a rest wants the Mac.
    static let restless = 2.5
    /// So long after a click or a key with Command, a new app in front is what the person wanted.
    static let switchTime = 1.5

    let senses: any Senses
    private let tell: @Sendable (Event) -> Void
    /// The number of the window that has the keyboard inside an app.
    private let focused: @Sendable (pid_t) -> CGWindowID?
    /// Puts an app in front.
    private let bringBack: @Sendable (pid_t) -> Void
    private let state = OSAllocatedUnfairLock(uncheckedState: State())
    private let queue = DispatchQueue(label: "net.oovra.hypergravity.hands.watch", qos: .userInteractive)

    init(
        senses: any Senses, focused: @escaping @Sendable (pid_t) -> CGWindowID? = Watch.focusedWindow,
        bringBack: @escaping @Sendable (pid_t) -> Void = { _ in }, tell: @escaping @Sendable (Event) -> Void
    ) {
        self.senses = senses
        self.focused = focused
        self.bringBack = bringBack
        self.tell = tell
    }

    static func focusedWindow(_ pid: pid_t) -> CGWindowID? { Element.app(pid).element(kAXFocusedWindowAttribute)?.windowID }

    // MARK: What the hands ask

    /// Throws when a session may not go on.
    func check(_ session: String) throws {
        let (isHalted, isTouched) = state.withLock {
            ($0.halted.contains(session) || $0.interrupted.contains(session), $0.touched.contains(session))
        }
        if isHalted { throw Trouble(.stopped, "The work was stopped.") }
        if isTouched { throw Trouble(.person, "The person works in this window.") }
        if senses.isLocked { throw Trouble(.locked, "The screen is locked.") }
    }

    /// A session begins to work. From now on it can be stopped.
    func begin(_ session: String, isTimed: Bool = false, inFront: Bool = false, live: Bool = false, idle: Bool = false) {
        let keys = senses.keys, clicks = senses.clicks, moves = senses.moves, pointer = senses.pointer
        state.withLock { state in
            state.handedOver.remove(session)
            state.watched.insert(session)
            if live { state.live.insert(session) } else { state.live.remove(session) }
            if live && idle {
                state.idle.insert(session)
                state.places[session] = nil
                state.lastInput[session] = nil
                state.touched.remove(session)
            } else {
                state.idle.remove(session)
            }
            if inFront && !live {
                // What the person did before does not count.
                if state.inFront.isEmpty {
                    (state.keys, state.clicks, state.moves, state.pointer, state.way) = (keys, clicks, moves, pointer, 0)
                    (state.isArmed, state.restBegan, state.armingBegan) = (false, nil, nil)
                }
                state.inFront.insert(session)
            } else {
                state.inFront.remove(session)
            }
            if isTimed { listen(&state) }
        }
    }

    /// Escape also works before the first window and while a script runs.
    private func listen(_ state: inout State) {
        guard !state.watched.isSubset(of: state.idle) || !state.handedOver.isSubset(of: state.live) else {
            state.timer?.cancel()
            state.timer = nil
            return
        }
        guard state.timer == nil else { return }
        let timer = DispatchSource.makeTimerSource(queue: queue)
        // Often enough to see a short press of Escape.
        timer.schedule(deadline: .now(), repeating: .milliseconds(25), leeway: .milliseconds(5))
        timer.setEventHandler { [weak self] in self?.look(at: ProcessInfo.processInfo.systemUptime) }
        timer.resume()
        state.timer = timer
    }

    func way(_ session: String) -> Way {
        state.withLock { $0.live.contains(session) ? .live : $0.inFront.contains(session) ? .shortcut : .background }
    }

    var isIdle: Bool { state.withLock { $0.timer == nil } }

    /// A key event instead of a polling timer while the live conversation waits.
    func escapeWhileIdle(at now: Double) {
        let stops = state.withLock { state in
            guard state.timer == nil, !state.live.isEmpty else { return false }
            return Self.escape(&state, at: now)
        }
        if stops { stop(nil, by: "escape") }
    }

    private static func escape(_ state: inout State, at now: Double) -> Bool {
        state.escapes = state.escapes.filter { now - $0 < escapeTime } + [now]
        guard state.escapes.count >= 3 else { return false }
        state.escapes = []
        return true
    }

    /// Throws when nobody could see and stop what a session does.
    func mustBeWatched(_ session: String) throws {
        guard state.withLock({ $0.watched.contains(session) && !$0.idle.contains(session) }) else { throw Trouble(.unclear, "Say watch first.") }
    }

    /// The person can click between the last tick of the timer and the arrival of the pointer.
    func checkLive(_ session: String) throws {
        try check(session)
        try mustBeWatched(session)
        guard way(session) == .live else { throw Trouble(.stopped, "The work was stopped.") }
        if let place = state.withLock({ $0.places[session] }), recentlyUsed(place) {
            throw Trouble(.person, "The person works in this window.")
        }
    }

    /// Waits, and throws as soon as the session may not go on.
    func pause(_ milliseconds: Int, for session: String) throws {
        var left = milliseconds
        repeat {
            try check(session)
            let part = min(left, 25)
            usleep(UInt32(max(part, 0)) * 1_000)
            left -= part
        } while left > 0
    }

    /// A native control often answers immediately. Wait only while the old state is still there.
    @discardableResult
    func wait(upTo milliseconds: Int, for session: String, until ready: () -> Bool) throws -> Bool {
        let end = ContinuousClock.now + .milliseconds(milliseconds)
        var interval = 4
        while true {
            try check(session)
            let changed = ready()
            try check(session)
            if changed { return true }
            let left = Int(((end - .now) / .milliseconds(1)).rounded(.up))
            guard left > 0 else { return false }
            try pause(min(interval, left), for: session)
            interval = min(20, interval * 2)
        }
    }

    /// Notes where a session works, and looks after the person there from now on.
    func work(at place: Place, isTimed: Bool = true) {
        let keys = senses.keys, clicks = senses.clicks, front = senses.front
        // A first step can arrive while the person is already typing or clicking.
        let recent = way(place.session) == .live && recentlyUsed(place)
        state.withLock { state in
            // It ended while a step was under way.
            guard state.watched.contains(place.session), !state.idle.contains(place.session) else { return }
            // What the person did before does not count.
            if state.places.isEmpty, state.openings == 0 { (state.keys, state.clicks, state.front, state.isTaken) = (keys, clicks, front, false) }
            state.places[place.session] = place
            if recent {
                state.touched.insert(place.session)
                state.lastInput[place.session] = ProcessInfo.processInfo.systemUptime - senses.idle
            }
            if isTimed { listen(&state) }
        }
    }

    /// An app is about to open. It may come to the front before anybody knows which process it is.
    func beginOpening() {
        let keys = senses.keys, clicks = senses.clicks, front = senses.front
        state.withLock { state in
            if state.places.isEmpty, state.openings == 0 { (state.keys, state.clicks, state.front, state.isTaken) = (keys, clicks, front, false) }
            state.openings += 1
        }
    }

    func endOpening() { state.withLock { $0.openings -= 1 } }

    /// A session is done. A stop holds until somebody says that it may go on, and so does the person at the window.
    func rest(_ session: String, handOver: Bool = false) {
        state.withLock { state in
            state.watched.remove(session)
            state.inFront.remove(session)
            state.places[session] = nil
            if state.live.contains(session) {
                state.touched.remove(session)
                state.lastInput[session] = nil
            }
            state.idle.remove(session)
            if handOver {
                state.handedOver.insert(session)
            } else {
                state.handedOver.remove(session)
                state.live.remove(session)
            }
            if state.timer != nil { listen(&state) }
            if state.watched.isEmpty, state.handedOver.isEmpty { state.escapes = [] }
        }
    }

    var places: [Place] { state.withLock { Array($0.places.values) } }

    /// How often an app took the front until now.
    var takenCount: Int { state.withLock { $0.takenCount } }

    /// Whether the person switched apps a moment ago.
    var hasPersonSwitched: Bool {
        let command = state.withLock { $0.command }
        return senses.sinceClick < Self.switchTime || senses.isCommandDown || ProcessInfo.processInfo.systemUptime - command < Self.switchTime
    }

    /// Ends the work of one session, or of all that work now. Each goes on only when somebody says so for this one.
    func stop(_ session: String?, by whom: String) {
        let new = state.withLock { state in
            let new = (session.map { [$0] } ?? state.watched.union(state.handedOver)).subtracting(state.halted)
            state.halted.formUnion(new)
            return new.sorted()
        }
        if !new.isEmpty { tell(.stopped(by: whom, sessions: new)) }
    }

    /// Ends the step that a session is at, and nothing else.
    func interrupt(_ session: String) { state.withLock { _ = $0.interrupted.insert(session) } }
    func endInterrupt(_ session: String) { state.withLock { _ = $0.interrupted.remove(session) } }

    /// The person said that it may go on.
    func goOn(_ session: String) {
        let keys = senses.keys, clicks = senses.clicks, moves = senses.moves, pointer = senses.pointer
        state.withLock { state in
            state.halted.remove(session)
            state.touched.remove(session)
            state.lastInput[session] = nil
            (state.keys, state.clicks, state.moves, state.pointer, state.way) = (keys, clicks, moves, pointer, 0)
            (state.isArmed, state.restBegan, state.armingBegan) = (false, nil, nil)
        }
    }

    // MARK: Looking

    /// One look at the person. A timer calls it while somebody works.
    func look(at now: Double) {
        let isEscapeDown = senses.isEscapeDown, isLocked = senses.isLocked, keys = senses.keys, clicks = senses.clicks
        let (places, hasTyped, hasClicked, isNewlyLocked, isStop) = state.withLock { state in
            let isStop = isEscapeDown && !state.wasEscapeDown && Self.escape(&state, at: now)
            for (session, time) in state.lastInput where now - time >= Self.rest {
                state.touched.remove(session)
                state.lastInput[session] = nil
            }
            let changes = (keys != state.keys, clicks != state.clicks, isLocked != state.isLocked)
            state.wasEscapeDown = isEscapeDown
            state.isLocked = isLocked
            (state.keys, state.clicks) = (keys, clicks)
            return (Array(state.places.values), changes.0, changes.1, changes.2, isStop)
        }
        if isNewlyLocked { tell(isLocked ? .locked : .unlocked) }
        if isStop { stop(nil, by: "escape") }
        if state.withLock({ !$0.inFront.isEmpty }) {
            giveBack(at: now, hasUsed: hasTyped || hasClicked, isEscape: isEscapeDown)
        }
        keepFront(at: now)
        guard !places.isEmpty, hasTyped || hasClicked else { return }

        let clicked = hasClicked ? clickedWindow() : nil
        // A key that lands in an app only because it took the front was meant for another one.
        let focusedApp = hasTyped && !isEscapeDown && !state.withLock({ $0.isTaken }) ? senses.focusedApp : nil
        for place in places where way(place.session) != .shortcut {
            let isClicked = clicked.map(place.ids.contains) ?? false
            // A key goes to the window in use of the app with keyboard focus. Escape is for stopping.
            let isTyped = hasTyped && !isEscapeDown && focusedApp == place.pid && focused(place.pid).map(place.ids.contains) == true
            guard isClicked || isTyped else { continue }
            let first = state.withLock { state in
                guard state.places[place.session] == place else { return false }
                if state.live.contains(place.session) { state.lastInput[place.session] = now }
                return state.touched.insert(place.session).inserted
            }
            guard first else { continue }
            tell(.person(session: place.session, app: place.app, window: place.window))
        }
    }

    private func clickedWindow() -> CGWindowID? {
        let pointer = senses.pointer
        return senses.windows.first { $0.frame.contains(pointer) }?.id
    }

    private func recentlyUsed(_ place: Place) -> Bool {
        let click = senses.sinceClick, idle = senses.idle
        guard idle < Self.rest else { return false }
        if click < Self.rest, clickedWindow().map(place.ids.contains) == true { return true }
        return idle < click && !senses.isEscapeDown && senses.focusedApp == place.pid && focused(place.pid).map(place.ids.contains) == true
    }

    /// Whoever took over the Mac gives it back as soon as the person moves the pointer, clicks or presses a key. With Escape
    /// the work ends, and otherwise it waits.
    private func giveBack(at now: Double, hasUsed: Bool, isEscape: Bool) {
        let moves = senses.moves, pointer = senses.pointer
        let (sessions, isBack) = state.withLock { state -> ([String], Bool) in
            let sessions = state.inFront.intersection(state.watched).subtracting(state.touched).subtracting(state.halted).sorted()
            defer { (state.moves, state.pointer) = (moves, pointer) }
            if !state.isArmed {
                if moves != state.moves || state.restBegan == nil { state.restBegan = now }
                if state.armingBegan == nil { state.armingBegan = now }
                state.isArmed = now - (state.restBegan ?? now) >= Self.rest
                (state.way, state.wayBegan) = (0, now)
                return (sessions, hasUsed || (!state.isArmed && now - (state.armingBegan ?? now) >= Self.restless))
            }
            if now - state.wayBegan > Self.wayTime { (state.way, state.wayBegan) = (0, now) }
            if moves != state.moves { state.way += hypot(pointer.x - state.pointer.x, pointer.y - state.pointer.y) }
            return (sessions, hasUsed || state.way >= Self.wayBack)
        }
        guard !sessions.isEmpty else { return }
        if isEscape { return sessions.forEach { stop($0, by: "escape") } }
        guard isBack else { return }
        for session in sessions {
            let place = state.withLock { $0.touched.insert(session); return $0.places[session] }
            tell(.person(session: session, app: place?.app ?? "", window: place?.window ?? 0))
        }
    }

    /// An app that comes to the front because of our work takes the keyboard away from the person. The one they were in
    /// gets it back at once.
    private func keepFront(at now: Double) {
        if senses.isCommandDown { state.withLock { $0.command = now } }
        guard let front = senses.front else { return }
        let hasClicked = senses.sinceClick < Self.switchTime
        let (before, app) = state.withLock { state -> (pid_t?, String?) in
            guard let place = state.places.values.first(where: { $0.pid == front }) else {
                // While an app opens, this may be that one.
                if state.openings == 0 || hasClicked || now - state.command < Self.switchTime { (state.front, state.isTaken) = (front, false) }
                return (nil, nil)
            }
            // There it belongs in front.
            if state.inFront.contains(place.session) || state.live.contains(place.session) {
                (state.front, state.isTaken) = (front, false)
                return (nil, nil)
            }
            // It was in front before the work began, or the person went there.
            guard let before = state.front, before != front, !state.isTaken else { return (nil, nil) }
            if hasClicked || now - state.command < Self.switchTime {
                state.front = front
                return (nil, nil)
            }
            state.isTaken = true
            state.takenCount += 1
            return (before, place.app)
        }
        guard let before, let app else { return }
        bringBack(before)
        tell(.cameToFront(app: app))
    }
}
