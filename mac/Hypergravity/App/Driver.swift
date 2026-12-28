#if HG_TESTING
import AppKit
import SwiftUI

/// For the film: no microphone. The words come one after the other as if somebody spoke them.
@MainActor
final class FilmMicrophone: SlingshotInput {
    static let shared = FilmMicrophone()
    var isListening = false
    var error: VoiceControlError?
    var onFinal: ((String) -> Void)?
    var onSegment: ((String, Bool) -> Void)?
    var onLevel: ((Float) -> Void)?
    var onConfigurationChange: (() -> Void)?
    private var level: Float = 0.002
    private var words = ""
    private var meter: Task<Void, Never>?

    func startListening(origin: ListeningOrigin, locale: Locale, dictionary: DictationDictionary) async -> Bool {
        isListening = true
        meter?.cancel()
        meter = Task {
            while !Task.isCancelled {
                onLevel?(level)
                try? await Task.sleep(for: .milliseconds(40))
            }
        }
        return true
    }

    func say(_ sentence: String, seconds: Double) async {
        let all = sentence.split(separator: " ")
        level = 0.06
        words = ""
        for word in all {
            try? await Task.sleep(for: .seconds(seconds / Double(all.count)))
            words += (words.isEmpty ? "" : " ") + word
            onSegment?(words, false)
        }
        level = 0.002
    }

    func finishSegment() async {
        onSegment?(words, true)
        words = ""
    }
    func cancelListening() { isListening = false; meter?.cancel() }
    func endLiveInput() { cancelListening() }
    func downloadLanguagePack(for locale: Locale) async -> Bool { false }
}

/// Only in test builds, never in the app that is given to people. Reads one line at a time
/// from a folder, does what it says, and draws the app's own windows into files. Its windows
/// stay below the desktop, take no clicks and never come to the front.
@MainActor
final class Driver {
    /// `nil` leaves it to the windows.
    static var pretendsInFront: Bool?

    static let shared = Driver()

    private let folder = ProcessInfo.processInfo.environment["HYPERGRAVITY_DRIVER"].map { URL(fileURLWithPath: $0) }
    private var desk: Desk!
    private var quick: QuickQuestion!
    private var extra: [String: NSWindow] = [:]
    private var film: Slingshot?

    static func note(_ text: String) {
        FileHandle.standardError.write(Data((text + "\n").utf8))
    }

    static func show(_ window: NSWindow) {
        window.level = NSWindow.Level(rawValue: Int(CGWindowLevelForKey(.minimumWindow)) + 10)
        window.alphaValue = 0.01
        window.ignoresMouseEvents = true
        window.hasShadow = false
        window.collectionBehavior = [.stationary, .ignoresCycle]
        window.orderBack(nil)
        Desk.shared.windowDidBecomeKey(Notification(name: NSWindow.didBecomeKeyNotification, object: window))
    }

    func start(_ desk: Desk, _ quick: QuickQuestion) {
        self.desk = desk
        self.quick = quick
        guard let folder else { return }
        Task {
            let input = folder.appending(path: "in")
            while true {
                try? await Task.sleep(for: .milliseconds(40))
                guard let line = try? String(contentsOf: input, encoding: .utf8) else { continue }
                try? FileManager.default.removeItem(at: input)
                let answer = await run(line.trimmingCharacters(in: .newlines))
                try? answer.write(to: folder.appending(path: "out"), atomically: true, encoding: .utf8)
            }
        }
    }

    private func run(_ line: String) async -> String {
        let parts = line.split(separator: " ", maxSplits: 1).map(String.init)
        let word = parts.first ?? "", rest = parts.count > 1 ? parts[1] : ""
        let words = rest.split(separator: " ").map(String.init)
        switch word {
        case "sling":
            let sling = film ?? Slingshot(app: desk.app, input: FilmMicrophone.shared)
            film = sling
            switch words.first {
            case "open":
                desk.app.preferences.readsSlingshot = false
                desk.app.preferences.listensSlingshot = true
                sling.worker = Worker(agentID: words[1], modelID: words[2])
                sling.effort = .low
                sling.open()
            case "say": Task { await FilmMicrophone.shared.say(words.dropFirst(2).joined(separator: " "), seconds: Double(words[1]) ?? 3) }
            case "yes":
                guard let approval = sling.approval, let question = ComputerQuestion(approval),
                      let choice = question.choices.first(where: \.isFilled) else { return "no question" }
                sling.decide(approval, choice.decision)
                return "yes to " + question.title
            case "stop": sling.stop()
            default: break
            }
            return "active \(sling.active) ready \(sling.ready) hears \(sling.ear.isListening) works \(sling.isWorking) asks \(sling.approval != nil) messages \(sling.messages.count) problem \(sling.session.problem ?? sling.failure ?? "none") now \(sling.action)"
        case "computer":
            guard let folder else { return "no folder" }
            do { try Self.computerSheet().write(to: folder.appending(path: "computer.png")) }
            catch { return error.localizedDescription }
        case "permissions": desk.openMain().offersPermissions = true
        case "main": desk.openMain()
        case "pair": desk.openPairing()
        case "about": desk.openAbout()
        case "welcome": desk.openWelcome()
        case "login": desk.app.login.set(rest == "on")
        case "settings": desk.openSettings(SettingsPage(rawValue: rest) ?? .general)
        case "quick": quick.open()
        case "ask-quick":
            quick.text = rest
            quick.send()
        case "menubar":
            extra["menubar"]?.orderOut(nil)
            let panel = StatusItem.makePanel(desk.app, isIntroduction: rest == "first")
            extra["menubar"] = panel
            Self.show(panel)
        case "number": desk.show(number: Int(rest) ?? 1)
        case "open": desk.show(rest)
        case "seen":
            // To measure what it costs to be looked at: over all other windows, but as good as
            // transparent and without clicks.
            guard words.count == 2, let window = window(words[0]) else { return "seen window on|off" }
            if words[1] == "on" {
                window.level = .statusBar
                window.orderFrontRegardless()
            } else {
                Self.show(window)
            }
            try? await Task.sleep(for: .milliseconds(600))
            return window.occlusionState.contains(.visible) ? "visible" : "not visible"
        case "screen":
            // As macOS tells it when the display goes to sleep.
            let name = rest == "off" ? NSWorkspace.screensDidSleepNotification : NSWorkspace.screensDidWakeNotification
            NSWorkspace.shared.notificationCenter.post(name: name, object: nil)
        case "front":
            // The test app never comes to the front, so what happens there has to be pretended.
            Self.pretendsInFront = rest == "on"
            NotificationCenter.default.post(name: NSApplication.didBecomeActiveNotification, object: nil)
        case "mac":
            switch words.first {
            case "get": desk.current?.showMac(.getModel)
            case "tools": desk.current?.showMac(.tools)
            case "model": desk.current?.showMac(.model(words.count > 1 ? words[1] : desk.app.models.first?.id ?? ""))
            default: desk.current?.showMac()
            }
        case "rules": desk.current?.showRules(tab: rest == "night" ? .night : rest == "week" ? .week : .active)
        case "import": desk.current?.isImporting = rest != "off"
        case "share": desk.current?.isSharing = rest != "off"
        case "alone": if let id = desk.current?.sessionID { desk.openAlone(id) }
        case "do":
            guard let command = AppCommand(rawValue: rest) else { return "unknown command" }
            guard desk.can(command) else { return "not possible now" }
            desk.perform(command)
        case "can": return AppCommand(rawValue: rest).map { desk.can($0) ? "yes" : "no" } ?? "unknown command"
        case "type":
            let text = rest.replacingOccurrences(of: "\\n", with: "\n")
            if let id = desk.current?.sessionID { desk.app.conversation(id)?.draft = text } else { desk.current?.new.text = text }
        case "picture":
            guard let data = try? Data(contentsOf: URL(fileURLWithPath: rest)),
                  let encoded = await ImageEncodingHelper.encodeJPEGDataURLOffMain(from: data) else { return "no picture" }
            if let id = desk.current?.sessionID { desk.app.conversation(id)?.pictures.append(encoded) } else { desk.current?.new.pictures.append(encoded) }
        case "folder": desk.current?.new.folder = rest
        case "open-folder": (NSApplication.shared.delegate as? AppDelegate)?.application(.shared, open: [URL(fileURLWithPath: rest)])
        case "mode": desk.current?.new.mode = AgentMode(rawValue: rest) ?? .agent
        case "session-mode":
            if let id = desk.current?.sessionID, let mode = AgentMode(rawValue: rest) { await desk.app.update(id, SessionChanges(mode: mode)) }
        case "file": desk.current?.file = rest.isEmpty ? nil : rest
        case "page":
            switch words.first {
            case "getmodel": desk.current?.showMac(.getModel)
            case "model": desk.current?.showMac(.model(words.count > 1 ? words[1] : ""))
            case "mac": desk.current?.showMac(.overview)
            case "tools": desk.current?.showMac(.tools)
            case "imports": desk.current?.openImports()
            case "pr": desk.current?.open(.changes); desk.current?.gitForm = .pullRequest
            default: return "page getmodel|model id|mac|tools|imports|pr"
            }
        case "worker":
            guard words.count == 2 else { return "worker agent model" }
            let worker = Worker(agentID: words[0], modelID: words[1])
            if let id = desk.current?.sessionID { await desk.app.update(id, SessionChanges(worker: worker)) } else { desk.current?.new.worker = worker }
        case "copy": desk.current?.new.ownCopy = rest == "on"
        case "restore": if let id = desk.current?.sessionID { desk.current?.ask = .restore(id, before: rest.isEmpty ? nil : rest) }
        case "message": return desk.current?.sessionID.flatMap { desk.app.conversation($0)?.socket.messages.first { $0.role == .user }?.id } ?? "none"
        case "commit":
            guard let id = desk.current?.sessionID, let conversation = desk.app.conversation(id) else { return "no session" }
            conversation.git.message = "A test"
            await conversation.git.commit(thenPush: rest == "push")
            await conversation.loadChanges()
            return conversation.git.problem ?? conversation.git.news ?? "nothing"
        case "ask-unload": desk.current?.ask = .unload
        case "ask-none": desk.current?.ask = nil
        case "answer":
            guard let id = desk.current?.sessionID, let socket = desk.app.conversation(id)?.socket, let question = socket.pendingQuestions.first else { return "no question" }
            await socket.answerQuestion(questionID: question.id, answer: rest)
        case "step":
            // A button of the row above the message box, by what it does.
            guard let window = desk.current, let id = window.sessionID, let session = desk.app.session(id), let conversation = desk.app.conversation(id) else { return "no session" }
            let now = Standing(session, conversation.socket, window, desk.app)
            let choices = [now.row?.next].compactMap { $0 } + (now.row?.also ?? [])
            guard let choice = choices.first(where: { $0.id == rest }) else { return "only \(choices.map(\.id))" }
            switch choice {
            case let .step(step): window.take(step, now, in: conversation, desk.app)
            case .look: if let approval = now.approval { window.look(at: approval) }
            case .others: window.askWho()
            }
        case "side":
            guard let side = WindowModel.Side(rawValue: rest) else { desk.current?.side = nil; return "closed" }
            desk.current?.open(side)
        case "rename":
            if let id = desk.current?.sessionID { await desk.app.update(id, SessionChanges(title: rest)) }
        case "delete": if let id = desk.current?.sessionID { await desk.app.delete(id) }
        case "load": Task { await desk.app.load(rest, contextLength: 0) }
        case "unload": await desk.app.unloadModels()
        case "cancel-load": await desk.app.cancelLoading()
        case "new-code": return await desk.app.endAllPairings() ? "made" : "failed"
        case "link": return await desk.app.pairingCode()?.link ?? "none"
        case "relay": await desk.app.change(HelperSettingsChange(relayEnabled: rest == "on"))
        case "pref":
            let isOn = words.last == "on"
            switch words.first {
            case "awake": desk.app.preferences.keepsAwake = isOn; desk.app.updateKeepAwake()
            case "quick": desk.app.preferences.hasQuickQuestion = isOn
            default: return "unknown"
            }
        case "size":
            guard words.count == 3, let window = window(words[0]), let width = Double(words[1]), let height = Double(words[2]) else { return "no window" }
            window.setContentSize(NSSize(width: width, height: height))
        case "full":
            guard let model = desk.current else { return "no window" }
            model.isFullScreen = rest == "on"
        case "close": window(rest)?.close()
        case "popover": popover(rest)
        case "key": return key(rest) ? "taken" : "not taken"
        case "letters": return letters(rest)
        case "find":
            desk.current?.finding = rest == "words" ? .words : rest == "files" ? .files : nil
        case "find-words": desk.current?.words.words = rest
        case "file-alone": if let id = desk.current?.sessionID { desk.openFile(FileKey(place: .session(id), path: rest)) }
        case "click":
            // A click at this place, from the top left, given to the window itself.
            guard words.count == 3, let window = window(words[0]), let view = window.contentView?.superview,
                  let x = Double(words[1]), let y = Double(words[2]) else { return "click window x y" }
            for type in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
                guard let event = NSEvent.mouseEvent(
                    with: type, location: NSPoint(x: x, y: view.bounds.height - y), modifierFlags: [],
                    timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber, context: nil,
                    eventNumber: 0, clickCount: 1, pressure: type == .leftMouseDown ? 1 : 0
                ) else { return "no event" }
                window.sendEvent(event)
                try? await Task.sleep(for: .milliseconds(60))
            }
        case "shot":
            guard words.count == 2 else { return "shot window file" }
            return await shot(words[0], words[1])
        case "hit":
            // What takes a click at this place, from the top left.
            guard words.count == 3, let window = window(words[0]), let view = window.contentView?.superview,
                  let x = Double(words[1]), let y = Double(words[2]) else { return "hit window x y" }
            return view.hitTest(NSPoint(x: x, y: view.isFlipped ? y : view.bounds.height - y)).map { "\(type(of: $0))" } ?? "nothing"
        case "scroll":
            // Where the longest page of the window stands, after moving it if a place is given.
            guard let window = window(words[0]), let page = Self.longestPage(in: window.contentView) else { return "no page" }
            let end = max(0, (page.documentView?.frame.height ?? 0) - page.contentView.bounds.height + page.contentInsets.bottom)
            if words.count > 1, let y = Double(words[1]) {
                NotificationCenter.default.post(name: NSScrollView.willStartLiveScrollNotification, object: page)
                page.contentView.scroll(to: NSPoint(x: 0, y: min(max(0, y), end)))
                page.reflectScrolledClipView(page.contentView)
                NotificationCenter.default.post(name: NSScrollView.didEndLiveScrollNotification, object: page)
            }
            return "at \(Int(page.contentView.bounds.minY)) end \(Int(end))"
        case "layers":
            guard let window = window(rest), let layer = window.contentView?.superview?.layer else { return "no layer" }
            var text = ""
            func walk(_ layer: CALayer, _ depth: Int) {
                let contents = layer.contents.map { "\(type(of: $0))" } ?? "-"
                text += String(repeating: " ", count: depth) + "\(type(of: layer)) \(layer.frame) \(contents.prefix(60))\n"
                for child in layer.sublayers ?? [] { walk(child, depth + 1) }
            }
            walk(layer, 0)
            return text
        case "state": return state()
        case "sleep": try? await Task.sleep(for: .seconds(Double(rest) ?? 1))
        case "windows":
            return NSApplication.shared.windows.filter(\.isVisible)
                .map { "\(type(of: $0)) level \($0.level.rawValue) alpha \($0.alphaValue) \($0.frame)" }.joined(separator: "\n")
        // Not from here: it waits for work that comes through the same queue as this.
        case "quit": NSApplication.shared.perform(#selector(NSApplication.terminate(_:)), with: nil, afterDelay: 0.05)
        default: return "unknown: \(word)"
        }
        return "ok"
    }

    private func window(_ name: String) -> NSWindow? {
        switch name {
        case "main": return desk.windows.first { $0.kind == .main }?.window
        case "pair": return desk.windows.first { $0.kind == .pair }?.window
        case "about": return desk.windows.first { $0.kind == .about }?.window
        case "welcome": return desk.windows.first { $0.kind == .welcome }?.window
        case "settings": return desk.windows.first { $0.kind == .settings }?.window
        case "alone": return desk.windows.first { if case .session = $0.kind { return true } else { return false } }?.window
        case "file": return desk.windows.first { if case .file = $0.kind { return true } else { return false } }?.window
        case "quick": return NSApplication.shared.windows.first { $0.isVisible && $0 is FloatingPanel && $0 !== extra["menubar"] }
        case "sheet": return NSApplication.shared.windows.first { $0.sheetParent != nil }
        default: return extra[name]
        }
    }

    private static func longestPage(in view: NSView?) -> NSScrollView? {
        guard let view else { return nil }
        let pages = [view as? NSScrollView].compactMap { $0 } + view.subviews.compactMap(longestPage)
        return pages.max { ($0.documentView?.frame.height ?? 0) < ($1.documentView?.frame.height ?? 0) }
    }

    /// What a choice in the message box opens, in a window of its own: a real popover would
    /// come above everything.
    private func popover(_ name: String) {
        NotificationCenter.default.post(name: Self.openChoice, object: name)
    }

    static let openChoice = Notification.Name("DriverOpenChoice")

    func present(_ content: some View) {
        guard let model = desk.current else { return }
        extra["popover"]?.orderOut(nil)
        let host = NSHostingController(rootView: content.environment(desk.app).environment(model))
        host.sizingOptions = [.preferredContentSize]
        let panel = FloatingPanel(contentViewController: host)
        panel.setContentSize(host.view.fittingSize)
        extra["popover"] = panel
        Self.show(panel)
    }

    /// Gives a key like "cmd+shift+a" to the menus, made from the key's code as the system does.
    private func key(_ text: String) -> Bool {
        let codes: [String: CGKeyCode] = [
            "a": 0, "s": 1, "f": 3, "c": 8, "r": 15, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "0": 29, "o": 31, "p": 35,
            "return": 36, "j": 38, "k": 40, ",": 43, "/": 44, "n": 45, ".": 47, "delete": 51,
        ]
        var flags: CGEventFlags = []
        var parts = text.split(separator: "+").map(String.init)
        guard let last = parts.popLast(), let code = codes[last] else { return false }
        for part in parts {
            switch part {
            case "cmd": flags.insert(.maskCommand)
            case "shift": flags.insert(.maskShift)
            case "opt": flags.insert(.maskAlternate)
            case "ctrl": flags.insert(.maskControl)
            default: return false
            }
        }
        guard let made = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: true) else { return false }
        made.flags = flags
        guard let event = NSEvent(cgEvent: made) else { return false }
        return NSApplication.shared.mainMenu?.performKeyEquivalent(with: event) ?? false
    }

    /// Types into whatever has the cursor, one key after the other, as the system would.
    private func letters(_ text: String) -> String {
        guard let window = desk.windows.last(where: { $0.window.firstResponder is NSTextView })?.window else { return "no cursor" }
        for letter in text.replacingOccurrences(of: "\\n", with: "\r") {
            for type in [NSEvent.EventType.keyDown, .keyUp] {
                guard let event = NSEvent.keyEvent(
                    with: type, location: .zero, modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                    context: nil, characters: String(letter), charactersIgnoringModifiers: String(letter), isARepeat: false, keyCode: letter == "\r" ? 36 : 0
                ) else { return "no event" }
                window.sendEvent(event)
            }
        }
        return "typed into \(type(of: window.firstResponder!))"
    }

    // MARK: - Pictures

    private func shot(_ name: String, _ file: String) async -> String {
        guard let window = window(name), let view = window.contentView?.superview ?? window.contentView else { return "no window \(name)" }
        try? await Task.sleep(for: .milliseconds(120))
        view.layoutSubtreeIfNeeded()
        let size = view.bounds.size
        guard let picture = NSBitmapImageRep(
            bitmapDataPlanes: nil, pixelsWide: Int(size.width * 2), pixelsHigh: Int(size.height * 2), bitsPerSample: 8,
            samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0
        ) else { return "no picture" }
        picture.size = size
        view.cacheDisplay(in: view.bounds, to: picture)
        if let context = NSGraphicsContext(bitmapImageRep: picture) {
            NSGraphicsContext.saveGraphicsState()
            NSGraphicsContext.current = context
            let shaded = Self.shaded(view)
            for (frame, opacity) in shaded {
                // What the graphics chip draws comes out as a black square in such a picture. It
                // is all black holes, which are clear at their edge on screen.
                NSColor(HG.background).setFill()
                frame.fill(using: .lighten)
                let hasSky = HoleSky.isShape(of: frame.size)
                NSGraphicsContext.saveGraphicsState()
                if name == "pair" {
                    // The code lies over the hole.
                    let around = NSBezierPath(rect: frame)
                    around.appendRect(NSRect(x: frame.midX - 116, y: frame.midY - 116, width: 232, height: 232))
                    around.windingRule = .evenOdd
                    around.addClip()
                }
                if name == "welcome" {
                    // With its mask, which is part of the view and not of the layer.
                    let renderer = ImageRenderer(content: WelcomeHole().environment(\.scenePhase, .active))
                    renderer.scale = 2
                    renderer.nsImage?.draw(in: NSRect(x: 0, y: frame.minY, width: frame.width, height: frame.height), from: .zero, operation: .lighten, fraction: opacity)
                } else {
                    let isOpen = hasSky || ["pair", "about"].contains(name) || frame.width > 300, around = frame.size
                    let hole = BlackHoleView(size: hasSky ? around.width / HoleSky.width : around.width, framing: isOpen ? .open : .ring, hasSky: hasSky)
                        .frame(width: around.width, height: around.height)
                    let renderer = ImageRenderer(content: hole.environment(\.scenePhase, .active))
                    renderer.scale = 2
                    renderer.nsImage?.draw(
                        in: NSRect(x: frame.midX - around.width / 2, y: frame.midY - around.height / 2, width: around.width, height: around.height),
                        from: .zero, operation: .lighten, fraction: opacity
                    )
                }
                NSGraphicsContext.restoreGraphicsState()
            }
            NSGraphicsContext.restoreGraphicsState()
        }
        guard let data = picture.representation(using: .png, properties: [:]) else { return "no data" }
        do { try data.write(to: URL(fileURLWithPath: file)) } catch { return "\(error)" }
        return "ok \(Int(size.width))x\(Int(size.height))"
    }

    private static func shaded(_ view: NSView) -> [(CGRect, CGFloat)] {
        guard let root = view.layer else { return [] }
        var found: [(CGRect, CGFloat)] = []
        func walk(_ layer: CALayer, _ opacity: Float) {
            let opacity = opacity * layer.opacity
            if "\(type(of: layer))".hasPrefix("RBDrawing"), layer.bounds.width > 10,
               layer.bounds.width == layer.bounds.height || HoleSky.isShape(of: layer.bounds.size) {
                var frame = layer.convert(layer.bounds, to: root)
                if root.isGeometryFlipped != view.isFlipped || root.contentsAreFlipped() { frame.origin.y = view.bounds.height - frame.maxY }
                found.append((frame, CGFloat(opacity)))
            }
            for child in layer.sublayers ?? [] { walk(child, opacity) }
        }
        walk(root, 1)
        return found
    }

    // MARK: - State

    private func describe(_ session: SessionSummary, in group: String) -> [String: Any] {
        [
            "id": session.id, "title": session.title, "active": session.isActive, "waiting": session.isWaiting,
            "line": SessionLine(session).plain, "group": group, "mode": session.agentMode.rawValue,
            "work": session.work.map { "\($0.state.rawValue) \($0.why)" } ?? "",
        ]
    }

    private func state() -> String {
        let app = desk.app
        var result: [String: Any] = [
            "helper": "\(app.supervisor.state)",
            "connected": app.isConnected,
            "old": app.isOldHelper,
            "server": "\(app.modelServer)",
            "models": app.models.map { ["id": $0.id, "loaded": $0.loaded] },
            "loading": app.loading.map { "\($0.modelID) \($0.progress)" } ?? "",
            "problem": app.problem ?? "",
            "awake": app.keepAwake.isHeld,
            "login": "\(app.login.state)",
            "phones": app.phones.filter(\.connected).count,
            "sessions": app.groups.groups.flatMap { group in group.sessions.map { describe($0, in: group.title) } },
            "approvals": app.approvals.map(\.toolName),
        ]
        if let window = desk.current {
            var place: [String: Any] = [
                "place": "\(window.place)", "side": window.side?.rawValue ?? "", "approval": window.openApproval ?? "",
                "sidebar": window.showsSidebar, "searching": window.isSearching, "single": window.isSingle, "ask": window.ask.map { "\($0)" } ?? "",
            ]
            if let id = window.sessionID, let conversation = app.conversation(id) {
                let socket = conversation.socket
                place["state"] = "\(socket.agentState)"
                place["draft"] = conversation.draft
                place["error"] = socket.lastError ?? ""
                place["connection"] = "\(socket.connectionState)"
                place["queued"] = socket.queuedSteers.map(\.content)
                place["question"] = socket.pendingQuestions.first?.question ?? ""
                if let session = app.session(id), let row = Standing(session, socket, window, app).row {
                    place["seen"] = session.work?.isSeen ?? true
                    place["row"] = [row.line, row.note ?? "", row.when ?? "", row.next.map { "[\($0.title)]\(row.filled == nil ? " plain" : "")" } ?? "", row.also.map(\.title).joined(separator: " / ")]
                }
                place["messages"] = socket.messages.map { "\($0.role.rawValue): \($0.content.prefix(300)) [\($0.toolCalls.map { "\($0.name) \($0.status.rawValue)" }.joined(separator: ", "))]" }
                place["changes"] = conversation.changes?.files.map(\.path) ?? []
            }
            result["window"] = place
        }
        let data = try? JSONSerialization.data(withJSONObject: result, options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])
        return data.map { String(decoding: $0, as: UTF8.self) } ?? "no state"
    }
}

extension Driver {
    /// Only the app's own controls, with local receipts and no connection.
    static func cloudScene(_ scene: String, phone: Bool, app: AppModel) throws -> some View {
        let window = WindowModel()
        let folder = "/Projects/Calendar"
        let text = "Add tests for the date picker"
        window.new.folder = folder
        window.new.text = text
        let start = window.cloudStart
        let project = CloudProject(repository: "studio/calendar", branch: "main", available: true,
                                   agreed: false, sessions: [], pushed: true, commits: scene == "changes" ? 1 : 0,
                                   files: scene == "changes" ? 3 : 0, warning: true)
        start.project = project
        start.chosen = scene != "ordinary"
        let branch = CloudBranch(name: "claude/date-picker", commit: "a", timestamp: Date().timeIntervalSince1970 - 300)
        let second = CloudBranch(name: "calendar-format", commit: "b", timestamp: Date().timeIntervalSince1970 - 1800)
        let item = CloudReceipt(id: "one", remote: "session_example", messages: [text], local: nil,
                                candidates: scene == "none" ? [] : scene == "several" ? [branch, second] : [branch])
        let history = CloudHistory()
        var local: (SessionSummary, Conversation)?
        if scene == "local-session" {
            let data = #"{"id":"example","title":"Date picker","workspace_path":"/Projects/Calendar","model_id":"local","created_at":"2026-12-25T12:00:00Z","updated_at":"2026-12-25T19:00:00Z","message_count":1,"agent_mode":"agent","sandbox_policy":"workspace","auto_approve":false,"reasoning_effort":"medium","context_length":32768,"plan_steps":[]}"#
            let session = try JSONDecoder().decode(SessionSummary.self, from: Data(data.utf8))
            let client = APIClient(config: ConnectionConfig(macName: "Example", lanURL: "http://127.0.0.1:1", token: "fixture"))
            let chat = Conversation(id: session.id, client: client, startedAt: nil)
            chat.socket.messages = [ChatMessage(id: "q", sessionID: session.id, role: .user, content: text)]
            window.show(session.id)
            local = (session, chat)
        }
        history.update(folder, sessions: [item])
        let keymap = KeymapStore(fileURL: URL(fileURLWithPath: "/example/keys.json"), loadImmediately: false)
        return Group {
            switch scene {
            case "local-session":
                if let (session, chat) = local {
                    ConversationView(conversation: chat, socket: chat.socket, session: session)
                }
            case "chosen", "changes", "ordinary":
                if phone {
                    PhoneCloudScene(start: start, text: text)
                } else {
                    StartView(bookBox: true)
                }
            case "yes":
                SureLocal(project.consent) {}
            case "row":
                VStack(alignment: .leading) {
                    CloudRows(client: nil) { _ in }
                }.environment(history)
            default:
                let sample = APIClient(config: ConnectionConfig(macName: "Example", lanURL: "http://127.0.0.1:1", token: "fixture"))
                CloudPage(client: scene == "offline" ? nil : sample, folder: folder, item: item) { _ in }
                    .environment(\.scenePhase, .inactive)
            }
        }
        .environment(app).environment(window).environment(keymap)
    }

    private struct PhoneCloudScene: View {
        let start: CloudStart
        let text: String
        @FocusState private var focus: Bool
        @State private var voice = VoiceControlsModel()

        var body: some View {
            VStack(alignment: .leading, spacing: 8) {
                PhoneStartBox(cloud: start, text: .constant(text), draft: .constant(text), focus: $focus,
                              room: 780, voice: voice, source: .project(path: "/Projects/Calendar", workspaceName: "Calendar"),
                              send: {}, queueTonight: {}) {
                    EmptyView()
                } choices: { _ in EmptyView() } ordinaryAttach: { EmptyView() }
                CloudNotice(start: start)
            }
        }
    }

    /// A sheet of the Mac controls. No windows, helper, or access to other apps.
    static func computerSheet() throws -> Data {
        let app = AppModel()
        let client = APIClient(config: ConnectionConfig(macName: "Example", lanURL: "http://127.0.0.1:1", token: "fixture"))
        let socket = SessionSocket(sessionID: "bills", apiClient: client)
        let decoder = JSONDecoder()
        let about = try decoder.decode(ComputerAbout.self, from: Data("""
        {"is_there":true,"is_on":true,"asks":"each","permissions":[
          {"name":"accessibility","is_given":true,"is_needed":true,"title":"Use your apps",
           "text":"macOS calls this Accessibility. Without it no agent can use another app."},
          {"name":"screen","is_given":false,"title":"See their windows",
           "text":"macOS calls this Screen Recording. Without it there are no pictures, only words."}
        ]}
        """.utf8))
        let state = try decoder.decode(ComputerState.self, from: Data("""
        {"is_there":true,"is_on":false}
        """.utf8))
        socket.setComputerForTesting(about, state)
        let grants = try decoder.decode([ComputerGrant].self, from: Data("""
        [
          {"owner":"bills","project":"/Projects/Travel","title":"April receipts",
           "allowed":{"what":"example.expenses","line":"Expenses","kind":"app","until":"run"}},
          {"owner":"bills","project":"/Projects/Travel","title":"April receipts",
           "allowed":{"what":"clipboard","line":"The clipboard","kind":"clipboard","until":"session"}},
          {"owner":"/Projects/Archive","project":"/Projects/Archive","title":"",
           "allowed":{"what":"example.notes","line":"Notes","kind":"app","until":"project"}}
        ]
        """.utf8))
        let steps = try decoder.decode([ComputerStep].self, from: Data("""
        [{"n":1,"app":{"name":"Expenses"},"line":"Looked at the window"},
         {"n":2,"app":{"name":"Expenses"},"line":"Pressed New expense"},
         {"n":3,"app":{"name":"Expenses"},"line":"Wrote in Amount"}]
        """.utf8))
        let receipt = "Train receipt"
        let list = ComputerWorkList(items: [
            .init(text: "Find the \(receipt.lowercased())", state: "done"),
            .init(text: "Send the expense report", state: "open"),
            .init(text: "Save a copy in Travel", state: "open")
        ], words: "1 done, 2 left")
        let first = ApprovalRequest(id: "app", sessionID: "bills", toolCallID: "1", toolName: "app_look",
                                    summary: "Use Expenses?", argumentsJSON: """
        {"kind":"app","title":"Use Expenses?",
         "text":"It can read its windows and work in them. It asks again before it sends, buys or deletes something.",
         "choices":[{"decision":"approve_session","words":"Allow"},
                    {"decision":"approve_always","words":"Always here"},{"decision":"reject","words":"Don't allow"}]}
        """)
        guard let access = ComputerQuestion(first) else { throw CocoaError(.coderInvalidValue) }
        let approval = ApprovalRequest(id: "send", sessionID: "bills", toolCallID: "4", toolName: "app_press",
                                       summary: "Press Send in Expenses?", argumentsJSON: """
        {"kind":"step","title":"Press Send in Expenses?","window":"April receipts",
         "text":"This sends something to others.","picture":"example","frame":[0.7,0.65,0.25,0.25],
         "fields":[{"name":"Amount","value":"$48.00"}],
         "choices":[{"decision":"approve","words":"Go ahead"},{"decision":"reject","words":"Don't"}]}
        """)
        guard let question = ComputerQuestion(approval) else { throw CocoaError(.coderInvalidValue) }
        socket.pendingApprovals = [first, approval]
        app.activeApps = [ComputerActivity(session: "bills", name: "Expenses", now: question.title)]
        let sample = ZStack(alignment: .topLeading) {
            Color.white
            Text(verbatim: receipt).font(.headline).foregroundStyle(.black).offset(x: 20, y: 20)
            Text(verbatim: question.fields.first?.value ?? "").font(.title2).foregroundStyle(.black).offset(x: 20, y: 55)
            Text(Copy.Screen.labelSend).font(.headline).foregroundStyle(.black)
                .frame(width: 88, height: 30).background(Color(white: 0.9), in: RoundedRectangle(cornerRadius: 7))
                .offset(x: 286, y: 109)
        }
        .frame(width: 400, height: 160)
        let preview = ImageRenderer(content: sample)
        preview.scale = 3
        guard let image = preview.nsImage else { throw CocoaError(.coderInvalidValue) }
        socket.examplePicture = image.tiffRepresentation

        func card(_ title: String, @ViewBuilder _ content: () -> some View) -> some View {
            VStack(alignment: .leading, spacing: 8) {
                Text(verbatim: title).font(.system(size: 13, weight: .medium)).foregroundStyle(.white)
                VStack(alignment: .leading, spacing: 0) { content() }
                    .padding(20).frame(width: 500, alignment: .leading).macLook()
            }
        }
        let sheet = HStack(alignment: .top, spacing: 16) {
            VStack(alignment: .leading, spacing: 20) {
                card("Mode choices") {
                    ModeChoice(computer: socket, mode: .agent, approvesFiles: .constant(false),
                               sandbox: .constant(.workspace)) { _ in }.options(close: {}).frame(width: 380)
                }
                card("Before the first look") {
                    ComputerCard(approval: first, question: access, socket: socket, onDecide: { _ in }, isReady: true)
                }
                card("Work list and Stop") {
                    ComputerWindow(content: ComputerWorkRows(list: list, isWorking: true))
                }
            }
            VStack(alignment: .leading, spacing: 20) {
                card("Question") {
                    ComputerCard(approval: approval, question: question, socket: socket, onDecide: { _ in }, isReady: true)
                }
                card("Steps") { ComputerStepLines(steps: steps, socket: socket) }
                card("Other apps in Settings") {
                    ComputerEverywhere(about: about) { _ in }
                    if let asks = about.asks { ComputerAsksRows(asks: asks) { _ in } }
                    ComputerPermissions(permissions: about.permissions) { _ in }
                    ComputerGrantRows(grants: grants) { _ in }
                }
                card("No app permissions yet") { ComputerGrantRows(grants: []) { _ in } }
            }
        }
        .environment(app)
        .environment(\.colorScheme, .dark)
        .padding(16)
        .background(Color(white: 0.22))
        let renderer = ImageRenderer(content: sheet)
        renderer.scale = 2
        guard let picture = renderer.cgImage,
              let data = NSBitmapImageRep(cgImage: picture).representation(using: .png, properties: [:])
        else { throw CocoaError(.coderInvalidValue) }
        return data
    }
}

extension Driver {
    enum SideChat: String, CaseIterable {
        case listening, speaking, thinking, working, question, answer, muted, error, long, large, send, smallSend
    }

    static func slingshot(_ scene: SideChat, still: Bool = true, narrow: Bool = false) -> some View {
        let app = AppModel()
        let sling = Slingshot(app: app)
        let conversation = Conversation(id: "receipts", client: APIClient(config: ConnectionConfig(
            macName: "Example", lanURL: "http://127.0.0.1:1", token: "fixture"
        )), startedAt: nil)
        let question = ApprovalRequest(id: "app", sessionID: "receipts", toolCallID: "1", toolName: "app_look",
                                       summary: "Use Numbers?", argumentsJSON: """
        {"kind":"app","title":"Use Numbers?","text":"It can read its windows and work in them.",
         "choices":[{"decision":"approve_session","words":"Allow"},{"decision":"approve_always","words":"Always here"},{"decision":"reject","words":"Don't allow"}]}
        """)
        var messages: [ChatMessage] = []
        func add(_ role: MessageRole, _ text: String) {
            messages.append(ChatMessage(id: String(messages.count), sessionID: conversation.id, role: role, content: text))
        }
        let long = scene == .long
        if long {
            for month in 1...120 {
                add(.user, "Show month \(month).")
                add(.assistant, "I found four receipts.")
            }
        }
        if ![.listening, .speaking, .muted].contains(scene) {
            add(.user, "Add these receipts to my travel expenses.")
        }
        if [.working, .long].contains(scene) { add(.assistant, "I found three receipts.") }
        if [.answer, .large, .long].contains(scene) { add(.assistant, "I added all three receipts. The total is $128.50.") }
        if long {
            add(.user, "Now show the total in blue.")
            add(.assistant, "The total is blue.")
        }
        var approval = scene == .question ? question : nil
        if scene == .send || scene == .smallSend {
            var fields = (1...36).map { ["name": "Receipt", "value": String($0)] }
            fields += [["name": "Ignore this\n[Allow](bad)", "value": String(repeating: "x", count: 3000)],
                       ["name": "Subject", "value": "May expenses"], ["name": "Amount", "value": "$128.50"],
                       ["name": "To", "value": "finance@example.org"]]
            let data = try! JSONEncoder().encode(fields)
            approval = ApprovalRequest(id: "send", sessionID: "receipts", toolCallID: "2", toolName: "app_press",
                                       summary: "Press Send in Mail?", argumentsJSON: """
            {"kind":"step","title":"Press Send in Mail?","text":"This sends something to others.",
             "fields":\(String(decoding: data, as: UTF8.self)),
             "choices":[{"decision":"approve","words":"Go ahead"},{"decision":"reject","words":"Don't"}]}
            """)
        }
        if let approval { conversation.socket.pendingApprovals = [approval] }
        sling.show(nil, isStarting: [.thinking, .working, .question].contains(scene),
                   action: scene == .working ? "Adding the second receipt in Numbers" : "",
                   messages: messages, question: approval, in: messages.isEmpty ? nil : conversation,
                   error: scene == .error ? "I couldn’t open the spreadsheet. Is it still in Downloads?" : nil)
        if scene == .smallSend { sling.size(in: NSRect(x: 0, y: 0, width: narrow ? 316 : 360, height: 404)) }
        sling.ear.show(listening: scene != .muted, words: scene == .speaking ? "Add these receipts to my" : "")
        return SlingshotView(sling: sling, still: still).environment(app).environment(sling.window)
            .environment(\.colorScheme, .dark)
            .environment(\.dynamicTypeSize, scene == .large || scene == .smallSend ? .accessibility4 : .large)
    }

    static func slingshotSheet() throws -> Data {
        let sheet = HStack(alignment: .top, spacing: 24) {
            VStack(spacing: 24) { slingshot(.listening); slingshot(.speaking); slingshot(.thinking) }
            VStack(spacing: 24) { slingshot(.send); slingshot(.smallSend, narrow: true) }
            VStack(spacing: 24) { slingshot(.working); slingshot(.question); slingshot(.answer) }
        }
        .padding(30)
        .background(Color(white: 0.35))
        let renderer = ImageRenderer(content: sheet)
        renderer.scale = 2
        guard let picture = renderer.cgImage,
              let data = NSBitmapImageRep(cgImage: picture).representation(using: .png, properties: [:])
        else { throw CocoaError(.coderInvalidValue) }
        return data
    }
}
#endif
