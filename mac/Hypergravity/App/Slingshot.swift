import AppKit
import Combine
import Observation
import SwiftUI

/// One conversation from the shortcut until Stop. The screen and microphone have shorter lives.
@MainActor @Observable
final class Slingshot {
    let app: AppModel
    let window = WindowModel()
    let ear: SlingshotEar
    let session: SlingshotSession
    var text = ""
    private(set) var drafts: [String] = []
    var worker: Worker?
    var effort = ReasoningEffort.low
    var context = 0
    var isFast = false
    var about: ComputerAbout?
    var notice: String?
    private(set) var active = false
    private(set) var asleep = false
    private(set) var locked = false
    private(set) var offline = false
    private(set) var conversation: Conversation?
    private(set) var wantsMic = false
    private(set) var approval: ApprovalRequest?
    private(set) var hasQuestion = false
    private(set) var messages: [ChatMessage] = []
    private(set) var working = false
    private(set) var action = ""
    private(set) var thinking = ""
    private(set) var failure: String?
    private(set) var maxHeight: CGFloat = 560
    private(set) var width: CGFloat = 340

    @ObservationIgnored private let preparation = MessagePreparation()
    @ObservationIgnored private var readyID = UUID().uuidString
    @ObservationIgnored private var pointedAt = ""
    @ObservationIgnored private let reader = SlingshotReader()
    @ObservationIgnored private let playback: SpeechPlayback
    @ObservationIgnored private var watching = false
    @ObservationIgnored private let readyClient: (any ReadyClient)?
    @ObservationIgnored private let openPermission: @MainActor (String) -> Void
    @ObservationIgnored private let openMain: @MainActor () -> Void
    @ObservationIgnored var chatTarget: @MainActor () -> ChatTarget? = { Desk.shared.slingshotTarget() }
    @ObservationIgnored private let now: () -> TimeInterval
    @ObservationIgnored private var replyDeadline: TimeInterval = 0
    private(set) var waitingForChat: String?
    private(set) var sendingToChat: Task<Void, Never>?
    @ObservationIgnored private var needsNamedClose = false
    @ObservationIgnored private var looking: Task<Void, Never>?
    @ObservationIgnored private var observing: AnyCancellable?
    @ObservationIgnored private var activeObserver: AnyCancellable?
    @ObservationIgnored private var focusObserver: AnyCancellable?
    @ObservationIgnored private var foreground: pid_t?
    @ObservationIgnored private var previous: pid_t?
    @ObservationIgnored private var panel: SlingshotPanel?
    @ObservationIgnored private var spokenApproval: ApprovalRequest?
    @ObservationIgnored private var approvalSince = ContinuousClock.now
    @ObservationIgnored private var lastRun: LastRun?
    @ObservationIgnored private var confirmed = false
    @ObservationIgnored private var reconnecting = false
    @ObservationIgnored private var wasConnected = false
    @ObservationIgnored private var keyMonitors: [Any] = []
    @ObservationIgnored private var escapes = SlingshotEscape()
    @ObservationIgnored private lazy var key = HotKey(onRelease: {}) { [weak self] in self?.toggle() }
    @ObservationIgnored private lazy var stopKey = HotKey(onRelease: {}) { [weak self] in self?.stop() }

    init(
        app: AppModel, input: SlingshotInput? = nil, service: SlingshotService? = nil, playback: SpeechPlayback? = nil,
        readyClient: (any ReadyClient)? = nil, openPermission: (@MainActor (String) -> Void)? = nil,
        openMain: (@MainActor () -> Void)? = nil,
        now: @escaping () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }
    ) {
        self.app = app
        self.now = now
        self.readyClient = readyClient
        self.openPermission = openPermission ?? { Outside.openComputerPermission($0) }
        self.openMain = openMain ?? { Desk.shared.returnToApp() }
        self.playback = playback ?? .shared
        ear = SlingshotEar(input: input ?? SpeechInput(), now: now)
        session = SlingshotSession(service: service ?? app)
        #if !HG_TESTING
        // Warm the vocabulary before the first shortcut, off the input path.
        if app.preferences.hasSlingshot && app.preferences.listensSlingshot { Self.refreshApplicationNames() }
        #endif
        reader.connect(ear)
        ear.dictionaryProvider = { [weak self] in self?.buildLiveDictionary() ?? .empty }
        ear.voiceProcessingProvider = { [weak self] in self?.app.preferences.readsSlingshot ?? true }
        ear.began = { [weak self] in self?.firstWord() }
        ear.sent = { [weak self] in self?.heard($0) }
        ear.stopped = { [weak self] end in
            if end { self?.stop() } else { self?.stopTask() }
        }
        session.attached = { [weak self] id in self?.attach(id) }
        ear.interrupted = { [weak self] words in self?.keepDraft(words) }
        session.unsent = { [weak self] words, _ in
            guard let self, active else { return }
            if text.isEmpty { text = words }
            else { keepDraft(words) }
        }
        session.willSend = { [weak self] in
            guard let self else { return }
            preparation.close()
            reader.begin(after: conversation?.socket.messages.last?.id)
        }
    }

    var paused: Bool { locked || asleep || offline || reconnecting }
    var missing: ComputerPermission? { about?.permissions.first { $0.isNeeded && !$0.isGiven } }
    var isOff: Bool { about.map { !$0.isThere || $0.isOn == false } ?? false }
    var ready: Bool { active && !paused && !isOff && missing == nil }
    var isWorking: Bool { working || session.sending || !session.pending.isEmpty }
    var isStrict: Bool { app.preferences.slingshotStrict }
    var isMuted: Bool { !app.preferences.readsSlingshot }

    enum Setup: Equatable {
        case choose, checking, loading(ModelInfo)
    }

    var setup: Setup? {
        guard ready, session.id == nil, conversation == nil, !isWorking, app.hasOverview else { return nil }
        let choice = worker ?? app.suggestedWorker
        let models = app.chooserModels
        if let choice, AppModel.isWorkerStartable(choice, models: models, agents: app.agents) { return nil }
        if let model = models.first(where: { $0.state == .loading && (choice == nil || $0.id == choice?.modelID) }) {
            return .loading(model)
        }
        return app.agents.contains(where: { $0.state == .checking }) ? .checking : .choose
    }

    func follow() {
        let choice = withObservationTracking {
            app.preferences.hasSlingshot ? app.preferences.slingshotKey : nil
        } onChange: { [weak self] in
            Task { @MainActor in self?.follow() }
        }
        app.stopSlingshot = { [weak self] in self?.stop() }
        if choice == nil { stop() }
        #if !HG_TESTING
        if !key.set(choice) { app.problem = Copy.Screen.labelAnotherAppUsesChooseAnotherShortcutFor(choice?.text ?? Copy.Slingshot.name) }
        #endif
    }

    func toggle() {
        if active { stop() } else { open() }
    }

    func open() {
        guard !active, !locked, !asleep, !app.isTestingDictation else { return }
        if let other = NSWorkspace.shared.frontmostApplication, other != .current {
            pointedAt = other.bundleIdentifier ?? ""
        }
        begin(connected: app.isConnected)
        #if !HG_TESTING
        let panel = panel ?? makePanel()
        self.panel = panel
        place(panel)
        panel.orderFrontRegardless()
        observeKeys()
        #endif
        watchHelper()
    }

    /// Also used by tests, without creating or ordering a window.
    func begin(connected: Bool) {
        guard !active else { return }
        active = true
        app.slingshotIsOn = true
        offline = !connected
        wantsMic = app.preferences.listensSlingshot
        #if !HG_TESTING
        Self.refreshApplicationNames()
        #endif
        readyID = UUID().uuidString
        notice = nil
        session.problem = nil
        observeActive()
        if connected { prepareInput() }
    }

    private func observeActive() {
        guard activeObserver == nil else { return }
        #if !HG_TESTING
        let workspace = NSWorkspace.shared
        if let front = workspace.frontmostApplication { focused(front.processIdentifier) }
        focusObserver = workspace.notificationCenter.publisher(for: NSWorkspace.didActivateApplicationNotification)
            .sink { [weak self] event in
                guard let app = event.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication,
                      app.activationPolicy == .regular else { return }
                self?.focused(app.processIdentifier)
            }
        #endif
        activeObserver = NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)
            .sink { [weak self] _ in
                Task { @MainActor [weak self] in
                    guard let self, active, !paused, ready, wantsMic, let error = ear.error,
                          error.recoveryAction == .openSettings else { return }
                    await ear.recover()
                }
            }
    }

    /// Only the immediately preceding app counts. Opening a tab does not change apps.
    func focused(_ pid: pid_t) {
        guard active, pid != foreground else { return }
        if pid != ProcessInfo.processInfo.processIdentifier {
            needsNamedClose = false
            if waitingForChat != nil { replyDeadline = 0 }
        }
        previous = foreground
        foreground = pid
    }

    private func forgetFocus() {
        focusObserver = nil
        previous = nil
        foreground = nil
        needsNamedClose = false
    }

    private func watchHelper() {
        guard active, !watching else { return }
        watching = true
        let connected = withObservationTracking {
            if !app.preferences.readsSlingshot { reader.cancel() }
            return app.isConnected
        } onChange: { [weak self] in
            Task { @MainActor in
                self?.watching = false
                self?.watchHelper()
            }
        }
        helper(connected: connected)
    }

    func helper(connected: Bool) {
        guard active, connected == offline else { return }
        offline = !connected
        if offline {
            suspend()
            detach()
        } else {
            notice = Copy.Slingshot.connected
            if let id = session.id { attach(id) }
            if !paused { prepareInput() }
        }
    }

    func screen(locked: Bool? = nil, asleep: Bool? = nil) {
        let wasPaused = paused
        if let locked { self.locked = locked }
        if let asleep { self.asleep = asleep }
        guard active, paused != wasPaused else { return }
        if paused {
            suspend()
        } else {
            notice = Copy.Slingshot.resumed
            prepareInput()
        }
    }

    private func suspend() {
        clearSteering()
        looking?.cancel()
        activeObserver = nil
        forgetFocus()
        preparation.close()
        reader.forget()
        if !locked && !asleep { keepDraft(ear.partial) }
        ear.stop()
        confirmed = false
        approval = nil
        spokenApproval = nil
        hasQuestion = false
        session.halt(release: true)
        working = false
        action = ""
        thinking = ""
    }

    private func prepareInput() {
        guard active, !paused else { return }
        observeActive()
        if app.client == nil || about != nil {
            if wantsMic && ready { ear.start() }
            prepare()
        }
        guard app.client != nil else { return }
        looking?.cancel()
        looking = Task { [weak self] in await self?.lookUntilReady() }
    }

    private func lookUntilReady() async {
        var pollError: String?
        while active, !paused, !Task.isCancelled {
            let wasReady = about != nil && ready
            do {
                let found = try await app.client?.fetchComputerAbout(need: "accessibility")
                guard !Task.isCancelled, active, !paused else { return }
                about = found
                if pollError != nil && session.problem == pollError {
                    session.problem = nil
                }
                pollError = nil
                if ready {
                    if !wasReady && session.id == nil && !session.sending {
                        session.problem = nil
                    }
                    if wantsMic && !ear.isOn && ear.error == nil { ear.start() }
                    prepare()
                    return
                }
                preparation.close()
                ear.stop()
            } catch {
                if !Task.isCancelled {
                    pollError = error.localizedDescription
                    session.problem = pollError
                }
            }
            try? await Task.sleep(for: .seconds(1))
        }
    }

    func allow(_ permission: ComputerPermission) {
        session.problem = nil
        Task {
            do {
                let found = try await app.client?.askForComputerPermission(permission.name)
                if let found { about = found }
                guard active else { return }
                let given = (found ?? about)?.permissions.contains { $0.name == permission.name && $0.isGiven } == true
                if !given { openPermission(permission.name) }
            } catch {
                session.problem = error.localizedDescription
            }
        }
    }

    func toggleMic() {
        guard ready else { return }
        wantsMic = !ear.isOn
        if wantsMic { ear.start() } else { ear.stop() }
    }

    func toggleMute() {
        app.preferences.readsSlingshot.toggle()
        if !app.preferences.readsSlingshot { reader.cancel() }
        if ear.isOn, ear.partial.isEmpty { ear.refreshAudioMode() }
    }

    func toggleStrict() {
        app.preferences.slingshotStrict.toggle()
        let strict = app.preferences.slingshotStrict
        session.updateStrict(strict)
    }

    private static var installedNames: [String] = []
    private static var refreshed: ContinuousClock.Instant?

    /// The first utterance must never wait for disk I/O. Running apps are available
    /// immediately. A later microphone start can use the rest of the installed apps.
    private static func refreshApplicationNames() {
        if let refreshed, ContinuousClock.now - refreshed < .seconds(600) { return }
        refreshed = .now
        Task {
            installedNames = await Task.detached(priority: .utility) {
                applicationNames(in: ["/Applications", NSHomeDirectory() + "/Applications", "/System/Applications"])
            }.value
        }
    }

    nonisolated static func applicationNames(in roots: [String]) -> [String] {
        let fm = FileManager.default
        var names: [String] = []
        for root in roots {
            let folder = URL(fileURLWithPath: root, isDirectory: true)
            let keys: Set<URLResourceKey> = [.isDirectoryKey, .isSymbolicLinkKey]
            let entries = (try? fm.contentsOfDirectory(at: folder, includingPropertiesForKeys: Array(keys),
                                                      options: [.skipsHiddenFiles])) ?? []
            for entry in entries {
                if entry.pathExtension.lowercased() == "app" {
                    names.append(entry.deletingPathExtension().lastPathComponent)
                } else if let values = try? entry.resourceValues(forKeys: keys),
                          values.isDirectory == true, values.isSymbolicLink == false,
                          let nested = try? fm.contentsOfDirectory(at: entry, includingPropertiesForKeys: nil,
                                                                  options: [.skipsHiddenFiles]) {
                    for child in nested where child.pathExtension.lowercased() == "app" {
                        names.append(child.deletingPathExtension().lastPathComponent)
                    }
                }
            }
        }
        return names.sorted()
    }

    /// Include familiar short names only for matching apps on this Mac.
    nonisolated static func spokenNames(for name: String) -> [String] {
        for prefix in ["Google ", "Claude ", "Apple ", "Microsoft ", "Adobe "] where name.hasPrefix(prefix) {
            let short = String(name.dropFirst(prefix.count))
            if !short.isEmpty, !short.contains(" ") { return [name, short] }
        }
        return [name]
    }

    /// Contextual vocabulary of running/installed apps and recent workspaces for on-device recognition.
    func buildLiveDictionary() -> DictationDictionary {
        var terms: [String] = ["Hypergravity", "Slingshot"]
        var seen = Set(terms.map { $0.lowercased() })
        func add(_ raw: String?) {
            guard let raw else { return }
            let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            guard trimmed.count >= 2, trimmed.count <= 60, seen.insert(trimmed.lowercased()).inserted else { return }
            terms.append(trimmed)
        }
        #if !HG_TESTING
        for running in NSWorkspace.shared.runningApplications where running.activationPolicy == .regular {
            add(running.localizedName)
            if let name = running.bundleURL?.deletingPathExtension().lastPathComponent {
                for word in Self.spokenNames(for: name) { add(word) }
            }
        }
        #endif
        for item in app.sessions.prefix(24) {
            add(URL(fileURLWithPath: item.effectiveProjectPath).lastPathComponent)
        }
        for name in Self.installedNames {
            if terms.count >= DictationDictionary.speechAnalyzerLimit { break }
            for word in Self.spokenNames(for: name) { add(word) }
        }
        return DictationDictionary(terms: Array(terms.prefix(DictationDictionary.speechAnalyzerLimit)))
    }

    func recoverMic() {
        guard ready, let error = ear.error else { return }
        if error.recoveryAction == .openSettings { return VoiceSystem.openPrivacySettings(for: error) }
        Task { if ready && wantsMic { await ear.recover() } }
    }

    private func firstWord() {
        reader.interrupt()
        spokenApproval = approval
        if !SlingshotPause.isStop(SlingshotPause.words(ear.partial), language: AppLanguage.current) {
            prepare(speaking: true)
        }
    }

    var coming: ComingMessage? {
        var message = ComingMessage(
            worker: worker ?? app.suggestedWorker, folder: WithoutProject.folder, mode: .auto, effort: effort,
            contextLength: context, readyID: app.status?.startsAgentsEarly == true ? readyID : nil, fast: isFast
        )
        message?.live = true
        return message
    }

    func prepare(speaking: Bool = false) {
        guard ready, waitingForChat == nil, sendingToChat == nil, session.id == nil, !session.sending else { return }
        preparation.tell(coming, text: text, speaking: speaking, client: readyClient ?? app.client)
    }

    private func keepDraft(_ words: String) {
        guard active, !words.isEmpty, words != text, !drafts.contains(words) else { return }
        drafts.append(words)
    }

    private func heard(_ words: String) {
        guard ready else { keepDraft(words); return }
        if approval != nil || spokenApproval != nil || hasQuestion {
            guard !ear.requiresManualApproval, let shown = approval, shown == spokenApproval, let question = ComputerQuestion(shown),
                  let choice = Self.spokenDecision(words, question: question, language: AppLanguage.current) else {
                keepDraft(words)
                notice = Copy.Slingshot.choose
                return
            }
            decide(shown, choice)
            return
        }
        send(words, speech: ear.speechEnd)
    }

    static func spokenDecision(_ words: String, question: ComputerQuestion, language: String) -> ApprovalDecision? {
        guard question.kind == .app, let list = Copy.Slingshot.spoken[language],
              !words.contains("?"), !words.contains("？") else { return nil }
        let answer = SlingshotPause.words(words)
        guard answer == list.yes || answer == list.no else { return nil }
        let yes: ApprovalDecision = question.choices.contains { $0.decision == .approve } ? .approve : .approveSession
        let choice: ApprovalDecision = answer == list.no ? .reject : yes
        return question.choices.contains { $0.decision == choice } ? choice : nil
    }

    func decide(_ shown: ApprovalRequest, _ choice: ApprovalDecision) {
        guard ready, approval == shown, ContinuousClock.now - approvalSince >= ApprovalGuard.delay,
              let socket = conversation?.socket, ComputerStanding(shown: shown, pending: socket.pendingApprovals) == .open,
              ComputerQuestion(shown)?.choices.contains(where: { $0.decision == choice }) == true else { return }
        reader.interrupt()
        notice = nil
        Task {
            guard ready, approval == shown else { return }
            if !(await app.decide(shown, choice)) { session.problem = app.problem ?? socket.problem }
        }
    }

    /// Keep a correction separate from a request that failed while it was being typed.
    func openDraft(_ words: String) {
        guard let index = drafts.firstIndex(of: words) else { return }
        drafts.remove(at: index)
        if !text.isEmpty && text != words && !drafts.contains(text) { drafts.insert(text, at: index) }
        text = words
    }

    func dismissDraft(_ words: String) { drafts.removeAll { $0 == words } }

    var canSend: Bool {
        ready && approval == nil && !hasQuestion && !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    func submit() {
        guard ready else { return }
        let words = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if let approval, text.isEmpty, let choice = ComputerQuestion(approval)?.choices.first(where: \.isFilled) {
            decide(approval, choice.decision)
            return
        }
        guard !words.isEmpty else { return }
        let command = SlingshotPause.words(words)
        if SlingshotPause.endsSession(command) {
            stop()
            return
        }
        if isWorking, SlingshotPause.isStop(command, language: AppLanguage.current, spoken: false) {
            text = ""
            stopTask()
            return
        }
        if approval != nil || hasQuestion {
            notice = Copy.Slingshot.choose
            return
        }
        text = ""
        send(words)
    }

    /// An explicit request for our own window can be handled locally. Keep punctuation
    /// so a question, correction, second task or browser destination never matches.
    nonisolated static func opensMainWindow(_ text: String) -> Bool {
        guard text.utf8.count <= 160, text.rangeOfCharacter(from: .newlines) == nil else { return false }
        let words = text.lowercased().split(whereSeparator: \.isWhitespace).joined(separator: " ")
        let app = #"(?:the |my )?hyper[ -]?gravity(?: (?:app|application|window))?"#
        let verb = #"(?:(?:go|switch|jump|take me|bring me|return)(?: back)? to|back to|open(?: up)?|launch|show(?: me)?|focus(?: on)?|activate|bring up|pull up|restore)"#
        let target = #"(?:\#(verb) \#(app)|(?:bring|put) \#(app) (?:back )?(?:up|to (?:the )?front|in front))"#
        let command = #"^(?:(?:hey|okay|ok|please|just),? )?\#(target)(?:,? (?:please|now|for me))?[.!]?$"#
        return words.range(of: command, options: .regularExpression) != nil
    }

    /// Spoken punctuation and a missing "to" are common across recognition segments.
    /// Require the exact product name, never a fuzzy match against browser contents.
    private func spokenReturn(_ text: String) -> Bool {
        guard text.utf8.count <= 180, text.rangeOfCharacter(from: .newlines) == nil else { return false }
        let words = SlingshotPause.words(text)
        if ["go back", "switch back", "take me back", "go back to the previous app",
            "go back to the last app", "go back to where we were"].contains(words) {
            return previous == ProcessInfo.processInfo.processIdentifier || needsNamedClose
        }
        guard words.contains("gravity") else { return false }
        // Speech sometimes splits our name into "high gravity". Only correct
        // that in a return request when we really were the previous app.
        if previous == ProcessInfo.processInfo.processIdentifier,
           words.range(of: #"^(go|switch|take me|bring me) back to (the )?high gravity( app)?$"#,
                       options: .regularExpression) != nil { return true }
        let prefix = #"(?:hey|sling ?shot|please|just|ok|okay|now|no|actually|i meant?|(?:can|could|would|will) you|i (?:want|need) (?:you )?to)"#
        let verb = #"(?:(?:go|switch|take me|bring me|jump|get me|return)(?: back)? to|(?:go |switch |take me |bring me )?back|(?:the|go) bat|open|show me)"#
        let tail = #"(?:where (?:we|i|you|it) (?:just )?(?:was|were)|for me|please|now|thanks)"#
        let command = #"^(?:\#(prefix) ){0,3}(?:\#(verb) )?(?:the |my )?hyper ?gravity(?: (?:app|application|window))?(?: \#(tail))?$"#
        return words.range(of: command, options: .regularExpression) != nil
    }

    /// A local return is invisible to the helper. Never let "close it" target the
    /// last app the helper opened before that return.
    private static func unnamedClose(_ text: String) -> Bool {
        guard text.utf8.count <= 160 else { return false }
        let prefix = #"(?:hey|hi|ok|okay|please|just|go ahead and|(?:can|could|would|will) you|i (?:want|need) you to|let s|lets|first)"#
        let recent = #"the (?:last (?:one|app)(?: (?:i|you|we) (?:just )?opened)?|(?:one|app) (?:i|you|we) (?:just )?opened)"#
        let close = #"(?:close|quit|exit)(?: (?:it|that|that one|that app|this|this one|this app|the app|\#(recent)))?"#
        let command = #"^(?:\#(prefix) )*\#(close)(?: (?:please|for me|right now|now|thanks|thank you))*$"#
        return SlingshotPause.words(text).range(of: command, options: .regularExpression) != nil
    }

    struct ChatTarget {
        let id: String
        let title: String
        let deliver: @MainActor (String) async -> Bool
    }

    /// Match a command prefix only. Preserve the original spelling and punctuation of the payload.
    nonisolated static func chatCommand(_ text: String) -> String? {
        let prefix = #"(?i)^(?:(?:hey[, ]+)?sling ?shot[, ]+)?(?:(?:can|could|would|will) you |please )?(?:steer|message|tell|ask|send (?:a message |this )?to) (?:the |this |my |current |the current |the open )?(?:hyper[ -]?gravity )?(?:chat|session|conversation|agent)\b"#
        let input = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let match = input.range(of: prefix, options: .regularExpression) else { return nil }
        let tail = String(input[match.upperBound...]).trimmingCharacters(in: .whitespacesAndNewlines)
        if tail.isEmpty || [".", "?", "!"].contains(tail) { return "" }
        // Leave explicit references to another application's chat with that application.
        if tail.range(of: #"(?i)^(?:in|on|inside|from) (?!hyper[ -]?gravity\b)"#, options: .regularExpression) != nil { return nil }
        let stripped = tail.replacingOccurrences(
            of: #"(?i)^(?:(?:in|on|inside|from) hyper[ -]?gravity\b\s*)?(?:[:,.!\-]\s*)?(?:(?:and )?(?:say|tell (?:it|them)|to|saying|with)[: ,]+)?"#,
            with: "", options: .regularExpression)
        return stripped.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private func clearSteering() {
        waitingForChat = nil
        sendingToChat?.cancel()
        sendingToChat = nil
    }

    private func steerChat(_ words: String) -> Bool {
        let command = Self.chatCommand(words)
        guard command != nil || waitingForChat != nil else { return false }
        preparation.close()
        pointedAt = ""
        confirmed = false
        if session.live || session.sending { session.halt(release: true) }
        working = false
        action = ""
        thinking = ""
        let expected = waitingForChat
        waitingForChat = nil
        if expected != nil && ["cancel", "never mind", "nevermind"].contains(SlingshotPause.words(words)) {
            return true
        }
        let payload = expected == nil ? (command ?? words) : words
        guard let target = chatTarget(), target.id != session.id,
              expected == nil || (expected == target.id && now() < replyDeadline) else {
            if expected == nil { openMain() }
            if !payload.isEmpty { keepDraft(payload) }
            notice = Copy.Slingshot.selectSession
            return true
        }
        guard sendingToChat == nil else {
            keepDraft(payload)
            notice = Copy.Slingshot.checkSession
            return true
        }
        openMain()
        if payload.isEmpty || command == "" {
            replyDeadline = now() + 45
            waitingForChat = target.id
            notice = Copy.Slingshot.askSession(target.title)
            return true
        }
        notice = Copy.Slingshot.sendingSession(target.title)
        sendingToChat = Task { [weak self] in
            guard let self, !Task.isCancelled else { return }
            let canSend = ready && chatTarget()?.id == target.id
            var delivered = false
            if canSend { delivered = await target.deliver(payload) }
            guard !Task.isCancelled else { return }
            sendingToChat = nil
            if delivered {
                notice = Copy.Slingshot.sentSession(target.title)
            } else {
                keepDraft(payload)
                notice = Copy.Slingshot.checkSession
            }
        }
        return true
    }

    private func send(_ words: String, speech: TimeInterval? = nil) {
        guard ready else { return }
        reader.cancel()
        notice = nil
        failure = nil
        if Self.opensMainWindow(words) || (speech != nil && spokenReturn(words)) {
            preparation.close()
            pointedAt = ""
            clearSteering()
            // Revoke the old target even if Chrome's first turn is still starting.
            // Keep this conversation available for the next explicit request.
            confirmed = false
            if session.live || session.sending { session.halt(release: true) }
            working = false
            action = ""
            thinking = ""
            needsNamedClose = true
            openMain()
            return
        }
        if steerChat(words) { return }
        if needsNamedClose && Self.unnamedClose(words) {
            preparation.close()
            notice = Copy.Slingshot.nameAppToClose
            return
        }
        needsNamedClose = false
        preparation.sendingMessage()
        var new = NewSession()
        new.text = words
        new.folder = WithoutProject.folder
        new.worker = worker
        new.effort = effort
        new.contextLength = context
        new.isFast = isFast
        new.mode = .auto
        session.submit(new, readyID: readyID, front: session.id == nil ? pointedAt : "", working: working, speech: speech,
                       after: messages.last(where: \.isFromPerson)?.id)
        pointedAt = ""
    }

    private func attach(_ id: String) {
        guard active, let conversation = app.conversation(id) else { return }
        detach()
        app.hold(conversation)
        observe(conversation)
    }

    func observe(_ conversation: Conversation) {
        self.conversation = conversation
        let socket = conversation.socket
        lastRun = socket.lastRun
        observing = socket.objectWillChange.sink { [weak self, weak socket] _ in
            Task { @MainActor in
                guard let self, let socket, self.conversation?.socket === socket else { return }
                self.refresh(socket)
            }
        }
        refresh(socket)
    }

    private func detach() {
        observing = nil
        if let conversation { app.letGo(conversation) }
        conversation = nil
        reconnecting = false
        wasConnected = false
        confirmed = false
    }

    private func refresh(_ socket: SessionSocket) {
        guard active, !offline else { return }
        if socket.connectionState.isConnected {
            wasConnected = true
            if reconnecting {
                reconnecting = false
                notice = Copy.Slingshot.connected
                if !paused { prepareInput() }
            }
        } else if wasConnected {
            wasConnected = false
            reconnecting = true
            suspend()
            notice = Copy.Slingshot.disconnected
            return
        }
        guard !paused else { return }
        if session.live || session.sending, socket.computer.state?.live == true { confirmed = true }
        if confirmed, socket.computer.state?.live == false { return stop() }

        let last = socket.messages.last
        let assistant = socket.messages.last(where: { $0.role == .assistant })
        working = socket.agentState.isActive
        if working { lastRun = nil }
        action = working ? socket.computer.state?.now ?? "" : ""
        thinking = working && action.isEmpty ? Self.thinkingLine(for: assistant, socket: socket) : ""
        messages = socket.messages
        session.shown(messages)
        failure = socket.problem ?? (socket.lastRun?.outcome == .error ? socket.lastRun?.detail : nil)
        if failure != nil { reader.cancel() }
        let enabled = app.preferences.readsSlingshot
        if let last, working {
            reader.update(last, in: socket.sessionID, enabled: enabled, playback: playback)
        } else if let last, let run = socket.lastRun, run != lastRun, last.role == .assistant {
            lastRun = run
            reader.ended(run.outcome, answer: last, in: socket.sessionID, enabled: enabled, playback: playback)
        }
        hasQuestion = !socket.pendingQuestions.isEmpty
        let pending = socket.pendingApprovals.first
        if approval != pending {
            approval = pending
            approvalSince = .now
            notice = nil
            if enabled, let pending, let question = ComputerQuestion(pending) {
                reader.question([question.title, question.text].joined(separator: " "), in: socket.sessionID, playback: playback)
            }
        }
    }

    func stopTask() {
        guard active else { return }
        preparation.close()
        reader.cancel()
        session.halt(release: false)
        clearSteering()
        notice = nil
    }

    func stop() {
        guard active else { return }
        clearSteering()
        active = false
        app.slingshotIsOn = false
        looking?.cancel()
        activeObserver = nil
        forgetFocus()
        preparation.close()
        ear.stop()
        reader.forget()
        session.halt(release: true, close: true)
        detach()
        panel?.orderOut(nil)
        keyMonitors.forEach(NSEvent.removeMonitor)
        keyMonitors.removeAll()
        stopKey.set(nil)
        text = ""
        drafts.removeAll()
        wantsMic = false
        pointedAt = ""
        messages = []
        working = false
        action = ""
        thinking = ""
        failure = nil
        spokenApproval = nil
        approval = nil
        hasQuestion = false
    }

    func openInWindow() {
        guard let id = session.id else { return }
        Desk.shared.show(id)
    }

    private func observeKeys() {
        stopKey.set(KeyChoice(code: 53, modifiers: NSEvent.ModifierFlags.control.rawValue, character: ""))
        escapes = SlingshotEscape()
        let see: (NSEvent) -> Void = { [weak self] event in
            guard event.keyCode == 53, !event.isARepeat, let self else { return }
            if self.escapes.press(at: event.timestamp, control: event.modifierFlags.contains(.control)) { self.stop() }
        }
        if let global = NSEvent.addGlobalMonitorForEvents(matching: .keyDown, handler: see) { keyMonitors.append(global) }
        if let local = NSEvent.addLocalMonitorForEvents(matching: .keyDown, handler: { see($0); return $0 }) {
            keyMonitors.append(local)
        }
    }

    static func thinkingLine(for message: ChatMessage?, socket: SessionSocket? = nil) -> String {
        if let active = message?.toolCalls.last(where: { $0.status == .running }) {
            let label = StepWords.describe(active).plain.trimmingCharacters(in: .whitespacesAndNewlines)
            if !label.isEmpty { return label }
        }
        if let load = socket?.modelLoadProgress, let detail = load.detail?.trimmingCharacters(in: .whitespacesAndNewlines), !detail.isEmpty {
            return detail
        }
        if let draft = socket?.toolDraft, !draft.toolName.isEmpty {
            let synthetic = ToolCallItem(id: "", name: draft.toolName, argumentsJSON: "", status: .running)
            let label = StepWords.describe(synthetic).plain.trimmingCharacters(in: .whitespacesAndNewlines)
            if !label.isEmpty { return label }
        }
        if let detail = socket?.statusDetail?.trimmingCharacters(in: .whitespacesAndNewlines), !detail.isEmpty {
            return detail
        }
        guard let message, message.role == .assistant else { return "" }
        // Once visible answer text starts streaming, stop displaying stale reasoning lines.
        guard message.content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return "" }
        guard let reasoning = message.reasoningContent, !reasoning.isEmpty else { return "" }
        for raw in reasoning.split(whereSeparator: \.isNewline).reversed() {
            let trimmed = raw.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix("<"), let first = trimmed.dropFirst().first, first == "/" || first.isLetter {
                if trimmed.hasSuffix(">") || !trimmed.contains(" ") { continue }
            }
            let cleaned = trimmed
                .replacingOccurrences(of: "**", with: "")
                .replacingOccurrences(of: "`", with: "")
                .trimmingCharacters(in: CharacterSet(charactersIn: "#>*- ").union(.whitespaces))
            guard cleaned.contains(where: \.isLetter) else { continue }
            return cleaned.count > 120 ? String(cleaned.prefix(119)).trimmingCharacters(in: .whitespaces) + "…" : cleaned
        }
        return ""
    }

    #if HG_TESTING
    func show(_ about: ComputerAbout?, isStarting: Bool = false, action: String = "", thinking: String = "", messages: [ChatMessage] = [],
              question: ApprovalRequest? = nil, in conversation: Conversation? = nil, error: String? = nil) {
        self.active = true
        self.about = about
        self.working = isStarting
        self.action = action
        self.thinking = thinking
        self.messages = messages
        self.approval = question
        self.conversation = conversation
        self.failure = error
    }
    #endif

    func makePanel() -> SlingshotPanel {
        let host = NSHostingController(rootView: SlingshotView(sling: self).environment(app).environment(window).appLanguage())
        host.sizingOptions = [.preferredContentSize]
        host.safeAreaRegions = []
        let panel = SlingshotPanel(contentViewController: host)
        panel.level = .floating
        panel.setContentSize(host.view.fittingSize)
        return panel
    }

    func size(in screen: NSRect) {
        width = min(340, screen.width - 16)
        maxHeight = min(560, screen.height - 24)
    }

    private func place(_ panel: NSPanel) {
        guard let screen = (NSScreen.main ?? NSScreen.screens.first)?.visibleFrame else { return }
        size(in: screen)
        let home = NSPoint(x: screen.maxX - width - 20, y: screen.minY + 20)
        let saved = panel.setFrameUsingName("Slingshot") ? panel.frame.origin : home
        let visible = NSScreen.screens.first { $0.visibleFrame.contains(saved) }?.visibleFrame ?? screen
        panel.setFrameOrigin(Self.fit(saved, size: panel.frame.size, in: visible))
        panel.setFrameAutosaveName("Slingshot")
    }

    static func fit(_ origin: NSPoint, size: NSSize, in screen: NSRect) -> NSPoint {
        NSPoint(x: max(screen.minX, min(origin.x, screen.maxX - size.width)),
                y: max(screen.minY, min(origin.y, screen.maxY - size.height)))
    }
}

struct SlingshotEscape {
    private var last = -Double.infinity
    private var presses = 0

    mutating func press(at now: Double, control: Bool) -> Bool {
        presses = now - last < 0.7 ? presses + 1 : 1
        last = now
        return control || presses == 3
    }
}
