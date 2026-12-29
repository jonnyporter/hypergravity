import AppKit
import Carbon.HIToolbox

/// The steps in a window. Whatever can be done by naming a thing is done so: it works behind other windows and touches
/// neither the pointer nor the keyboard of the person. Keys and clicks come only where there is no other way.
extension Desk {
    /// What a step holds in its hands.
    struct Grip {
        let session: String
        var view: View
        let before: Stage.Moment
        let watch: Watch
        let pointer: Pointer?
        let action: String
        /// Throws when the window has another mark now.
        let confirm: (String) throws -> Void
        let deed: Deed

        /// Waits some milliseconds, and throws as soon as the work was stopped or the person is at the window.
        func pause(_ milliseconds: Int) throws { try watch.pause(milliseconds, for: session) }

        func arrive(at target: CGPoint, batch: Bool, revealing: Bool = false) throws {
            guard let pointer else { throw Trouble(.notPossible, "The pointer is not available.") }
            try pointer.travel(to: target, batch: batch, session: session, watch: watch)
            deed.target = target
            deed.revealing = revealing
            deed.moved = true
        }

        /// Comes right before whatever changes something in the app: the last moment to find out that it should not be done
        /// any more. From then on nobody can say that nothing was done.
        func begin(pressesButton: Bool = false) throws {
            try watch.check(session)
            if !deed.hasBegun, let mark = deed.mark, deed.moved || ContinuousClock.now - deed.looked > .milliseconds(250) {
                try confirm(mark)
                try watch.check(session)
            }
            if let pointer {
                try watch.checkLive(session)
                if !deed.hasBegun, let target = deed.target {
                    let sign = deed.revealing ? "scroll" : pressesButton ? "press" : action
                    try DispatchQueue.main.sync { [session] in try pointer.action(sign, at: target, session: session) }
                }
            }
            deed.hasBegun = true
        }
    }

    final class Deed {
        var hasBegun = false
        var moved = false
        var target: CGPoint?
        var revealing = false
        var written: (number: Int, text: String)?

        func checkWrite(in last: WindowState?, notes: inout Set<StepAnswer.Note>) {
            guard let written, let field = last?.things.first(where: { $0.n == written.number }),
                  !field.isSecret, field.length == nil else { return }
            if (field.value ?? "") != written.text { notes.insert(.changedByApp) }
        }

        /// The mark of the window that somebody said yes to, and when it was last compared.
        var mark: String?
        var looked = ContinuousClock.now
        init(mark: String?) { self.mark = mark }
    }

    // MARK: One step

    func step(_ question: Question, session: String) throws -> StepAnswer {
        try room.watch.mustBeWatched(session)
        try room.watch.check(session)
        var view = try view(question.window)
        noteWhatChangedMeanwhile(view.state)
        func compare(_ state: WindowState, _ mark: String) throws {
            if mark != state.mark { throw Trouble(.changed, "The window is not what it was any more.") }
        }
        if let mark = question.expect?.mark { try compare(view.state, mark) }
        room.watch.work(at: Watch.Place(session: session, app: app.id, pid: pid, window: view.window.number, ids: view.ids))
        try room.watch.check(session)
        let way = room.watch.way(session)
        let mark = question.expect?.mark
        if way.worksInFront, try comeForward(view, session) {
            // Some apps read their files again when they come to the front.
            let now = try self.view(view.window.number)
            if mark != nil {
                guard now.state.things == view.state.things, now.state.mark == mark else {
                    throw Trouble(.changed, "The window is not what it was any more.")
                }
            }
            view = now
        }
        let pointer = way == .live ? room.pointer : nil
        var keepActive = false
        defer {
            if let pointer, !keepActive { DispatchQueue.main.async { pointer.rest(session) } }
        }
        let number = view.window.number
        let deed = Deed(mark: mark ?? (way == .live ? view.state.mark : nil))
        var grip = Grip(session: session, view: view, before: room.stage.now(), watch: room.watch, pointer: pointer, action: question.do, confirm: { [self] mark in
            let current = try self.view(number)
            try compare(current.state, mark)
            if way == .live {
                try requireFront(current)
                if let target = deed.target, try destination(question, current) != target {
                    throw Trouble(.changed, "The target moved.")
                }
            }
        }, deed: deed)
        if way == .live { try requireFront(view) }
        // A row that was searched for may be out of sight. A person would go there first.
        if let hidden = question.thing, view.found[hidden] == nil, question.do != "scroll" {
            let row = try thing(hidden, in: view, expect: question.expect)
            if way == .live {
                try grip.arrive(at: destination(question, view), batch: true, revealing: true)
                try grip.begin()
            }
            _ = try reveal(row, grip)
            let end = ContinuousClock.now + .milliseconds(80)
            repeat {
                try grip.pause(10)
                grip.view = try self.view(number)
            } while grip.view.found[hidden] == nil && ContinuousClock.now < end
            // Scrolling may have brought other fields into sight. Keep the mark that was judged.
            (grip.deed.hasBegun, grip.deed.looked) = (false, .now)
            if let mark { try compare(grip.view.state, mark) }
        }
        // A preview of a popup actually opens it. A preview of a key only looks up its meaning.
        if question.how != "say" || way == .live && question.do == "choose" && question.thing != nil {
            try way.point(legacy: {
                if let place = place(for: question, in: grip.view) { try pointForShortcut(to: place, grip) }
            }, live: {
                try grip.arrive(at: destination(question, grip.view), batch: question.batch == true || question.quick == true)
            })
        }
        var answer = StepAnswer(how: "nothing", changed: false)
        let eyes = needsEyes(question, view) ? eyes(on: grip.view) : nil
        do {
            switch question.do {
            case "press": answer.how = try press(question, grip)
            case "write": answer.how = try write(question, grip, &answer)
            case "choose": try choose(question, grip, &answer)
            case "scroll": answer.how = try scroll(question, grip)
            case "drag": answer.how = try drag(question, grip, &answer)
            case "keys": try keys(question, grip, &answer)
            default: throw Trouble(.unclear, "There is no step \(question.do).")
            }
            // Somebody only wanted to know something. To find out, a menu may have been open for a moment.
            if answer.choices != nil || question.how == "say" {
                answer.state = grip.view.state
                answer.notes = restore(grip)
                return answer
            }
            // A live viewport move has already read back the scroll bar. Waiting for
            // the visible labels to change can add 1.5 seconds in a text editor.
            // Keep the normal settling path for wheels, targets and model batches.
            if way == .live, question.quick == true, question.do == "scroll",
               question.thing == nil, question.expect == nil, question.batch != true,
               answer.how == "value" || answer.how == "nothing" {
                try grip.watch.check(session)
                let after = try self.view(number)
                try requireFront(after)
                remember(after.state)
                answer.state = after.state
                answer.changed = answer.how == "value"
                answer.notes = restore(grip)
                restIfPossible(after.state)
                return answer
            }
            try settle(grip, eyes, isQuick: question.quick == true && opensNothing(question, view), &answer)
            restIfPossible(answer.state)
            keepActive = question.quick == true
        } catch {
            // Also a step that went wrong may have brought the app to the front.
            let notes = restore(grip)
            guard grip.deed.hasBegun, let why = (error as? Trouble)?.why, let cut = StepAnswer.Cut(rawValue: why.rawValue) else { throw error }
            answer.cut = cut
            answer.notes = Set(answer.notes + notes).sorted { $0.rawValue < $1.rawValue }
            // When it was the person who came, the agent goes on later, and wants to know where it was.
            if cut == .person || cut == .secret { answer.state = try? self.view(number).state }
            answer.changed = answer.state != grip.view.state
        }
        return answer
    }

    // MARK: In front

    private func restore(_ grip: Grip) -> [StepAnswer.Note] {
        grip.pointer == nil ? room.stage.putBack(pid, since: grip.before) : []
    }

    private func requireFront(_ view: View) throws {
        let senses = room.watch.senses
        guard senses.front == pid, !view.state.states.contains(where: { ["minimised", "hidden", "elsewhere"].contains($0) }),
              let window = element.element(kAXFocusedWindowAttribute)?.windowID ?? senses.windows.first(where: { $0.pid == pid && $0.level == 0 })?.id,
              view.ids.contains(window) else {
            throw Trouble(.changed, "The window is no longer in front.")
        }
    }

    /// Whoever takes over the Mac works in front of the person. Says whether the window had to be brought there.
    private func comeForward(_ view: View, _ session: String) throws -> Bool {
        let senses = room.watch.senses
        let isInUse = element.element(kAXFocusedWindowAttribute)?.windowID.map(view.ids.contains) ?? false
        let isHidden = element.flag(kAXHiddenAttribute)
        let isMinimised = view.window.element.flag(kAXMinimizedAttribute)
        guard senses.front != pid || !isInUse || isHidden || isMinimised else { return false }
        try room.watch.check(session)
        if isHidden {
            element.set(kAXHiddenAttribute, false)
        }
        if isMinimised {
            view.window.element.set(kAXMinimizedAttribute, false)
        }
        if !isInUse || isMinimised {
            view.window.element.set(kAXMainAttribute, true)
            view.window.element.perform(kAXRaiseAction)
        }
        if senses.front != pid { element.set(kAXFrontmostAttribute, true) }
        let end = ContinuousClock.now + .milliseconds(500)
        while senses.front != pid, ContinuousClock.now < end { try room.watch.pause(10, for: session) }
        return true
    }

    /// Where a person would point for this step.
    private func place(for question: Question, in view: View) -> CGPoint? {
        if let at = question.at, at.count == 2 { return view.onScreen(CGPoint(x: at[0], y: at[1])) }
        guard let seen = question.thing.flatMap({ view.found[$0] })?.seen.intersection(view.topFrame), seen.width > 1, seen.height > 1 else { return nil }
        return CGPoint(x: seen.midX, y: seen.midY)
    }

    private func destination(_ question: Question, _ view: View) throws -> CGPoint {
        let middle = CGPoint(x: view.topFrame.midX, y: view.topFrame.midY)
        if let at = question.at, at.count == 2 {
            let point = view.onScreen(CGPoint(x: at[0], y: at[1]))
            guard view.topFrame.contains(point) else { throw Trouble(.unclear, "This place is outside the window.") }
            return point
        }
        if let title = question.path?.first, let point = try Menus(element).point(at: title) { return point }
        var number = question.thing
        if question.do == "keys" || question.do == "write" {
            if number == nil { number = view.state.focused }
            if question.do == "keys", let key = try Key.list(question.keys ?? "").first, !key.hasCommand, !key.flags.contains(.maskControl), !key.isFunction {
                let what = meaning(of: key, focused: number, in: view).0
                if what.what == "button" { number = what.thing }
            }
        }
        if let number, let item = view.found[number] {
            if item.isSecret { throw Trouble(.secret, "Passwords are for the person.") }
            return try place(of: item, in: view)
        }
        if question.do == "scroll" || number != nil, let frame = view.scroller?.read([kAXPositionAttribute, kAXSizeAttribute]).frame {
            let shown = frame.intersection(view.topFrame)
            if !shown.isEmpty { return CGPoint(x: shown.midX, y: shown.midY) }
        }
        return middle
    }

    /// Whether a step only changes the thing itself, as far as anybody can know.
    private func opensNothing(_ question: Question, _ view: View) -> Bool {
        guard let role = question.thing.flatMap({ view.found[$0]?.role }) else { return false }
        return question.do == "write" || question.do == "press" && ["checkbox", "switch", "radio"].contains(role)
    }

    /// Whether a step works on something without words. Then only a picture can say if anything happened.
    private func needsEyes(_ question: Question, _ view: View) -> Bool {
        let silent: Set = ["canvas", "image", "group"]
        return question.at != nil || question.do == "drag" || question.thing.flatMap { view.found[$0]?.role }.map(silent.contains) ?? false
    }

    private func eyes(on view: View) -> CGImage? { view.window.id.flatMap { try? room.pictures.take($0, part: nil, most: 640) } }

    static let firstRead = 12
    static let quietRead = 28

    /// Waits until the window is quiet: until it changed and two readings in a row say the same, or nothing happened for
    /// a while. A clock never says the same twice, so what changes with every reading does not hold this up. `isQuick`: the
    /// first change is enough.
    private func settle(_ grip: Grip, _ eyes: CGImage?, isQuick: Bool, _ answer: inout StepAnswer) throws {
        let start = ContinuousClock.now, resting = restless
        var last: WindowState?, notes: Set<StepAnswer.Note> = Set(answer.notes), ticks: [Int: Int] = [:]
        var changingText = Set<Int>()
        var quietSince = start
        let known = Set(grip.view.state.others.map(\.window) + [grip.view.window.number])
        var number: Int? = grip.view.window.number
        var finalView: View?
        var nextRead = Self.firstRead
        if !isQuick { try grip.pause(Self.firstRead) }
        while true {
            try grip.watch.check(grip.session)
            notes.formUnion(restore(grip))
            // A part that says nothing yet, such as a page that opens, is waited for.
            finalView = try? view(number, waitingFor: last == nil ? nil : grip.session)
            // A window that came up and has to be answered first is the one to go on with.
            if let modal = finalView?.state.others.first(where: { $0.isModal && !known.contains($0.window) }) {
                number = modal.window
                finalView = try? view(number)
            }
            if finalView == nil, number != nil, last == nil, ContinuousClock.now - start > .milliseconds(300) {
                // The window was closed. The app goes on with another one, or has none.
                notes.insert(isRunning ? .windowClosed : .appClosed)
                number = nil
                finalView = try? view(nil)
            }
            try grip.watch.check(grip.session)
            let state = finalView?.state
            var isQuiet = false
            if let state {
                let previous = last ?? grip.view.state
                let old = Dictionary(previous.things.map { ($0.n, $0) }) { first, _ in first }
                for thing in state.things where thing.role == "text" {
                    guard let was = old[thing.n], was.role == thing.role,
                          was.name != thing.name || was.value != thing.value else { continue }
                    ticks[thing.n, default: 0] += 1
                    changingText.insert(thing.n)
                    quietSince = .now
                }
                isQuiet = last != nil && state.isLike(previous, besides: resting.union(ticks.filter { $0.value >= 3 }.keys))
                // A ticking label alone should not count as confirmation of a click.
                if isQuiet, !changingText.isEmpty, ContinuousClock.now - quietSince < .milliseconds(130),
                   state.isLike(grip.view.state, besides: resting.union(changingText)) { isQuiet = false }
            }
            let ignored = resting.union(ticks.filter { $0.value >= 3 }.keys)
            let isChanged = state.map { !$0.isLike(grip.view.state, besides: ignored) } ?? true
            last = state
            if isChanged, isQuiet || isQuick && state != nil { break }
            if !isChanged, let eyes, let now = self.eyes(on: grip.view), Blank.isDifferent(eyes, now) {
                notes.insert(.looksDifferent)
                break
            }
            if ContinuousClock.now - start > .milliseconds(1_500) { break }
            if isChanged, state != nil {
                try grip.pause(Self.quietRead)
                nextRead = Self.firstRead
            } else {
                try grip.pause(nextRead)
                nextRead = min(nextRead * 2, 80)
            }
        }
        for (number, count) in ticks where count >= 3 { noteThatItNeverRests(number) }
        grip.deed.checkWrite(in: last, notes: &notes)
        remember(last)
        answer.state = last
        answer.changed = (last.map { !$0.isLike(grip.view.state, besides: restless) } ?? true) || notes.contains(.looksDifferent)
        if answer.changed { notes.remove(.disabled) }
        answer.notes = notes.sorted { $0.rawValue < $1.rawValue }
        if let finalView {
            room.watch.work(at: Watch.Place(session: grip.session, app: app.id, pid: pid, window: finalView.state.window, ids: finalView.ids))
        }
    }

    // MARK: Press

    private func press(_ question: Question, _ grip: Grip) throws -> String {
        if let at = question.at {
            guard at.count == 2 else { throw Trouble(.unclear, "A place has two numbers.") }
            return try click(grip.view.onScreen(CGPoint(x: at[0], y: at[1])), question.times, grip)
        }
        let thing = try thing(question.thing, in: grip.view, expect: question.expect)
        if thing.isSecret { throw Trouble(.secret, "Passwords are for the person.") }
        if thing.states.contains("disabled") { throw Trouble(.notPossible, "\"\(thing.name)\" is switched off.") }
        let isTwice = question.times == 2
        switch thing.role {
        case "popup", "menu": throw Trouble(.unclear, "Use choose, and say what to choose.")
        case "slider", "stepper": throw Trouble(.unclear, "Use write, and say the number.")
        case "field", "textarea", "combobox", "search", "date":
            try grip.begin()
            thing.element.set(kAXFocusedAttribute, true)
            return "value"
        case "row" where !isTwice:
            try grip.begin()
            thing.element.set(kAXSelectedAttribute, true)
            if try grip.watch.wait(upTo: 30, for: grip.session, until: { thing.element.flag(kAXSelectedAttribute) }) { return "value" }
            if thing.element.actions.contains(kAXPressAction) { return try perform(kAXPressAction, on: thing.element, grip) }
        default:
            let actions = thing.element.actions
            if isTwice, actions.contains("AXOpen") { return try perform("AXOpen", on: thing.element, grip) }
            if !isTwice {
                for action in [kAXPressAction, kAXPickAction, "AXOpen"] where actions.contains(action) { return try perform(action, on: thing.element, grip) }
            }
        }
        return try click(place(of: thing, in: grip.view), question.times, grip, isNamed: true)
    }

    /// Where to point at something. The part of it that its list cuts off lies behind something else.
    private func place(of thing: Reader.Found, in view: View) throws -> CGPoint {
        let seen = thing.seen.intersection(view.topFrame)
        guard seen.width > 1, seen.height > 1 else { throw Trouble(.gone, "\(thing.role) \"\(thing.name)\" is out of sight. Scroll to it first.") }
        return CGPoint(x: seen.midX, y: seen.midY)
    }

    /// An app that asks something answers only when its question was answered. So nobody waits here for long. What it
    /// says about success is no use either: some report an error and did it, others the other way round.
    @discardableResult
    private func perform(_ action: String, on element: Element, _ grip: Grip) throws -> String {
        try grip.begin(pressesButton: grip.action == "keys" && action == kAXPressAction)
        let done = DispatchSemaphore(value: 0)
        Thread.detachNewThread {
            element.perform(action)
            done.signal()
        }
        _ = done.wait(timeout: .now() + 0.35)
        return "action"
    }

    /// A click at a place. It lifts the window for a moment, so it is only for things that have no words.
    private func click(_ point: CGPoint, _ times: Int?, _ grip: Grip, isNamed: Bool = false) throws -> String {
        let view = grip.view
        guard view.topFrame.contains(point) else { throw Trouble(.unclear, "This place is outside the window.") }
        try mustBeOnScreen(view)
        if !isNamed { try mustBeNameless(point, view) }
        try grip.begin()
        // Most things ignore the first press in an app that is not in use, because it only brings a window to the front.
        try inUse(grip) { try $0.click(at: point, times: times == 2 ? 2 : 1) }
        return "click"
    }

    /// What has a number is used by its number. Using it by its place would get around the questions that belong to it.
    private func mustBeNameless(_ point: CGPoint, _ view: View, orAlso more: Set<String> = []) throws {
        if view.secrets.contains(where: { $0.contains(point) }) { throw Trouble(.secret, "Passwords are for the person.") }
        let silent = Set(["table", "list", "canvas", "group", "image", "text", "heading", "row"]).subtracting(more)
        let here = view.state.things.filter { !silent.contains($0.role) && view.found[$0.n]?.frame.contains(point) == true }
        if let thing = here.min(by: { $0.frame[2] * $0.frame[3] < $1.frame[2] * $1.frame[3] }) {
            throw Trouble(.unclear, "e\(thing.n) \(thing.role) \"\(thing.name)\" is at this place. Use its number.")
        }
        if let other = control(at: point, view) { throw Trouble(.unclear, "The \(other) is at this place. Search for it, and use its number.") }
    }

    /// A control that has no number, because the window has too many things or because it belongs to the window itself.
    private func control(at point: CGPoint, _ view: View) -> String? {
        var found: AXUIElement?
        guard AXUIElementCopyElementAtPosition(element.ref, Float(point.x), Float(point.y), &found) == .success, let found else { return nil }
        var place: Element? = Element(ref: found)
        // Another window of the app may lie over this one. The click goes to this one.
        if let window = place?.element(kAXWindowAttribute), window != view.window.element, window != view.top { return nil }
        for _ in 0..<8 {
            guard let here = place else { return nil }
            let facts = here.read([kAXRoleAttribute, kAXTitleAttribute, kAXDescriptionAttribute]), role = facts.text(kAXRoleAttribute)
            if let kind = Reader.pressable[role] ?? ([kAXTextFieldRole, kAXTextAreaRole, kAXComboBoxRole].contains(role) ? "field" : nil) {
                return "\(kind) \"\([facts.text(kAXTitleAttribute), facts.text(kAXDescriptionAttribute)].first { !$0.isEmpty } ?? "")\""
            }
            place = here.element(kAXParentAttribute)
        }
        return nil
    }

    private func mustBeOnScreen(_ view: View) throws {
        guard Events.canPoint else { throw Trouble(.notPossible, "Clicks at a place are not possible on this version of macOS.") }
        if let away = view.state.states.first(where: { ["minimised", "hidden", "elsewhere"].contains($0) }) {
            throw Trouble(.notPossible, "The window is \(away). Only things with a number can be used in it.")
        }
    }

    func events(_ grip: Grip) -> Events {
        Events(pid: pid, window: grip.view.id, frame: grip.view.topFrame, pause: grip.pause)
    }

    /// Does something for which the window has to be the one in use inside its app, and leaves everything as it was.
    private func inUse<Result>(_ grip: Grip, _ work: (Events) throws -> Result) throws -> Result {
        let events = events(grip), senses = room.watch.senses
        if grip.pointer != nil {
            try requireFront(grip.view)
            try grip.watch.check(grip.session)
            return try work(events)
        }
        // A popover has the keyboard already, and closes with any click beside it, also with one that goes nowhere.
        let isUnderPopover = grip.view.state.things.contains { $0.section == Reader.popover }
        let used = element.element(kAXFocusedWindowAttribute)?.windowID
        let other = used.flatMap { grip.view.ids.contains($0) ? nil : $0 }
        func giveBack() { if let other, !isUnderPopover { events.giveKeyboard(to: other) } }
        if senses.front == pid {
            // The person has this app in front. Their window there stays in use, unless nobody was here for a while.
            if other != nil {
                guard senses.idle > 30 else { throw Trouble(.person, "The person uses \(app.name) right now.") }
                if !isUnderPopover { try events.takeKeyboard() }
            }
            defer { giveBack() }
            return try work(events)
        }
        // It closes too when the app hears that it is not in use any more.
        if isUnderPopover { staysInUse = events }
        return try events.inUse(isStillBehind: { senses.front != self.pid && !isUnderPopover }, takesKeyboard: !isUnderPopover) {
            defer { if grip.view.window.element.children.allSatisfy({ $0.role != kAXSheetRole }) { giveBack() } }
            return try work(events)
        }
    }

    /// Tells an app that it is not in use any more, as soon as nothing is open in it that would close with that.
    func restIfPossible(_ state: WindowState?) {
        guard let events = staysInUse, state?.things.contains(where: { $0.section == Reader.popover }) != true else { return }
        staysInUse = nil
        if room.watch.senses.front != pid { events.tell(isActive: false) }
    }

    // MARK: Write

    private static let fields: Set = ["field", "textarea", "combobox", "search", "date"]

    private func write(_ question: Question, _ grip: Grip, _ answer: inout StepAnswer) throws -> String {
        guard let given = question.text else { throw Trouble(.unclear, "Say what to write.") }
        let text = given.replacingOccurrences(of: "\r\n", with: "\n").replacingOccurrences(of: "\r", with: "\n")
        // As keys these would do something instead of writing it.
        guard !text.unicodeScalars.contains(where: { ($0.value < 32 || $0.value == 127 || (0xf700...0xf8ff).contains($0.value)) && $0 != "\n" && $0 != "\t" }) else {
            throw Trouble(.unclear, "There are characters in this text that nobody can write.")
        }
        guard let number = question.thing else { return try type(text, question, grip, &answer) }
        let thing = try thing(number, in: grip.view, expect: question.expect)
        if thing.isSecret { throw Trouble(.secret, "Passwords are for the person.") }
        if thing.states.contains("disabled") { throw Trouble(.notPossible, "\"\(thing.name)\" is switched off.") }
        if ["slider", "stepper"].contains(thing.role) { return try set(text, thing, grip) }
        guard Self.fields.contains(thing.role) else { throw Trouble(.notPossible, "Nothing can be written into this \(thing.role).") }
        guard thing.role == "textarea" || !text.contains(where: { $0 == "\n" || $0 == "\t" }) else {
            throw Trouble(.unclear, "Only one line fits into this \(thing.role).")
        }

        let element = thing.element, old = element.text(kAXValueAttribute), isMore = question.how == "append"
        let wanted = isMore ? old + text : text
        try grip.begin()
        element.set(kAXFocusedAttribute, true)
        try grip.watch.wait(upTo: 20, for: grip.session) { element.flag(kAXFocusedAttribute) }
        var how = "text"
        if !thing.isWeb {
            // In place of what is selected, as if it was typed. So the app learns of it like of any typing.
            let length = (old as NSString).length
            var range = isMore ? CFRange(location: length, length: 0) : CFRange(location: 0, length: length)
            if let range = AXValueCreate(.cfRange, &range) { element.set(kAXSelectedTextRangeAttribute, range) }
            element.set(kAXSelectedTextAttribute, text)
            try grip.watch.wait(upTo: 20, for: grip.session) { element.text(kAXValueAttribute) != old || wanted == old }
        }
        if element.text(kAXValueAttribute) == old, wanted != old {
            how = "value"
            element.set(kAXValueAttribute, wanted)
            try grip.watch.wait(upTo: 40, for: grip.session) { element.text(kAXValueAttribute) != old }
        }
        if element.text(kAXValueAttribute) == old, wanted != old {
            how = "keys"
            let all = try Key(name: "cmd+a")
            try mayType(grip)
            try inUse(grip) { events in
                guard self.element.element(kAXFocusedUIElementAttribute) == thing.element else {
                    throw Trouble(.changed, "The field is no longer in use.") // words: draft
                }
                if !isMore { try events.press(all) }
                let place = self.element.element(kAXFocusedUIElementAttribute)
                try typing(grip).type(text, in: Events.Field(thing.role, isWeb: thing.isWeb)) { if let place { try mustStay(in: place, grip) } }
            }
        }
        grip.deed.written = (number, wanted)
        try leave(number, thing, grip)
        // Some apps look at a text only after the field was left, and then take it back or write it in their own way.
        if try !grip.watch.wait(upTo: 40, for: grip.session, until: { element.text(kAXValueAttribute) == wanted }) {
            answer.notes.append(.changedByApp)
        }
        // What is written into the large field of a page is mostly a message, and Return sends it only from there.
        if thing.isWeb, thing.role == "textarea" { element.set(kAXFocusedAttribute, true) }
        return how
    }

    /// Goes on to the next field, as with the Tab key. Many apps learn of a text only then.
    private func leave(_ number: Int, _ thing: Reader.Found, _ grip: Grip) throws {
        guard ["field", "combobox", "date"].contains(thing.role) || thing.isWeb && thing.role != "search" else { return }
        // In a toolbar it is an address or a search. It goes where Return sends it, and is lost when somebody leaves it.
        guard thing.section != Reader.toolbar else { return }
        if thing.isWeb {
            // The page itself.
            var place = thing.element.element(kAXParentAttribute)
            while let here = place, here.role != "AXWebArea" { place = here.element(kAXParentAttribute) }
            place?.set(kAXFocusedAttribute, true)
            return
        }
        /// What comes next in the window, or else what comes right before. A popover is a window of its own.
        func other(_ roles: Set<String>) -> Element? {
            let things = grip.view.state.things, place = things.firstIndex { $0.n == number } ?? 0
            func fits(_ other: Thing) -> Bool {
                roles.contains(other.role) && !other.isWeb && !other.states.contains("disabled") && (other.section == Reader.popover) == (thing.section == Reader.popover)
            }
            return (things.dropFirst(place + 1).first(where: fits) ?? things.prefix(place).last(where: fits)).flatMap { grip.view.found[$0.n]?.element }
        }
        if let field = other(["field", "textarea", "combobox"]) {
            field.set(kAXFocusedAttribute, true)
            return
        }
        // The only one. Something else has the keyboard for a moment and gives it back. Nothing is pressed by that.
        other(["popup", "checkbox", "switch", "radio", "slider", "button", "table", "list"])?.set(kAXFocusedAttribute, true)
        if try !grip.watch.wait(upTo: 20, for: grip.session, until: { element.element(kAXFocusedUIElementAttribute) != thing.element }) {
            try inUse(grip) { try $0.press(Key(code: CGKeyCode(kVK_Tab))) }
        }
        thing.element.set(kAXFocusedAttribute, true)
    }

    /// Writes with keys into whatever the window has in use, for tables and drawings that have no fields.
    private func type(_ text: String, _ question: Question, _ grip: Grip, _ answer: inout StepAnswer) throws -> String {
        guard text.count <= 2_000 else { throw Trouble(.unclear, "This is too long to type. Write it into a field.") }
        let state = grip.view.state, used = state.focused.flatMap { number in state.things.first { $0.n == number } }
        let isText = used.map { Self.fields.contains($0.role) } ?? false
        // Outside of a text letters are keys, and an app may do anything with them.
        answer.means = Meaning(what: isText ? "text" : "unknown", thing: used?.n, name: used?.name)
        if question.how == "say" { return "nothing" }
        if used?.role != "textarea", text.contains(where: { $0 == "\n" || $0 == "\t" }) {
            let meaning = meaning(of: Key(code: CGKeyCode(kVK_Return)), focused: state.focused, in: grip.view).0
            if meaning.what == "button" { throw Trouble(.unclear, "A new line would press \"\(meaning.name ?? "")\" here. Send return alone.") }
            if !grip.view.secrets.isEmpty { throw Trouble(.unclear, "A tab or a new line could lead into a password here. Write into each field by its number.") }
        }
        try mayType(grip)
        let place = used?.role == "textarea" ? element.element(kAXFocusedUIElementAttribute) : nil
        try inUse(grip) { _ in
            try grip.begin()
            try typing(grip).type(text, in: Events.Field(used?.role ?? "", isWeb: used?.isWeb == true)) {
                if let place { return try mustStay(in: place, grip) }
                // Tab and Return can lead anywhere, also to a field that is out of sight.
                try grip.pause(30)
                if isAtSecret { throw Trouble(.secret, "The next field is one for a password.") }
            }
        }
        return "keys"
    }

    /// In some apps a tab leaves a large field, and the rest of the text would end up in whatever comes next.
    private func mustStay(in field: Element, _ grip: Grip) throws {
        try grip.pause(30)
        guard element.element(kAXFocusedUIElementAttribute) == field else {
            throw isAtSecret ? Trouble(.secret, "The next field is one for a password.") : Trouble(.unclear, "A tab leaves this field, so only the text before it was written. Write it without tabs.")
        }
    }

    /// For letters. While somebody types a password macOS keeps all keys to itself, and ours would be lost.
    private func typing(_ grip: Grip) -> Events {
        var events = events(grip)
        let senses = room.watch.senses
        events.pause = { milliseconds in
            try grip.pause(milliseconds)
            while senses.isSecureInput { try grip.pause(100) }
        }
        return events
    }

    /// Whether the app has a field for a password in use right now.
    private var isAtSecret: Bool {
        guard let used = element.element(kAXFocusedUIElementAttribute) else { return false }
        let facts = used.read([
            kAXRoleAttribute, kAXSubroleAttribute, kAXRoleDescriptionAttribute, kAXTitleAttribute,
            kAXDescriptionAttribute, kAXIdentifierAttribute, kAXPlaceholderValueAttribute, kAXHelpAttribute,
        ])
        let names = [kAXTitleAttribute, kAXDescriptionAttribute, kAXIdentifierAttribute, kAXPlaceholderValueAttribute, kAXHelpAttribute].map(facts.text)
        let role = facts.text(kAXRoleAttribute), subrole = facts.text(kAXSubroleAttribute), roleDesc = facts.text(kAXRoleDescriptionAttribute)
        return names.contains { Rules.isSecret(role: role, subrole: subrole, name: $0, roleDescription: roleDesc) }
    }

    /// Whether keys may be sent now: not into a password, and not while macOS keeps all keys for somebody's password.
    private func mayType(_ grip: Grip) throws {
        if let focused = grip.view.state.focused, grip.view.found[focused]?.isSecret == true {
            throw Trouble(.secret, "A password field is in use. Passwords are for the person.")
        }
        let end = ContinuousClock.now + .seconds(8)
        while room.watch.senses.isSecureInput {
            guard ContinuousClock.now < end else { throw Trouble(.secureInput, "Somebody types a password, so macOS lets no keys through.") }
            try grip.pause(100)
        }
    }

    private func set(_ text: String, _ thing: Reader.Found, _ grip: Grip) throws -> String {
        guard let wanted = Double(text.trimmingCharacters(in: .whitespaces).replacingOccurrences(of: ",", with: ".")) else {
            throw Trouble(.unclear, "Write a number.")
        }
        func now() -> Double { (thing.element.value(kAXValueAttribute) as? NSNumber)?.doubleValue ?? .nan }
        try grip.begin()
        if thing.role == "slider" {
            thing.element.set(kAXValueAttribute, NSNumber(value: wanted))
            if try grip.watch.wait(upTo: 30, for: grip.session, until: { abs(now() - wanted) < 0.001 }) { return "value" }
        }
        // Others know only one step up and one step down.
        var last = now()
        let isUp = wanted > last
        for _ in 0..<200 where abs(last - wanted) > 0.001 {
            try perform(isUp ? kAXIncrementAction : kAXDecrementAction, on: thing.element, grip)
            try grip.watch.wait(upTo: 20, for: grip.session) { now() != last }
            let new = now()
            if new == last || (isUp ? new > wanted : new < wanted) { break }
            last = new
        }
        return "action"
    }

    // MARK: Choose

    private func choose(_ question: Question, _ grip: Grip, _ answer: inout StepAnswer) throws {
        if let path = question.path { return try command(path, question, grip, &answer) }
        let thing = try thing(question.thing, in: grip.view, expect: question.expect)
        if thing.states.contains("disabled") { throw Trouble(.notPossible, "\"\(thing.name)\" is switched off.") }
        if thing.isSecret { throw Trouble(.secret, "Passwords are for the person.") }
        guard let option = question.option, !option.isEmpty else {
            answer.choices = try open(thing, grip) { $0.map(\.choice) }
            answer.how = "open"
            return
        }
        func pick(_ items: [Menus.Item]) throws -> Menus.Item {
            // Only these words, and not something that begins so: whoever judged this step judged the name that was given.
            guard let index = Menus.best(option, in: items.map(\.title), isBeginningEnough: false) else {
                throw Trouble(.unclear, "There is no \(option). There are: \(items.prefix(60).map(\.title).joined(separator: ", ")).")
            }
            return items[index]
        }
        if question.how == "say" {
            answer.means = try open(thing, grip) { items in
                let item = try pick(items)
                return Meaning(what: "menu", thing: question.thing, name: item.title, clipboard: item.usesClipboard ? true : nil)
            }
            return
        }
        let before = thing.element.text(kAXValueAttribute)
        // In front of the person a menu may open, and that is quicker than typing.
        if thing.role == "popup", !room.watch.way(grip.session).worksInFront, let how = try type(choice: option, in: thing, grip) { answer.how = how; return }
        if thing.role == "combobox" {
            var written = question
            written.text = option
            answer.how = try write(written, grip, &answer)
            return
        }
        answer.how = "open"
        do {
            try open(thing, grip) { items in
                let item = try pick(items)
                guard item.isEnabled else { throw Trouble(.notPossible, "\(item.title) is switched off.") }
                guard !item.usesClipboard || question.clipboard == true else { throw Self.clipboardTrouble }
                try perform(kAXPressAction, on: item.element, grip)
            }
        } catch {
            // The letters may have led to another entry that begins the same. Then the old one comes back.
            if thing.role == "popup", !before.isEmpty, thing.element.text(kAXValueAttribute) != before {
                _ = try? open(thing, grip) { items in
                    if let old = items.first(where: { $0.title == before }) { try perform(kAXPressAction, on: old.element, grip) }
                }
            }
            throw error
        }
    }

    static let clipboardTrouble = Trouble(.notAllowed, "The clipboard belongs to the person.")

    /// Picks an entry of a closed popup by typing its name, so that no menu opens over the work of the person.
    private func type(choice: String, in thing: Reader.Found, _ grip: Grip) throws -> String? {
        let element = thing.element, before = element.text(kAXValueAttribute)
        if before == choice { return "nothing" }
        guard !choice.contains(where: { $0.isNewline || $0 == "\t" }), (try? mayType(grip)) != nil else { return nil }
        func wait(_ seconds: Double) throws -> Bool {
            try grip.watch.wait(upTo: Int(seconds * 1_000), for: grip.session) { element.text(kAXValueAttribute) != before }
            return element.text(kAXValueAttribute).lowercased() == choice.lowercased()
        }
        try grip.begin()
        element.set(kAXFocusedAttribute, true)
        if thing.isWeb {
            // The window has to be the one that gets the keys of this app, but pages take them only while they rest.
            try inUse(grip) { _ in }
            element.set(kAXFocusedAttribute, true)
            try events(grip).type(choice)
            return try wait(0.6) ? "keys" : nil
        }
        return try inUse(grip) { events in
            element.set(kAXFocusedAttribute, true)
            guard try grip.watch.wait(upTo: 20, for: grip.session, until: {
                self.element.element(kAXFocusedUIElementAttribute) == element
            }) else { return false }
            try events.type(choice)
            // The letters count only after a while, when no more come.
            return try wait(2.2)
        } ? "keys" : nil
    }

    /// Opens a menu, does something with its entries, and closes it again if it is still there. It lies over everything
    /// on the screen, so this waits for a moment in which the person does nothing.
    @discardableResult
    private func open<Result>(_ thing: Reader.Found, _ grip: Grip, _ work: ([Menus.Item]) throws -> Result) throws -> Result {
        let end = ContinuousClock.now + .seconds(10)
        while room.watch.senses.idle < 0.5, ContinuousClock.now < end { try grip.pause(50) }

        let element = thing.element
        let action = ["popup", "menu"].contains(thing.role) ? kAXPressAction : element.actions.contains(kAXShowMenuAction) ? kAXShowMenuAction : nil
        let menuNumber = menusOpened.withLock { $0 += 1; return $0 }
        if let action {
            try perform(action, on: element, grip)
            return try readMenu(thing, grip, menuNumber, retry: action, work)
        }
        try mustBeOnScreen(grip.view)
        let place = try place(of: thing, in: grip.view)
        try grip.begin()
        // Deactivating a background window dismisses its context menu immediately.
        return try inUse(grip) { events in
            try events.click(at: place, isRight: true)
            return try readMenu(thing, grip, menuNumber, retry: nil, work)
        }
    }

    private func readMenu<Result>(_ thing: Reader.Found, _ grip: Grip, _ menuNumber: Int,
                                  retry: String?, _ work: ([Menus.Item]) throws -> Result) throws -> Result {
        let element = thing.element, table = holder(of: thing)
        var action = retry
        let places = [element, table, self.element, grip.view.top].compactMap { $0 }
        @Sendable func find() -> Element? {
            for place in places {
                if let menu = place.children.first(where: { $0.role == kAXMenuRole }), !menu.children.isEmpty { return menu }
            }
            return nil
        }
        let start = ContinuousClock.now
        var menu = find()
        while menu == nil, ContinuousClock.now - start < .seconds(2) {
            try grip.pause(10)
            menu = find()
            // Now and then a menu goes again in the moment in which it comes. An app that still says what is in it isn't
            // busy, so nothing will open later by itself, and a second time opens it.
            if menu == nil, let again = action, ContinuousClock.now - start > .milliseconds(500) {
                action = nil
                try perform(again, on: element, grip)
                menu = find()
            }
        }
        guard let menu else {
            // An app that is busy opens it later, when nobody waits for it any more. It must not stay open. One that comes
            // right after a click of the person is theirs.
            Thread.detachNewThread { [menusOpened, senses = room.watch.senses] in
                for _ in 0..<500 where menusOpened.withLock({ $0 }) == menuNumber {
                    usleep(20_000)
                    guard let late = find() else { continue }
                    if senses.idle > 0.5 { late.perform(kAXCancelAction) }
                    return
                }
            }
            throw Trouble(.notPossible, "\"\(thing.name)\" opened no menu.")
        }
        defer {
            // An entry that was picked closes the menu itself, after it has blinked.
            let start = ContinuousClock.now
            while find() != nil, ContinuousClock.now - start < .milliseconds(500) { usleep(10_000) }
            if find() != nil { menu.perform(kAXCancelAction) }
        }
        do {
            let result = try work(Menus.items(of: menu))
            if Result.self != Void.self { menu.perform(kAXCancelAction) }
            return result
        } catch {
            menu.perform(kAXCancelAction)
            throw error
        }
    }

    /// The table or list that something is in. Its menu is the menu of its rows.
    private func holder(of thing: Reader.Found) -> Element? {
        var place = thing.element.element(kAXParentAttribute)
        for _ in 0..<6 {
            guard let here = place else { return nil }
            if [kAXTableRole, kAXOutlineRole, kAXListRole, "AXWebArea"].contains(here.role) { return here }
            place = here.element(kAXParentAttribute)
        }
        return nil
    }

    /// A command from the menus in the menu bar, without opening them. When somebody reads a menu, the app switches off
    /// what can't be done now, once a second at most. While it is not in use that is nearly everything, and pressing
    /// something that is switched off does nothing. So menus are read while the app is in use.
    private func command(_ path: [String], _ question: Question, _ grip: Grip, _ answer: inout StepAnswer) throws {
        let menus = try Menus(element)
        guard !path.isEmpty else {
            answer.choices = menus.names
            return
        }
        try inUse(grip) { _ in
            let last = menusRead
            menusRead = .now
            var found = try menus.find(path)
            let isOff = found.item?.isEnabled == false || found.choices.contains { $0.states.contains("disabled") }
            if isOff, let last, case let left = .milliseconds(1_050) - (.now - last), left > .zero {
                try grip.pause(Int(left / .milliseconds(1)))
                menusRead = .now
                found = try menus.find(path)
            }
            guard let item = found.item else {
                answer.choices = found.choices
                return
            }
            answer.means = Meaning(what: "menu", name: item.title, path: found.path, clipboard: item.usesClipboard ? true : nil)
            if question.how == "say" { return }
            guard !item.usesClipboard || question.clipboard == true else { throw Self.clipboardTrouble }
            guard item.isEnabled else { throw Trouble(.notPossible, "\(found.path.joined(separator: " > ")) is switched off.") }
            answer.how = "menu"
            try perform(kAXPressAction, on: item.element, grip)
            try grip.pause(80)
        }
    }

    // MARK: Scroll

    private func scroll(_ question: Question, _ grip: Grip) throws -> String {
        let view = grip.view
        try grip.begin()
        if case .thing(let number) = question.to { return try reveal(try thing(number, in: view, mayBeHidden: true), grip) }
        guard case .word(let word) = question.to ?? .word("down") else { throw Trouble(.unclear, "Say up, down, left, right, top, bottom or a thing.") }
        let pages = min(max(question.pages ?? 1, 0.1), 20)
        let place = try question.thing.map { try thing($0, in: view) }
        guard let area = place.flatMap({ Self.scrollArea(of: $0.element) }) ?? view.scroller ?? place?.element else {
            // Nothing says that it scrolls. A drawing or a page may still do so.
            return try wheel(word, pages, at: CGPoint(x: view.topFrame.midX, y: view.topFrame.midY), height: view.topFrame.height, grip)
        }
        let isAcross = ["left", "right"].contains(word), isBack = ["up", "left", "top"].contains(word)
        guard ["up", "down", "left", "right", "top", "bottom"].contains(word) else { throw Trouble(.unclear, "Say up, down, left, right, top or bottom.") }
        let frame = area.read([kAXPositionAttribute, kAXSizeAttribute]).frame ?? view.topFrame
        if let bar = area.element(isAcross ? kAXHorizontalScrollBarAttribute : kAXVerticalScrollBarAttribute), let now = position(bar) {
            if now == (isBack ? 0 : 1) { return "nothing" }
            if word == "top" || word == "bottom" {
                bar.set(kAXValueAttribute, NSNumber(value: isBack ? 0 : 1))
            } else if let content = Self.contentFrame(of: area), case let room = isAcross ? content.width - frame.width : content.height - frame.height, room > 0 {
                let step = pages * 0.9 * Double(isAcross ? frame.width : frame.height) / Double(room)
                bar.set(kAXValueAttribute, NSNumber(value: min(max(now + (isBack ? -step : step), 0), 1)))
            }
            // Pages move only a moment later.
            if try grip.watch.wait(upTo: 240, for: grip.session, until: { position(bar) != now }) { return "value" }
        }
        return try wheel(word, word == "top" || word == "bottom" ? 20 : pages, at: CGPoint(x: frame.midX, y: frame.midY), height: isAcross ? frame.width : frame.height, grip)
    }

    private func position(_ bar: Element) -> Double? { (bar.value(kAXValueAttribute) as? NSNumber)?.doubleValue }

    /// Brings something into sight.
    private func reveal(_ thing: Reader.Found, _ grip: Grip) throws -> String {
        if thing.element.actions.contains("AXScrollToVisible") { return try perform("AXScrollToVisible", on: thing.element, grip) }
        guard let area = Self.scrollArea(of: thing.element), let bar = area.element(kAXVerticalScrollBarAttribute), let content = Self.contentFrame(of: area),
              let frame = area.read([kAXPositionAttribute, kAXSizeAttribute]).frame, content.height > frame.height,
              let place = thing.element.read([kAXPositionAttribute, kAXSizeAttribute]).frame else {
            throw Trouble(.notPossible, "\(thing.role) \"\(thing.name)\" can't be scrolled to.")
        }
        // Into the middle, so that its neighbours are visible too.
        let offset = place.midY - content.minY - frame.height / 2
        bar.set(kAXValueAttribute, NSNumber(value: min(max(Double(offset / (content.height - frame.height)), 0), 1)))
        return "value"
    }

    private func wheel(_ word: String, _ pages: Double, at point: CGPoint, height: CGFloat, _ grip: Grip) throws -> String {
        try mustBeOnScreen(grip.view)
        let size = Double(height) * 0.9 * pages, isAcross = word == "left" || word == "right"
        let length = ["up", "left", "top"].contains(word) ? size : -size
        try events(grip).scroll(at: point, across: isAcross ? length : 0, down: isAcross ? 0 : length)
        return "wheel"
    }

    // MARK: Drag

    private func drag(_ question: Question, _ grip: Grip, _ answer: inout StepAnswer) throws -> String {
        let view = grip.view
        try mustBeOnScreen(view)
        func middle(_ thing: Reader.Found) throws -> CGPoint {
            if thing.isSecret { throw Trouble(.secret, "Passwords are for the person.") }
            return try place(of: thing, in: view)
        }
        let start: CGPoint, dragged = question.at == nil ? try thing(question.thing, in: view, expect: question.expect) : nil
        if let at = question.at {
            guard at.count == 2 else { throw Trouble(.unclear, "A place has two numbers.") }
            start = view.onScreen(CGPoint(x: at[0], y: at[1]))
        } else {
            start = try middle(dragged!)
        }
        let end: CGPoint = switch question.to {
        case .thing(let number): try middle(try thing(number, in: view))
        case .place(let x, let y): view.onScreen(CGPoint(x: x, y: y))
        default: throw Trouble(.unclear, "Say where to: a thing or a place.")
        }
        guard view.topFrame.contains(start), view.topFrame.contains(end) else { throw Trouble(.unclear, "This place is outside the window.") }
        // Down and up again in one place, or inside one button, is a click.
        guard hypot(end.x - start.x, end.y - start.y) >= 4, dragged.map({ Reader.isPressable($0.role) && $0.frame.contains(end) }) != true else {
            throw Trouble(.unclear, "This ends where it begins. Use press.")
        }
        // Text is selected like this, and that stays inside its field.
        let isInText = view.found.values.contains { ["textarea", "field"].contains($0.role) && !$0.isSecret && $0.frame.contains(start) && $0.frame.contains(end) }
        if !isInText {
            if question.at != nil { try mustBeNameless(start, view) }
            // What it is dropped on decides what happens, such as a folder.
            if case .place = question.to { try mustBeNameless(end, view, orAlso: ["row"]) }
        }
        // Dragged files and rows land in whatever lies on top, also when it is another app.
        let senses = room.watch.senses, windows = senses.windows
        for step in 0...20 {
            let part = CGFloat(step) / 20
            let point = CGPoint(x: start.x + (end.x - start.x) * part, y: start.y + (end.y - start.y) * part)
            guard !Stage.isCovered(view.id, at: point, in: windows, app: senses.app) else {
                throw Trouble(.notPossible, "Another window lies over the way. Dragging works only where nothing covers it.")
            }
        }
        try grip.begin()
        // Like a click, or nothing would be picked up.
        let isSystem = try inUse(grip) { events in
            try events.drag(from: start, to: end) { point in
                if let pointer = grip.pointer {
                    try DispatchQueue.main.sync { [session = grip.session] in try pointer.drag(to: point, session: session) }
                }
            }
        }
        if isSystem { answer.notes.append(.systemDrag) }
        return "drag"
    }

    // MARK: Keys

    private func keys(_ question: Question, _ grip: Grip, _ answer: inout StepAnswer) throws {
        let keys = try Key.list(question.keys ?? "")
        // What decides something comes alone, so that it is known before what it will do, as in: down down down.
        guard keys.count == 1 || keys.allSatisfy(\.isMove) || keys[0].isDelete && keys.allSatisfy({ $0 == keys[0] }) else {
            throw Trouble(.unclear, "Only keys that move come together, such as: down down tab. Send any other key alone, and look what it did.")
        }
        var focused = grip.view.state.focused
        if let number = question.thing {
            let thing = try thing(number, in: grip.view, expect: question.expect)
            if thing.isSecret { throw Trouble(.secret, "Passwords are for the person.") }
            focused = number
        }
        let (meaning, item) = meaning(of: keys[0], focused: focused, in: grip.view)
        answer.means = meaning
        if question.how == "say" { return }
        if meaning.clipboard == true, question.clipboard != true { throw Self.clipboardTrouble }

        // What a key would press is pressed by its name, which works behind other windows.
        if meaning.what == "button", let number = meaning.thing, let button = grip.view.found[number] {
            guard !button.states.contains("disabled") else { throw Trouble(.notPossible, "\"\(button.name)\" is switched off.") }
            answer.how = try perform(kAXPressAction, on: button.element, grip)
            return
        }
        let isIntoField = focused.flatMap { grip.view.found[$0]?.isSecret } == true
        if isIntoField, !keys.allSatisfy({ [kVK_Tab, kVK_Escape].contains(Int($0.code)) || $0.hasCommand }) {
            throw Trouble(.secret, "A password field is in use. Passwords are for the person.")
        }
        if !isIntoField { try mayType(grip) }
        answer.how = "keys"
        try inUse(grip) { events in
            try grip.begin()
            if let number = question.thing, let thing = grip.view.found[number] {
                thing.element.set(kAXFocusedAttribute, true)
                try grip.pause(20)
            }
            for key in keys { try events.press(key) }
            try grip.pause(60)
            // The key made the app look at its menus again.
            if item?.element.flag(kAXEnabledAttribute) == false { answer.notes.append(.disabled) }
        }
    }

    /// What a key would do in this window.
    private func meaning(of key: Key, focused: Int?, in view: View) -> (Meaning, Menus.Item?) {
        let used = focused.flatMap { number in view.state.things.first { $0.n == number } }
        func button(_ number: Int) -> (Meaning, Menus.Item?) {
            (Meaning(what: "button", thing: number, name: view.found[number]?.name), nil)
        }
        if key.hasCommand || key.flags.contains(.maskControl) || key.isFunction {
            menusRead = .now
            let sign = "\(key.code) \(key.flags.rawValue)"
            if let found = (try? Menus(element))?.command(for: key, last: commands[sign]) {
                commands[sign] = found.path
                return (Meaning(what: "menu", name: found.item.title, path: found.path, clipboard: found.item.usesClipboard ? true : nil), found.item)
            }
            // Some apps take these keys without a menu.
            let isClipboard = key.hasCommand && ["c", "x", "v"].contains(key.letter ?? "")
            return (Meaning(what: "unknown", clipboard: isClipboard ? true : nil), nil)
        }
        let isText = used.map { Self.fields.contains($0.role) } ?? false
        if key.letter != nil { return (Meaning(what: isText ? "text" : "unknown", thing: used?.n, name: used?.name), nil) }
        switch Int(key.code) {
        case kVK_Return, kVK_ANSI_KeypadEnter:
            if used?.role == "textarea" { return (Meaning(what: "text", thing: used?.n, name: used?.name), nil) }
            if let used, ["button", "link"].contains(used.role) { return button(used.n) }
            if let number = view.state.default { return button(number) }
            return (Meaning(what: "unknown", thing: used?.n, name: used?.name), nil)
        case kVK_Escape:
            if let number = view.state.cancel { return button(number) }
            return (Meaning(what: "move"), nil)
        case kVK_Space:
            if isText { return (Meaning(what: "text", thing: used?.n, name: used?.name), nil) }
            if let used, ["button", "link", "checkbox", "radio", "switch"].contains(used.role) { return button(used.n) }
            return (Meaning(what: "unknown", thing: used?.n, name: used?.name), nil)
        case kVK_Delete, kVK_ForwardDelete:
            return (Meaning(what: isText ? "text" : "unknown", thing: used?.n, name: used?.name), nil)
        default:
            return (Meaning(what: "move"), nil)
        }
    }
}
