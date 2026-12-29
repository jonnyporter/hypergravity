import AppKit
import os

/// The work in one running app. Everything here happens one after the other, on a thread of its own, so that an app that
/// hangs holds up nobody else.
final class Desk: @unchecked Sendable {
    /// What all desks share.
    struct Room: Sendable {
        var watch: Watch
        var stage: Stage
        var pictures: any Pictures
        /// The numbers of all things and of all windows, in every app.
        var things: Counter
        var windows: Counter
        var pointer: Pointer?
    }

    let app: AppName
    let pid: pid_t
    let room: Room
    let queue: DispatchQueue
    let element: Element
    private var windows: Windows
    private var numbers: [Int: Numbers] = [:]
    /// Everything that ever got a number, by window.
    private var things: [Int: [Int: Reader.Found]] = [:]
    /// Parts that stayed silent, so that nobody waits for them again and again.
    private var silent: Set<Element> = []
    private var isAwake = false
    /// Whether the app describes what is in it because we asked it to, and by which name we did.
    private var isAsked = false, isAskedMore = false
    /// When the menus of the app were last read.
    var menusRead: ContinuousClock.Instant?
    /// How many menus of popups, rows and fields were opened until now.
    let menusOpened = OSAllocatedUnfairLock(initialState: 0)
    /// The app still believes that it is in use, because of a popover that is open in it.
    var staysInUse: Events?
    /// Where in the menus the command of a key was the last time.
    var commands: [String: [String]] = [:]
    /// How often a thing changed while nobody did anything to it.
    private(set) var changes: [Int: Int] = [:]
    /// The last state of each window.
    private var last: [Int: WindowState] = [:]
    /// Whether something is drawn in a part without words, by window and place.
    private var drawings: [String: Bool] = [:]

    init(app: AppName, pid: pid_t, room: Room) {
        self.app = app
        self.pid = pid
        self.room = room
        element = .app(pid)
        windows = Windows(pid: pid, counter: room.windows)
        queue = DispatchQueue(label: "net.oovra.hypergravity.hands.desk.\(pid)", qos: .userInitiated)
    }

    var isRunning: Bool { kill(pid, 0) == 0 }

    // MARK: Reading

    /// A window at one moment, with everything that is needed to work in it.
    struct View {
        var window: Windows.Window
        /// The window, or the sheet that lies over it.
        var top: Element
        var topFrame: CGRect
        /// The number that the window server has for it.
        var id: CGWindowID
        var state: WindowState
        var found: [Int: Reader.Found]
        var secrets: [CGRect]
        var scroller: Element?
        /// Parts that will probably say more in a moment.
        var silent: [Reader.Silent]
        /// All silent parts found in this walk, including ones cached from earlier reads, for picture redaction.
        var allSilent: [Reader.Silent] = []

        /// The window and what lies over it.
        var ids: Set<CGWindowID> { Set([window.id, id].compactMap { $0 }) }
        /// The place on the screen of something in the window.
        func onScreen(_ point: CGPoint) -> CGPoint { CGPoint(x: window.frame.minX + point.x, y: window.frame.minY + point.y) }
    }

    /// Reads a window. Browsers and apps made with web pages say what is in them only a moment after the first question,
    /// so a session can wait for them until stopped.
    func view(_ number: Int?, waitingFor session: String? = nil) throws -> View {
        wake()
        var view = try read(number)
        guard let session, !view.silent.isEmpty else { return view }
        let start = ContinuousClock.now
        var interval = 20
        while !view.silent.isEmpty, ContinuousClock.now - start < (view.silent.contains(where: isPage) ? .seconds(4) : .seconds(1)) {
            try room.watch.pause(interval, for: session)
            interval = min(interval * 2, 80)
            try room.watch.check(session)
            if !isAsked, !isAskedMore, ContinuousClock.now - start > .milliseconds(300) { askMore() }
            view = try read(number)
        }
        for part in view.silent { silent.insert(part.element) }
        return view
    }

    /// Whether a part without words is a page. In apps that are made of pages every large one probably is, but not a drawing
    /// inside a page that has said already what is in it.
    func isPage(_ part: Reader.Silent) -> Bool { part.isPage || isAsked && !part.isWeb }

    /// Apps made with Electron describe their windows only to those who ask for it by this name.
    private func wake() {
        guard !isAwake else { return }
        isAwake = true
        isAsked = element.set("AXManualAccessibility", true) == .success
        if !isAsked, Self.browsers.contains(app.id.lowercased()) { askMore() }
    }

    /// Browsers, and apps with a browser inside, have another name for it. Programs that help blind people use it too, and
    /// it changes how windows move, so it is only for those who say nothing otherwise, and is taken back only by us.
    private func askMore() {
        guard !element.flag("AXEnhancedUserInterface") else { return }
        isAskedMore = true
        element.set("AXEnhancedUserInterface", true)
    }

    private static let browsers: Set = [
        "com.google.chrome", "com.google.chrome.beta", "com.google.chrome.canary", "org.chromium.chromium", "com.microsoft.edgemac",
        "com.brave.browser", "com.vivaldi.vivaldi", "com.operasoftware.opera", "company.thebrowser.browser", "company.thebrowser.dia",
        "org.mozilla.firefox", "org.mozilla.firefoxdeveloperedition", "org.mozilla.nightly", "app.zen-browser.zen", "io.gitlab.librewolf-community",
    ]

    /// Nobody works here any more. Describing itself costs an app some power.
    func sleep() {
        restIfPossible(nil)
        guard isAwake else { return }
        if isAsked { element.set("AXManualAccessibility", false) }
        if isAskedMore { element.set("AXEnhancedUserInterface", false) }
        (isAwake, isAsked, isAskedMore) = (false, false, false)
    }

    // MARK: What never rests

    /// Things such as a clock, that change by themselves again and again. They are no answer to a step.
    var restless: Set<Int> { Set(changes.filter { $0.value >= 3 }.keys) }

    /// Notes what changed between two looks although nobody did anything.
    func noteChanges(_ before: WindowState?, _ now: WindowState) {
        guard let before, before.window == now.window else { return }
        let known = Dictionary(before.things.map { ($0.n, $0) }) { first, _ in first }
        // What is in a field changes only because somebody writes.
        for thing in now.things where ["text", "image", "progress", "level", "slider"].contains(thing.role) {
            if let old = known[thing.n], old.name != thing.name || old.value != thing.value { changes[thing.n, default: 0] += 1 }
        }
        if changes.count > 1_000 { changes = changes.filter { $0.value >= 3 } }
    }

    /// Compares a window with how it was after the last step.
    func noteWhatChangedMeanwhile(_ now: WindowState) { noteChanges(last[now.window], now) }
    func remember(_ state: WindowState?) { if let state { last[state.window] = state } }
    func noteThatItNeverRests(_ number: Int) { changes[number] = max(changes[number] ?? 0, 3) }

    private func read(_ number: Int?) throws -> View {
        let all = windows.all()
        guard !all.isEmpty else {
            throw isRunning ? Trouble(.noWindow, "\(app.name) has no open window.") : Trouble(.noApp, "\(app.name) is not running any more.")
        }
        guard let window = choose(number, from: all) else { throw Trouble(.noWindow, "There is no window \(number ?? 0) any more.") }
        if Rules.isClosedPart(app: app.id, title: window.title) { throw Trouble(.never, "This part of the settings is for the person only.") }

        var top = window.element, frame = window.frame, over: String?
        while let sheet = top.children.first(where: { $0.role == kAXSheetRole }) {
            top = sheet
            frame = sheet.read([kAXPositionAttribute, kAXSizeAttribute]).frame ?? frame
            over = sheet.text(kAXSubroleAttribute) == "AXDialog" || sheet.text(kAXDescriptionAttribute) == "alert" ? "alert" : "sheet"
        }
        var reader = Reader(top, frame: frame, title: window.title)
        // A busy app is quicker the second time. Without all of its fields a window would be judged wrongly.
        if reader.isSlow { reader = Reader(top, frame: frame, title: window.title, patience: .seconds(4)) }
        var found = reader.found
        // Tabs identify pages. Even a document with many tabs may be a drawing.
        if reader.page == nil, found.lazy.filter({ $0.role != "tab" }).prefix(8).count < 8,
           let canvas = canvas(in: window, frame, reader) { found.append(canvas) }

        let numbers = self.numbers[window.number, default: Numbers(room.things)].number(found.map(sign), isWhole: reader.isComplete)
        let byElement = Dictionary(zip(found.map(\.element), numbers)) { first, _ in first }
        let known = Dictionary(zip(numbers, found)) { first, _ in first }
        things[window.number, default: [:]].merge(known) { _, new in new }
        if things[window.number, default: [:]].count > 4_000 { things[window.number] = known }

        guard let id = top.windowID ?? window.id else { throw Trouble(.noWindow, "macOS does not know this window.") }
        let screenWindows = room.watch.senses.windows
        let isHidden = element.flag(kAXHiddenAttribute), onScreen = Set(screenWindows.map(\.id))
        func states(_ window: Windows.Window) -> [String] {
            if window.isMinimised { return ["minimised"] }
            if isHidden { return ["hidden"] }
            guard let id = window.id, onScreen.contains(id) else { return ["elsewhere"] }
            return window.isMain && room.watch.senses.front == pid ? ["front"] : []
        }
        let pointerState = hover(
            in: window, topID: id, isHidden: isHidden, windows: screenWindows,
            byElement: byElement, found: known, secrets: reader.secrets
        )
        // A window that is asked for by its number, although another one has to be answered first, says so in the list.
        let isModal = window.isModal ? ["modal"] : []
        let buttons = top.read([kAXDefaultButtonAttribute, kAXCancelButtonAttribute])
        var state = WindowState(
            app: app, window: window.number, title: window.title, file: window.file, site: reader.page?.site, address: reader.page?.address,
            size: [Int(window.frame.width), Int(window.frame.height)],
            states: states(window) + isModal + (reader.isLoading ? ["loading"] : []) + (reader.isComplete ? [] : ["incomplete"]), over: over,
            things: zip(numbers, found).map { number, thing in describe(number, thing, in: window.frame, byElement) },
            more: reader.more, focused: focus(byElement), hovered: pointerState.hovered, pointer: pointerState.pointer,
            default: buttons.element(kAXDefaultButtonAttribute).flatMap { byElement[$0] },
            cancel: buttons.element(kAXCancelButtonAttribute).flatMap { byElement[$0] },
            scroll: reader.scroller?.percent,
            others: all.filter { $0.number != window.number }.map { OtherWindow(window: $0.number, title: $0.title, states: states($0), isModal: $0.isModal) }
        )
        state.mark = state.makeMark(besides: restless)
        return View(
            window: window, top: top, topFrame: frame, id: id, state: state, found: known, secrets: reader.secrets,
            scroller: reader.scroller?.element, silent: reader.silent.filter { !silent.contains($0.element) },
            allSilent: reader.silent
        )
    }

    /// The window that was asked for. Otherwise one that has to be answered before anything else, or the one in use.
    private func choose(_ number: Int?, from all: [Windows.Window]) -> Windows.Window? {
        if let number { return all.first { $0.number == number } }
        if let modal = all.first(where: \.isModal) { return modal }
        let used = element.element(kAXFocusedWindowAttribute) ?? element.element(kAXMainWindowAttribute)
        return all.first { $0.element == used } ?? all.first(where: \.isMain) ?? all.first
    }

    /// Encodes `isWeb` and `site` in `section` so `Numbers` never reuses a number across sites.
    func sign(_ thing: Reader.Found) -> (element: Element, sign: Numbers.Sign) {
        let section = thing.isWeb
            ? "w\u{1f}\(thing.site ?? "\u{1}")\u{1f}\(thing.section ?? "\u{1}")"
            : thing.section.map { "n\u{1f}\($0)" }
        return (thing.element, Numbers.Sign(role: thing.role, name: thing.name, section: section, frame: thing.frame))
    }

    func describe(_ number: Int, _ thing: Reader.Found, in window: CGRect, _ numbers: [Element: Int]) -> Thing {
        Thing(
            n: number, role: thing.role, name: thing.name, value: thing.value, length: thing.length, states: thing.states,
            section: thing.section, row: thing.row.flatMap { numbers[$0] },
            frame: [thing.frame.minX - window.minX, thing.frame.minY - window.minY, thing.frame.width, thing.frame.height].map { Int($0.rounded()) },
            identifier: thing.identifier, isWeb: thing.isWeb, isSecret: thing.isSecret,
            site: thing.isWeb ? thing.site : nil, address: thing.role == "link" ? thing.address : nil
        )
    }

    /// The thing that the keyboard writes into, if it is in this window.
    private func focus(_ numbers: [Element: Int]) -> Int? {
        var place = element.element(kAXFocusedUIElementAttribute)
        // The field that is edited is sometimes inside the one that has the number.
        for _ in 0..<4 {
            guard let here = place, here.role != kAXWindowRole else { return nil }
            if let number = numbers[here] { return number }
            place = here.element(kAXParentAttribute)
        }
        return nil
    }

    /// The thing under the person's pointer in this window, and its window-relative coordinates.
    private func hover(
        in window: Windows.Window, topID: CGWindowID, isHidden: Bool, windows screenWindows: [ScreenWindow],
        byElement: [Element: Int], found: [Int: Reader.Found], secrets: [CGRect]
    ) -> (hovered: Int?, pointer: [Int]?) {
        let pointer = room.watch.senses.pointer
        guard !window.isMinimised, !isHidden, window.frame.contains(pointer),
              !Stage.isCovered(topID, at: pointer, in: screenWindows, app: room.watch.senses.app(at:)) else {
            return (nil, nil)
        }
        return Self.resolveHover(
            pointer: pointer, windowFrame: window.frame, byElement: byElement, found: found, secrets: secrets
        ) { point in
            var raw: AXUIElement?
            guard AXUIElementCopyElementAtPosition(element.ref, Float(point.x), Float(point.y), &raw) == .success,
                  let raw else { return nil }
            return Element(ref: raw)
        }
    }

    static func resolveHover(
        pointer: CGPoint, windowFrame: CGRect, byElement: [Element: Int], found: [Int: Reader.Found],
        secrets: [CGRect], hit: (CGPoint) -> Element?
    ) -> (hovered: Int?, pointer: [Int]?) {
        guard !secrets.contains(where: { $0.contains(pointer) }) else { return (nil, nil) }
        var matched: Int?
        if var place = hit(pointer) {
            for _ in 0..<4 {
                if place.role == kAXWindowRole { break }
                if let number = byElement[place] {
                    matched = number
                    break
                }
                guard let parent = place.element(kAXParentAttribute) else { break }
                place = parent
            }
        }
        if matched == nil {
            matched = found.compactMap { number, thing -> (Int, CGFloat)? in
                guard !thing.frame.isNull, thing.frame.width > 0, thing.frame.height > 0,
                      thing.frame.contains(pointer) else { return nil }
                return (number, thing.frame.width * thing.frame.height)
            }.min { $0.1 < $1.1 }?.0
        }
        if let matched, found[matched]?.isSecret == true {
            return (nil, nil)
        }
        let rel = [Int((pointer.x - windowFrame.minX).rounded()), Int((pointer.y - windowFrame.minY).rounded())]
        return (matched, rel)
    }

    /// The largest part without words, if something is drawn there.
    private func canvas(in window: Windows.Window, _ frame: CGRect, _ reader: Reader) -> Reader.Found? {
        guard reader.isComplete, reader.silent.allSatisfy({ silent.contains($0.element) }), let id = window.id,
              let blank = Blank.largest(in: frame, besides: reader.found.filter { !["table", "list"].contains($0.role) }.map(\.frame)) else { return nil }
        let place = blank.offsetBy(dx: -window.frame.minX, dy: -window.frame.minY)
        let key = "\(window.number) \(Int(place.minX)) \(Int(place.minY)) \(Int(place.width)) \(Int(place.height))"
        if drawings[key] == nil {
            if drawings.count > 200 { drawings = [:] }
            drawings[key] = (try? room.pictures.take(id, part: place, most: 96)).map(Blank.isDrawn) ?? false
        }
        return drawings[key] == true ? Reader.Found(element: window.element, role: "canvas", frame: blank, seen: blank) : nil
    }

    // MARK: Finding

    /// The thing with a number, as it is now.
    func thing(_ number: Int?, in view: View, expect: Question.Expected? = nil, mayBeHidden: Bool = false) throws -> Reader.Found {
        guard let number else { throw Trouble(.unclear, "Say which thing.") }
        guard var thing = view.found[number] ?? things[view.window.number]?[number] else {
            throw Trouble(.gone, "There is no e\(number) in this window. Look again.")
        }
        if view.found[number] == nil {
            // Rows that were searched for may be out of sight. Anything else that is out of sight is gone for the person too.
            let isRow = ["row", "item"].contains(thing.role) && view.found.values.contains { ["table", "list"].contains($0.role) }
            guard isRow || mayBeHidden else {
                throw Trouble(.gone, "e\(number) \(thing.role) \"\(thing.name)\" is not visible any more. Look again.")
            }
            let facts = thing.element.read([kAXRoleAttribute, kAXPositionAttribute, kAXSizeAttribute])
            guard facts.error == .success else { throw Trouble(.gone, "e\(number) is gone. Look again.") }
            thing.frame = facts.frame ?? thing.frame
            thing.seen = .null
        }
        if let expect, expect.role != nil && expect.role != thing.role || expect.name != nil && expect.name != thing.name
            || expect.site != nil && expect.site != thing.site {
            let whereSite = thing.site.map { " on \($0)" } ?? ""
            throw Trouble(.changed, "e\(number) is now \(thing.role) \"\(thing.name)\"\(whereSite).")
        }
        return thing
    }

    /// Everything in the window that has these words, also what is out of sight.
    func search(_ words: String, in view: View, session: String) throws -> FoundAnswer {
        let search = Search(view.top, frame: view.topFrame, words: words)
        if search.found.isEmpty, let table = search.longTables.first {
            let wanted = Search.words(words)
            let isComplete = try turnPages(of: table, session) { Search.fits($0, wanted) }
            let now = try self.view(view.window.number)
            let rows = now.state.things.filter { ["row", "text"].contains($0.role) && Search.fits($0.name, wanted) }
            return FoundAnswer(things: rows, isComplete: !rows.isEmpty || isComplete)
        }
        // What is hidden in a look is not found either.
        let filtered = search.found.filter { thing in thing.role == "row" || !view.secrets.contains { $0.intersects(thing.frame) } }
        let numbers = self.numbers[view.window.number, default: Numbers(room.things)].number(filtered.map(sign), isWhole: false)
        let found = enrich(Array(zip(numbers, filtered)), in: view)
        for (number, thing) in zip(numbers, found) { things[view.window.number, default: [:]][number] = thing }
        let byElement = Dictionary(zip(found.map(\.element), numbers)) { first, _ in first }
        return FoundAnswer(
            things: zip(numbers, found).map { describe($0, $1, in: view.window.frame, byElement) },
            isComplete: search.isComplete
        )
    }

    /// Adds `site` and `address` to matches from `Search`, which does not read `AXURL`.
    func enrich(
        _ matches: [(Int, Reader.Found)], in view: View,
        siteOf: ((Element) -> String?)? = nil,
        addressOf: (Element) -> String? = { Site.address(of: $0.value(kAXURLAttribute)) }
    ) -> [Reader.Found] {
        let findSite = siteOf ?? { Self.site(of: $0, under: view.top) }
        return matches.map { number, found in
            var thing = found
            if let visible = view.found[number] {
                thing.isWeb = visible.isWeb
                thing.site = visible.site
                thing.address = visible.address
            } else {
                if thing.isWeb { thing.site = findSite(thing.element) }
                if thing.role == "link" { thing.address = addressOf(thing.element) }
            }
            return thing
        }
    }

    /// Walks up through enclosing `AXWebArea`s so searched matches get their frame's site.
    private static func site(of element: Element, under top: Element) -> String? {
        var urls: [String?] = []
        var place: Element? = element
        for _ in 0..<200 {
            guard let here = place else { break }
            let facts = here.read([kAXRoleAttribute, kAXParentAttribute])
            let role = facts.text(kAXRoleAttribute)
            if role == "AXWebArea" { urls.append(Site.address(of: here.value(kAXURLAttribute))) }
            if here == top || role == kAXWindowRole { break }
            place = facts.element(kAXParentAttribute)
        }
        return Site.nested(urls.reversed())
    }

    /// Goes through a long table like a person does, from the top to the bottom, and stops where a row fits. If none does,
    /// the table is as it was. Says whether all rows were seen.
    private func turnPages(of table: Element, _ session: String, until fits: (String) -> Bool) throws -> Bool {
        guard let area = Self.scrollArea(of: table), let bar = area.element(kAXVerticalScrollBarAttribute),
              let before = bar.value(kAXValueAttribute) as? NSNumber, let content = Self.contentFrame(of: area),
              let frame = area.read([kAXPositionAttribute, kAXSizeAttribute]).frame, content.height > frame.height else { return false }
        let page = 0.9 * frame.height / (content.height - frame.height), end = ContinuousClock.now + .seconds(12)
        var seen = Set<Element>(), place = 0.0
        while true {
            bar.set(kAXValueAttribute, NSNumber(value: min(place, 1)))
            try room.watch.pause(20, for: session)
            for row in table.elements("AXVisibleRows") where seen.insert(row).inserted {
                if fits(Reader.words(inside: row, limit: 20).joined(separator: " | ")) { return true }
            }
            guard place < 1, ContinuousClock.now < end else { break }
            place += page
        }
        bar.set(kAXValueAttribute, before)
        return place >= 1
    }

    /// The next thing around it that can scroll.
    static func scrollArea(of element: Element) -> Element? {
        var place: Element? = element
        for _ in 0..<30 {
            guard let here = place else { return nil }
            if here.role == kAXScrollAreaRole { return here }
            place = here.element(kAXParentAttribute)
        }
        return nil
    }

    /// Everything that a scroll area can show, also what is out of sight.
    static func contentFrame(of area: Element) -> CGRect? {
        area.elements(kAXContentsAttribute).first?.read([kAXPositionAttribute, kAXSizeAttribute]).frame
    }

    /// The whole text of one thing.
    func text(of number: Int, in view: View) throws -> TextAnswer {
        let thing = try thing(number, in: view)
        guard !thing.isSecret else { throw Trouble(.secret, "What is in e\(number) is not read.") }
        if thing.role == "text" || thing.role == "row" || thing.role == "heading" {
            let text = thing.element.text(kAXValueAttribute)
            let whole = text.count > thing.name.count ? text : thing.name
            return TextAnswer(text: String(whole.prefix(Self.longText)), length: whole.count)
        }
        let text = Reader.text(of: thing.element, limit: Self.longText)
        return TextAnswer(text: text.beginning, length: text.length)
    }

    static let longText = 20_000
}
