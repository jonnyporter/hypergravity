import AppKit
import Foundation
import Observation

/// What one window shows. Each window has its own.
@MainActor
@Observable
final class WindowModel {
    enum Place: Equatable, Sendable {
        /// The black hole and one message box.
        case start
        case decisions(Set<String>?)
        case rules
        case session(String)
        case project(String)
        /// This Mac: memory and models.
        case mac
    }

    /// Which detail panel is open beside a project page.
    enum ProjectSide: Equatable, Sendable {
        case piece(String)
        case checkpoint(ProjectCheckpoint)
    }

    /// Which page is open inside "This Mac".
    enum MacPage: Equatable, Sendable {
        case overview
        case model(String)
        case getModel
        case downloadedModels
        case tools
        case toolServer(String)
        case skill(String)
    }

    enum Side: String, CaseIterable, Sendable {
        case changes, checks, preview, files, env, plan
        /// These two have a tab only while they are open. Something else leads there.
        case clash, main
        /// Shown when a session has a pull request, or while it is open.
        case request
        /// Shown when a session belongs to a race, or while it is open.
        case race
        /// Shown when an agent has a work list, or while it is open.
        case workList
        /// Shown when collaborating agents or sub-agents are present, or while open.
        case agents

        init(_ place: WorkPlace) {
            switch place {
            case .changes: self = .changes
            case .checks: self = .checks
            case .clash: self = .clash
            case .main: self = .main
            }
        }

        var place: WorkPlace? {
            switch self {
            case .changes: return .changes
            case .checks: return .checks
            case .clash: return .clash
            case .main: return .main
            case .preview, .files, .env, .plan, .request, .race, .workList, .agents: return nil
            }
        }

        /// - Parameter branch: the real name of the main branch.
        /// - Parameter requestNumber: the pull request number shown in the tab title.
        func title(_ branch: String? = nil, requestNumber: Int? = nil) -> String {
            switch self {
            case .changes: return Copy.Screen.labelChanges
            case .preview: return Copy.Preview.title
            case .checks: return Copy.Checks.name
            case .files: return Copy.Screen.labelFiles
            case .env: return Copy.Env.title
            case .plan: return Copy.Screen.labelPlan
            case .clash: return Copy.Clash.name
            case .main: return Copy.Main.name(branch ?? "main")
            case .request: return requestNumber.map(Copy.PullRequest.tab) ?? Copy.PullRequest.fallbackTab
            case .race: return Copy.Screen.labelRace // words: draft
            case .workList: return Copy.Computer.workList
            case .agents: return Copy.Agents.name
            }
        }

        var icon: Icon {
            switch self {
            case .changes: return .changes
            case .preview: return .preview
            case .checks: return .checks
            case .files: return .folder
            case .env: return .key
            case .plan: return .plan
            case .clash: return .clash
            case .main: return .branch
            case .request: return .request
            case .race: return .race
            case .workList: return .tasks
            case .agents: return .talk
            }
        }

        /// The keys that open it, for those that have some.
        var keys: String? {
            switch self {
            case .changes: return AppCommand.changes.keys
            case .preview: return AppCommand.preview.keys
            case .checks: return AppCommand.checks.keys
            case .files: return AppCommand.files.keys
            case .env: return AppCommand.env.keys
            case .plan: return AppCommand.plan.keys
            case .request: return AppCommand.request.keys
            case .agents: return AppCommand.agents.keys
            case .clash, .main, .race, .workList: return nil
            }
        }

        /// Changes are what Git knows. Where there is none nobody is told about it, and a conversation without a project
        /// has none until something made it.
        static func hasChanges(_ changes: WorkspaceChangesResponse?, in session: SessionSummary) -> Bool {
            session.work?.isMultiRepo == true || (changes?.isGitRepo ?? !session.hasNoProject)
        }

        /// The tabs of the panel. Changes, plan, checks, race, and pull request tabs only appear when available.
        static func tabs(open: Side, hasPlan: Bool, hasChecks: Bool, hasChanges: Bool = true, hasRequest: Bool = false, hasRace: Bool = false, hasPreview: Bool = false, hasWorkList: Bool = false, hasAgents: Bool = false) -> [Side] {
            var order: [Side] = []
            if hasRequest || open == .request {
                order.append(.request)
            }
            for side in allCases where side != .request {
                switch side {
                case .files, .env:
                    order.append(side)
                case .changes:
                    if hasChanges || open == side { order.append(side) }
                case .preview:
                    if hasPreview || open == side { order.append(side) }
                case .checks:
                    if hasChecks || open == side { order.append(side) }
                case .plan:
                    if hasPlan || open == side { order.append(side) }
                case .race:
                    if hasRace || open == side { order.append(side) }
                case .workList:
                    if hasWorkList || open == side { order.append(side) }
                case .agents:
                    if hasAgents || open == side { order.append(side) }
                case .clash, .main:
                    if open == side { order.append(side) }
                case .request:
                    break
                }
            }
            return order
        }
    }

    /// What is being filled in under the changes.
    enum GitForm: Sendable { case commit, branch, pullRequest }

    /// Something that has to be answered before anything else happens.
    enum Ask: Hashable, Identifiable, Sendable {
        case delete(String)
        case rename(String)
        /// `nil` lets the person choose the message.
        case restore(String, before: String?)
        /// Takes the models out of memory while a session works with one.
        case unload

        var id: Self { self }
    }

    private(set) var place: Place = .start {
        didSet {
            if oldValue != place {
                terminal = MacTerminal()
                linkedEnvPath = nil
                openAgentID = nil
            }
        }
    }
    private(set) var terminal = MacTerminal()
    var macPage: MacPage = .overview
    private var modelHistory: [MacPage] = []

    func openModelPage(_ page: MacPage) {
        guard page != macPage else { return }
        modelHistory.append(macPage)
        macPage = page
    }

    func backFromModelPage() {
        if let parent = modelHistory.popLast() {
            macPage = parent
        } else if case .model = macPage {
            macPage = .downloadedModels
        } else {
            macPage = .overview
        }
    }
    /// The panel that was asked for.
    var linkedEnvPath: String?
    var openAgentID: String?
    var preparedSource: String?
    var side: Side? {
        didSet { if side != .env { linkedEnvPath = nil } }
    }
    var projectSide: ProjectSide?
    var gitForm: GitForm = .commit
    /// The approval that is open in the side panel.
    private(set) var openApproval: String?
    /// The approval that was put away, so it does not come back by itself.
    private var closedApproval: String?
    /// The approval whose box in the conversation is in sight, all of it.
    private(set) var boxInSight: String?
    private(set) var answerRequest = 0
    private(set) var agreedToggleRequest = 0
    @ObservationIgnored private var waiting: ApprovalRequest?
    /// The approval that can be answered from here, and since when.
    @ObservationIgnored private var seen: (id: String, since: ContinuousClock.Instant)?
    /// The file that is open in Files. Changes shows it first.
    var file: String?
    /// Where to go in it, until the page has gone there.
    var target: FileTarget?
    /// File and line to jump to in Changes (for example from a pending line comment summary).
    var changesTarget: ChangesTarget?
    private var changesTargetNonce: UInt64 = 0
    /// Message to reveal and scroll to once the transcript loads (for example from a search hit).
    private(set) var targetMessageID: String?
    private(set) var targetMessageNonce: UInt64 = 0
    /// Open "Why is this line here?" popover target.
    var whyLine: WhyLineTarget?
    /// Pending transcript jump target set by `Open message` in `WhyLinePopover`.
    var messageTarget: MessageTarget?
    private var messageTargetNonce: UInt64 = 0

    /// Classifies the current first responder for scoped shortcut routing.
    enum ResponderKind: Equatable, Sendable {
        case none
        case composerText
        case fileEditor
        case otherText
        case other
    }

    var showsSidebar = true {
        didSet {
            if !showsSidebar, focusedArea == .list {
                focusedArea = nil
            }
        }
    }
    var isSearching = false
    var offersPermissions = false
    var isImporting = false
    var isSharing = false
    var ask: Ask?
    @ObservationIgnored lazy var startVoice = VoiceControlsModel()
    @ObservationIgnored private(set) weak var visibleVoice: VoiceControlsModel?

    func setVoiceVisible(_ model: VoiceControlsModel?, _ visible: Bool) {
        guard let model else { return }
        if visible {
            if visibleVoice !== model { visibleVoice?.cancelAll() }
            visibleVoice = model
        } else if visibleVoice === model {
            visibleVoice = nil
            model.cancelAll()
        }
    }

    /// Explicit focus area override (for example, when focus sits in the session list).
    var focusedArea: KeyContext?
    @ObservationIgnored private var lastResponderKind: ResponderKind = .none
    private var changingDraft = false

    func selectDraft(_ folder: String?) {
        guard !changingDraft else { return }
        changingDraft = true
        defer { changingDraft = false }
        let saved = MessageDrafts.shared[MessageDrafts.project(folder)]
        new.text = saved?.text ?? ""
        new.pictures = saved?.pictures ?? []
    }

    /// The folder for what stands in the box. The words go along, and the ones that waited there change places with them.
    func work(in folder: String) {
        let old = new.folder
        guard folder != old else { return }
        guard !(new.text.isEmpty && new.pictures.isEmpty) else { return new.folder = folder }
        let there = MessageDrafts.shared[MessageDrafts.project(folder)]
        changingDraft = true
        new.folder = folder
        changingDraft = false
        MessageDrafts.shared.put(MessageDrafts.project(old), there?.text ?? "", there?.pictures ?? [])
        MessageDrafts.shared.put(MessageDrafts.project(folder), new.text, new.pictures)
    }

    let readyID = UUID().uuidString
    var new = NewSession() {
        didSet {
            if !changingDraft {
                if oldValue.folder != new.folder && oldValue.text == new.text && oldValue.pictures == new.pictures {
                    let destination = MessageDrafts.project(new.folder)
                    if queuedStart != nil && MessageDrafts.shared[destination] == nil {
                        // Changing the destination of a queued start keeps the edits.
                        MessageDrafts.shared.put(destination, new.text, new.pictures)
                        MessageDrafts.shared.put(MessageDrafts.project(oldValue.folder), "")
                    } else if oldValue.folder != nil || new.text.isEmpty && new.pictures.isEmpty {
                        selectDraft(new.folder)
                    } else {
                        MessageDrafts.shared.put(MessageDrafts.project(nil), "")
                        MessageDrafts.shared.put(MessageDrafts.project(new.folder), new.text, new.pictures)
                    }
                } else if oldValue.text != new.text || oldValue.pictures != new.pictures {
                    MessageDrafts.shared.put(MessageDrafts.project(new.folder), new.text, new.pictures)
                }
            }
            if new.text.isEmpty { preparedSource = nil }
        }
    }
    let cloudStart = CloudStart()
    var queuedStart: QueuedStart?
    /// Keeps the selected download's display name for vanished-download messages.
    @ObservationIgnored var lastSelectedDownloadName: String?
    var isStarting = false
    var isFullScreen = false
    /// Raised to put the cursor into the message box.
    private(set) var focusRequest = 0
    /// Opens the list of all who could work, at the button of the message box.
    private(set) var whoRequest = 0
    @ObservationIgnored private weak var watchedModelsWork: ModelsWork?

    /// A window for one session has no list.
    let isSingle: Bool
    /// Where the names of files lead.
    let door = FileDoor()
    @ObservationIgnored var openInWindow: ((FileKey, FileTarget?) -> Void)?

    init(session: String? = nil) {
        isSingle = session != nil
        if let session { place = .session(session) }
        door.open = { [weak self] spot, isAlone in
            self?.openFile(spot.path, FileTarget(line: spot.line, word: spot.word), isAlone: isAlone)
        }
    }

    var sessionID: String? {
        if case let .session(id) = place { return id }
        return nil
    }

    var projectPath: String? {
        if case let .project(path) = place { return path }
        return nil
    }

    static func normalizedProjectPath(_ raw: String) -> String {
        var value = raw
        while value.count > 1, value.hasSuffix("/") {
            value.removeLast()
        }
        return value
    }

    func show(_ id: String) {
        isSearching = false
        isImporting = false
        focusedArea = nil
        guard !isSingle else { return }
        if sessionID != id {
            openApproval = nil
            closedApproval = nil
            boxInSight = nil
            file = nil
            target = nil
            changesTarget = nil
            targetMessageID = nil
            whyLine = nil
            messageTarget = nil
            finding = nil
            gitForm = .commit
            // These are about something that the other session may not have.
            if side == .clash || side == .main || side == .request || side == .race { side = nil }
        }
        projectSide = nil
        place = .session(id)
        focus()
    }

    func show(_ id: String, messageID: String?) {
        isSearching = false
        isImporting = false
        if isSingle {
            if sessionID == id { setTargetMessage(messageID) }
            return
        }
        show(id)
        setTargetMessage(messageID)
    }

    func setTargetMessage(_ messageID: String?) {
        let trimmed = messageID?.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let trimmed, !trimmed.isEmpty else {
            targetMessageID = nil
            return
        }
        targetMessageNonce &+= 1
        targetMessageID = trimmed
    }

    func clearTargetMessage() {
        targetMessageID = nil
    }

    func clearTargetMessage(ifMatching messageID: String, nonce: UInt64? = nil) {
        guard targetMessageID == messageID else { return }
        if let nonce, targetMessageNonce != nonce { return }
        targetMessageID = nil
    }

    func showProject(_ path: String) {
        isSearching = false
        isImporting = false
        focusedArea = nil
        guard !isSingle else { return }
        let normalized = Self.normalizedProjectPath(path)
        if projectPath != normalized {
            projectSide = nil
        }
        whyLine = nil
        messageTarget = nil
        openApproval = nil
        targetMessageID = nil
        place = .project(normalized)
    }

    func startNew(folder: String? = nil, mode: AgentMode = .auto) {
        isSearching = false
        isImporting = false
        focusedArea = nil
        guard !isSingle else { return }
        if let folder { new.folder = folder }
        if new.text.isEmpty, new.pictures.isEmpty { new.mode = mode }
        whyLine = nil
        messageTarget = nil
        openApproval = nil
        projectSide = nil
        targetMessageID = nil
        place = .start
        focus()
    }

    @ObservationIgnored weak var decisionModel: DecisionsModel?
    private var beforeDecisions: Place = .start

    enum RulesTab { case active, night, week }
    var rulesTab: RulesTab = .active
    var stopNightRequest = 0
    var nightNotice: String?
    var queuingNight = false
    var selectedRule: String?
    var newRuleRequest = 0

    func showRules(_ id: String? = nil, tab: RulesTab = .active) {
        guard !isSingle else { return }
        isSearching = false
        isImporting = false
        finding = nil
        openApproval = nil
        projectSide = nil
        rulesTab = tab
        selectedRule = id
        place = .rules
    }

    func showDecisions(sessionIDs: Set<String>? = nil) {
        guard !isSingle else { return }
        if case .decisions = place {} else { beforeDecisions = place }
        isSearching = false
        isImporting = false
        finding = nil
        openApproval = nil
        place = .decisions(sessionIDs)
    }

    func closeDecisions() {
        guard case .decisions = place else { return }
        place = beforeDecisions
    }

    func showMac(_ page: MacPage = .overview) {
        isSearching = false
        isImporting = false
        focusedArea = nil
        guard !isSingle else { return }
        whyLine = nil
        messageTarget = nil
        projectSide = nil
        openApproval = nil
        targetMessageID = nil
        modelHistory.removeAll()
        macPage = page
        place = .mac
    }

    func openImports() {
        guard !isSingle else { return }
        isSearching = false
        isImporting = true
    }

    /// Opens StartView prefilled with a cached redacted summary when an original file was removed.
    func startImportSummaryDraft(for item: ImportedConversation) {
        guard !isSingle else { return }
        isSearching = false
        isImporting = false
        if !item.project.isEmpty { new.folder = item.project }
        new.text = ImportSheetModel.summaryDraft(for: item)
        whyLine = nil
        messageTarget = nil
        openApproval = nil
        projectSide = nil
        targetMessageID = nil
        place = .start
        focus()
    }

    func focus() { focusRequest += 1 }
    func askWho() { whoRequest += 1 }

    func toggle(_ side: Side) {
        if self.side == side, openApproval == nil {
            whyLine = nil
            self.side = nil
        } else {
            open(side)
        }
    }

    func open(_ side: Side) {
        // What was open is only put away, so it does not come back by itself.
        if let openApproval { closedApproval = openApproval }
        openApproval = nil
        if self.side != side { whyLine = nil }

        focusedArea = nil
        self.side = side
        lookAgain()
    }

    func openAgent(_ id: String) {
        if let openApproval { closedApproval = openApproval }
        openApproval = nil
        openAgentID = id
        focusedArea = nil
        side = .agents
        lookAgain()
    }

    // MARK: - Key context

    var activeKeyContext: KeyContext {
        activeKeyContext(for: lastResponderKind)
    }

    func activeKeyContext(for responderKind: ResponderKind) -> KeyContext {
        Self.resolveKeyContext(
            place: place,
            side: side,
            openApproval: openApproval,
            isSearching: isSearching,
            finding: finding,
            hasAsk: ask != nil,
            focusedArea: focusedArea,
            responderKind: responderKind
        )
    }

    func updateResponder(from responder: NSResponder?) {
        lastResponderKind = Self.responderKind(of: responder)
    }

    static func responderKind(of responder: NSResponder?) -> ResponderKind {
        guard let responder else { return .none }
        let name = String(describing: type(of: responder))
        let isEditableText: Bool
        if let textView = responder as? NSTextView {
            isEditableText = textView.isEditable
        } else if let textField = responder as? NSTextField {
            isEditableText = textField.isEditable
        } else {
            isEditableText = false
        }
        return classifyResponder(typeName: name, isEditableText: isEditableText)
    }

    static func classifyResponder(typeName: String, isEditableText: Bool) -> ResponderKind {
        if typeName == "MessageTextView" || typeName.hasSuffix(".MessageTextView") {
            return .composerText
        }
        if typeName == "CodeTextView" || typeName.hasSuffix(".CodeTextView") {
            return .fileEditor
        }
        if isEditableText {
            return .otherText
        }
        return .other
    }

    static func resolveKeyContext(
        place: Place,
        side: Side?,
        openApproval: String?,
        isSearching: Bool,
        finding: Finding?,
        hasAsk: Bool,
        focusedArea: KeyContext?,
        responderKind: ResponderKind
    ) -> KeyContext {
        if isSearching || finding != nil || hasAsk {
            return .everywhere
        }
        switch responderKind {
        case .composerText:
            return .composer
        case .fileEditor:
            return .files
        case .otherText:
            return .everywhere
        case .none, .other:
            break
        }
        if let focusedArea {
            return focusedArea
        }
        if case .session = place, openApproval == nil {
            switch side {
            case .changes: return .changes
            case .files: return .files
            case .checks: return .checks
            case .preview, .env, .plan, .clash, .main, .request, .race, .workList, .agents, nil: return .everywhere
            }
        }
        return .everywhere
    }

    func openChanges(at path: String, line: Int? = nil, side: LineComment.Side? = nil) {
        changesTargetNonce &+= 1
        changesTarget = ChangesTarget(path: path, line: line, side: side, nonce: changesTargetNonce)
        open(.changes)
    }

    func clearChangesTarget() { changesTarget = nil }

    func openRequestTab() { open(.request) }

    func openWhyLine(path: String, file: String, line: Int, sessionID: String?) {
        let trimmedFile = file.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !path.isEmpty, !trimmedFile.isEmpty else { return }
        whyLine = WhyLineTarget(path: path, file: trimmedFile, line: max(1, line), sessionID: sessionID)
    }

    func clearWhyLine() { whyLine = nil }

    func openMessage(sessionID: String, messageID: String) {
        guard !sessionID.isEmpty, !messageID.isEmpty else { return }
        guard !isSingle || self.sessionID == sessionID else { return }
        whyLine = nil
        if self.sessionID != sessionID {
            show(sessionID)
        }
        messageTargetNonce &+= 1
        messageTarget = MessageTarget(sessionID: sessionID, messageID: messageID, nonce: messageTargetNonce)
    }

    func clearMessageTarget() { messageTarget = nil }

    // MARK: - Files

    /// Looks for keys in the message that is being written.
    let keys = KeyWatch()

    /// What is looked for over the window: a file by its name, or words in all files.
    enum Finding: Sendable { case files, words }
    var finding: Finding?
    /// Kept, so that one can go on with the next place that was found.
    var words = WordSearch()
    /// The open file has keys, and they are shown.
    var isAsText = false
    /// The open file is a table that is typed in as text.
    var isTableText = false
    /// As wide as the lines of the open file need, until somebody chooses a width.
    var wantedWidth: CGFloat?
    private(set) var hasChosenWidth = false

    func chooseWidth() {
        hasChosenWidth = true
        wantedWidth = nil
    }

    /// A file by its name, from somewhere in the window.
    ///
    /// - Parameter isAsText: a file with keys as it is, and not only its names.
    func openFile(_ path: String, _ target: FileTarget? = nil, isAlone: Bool = false, isAsText: Bool = false) {
        finding = nil
        if isAlone, let sessionID, let openInWindow {
            return openInWindow(FileKey(place: .session(sessionID), path: path), target)
        }
        file = path
        self.isAsText = isAsText
        isTableText = false
        self.target = target ?? FileTarget()
        open(.files)
    }

    // MARK: - Approvals

    /// A change to a file opens by itself, once. Commands wait in the conversation.
    func waits(_ approval: ApprovalRequest?) {
        guard let approval, approval.sessionID == sessionID else {
            openApproval = nil
            waiting = nil
            seen = nil
            return
        }
        waiting = approval
        if openApproval != nil, openApproval != approval.id { openApproval = nil }
        if approval.isFileChange, closedApproval != approval.id { look(at: approval) } else { lookAgain() }
    }

    func look(at approval: ApprovalRequest) {
        closedApproval = nil
        waiting = approval
        openApproval = approval.id
        lookAgain()
    }

    /// Its box in the conversation came fully into sight, or no longer is.
    func box(of id: String, isInSight: Bool) {
        if isInSight { boxInSight = id } else if boxInSight == id { boxInSight = nil }
        lookAgain()
    }

    /// Whether a yes can be given next to the message box: all of it is on screen, or it is so
    /// short that the row says it.
    func canAnswer(_ approval: ApprovalRequest) -> Bool {
        // A question about another app is answered on its card only, never by a key.
        if ApprovalText(approval).isComputer { return false }
        return openApproval == approval.id || ApprovalText(approval).canAllow(approval, isInSight: boxInSight == approval.id)
    }

    private func lookAgain() {
        guard let waiting, canAnswer(waiting) else {
            seen = nil
            return
        }
        if seen?.id != waiting.id { seen = (waiting.id, .now) }
    }

    /// Leads to the open question, where nothing is chosen or typed yet.
    func askForAnswer() { answerRequest += 1 }

    /// Requests toggling the Agreed bar inside the open conversation.
    func toggleAgreed() { agreedToggleRequest += 1 }

    /// All of it was on screen for a moment. Only then may a key answer it, so that a key
    /// meant for something else does not approve what has just appeared.
    func hasSeen(_ approval: ApprovalRequest, now: ContinuousClock.Instant = .now) -> Bool {
        guard let seen, seen.id == approval.id else { return false }
        return now - seen.since >= ApprovalGuard.delay
    }

    func closeSide() {
        whyLine = nil
        if projectPath != nil {
            projectSide = nil
        } else if let openApproval {
            closedApproval = openApproval
            self.openApproval = nil
            // What stays is the box in the conversation, which may not show all of it.
            lookAgain()
        } else {
            side = nil
        }
    }

    var hasSide: Bool {
        (sessionID != nil && (side != nil || openApproval != nil)) ||
            (projectPath != nil && projectSide != nil)
    }

    // MARK: - First start and queued start

    func selectedDownload(in app: AppModel) -> ModelDownload? {
        guard let worker = new.worker, worker.isLocal,
              worker.modelID.hasPrefix("download:") else {
            return nil
        }
        let id = String(worker.modelID.dropFirst("download:".count))
        guard !id.isEmpty else { return nil }
        return app.modelsWork?.download(id: id)
    }

    func makeQueuedDraft(fallbackFolder: String?) -> QueuedStart.Draft? {
        guard let folder = new.folder ?? fallbackFolder,
              !folder.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return nil
        }
        return QueuedStart.Draft(
            folder: folder,
            mode: new.mode,
            text: new.text,
            pictures: new.pictures,
            ownCopy: new.ownCopy,
            repositories: new.repositories,
            sandbox: new.sandbox,
            effort: new.effort,
            contextLength: new.contextLength,
            approvesAll: new.approvesAll
        )
    }

    func canSendFromStart(
        suggestedWorker: Worker?,
        selectedDownload: ModelDownload?,
        models: [ModelInfo],
        agents: [AgentInfo]? = nil,
        modelsLoaded: Bool = true,
        isConnected: Bool
    ) -> Bool {
        guard !startVoice.isBusy, new.isReady || startVoice.state.attachedClip != nil,
              isConnected, !isStarting, queuedStart == nil else { return false }
        if startVoice.state.attachedClip != nil {
            guard selectedDownload == nil,
                  (new.worker ?? suggestedWorker)?.acceptsAudio(agents: agents ?? [], models: models) == true else { return false }
        }
        if let selectedDownload {
            return selectedDownload.helperOf?.isEmpty != false
                && selectedDownload.state != .failed
                && selectedDownload.state != .cancelled
        }
        guard let worker = new.worker ?? suggestedWorker else { return false }
        return AppModel.isWorkerStartable(
            worker,
            models: models,
            agents: agents,
            modelsLoaded: modelsLoaded
        )
    }

    func canSendFromStart(app: AppModel) -> Bool {
        canSendFromStart(
            suggestedWorker: app.suggestedWorker,
            selectedDownload: selectedDownload(in: app),
            models: app.chooserModels,
            agents: app.agents,
            modelsLoaded: app.modelsWork?.hasLoaded ?? true,
            isConnected: app.isConnected
        )
    }

    /// Nobody can work yet, but the message can be written and waits.
    func canWait(_ app: AppModel) -> Bool {
        new.worker?.lender == nil && !startVoice.isBusy && startVoice.state.attachedClip == nil && new.isReady && !isStarting && queuedStart == nil
            && (!app.isConnected || app.suggestedWorker == nil) && selectedDownload(in: app) == nil
    }

    func waitForAnybody(_ app: AppModel) {
        guard canWait(app), let draft = makeQueuedDraft(fallbackFolder: app.startFolder),
              case let .armed(queued) = QueuedStart.arm(draft: draft, keys: keys) else { return }
        app.problem = nil
        queuedStart = queued
        syncQueuedStartWatch(with: app.modelsWork)
    }

    /// Starts what waits as soon as it can.
    func advanceQueuedStart(_ app: AppModel, downloads: [ModelDownload]? = nil, hasLoadedDownloads: Bool? = nil) {
        guard let queued = queuedStart, !isStarting else { return }
        if queued.waitsForAnybody {
            guard app.isConnected, let worker = app.suggestedWorker,
                  AppModel.isWorkerStartable(worker, models: app.models, agents: app.agents, modelsLoaded: app.modelsWork?.hasLoaded ?? true)
            else { return }
            start(queued, as: worker, app)
        } else if let work = app.modelsWork {
            advanceQueuedStart(
                downloads: downloads ?? work.downloads, cancelledDownloadIDs: work.cancelledDownloadIDs, models: work.rows,
                hasLoadedDownloads: hasLoadedDownloads ?? app.hasLoadedDownloads, hasLoadedModels: work.hasLoaded, app: app
            )
        }
    }

    func resetNew(_ app: AppModel) {
        var next = NewSession()
        next.mode = app.startMode
        startVoice.cancelAll()
        startVoice.removeClip()
        MessageDrafts.shared.put(MessageDrafts.project(new.folder), "")
        changingDraft = true
        new = next
        changingDraft = false
        lastSelectedDownloadName = nil
    }

    @discardableResult
    func armQueuedStart(
        download: ModelDownload,
        app: AppModel
    ) -> QueuedStart.ArmResult {
        if let existing = queuedStart {
            return .armed(existing)
        }
        guard let draft = makeQueuedDraft(fallbackFolder: app.startFolder) else {
            return .emptyDraft
        }
        let result = QueuedStart.arm(download: download, draft: draft, keys: keys)
        if case let .armed(queued) = result {
            app.problem = nil
            lastSelectedDownloadName = download.displayName
            queuedStart = queued
            syncQueuedStartWatch(with: app.modelsWork)
        }
        return result
    }

    func disarmQueuedStartIfNeeded(fallbackFolder: String?) {
        guard let queued = queuedStart else { return }
        let currentDraft = makeQueuedDraft(fallbackFolder: fallbackFolder)
        if currentDraft == nil || queued.shouldDisarm(draft: currentDraft!, selectedWorker: new.worker) {
            queuedStart = nil
            releaseQueuedStartWatchIfDone()
        }
    }

    func cancelQueuedStart() {
        queuedStart = nil
        releaseQueuedStartWatchIfDone()
    }

    /// Updates only the worker when a queued start fails to launch so edits typed while
    /// `startSession` was in flight are preserved.
    static func applyQueuedStartFailure(
        to current: inout NewSession,
        placeholderWorker: Worker,
        arrivedWorker: Worker
    ) {
        if current.worker == placeholderWorker {
            current.worker = arrivedWorker
        }
    }

    enum SelectedDownloadUpdate: Equatable, Sendable {
        case keep
        case promote(Worker)
        case clear(reason: String)
    }

    /// Resolves a selected `"download:<id>"` placeholder against refreshed downloads and models.
    static func resolveSelectedDownloadWorker(
        worker: Worker?,
        downloads: [ModelDownload],
        cancelledDownloadIDs: Set<String>,
        models: [ModelInfo],
        hasLoadedDownloads: Bool,
        fallbackName: String?
    ) -> SelectedDownloadUpdate {
        guard let worker, worker.isLocal, worker.modelID.hasPrefix("download:") else {
            return .keep
        }
        let dlID = String(worker.modelID.dropFirst("download:".count))
        guard !dlID.isEmpty else { return .keep }

        if let download = downloads.first(where: { $0.id == dlID }) {
            if download.state == .cancelled {
                return .clear(reason: Copy.FirstStart.notStartedDownloadFailed(download.displayName))
            }
            if download.state == .done,
               let arrivedID = download.modelID?.trimmingCharacters(in: .whitespacesAndNewlines),
               FirstStartState.isEligibleModelID(arrivedID),
               models.contains(where: { $0.id == arrivedID && FirstStartState.isEligibleLocalModel($0) }) {
                return .promote(Worker(modelID: arrivedID))
            }
            return .keep
        }

        if let arrived = models.first(where: { $0.downloadID == dlID && FirstStartState.isEligibleLocalModel($0) }) {
            return .promote(Worker(modelID: arrived.id))
        }
        if cancelledDownloadIDs.contains(dlID) || hasLoadedDownloads {
            let trimmedFallback = fallbackName?.trimmingCharacters(in: .whitespacesAndNewlines)
            let listedName = models.first(where: { $0.downloadID == dlID || $0.id == "download:\(dlID)" })?.displayName
            let name = (trimmedFallback?.isEmpty == false ? trimmedFallback : nil) ?? listedName ?? Copy.Summary.theModel
            return .clear(reason: Copy.FirstStart.notStartedDownloadFailed(name))
        }
        return .keep
    }

    func advanceQueuedStart(
        downloads: [ModelDownload],
        cancelledDownloadIDs: Set<String> = [],
        models: [ModelInfo],
        hasLoadedDownloads: Bool = false,
        hasLoadedModels: Bool = false,
        app: AppModel
    ) {
        guard var queued = queuedStart, !isStarting else { return }
        let nextStatus = queued.update(
            downloads: downloads,
            cancelledDownloadIDs: cancelledDownloadIDs,
            models: models,
            hasLoadedDownloads: hasLoadedDownloads,
            hasLoadedModels: hasLoadedModels
        )
        switch nextStatus {
        case .waiting, .paused:
            if queuedStart != queued { queuedStart = queued }
            syncQueuedStartWatch(with: app.modelsWork)
        case let .cancelled(reason):
            queuedStart = nil
            releaseQueuedStartWatchIfDone()
            if new.worker?.isLocal == true, new.worker?.modelID == "download:\(queued.downloadID)" {
                new.worker = nil
                lastSelectedDownloadName = nil
            }
            app.problem = reason
        case .readyToStart:
            guard let worker = queued.startWorker else { return }
            start(queued, as: worker, app)
        }
    }

    private func start(_ queued: QueuedStart, as worker: Worker, _ app: AppModel) {
        let draft = queued.draft
        let request = NewSession(
            text: draft.text,
            pictures: draft.pictures,
            folder: draft.folder,
            worker: worker,
            ownCopy: draft.ownCopy,
            repositories: draft.repositories,
            mode: draft.mode,
            effort: draft.effort,
            sandbox: draft.sandbox,
            contextLength: draft.contextLength,
            approvesAll: draft.approvesAll
        )
        queuedStart = nil
        releaseQueuedStartWatchIfDone()
        isStarting = true
        let began = ContinuousClock.now
        Task {
            defer { isStarting = false }
            guard let id = await app.startSession(request) else {
                Self.applyQueuedStartFailure(
                    to: &new,
                    placeholderWorker: Worker(modelID: "download:\(queued.downloadID)"),
                    arrivedWorker: worker
                )
                return
            }
            await boxHasMoved(since: began)
            resetNew(app)
            // Whoever looks at something else by now is left there.
            if place == .start { show(id) }
        }
    }

    /// The box is on its way down to where it stands in the conversation, which takes its place then.
    func boxHasMoved(since began: ContinuousClock.Instant) async {
        guard place == .start, !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion else { return }
        try? await Task.sleep(until: began + .milliseconds(340), clock: .continuous)
    }

    func syncQueuedStartWatch(with work: ModelsWork?) {
        if queuedStart?.shouldKeepWatchingModels == true, let work {
            if watchedModelsWork !== work {
                watchedModelsWork?.leave()
                work.watch()
                watchedModelsWork = work
            }
        } else {
            releaseQueuedStartWatchIfDone()
        }
    }

    private func releaseQueuedStartWatchIfDone() {
        guard let previous = watchedModelsWork else { return }
        previous.leave()
        watchedModelsWork = nil
    }
}

/// Target file and optional line to reveal in the Changes side panel.
struct ChangesTarget: Equatable, Sendable {
    let path: String
    let line: Int?
    let side: LineComment.Side?
    var nonce: UInt64 = 0

    init(path: String, line: Int? = nil, side: LineComment.Side? = nil, nonce: UInt64 = 0) {
        self.path = path
        self.line = line
        self.side = side
        self.nonce = nonce
    }
}

/// Target line for the Mac "Why is this line here?" popover.
struct WhyLineTarget: Identifiable, Equatable, Hashable, Sendable {
    let path: String
    let file: String
    let line: Int
    let sessionID: String?

    var id: String { "\(path)\u{1F}\(file)\u{1F}\(line)\u{1F}\(sessionID ?? "")" }
    var displayLocation: String { "\(file):\(max(1, line))" }
}

/// Pending transcript message jump created by `Open message` in `WhyLinePopover`.
struct MessageTarget: Equatable, Sendable {
    let sessionID: String
    let messageID: String
    var nonce: UInt64 = 0
}

/// How the parts of a window share its width.
struct WindowSpace: Equatable {
    /// Wide enough for a title and its time where the window has the room.
    static func sidebar(in width: CGFloat) -> CGFloat { min(max((width * 0.245).rounded(), 260), 300) }
    static let smallestMiddle: CGFloat = 420
    static let smallestSide: CGFloat = 360

    let sidebar: CGFloat
    let side: CGFloat
    /// How wide the panel could be in this window.
    let widestSide: CGFloat
    /// There is no room for both, so the panel stands where the conversation was.
    let sideCovers: Bool
    /// As long as the panel is open there is no room for the list, whether somebody wants it or not.
    let givesUpList: Bool

    /// - Parameter wanted: the panel's width as it was dragged.
    init(width: CGFloat, showsSidebar: Bool, hasSide: Bool, wanted: CGFloat) {
        let list = showsSidebar ? Self.sidebar(in: width) : 0
        let pair = Self.smallestMiddle + Self.smallestSide
        // Leave the saved list preference alone so closing the panel restores it.
        givesUpList = hasSide && width >= pair && width < Self.sidebar(in: width) + pair
        sidebar = givesUpList ? 0 : list
        let rest = width - sidebar
        guard hasSide else {
            side = 0
            widestSide = 0
            sideCovers = false
            return
        }
        let room = rest - Self.smallestMiddle
        sideCovers = room < Self.smallestSide
        widestSide = sideCovers ? rest : room
        side = sideCovers ? rest : min(max(wanted, Self.smallestSide), room)
    }
}
