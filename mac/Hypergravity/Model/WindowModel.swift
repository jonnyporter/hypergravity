import Foundation
import Observation

/// What one window shows. Each window has its own.
@MainActor
@Observable
final class WindowModel {
    enum Place: Equatable, Sendable {
        /// The black hole and one message box.
        case start
        case session(String)
        /// This Mac: memory and models.
        case mac
    }

    /// Which page is open inside "This Mac".
    enum MacPage: Equatable, Sendable {
        case overview
        case model(String)
        case getModel
    }

    enum Side: String, CaseIterable, Sendable {
        case changes, checks, files, env, plan
        /// These two have a tab only while they are open. Something else leads there.
        case clash, main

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
            case .files, .env, .plan: return nil
            }
        }

        /// - Parameter branch: the real name of the main branch.
        func title(_ branch: String? = nil) -> String {
            switch self {
            case .changes: return "Changes"
            case .checks: return Copy.Checks.name
            case .files: return "Files"
            case .env: return Copy.Env.title
            case .plan: return "Plan"
            case .clash: return Copy.Clash.name
            case .main: return Copy.Main.name(branch ?? "main")
            }
        }

        /// The tabs of the panel. A plan and checks are only there when the session has them.
        static func tabs(open: Side, hasPlan: Bool, hasChecks: Bool) -> [Side] {
            allCases.filter { side in
                switch side {
                case .changes, .files, .env: return true
                case .checks: return hasChecks || open == side
                case .plan: return hasPlan || open == side
                case .clash, .main: return open == side
                }
            }
        }
    }

    /// What is being filled in under the changes.
    enum GitForm: Sendable { case commit, branch, pullRequest }

    /// Something that has to be answered before anything else happens.
    enum Ask: Hashable, Identifiable, Sendable {
        case delete(String)
        case rename(String)
        /// Auto has to be turned on on purpose. `nil` is the session that is not there yet.
        case auto(String?)
        /// `nil` lets the person choose the message.
        case restore(String, before: String?)
        /// Takes the models out of memory while a session works with one.
        case unload

        var id: Self { self }
    }

    private(set) var place: Place = .start
    var macPage: MacPage = .overview
    /// The panel that was asked for.
    var side: Side?
    var gitForm: GitForm = .commit
    /// The approval that is open in the side panel.
    private(set) var openApproval: String?
    /// The approval that was put away, so it does not come back by itself.
    private var closedApproval: String?
    /// The approval whose box in the conversation is in sight, all of it.
    private(set) var boxInSight: String?
    private(set) var answerRequest = 0
    @ObservationIgnored private var waiting: ApprovalRequest?
    /// The approval that can be answered from here, and since when.
    @ObservationIgnored private var seen: (id: String, since: ContinuousClock.Instant)?
    /// The file that is open in Files. Changes shows it first.
    var file: String?
    /// Where to go in it, until the page has gone there.
    var target: FileTarget?

    var showsSidebar = true
    var isSearching = false
    var ask: Ask?
    var new = NewSession()
    var isStarting = false
    var isFullScreen = false
    /// Raised to put the cursor into the message box.
    private(set) var focusRequest = 0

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

    func show(_ id: String) {
        isSearching = false
        guard !isSingle else { return }
        if sessionID != id {
            openApproval = nil
            closedApproval = nil
            boxInSight = nil
            file = nil
            target = nil
            finding = nil
            gitForm = .commit
            // These are about something that the other session may not have.
            if side == .clash || side == .main { side = nil }
        }
        place = .session(id)
        focus()
    }

    func startNew(folder: String? = nil, mode: AgentMode = .agent) {
        isSearching = false
        guard !isSingle else { return }
        if let folder { new.folder = folder }
        if new.text.isEmpty, new.pictures.isEmpty { new.mode = mode }
        openApproval = nil
        place = .start
        focus()
    }

    func showMac(_ page: MacPage = .overview) {
        isSearching = false
        guard !isSingle else { return }
        macPage = page
        place = .mac
    }

    func focus() { focusRequest += 1 }

    func toggle(_ side: Side) {
        if self.side == side, openApproval == nil { self.side = nil } else { open(side) }
    }

    func open(_ side: Side) {
        // What was open is only put away, so it does not come back by itself.
        if let openApproval { closedApproval = openApproval }
        openApproval = nil
        self.side = side
        lookAgain()
    }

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
        openApproval == approval.id || ApprovalText(approval).canAllow(approval, isInSight: boxInSight == approval.id)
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

    /// All of it was on screen for a moment. Only then may a key answer it, so that a key
    /// meant for something else does not approve what has just appeared.
    func hasSeen(_ approval: ApprovalRequest, now: ContinuousClock.Instant = .now) -> Bool {
        guard let seen, seen.id == approval.id else { return false }
        return now - seen.since >= ApprovalGuard.delay
    }

    func closeSide() {
        if let openApproval {
            closedApproval = openApproval
            self.openApproval = nil
            // What stays is the box in the conversation, which may not show all of it.
            lookAgain()
        } else {
            side = nil
        }
    }

    var hasSide: Bool { sessionID != nil && (side != nil || openApproval != nil) }
}

/// How the parts of a window share its width.
struct WindowSpace: Equatable {
    /// Wide enough for a title and its time where the window has the room.
    static func sidebar(in width: CGFloat) -> CGFloat { min(max((width * 0.245).rounded(), 260), 300) }
    static let smallestMiddle: CGFloat = 400
    static let smallestSide: CGFloat = 360

    let sidebar: CGFloat
    let side: CGFloat
    /// How wide the panel could be in this window.
    let widestSide: CGFloat
    /// There is no room for both, so the panel stands where the conversation was.
    let sideCovers: Bool

    /// - Parameter wanted: the panel's width as it was dragged.
    init(width: CGFloat, showsSidebar: Bool, hasSide: Bool, wanted: CGFloat) {
        sidebar = showsSidebar ? Self.sidebar(in: width) : 0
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
