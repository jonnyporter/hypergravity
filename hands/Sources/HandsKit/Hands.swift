import AppKit
import Carbon.HIToolbox
import os

/// Takes the questions, one line each, and brings them to the app they are about.
public final class Hands: Sendable {
    private let apps: Apps
    private let voice: Voice
    private let watch: Watch
    private let badge: Badge
    private let pointer: Pointer
    private let pictures: any Pictures
    private let things = Counter(), windows = Counter()

    private struct State {
        /// The apps that somebody said yes to, by session.
        var allowed: [String: Set<String>] = [:]
        /// Sessions allowed to access dev/AI apps in proactive (non-strict) Slingshot mode.
        var relaxed: Set<String> = []
        var desks: [pid_t: Desk] = [:]
        /// Questions about apps that have no answer yet, those that are worked on right now with their session, and those
        /// that nobody waits for any more.
        var asked: Set<Int> = []
        var running: [Int: (session: String, app: String)] = [:]
        var cancelled: Set<Int> = []

        func isAllowed(_ app: String, _ session: String) -> Bool { allowed[session]?.contains(app.lowercased()) == true }
        func isRelaxed(_ session: String) -> Bool { relaxed.contains(session) }
    }

    private let state = OSAllocatedUnfairLock(uncheckedState: State())

    /// `only`: nothing but this app exists. For tests.
    @MainActor
    public convenience init(only: String? = nil, write: @escaping @Sendable (Data) -> Void) {
        self.init(only: only, senses: RealSenses(), pictures: RealPictures(), write: write)
    }

    @MainActor
    init(only: String?, senses: any Senses, pictures: any Pictures, write: @escaping @Sendable (Data) -> Void) {
        // An app gets this long for one answer.
        Element.setLimit(1)
        Layout.current = .read()
        DistributedNotificationCenter.default().addObserver(
            forName: Notification.Name(kTISNotifySelectedKeyboardInputSourceChanged as String), object: nil, queue: .main
        ) { _ in MainActor.assumeIsolated { Layout.current = .read() } }
        let voice = Voice(write: write)
        self.voice = voice
        self.pictures = pictures
        let apps = Apps(only: only)
        self.apps = apps
        watch = Watch(senses: senses, bringBack: { pid in
            if apps.mayTouch(pid) { Element.app(pid).set(kAXFrontmostAttribute, true) }
        }, tell: { voice.say($0) })
        badge = Badge(watch: watch)
        pointer = Pointer(senses: senses)
    }

    // MARK: Questions

    public func take(_ line: Data) {
        let question: Question
        do {
            question = try JSONDecoder().decode(Question.self, from: line)
        } catch {
            // Whoever asked waits for an answer with its number.
            struct Asked: Decodable { var id: Int }
            if let asked = try? JSONDecoder().decode(Asked.self, from: line) {
                return voice.answer(asked.id, .failure(Trouble(.unclear, "This line is no question.")))
            }
            return voice.say(["error": "This line is no question."])
        }
        if question.do == "cancel" { return cancel(question.id) }
        do {
            try route(question)
        } catch {
            voice.answer(question.id, .failure(error))
        }
    }

    private func route(_ question: Question) throws {
        switch question.do {
        case "mac_check": Task { @MainActor in voice.answer(question.id, .success(MacCheck.read())) }
        case "permissions": Task { @MainActor in voice.answer(question.id, .success(permissions(question.ask))) }
        case "allow":
            let session = try session(question), app = try named(question)
            let isRelaxed = question.relaxed == true
            guard !apps.isNever(id: app, relaxed: isRelaxed) else { throw Trouble(.never, "This app is never offered.") }
            state.withLock {
                _ = $0.allowed[session, default: []].insert(app.lowercased())
                if isRelaxed { $0.relaxed.insert(session) }
            }
            done(question)
        case "forbid":
            let session = try session(question)
            state.withLock { state in
                if let app = question.app { state.allowed[session]?.remove(app.lowercased()) } else {
                    state.allowed[session] = nil
                    state.relaxed.remove(session)
                }
                // Also what is under way in this app ends.
                if state.running.values.contains(where: { $0.session == session && !state.isAllowed($0.app, session) }) { watch.interrupt(session) }
            }
            done(question)
        case "apps":
            Task { @MainActor in
                let isRelaxed = question.relaxed == true
                let windows = watch.senses.windows
                let pointer = watch.senses.pointer
                let hovered = watch.senses.app(at: pointer) ?? windows.first {
                    $0.level == 0 && $0.frame.width > 80 && $0.frame.height > 80 && $0.frame.contains(pointer)
                }?.pid
                let running = Apps.nearest(apps.running(relaxed: isRelaxed), windows: windows, hovered: hovered), search = question.search ?? ""
                let known = Set(running.map(\.id))
                let more = apps.installed(matching: search, relaxed: isRelaxed).filter { !known.contains($0.id) }
                voice.answer(question.id, .success(AppsAnswer(apps: running.filter { search.isEmpty || Apps.fits(search, id: $0.id, name: $0.name) } + more)))
            }
        case "stop":
            watch.stop(question.session, by: "helper")
            done(question)
        case "go_on":
            watch.goOn(try session(question))
            done(question)
        case "watch":
            let session = try session(question)
            if question.on ?? true {
                let live = question.live == true
                watch.begin(session, isTimed: true, inFront: question.front == true, live: live, idle: question.idle == true)
                DispatchQueue.main.async { [self] in
                    if let words = question.words { badge.show(session, words) }
                    if live { pointer.show(session, idle: question.idle == true) } else { pointer.hide(session) }
                }
            } else {
                let handOver = question.handOver == true
                watch.rest(session, handOver: handOver)
                DispatchQueue.main.async { [self] in
                    if handOver {
                        badge.update()
                        pointer.rest(session)
                    } else {
                        badge.hide(session)
                        pointer.hide(session)
                    }
                }
                let busy = Set(watch.places.map(\.pid))
                for desk in state.withLock({ Array($0.desks.values) }) where !busy.contains(desk.pid) { desk.queue.async { desk.sleep() } }
            }
            done(question)
        case "open":
            let session = try session(question), app = try allowed(question, session)
            try watch.mustBeWatched(session)
            try watch.check(session)
            if let file = question.file, !Rules.mayOpen(file) { throw Trouble(.never, "This file is not opened.") }
            if let url = question.url { _ = try Apps.webURL(url) }
            Task { @MainActor in
                let before = stage.now(), inFront = watch.way(session).worksInFront
                watch.beginOpening()
                do {
                    let opened = try await apps.open(app, pid: question.pid, file: question.file, url: question.url, inFront: inFront)
                    watch.work(at: Watch.Place(session: session, app: app, pid: opened.processIdentifier, window: 0, ids: []))
                    watch.endOpening()
                    // Its windows come a moment later, and some apps come to the front whatever they were told.
                    var notes: Set<StepAnswer.Note> = []
                    if inFront {
                        for _ in 0..<20 {
                            let now = stage.now()
                            if now.front == opened.processIdentifier, now.top != nil { break }
                            try? await Task.sleep(for: .milliseconds(20))
                        }
                    } else {
                        for _ in 0..<12 {
                            try? await Task.sleep(for: .milliseconds(60))
                            notes.formUnion(stage.putBack(opened.processIdentifier, since: before))
                        }
                    }
                    voice.answer(question.id, .success(OpenAnswer(
                        app: AppInfo(
                            id: app, name: opened.localizedName ?? app, pid: opened.processIdentifier,
                            isRunning: true, isFront: stage.now().front == opened.processIdentifier
                        ),
                        notes: notes.sorted { $0.rawValue < $1.rawValue }
                    )))
                } catch {
                    watch.endOpening()
                    voice.answer(question.id, .failure(error))
                }
            }
        case "look", "press", "write", "choose", "scroll", "drag", "keys", "picture": try atDesk(question)
        case "wait_for":
            let end = ContinuousClock.now + .seconds(min(max(question.seconds ?? 10, 0), 120))
            try waitFor(question, until: end)
        default: throw Trouble(.unclear, "There is no question \(question.do).")
        }
    }

    private struct OpenAnswer: Encodable { var app: AppInfo; var notes: [StepAnswer.Note] }

    private func done(_ question: Question) { voice.answer(question.id, .success(DoneAnswer())) }

    private func session(_ question: Question) throws -> String {
        guard let session = question.session, !session.isEmpty else { throw Trouble(.unclear, "Say which session.") }
        return session
    }

    private func named(_ question: Question) throws -> String {
        guard let app = question.app, !app.isEmpty else { throw Trouble(.unclear, "Say which app.") }
        return app
    }

    /// The app of a question, if somebody said yes to it. The hard blocklist counts more than any yes.
    private func allowed(_ question: Question, _ session: String) throws -> String {
        let app = try named(question)
        let (isAllowed, isRelaxed) = state.withLock { ($0.isAllowed(app, session), $0.isRelaxed(session)) }
        guard !apps.isNever(id: app, relaxed: isRelaxed) else { throw Trouble(.never, "This app is never offered.") }
        guard isAllowed else { throw Trouble(.notAllowed, "Nobody allowed this app yet.") }
        return app
    }

    // MARK: Work in an app

    private var stage: Stage { Stage(watch: watch) { [apps] in apps.mayTouch($0) } }

    private func desk(_ question: Question) throws -> (Desk, String) {
        let session = try session(question), id = try allowed(question, session)
        let isRelaxed = state.withLock { $0.isRelaxed(session) }
        guard AXIsProcessTrusted() else { throw Trouble(.noPermission, "macOS does not allow this yet.") }
        guard let app = apps.find(id, pid: question.pid) else { throw Trouble(.noApp, "This app does not run.") }
        let name = app.localizedName ?? id
        guard !apps.isNever(id: Apps.id(of: app) ?? id, name: name, relaxed: isRelaxed), apps.isOffered(app) else { throw Trouble(.never, "This app is never offered.") }
        let desk = state.withLock { state in
            if let desk = state.desks[app.processIdentifier] { return desk }
            state.desks = state.desks.filter { $0.value.isRunning }
            let room = Desk.Room(watch: watch, stage: stage, pictures: pictures, things: things, windows: windows, pointer: pointer)
            let made = Desk(app: AppName(id: id, name: name), pid: app.processIdentifier, room: room)
            state.desks[app.processIdentifier] = made
            return made
        }
        return (desk, session)
    }

    private func atDesk(_ question: Question) throws {
        let (desk, session) = try desk(question)
        state.withLock { _ = $0.asked.insert(question.id) }
        desk.queue.async { [self] in
            finish(question, inTurn(question, session, desk) {
                switch question.do {
                case "look": try desk.look(question, session: session)
                case "picture": try desk.picture(question, session: session)
                default: try desk.step(question, session: session)
                }
            })
        }
    }

    private func finish(_ question: Question, _ result: Result<any Encodable, any Error>) {
        state.withLock { _ = ($0.asked.remove(question.id), $0.cancelled.remove(question.id)) }
        voice.answer(question.id, result)
    }

    /// Does its work, unless nobody waits for it any more, or the app was taken back while it waited.
    private func inTurn<Answer>(_ question: Question, _ session: String, _ desk: Desk, _ work: () throws -> Answer) -> Result<Answer, any Error> {
        let trouble = state.withLock { state -> Trouble? in
            guard !state.cancelled.contains(question.id) else { return Trouble(.stopped, "Nobody waits for this any more.") }
            guard state.isAllowed(desk.app.id, session) else { return Trouble(.notAllowed, "Nobody allowed this app yet.") }
            state.running[question.id] = (session, desk.app.id)
            return nil
        }
        if let trouble { return .failure(trouble) }
        defer {
            state.withLock { state in
                state.running[question.id] = nil
                // Another step of this session may still have to end.
                if !state.running.values.contains(where: { $0.session == session }) { watch.endInterrupt(session) }
            }
        }
        return Result { try work() }
    }

    /// Nobody waits for the answer to a question any more. What is under way ends at the next moment where nothing is half
    /// done, and the session can go on with something else.
    private func cancel(_ id: Int) {
        state.withLock { state in
            guard state.asked.contains(id) else { return }
            state.cancelled.insert(id)
            if let session = state.running[id]?.session { watch.interrupt(session) }
        }
    }

    /// Looks again and again without holding up anybody else in this app.
    private func waitFor(_ question: Question, until end: ContinuousClock.Instant) throws {
        let (desk, session) = try desk(question)
        state.withLock { _ = $0.asked.insert(question.id) }
        desk.queue.async { [self] in
            let result = inTurn(question, session, desk) { try desk.isThere(question, session: session) }
            guard case .success(let found) = result, !found.isThere, ContinuousClock.now < end else {
                return finish(question, result.map { StepAnswer(how: "nothing", changed: false, state: $0.state, notes: $0.isThere ? [] : [.timeOver]) as any Encodable })
            }
            desk.queue.asyncAfter(deadline: .now() + 0.25) { [self] in
                do { try waitFor(question, until: end) } catch { finish(question, .failure(error)) }
            }
        }
    }

    // MARK: Permissions

    @MainActor
    private func permissions(_ ask: String?) -> PermissionsAnswer {
        // Only when the person pressed a button for it, and only from a real app bundle so bare binaries never register in Settings.
        if Bundle.main.bundleURL.pathExtension == "app" {
            if ask == "accessibility" { _ = AXIsProcessTrustedWithOptions(["AXTrustedCheckOptionPrompt": true] as CFDictionary) }
            if ask == "screen" { CGRequestScreenCaptureAccess() }
        }
        let version = ProcessInfo.processInfo.operatingSystemVersion
        return PermissionsAnswer(
            accessibility: AXIsProcessTrusted(), screen: CGPreflightScreenCaptureAccess(), isOwn: Own.isResponsible,
            system: "\(version.majorVersion).\(version.minorVersion).\(version.patchVersion)"
        )
    }
}

extension Desk {
    func look(_ question: Question, session: String) throws -> any Encodable {
        try room.watch.check(session)
        let view = try view(question.window, waitingFor: session)
        if let number = question.thing { return try text(of: number, in: view) }
        if let words = question.search { return try search(words, in: view, session: session) }
        noteWhatChangedMeanwhile(view.state)
        remember(view.state)
        restIfPossible(view.state)
        return view.state
    }

    func picture(_ question: Question, session: String) throws -> any Encodable {
        try room.watch.check(session)
        return try picture(question)
    }

    /// Whether what somebody waits for is there now, or is gone.
    func isThere(_ question: Question, session: String) throws -> (isThere: Bool, state: WindowState?) {
        try room.watch.check(session)
        let view = try view(question.window), isGone = question.gone ?? false
        if let number = question.thing { return ((view.found[number] != nil) != isGone, view.state) }
        guard let text = question.text?.lowercased(), !text.isEmpty else { throw Trouble(.unclear, "Say what to wait for.") }
        let isFound = view.state.title.lowercased().contains(text) || view.state.things.contains {
            $0.name.lowercased().contains(text) || $0.value?.lowercased().contains(text) == true
        } || view.state.others.contains { $0.title.lowercased().contains(text) }
        return (isFound != isGone, view.state)
    }
}
