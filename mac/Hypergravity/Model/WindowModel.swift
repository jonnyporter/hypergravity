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

    enum Side: String, CaseIterable, Sendable {
        case changes, plan, files

        var title: String {
            switch self {
            case .changes: return "Changes"
            case .plan: return "Plan"
            case .files: return "Files"
            }
        }
    }

    /// Something that has to be answered before anything else happens.
    enum Ask: Hashable, Identifiable, Sendable {
        case delete(String)
        case rename(String)
        /// Auto has to be turned on on purpose. `nil` is the session that is not there yet.
        case auto(String?)
        /// `nil` lets the person choose the message.
        case restore(String, before: String?)

        var id: Self { self }
    }

    private(set) var place: Place = .start
    /// The panel that was asked for.
    var side: Side?
    /// The approval that is open in the side panel.
    private(set) var openApproval: String?
    /// The approval that was put away, so it does not come back by itself.
    private var closedApproval: String?
    /// The approval that stands on screen and since when, as a card or in the side panel.
    @ObservationIgnored private var seen: (id: String, isWhole: Bool, since: ContinuousClock.Instant)?
    /// The file to show first in Changes.
    var file: String?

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

    init(session: String? = nil) {
        isSingle = session != nil
        if let session { place = .session(session) }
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
            file = nil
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

    func showMac() {
        isSearching = false
        guard !isSingle else { return }
        place = .mac
    }

    func focus() { focusRequest += 1 }

    func toggle(_ side: Side) {
        if self.side == side, openApproval == nil {
            self.side = nil
        } else {
            openApproval = nil
            self.side = side
        }
    }

    // MARK: - Approvals

    /// A change to a file opens by itself, once. Commands wait in the conversation.
    func waits(_ approval: ApprovalRequest?) {
        guard let approval, approval.sessionID == sessionID else {
            openApproval = nil
            seen = nil
            return
        }
        if seen?.id != approval.id { seen = (approval.id, ApprovalText(approval).canApproveFromCard(approval), .now) }
        if openApproval != nil, openApproval != approval.id { openApproval = nil }
        guard approval.toolName != "run_command", closedApproval != approval.id else { return }
        look(at: approval)
    }

    func look(at approval: ApprovalRequest) {
        closedApproval = nil
        openApproval = approval.id
        if seen?.id != approval.id || seen?.isWhole == false { seen = (approval.id, true, .now) }
    }

    /// All of it was on screen for a moment. Only then may a key answer it, so that a key
    /// meant for something else does not approve what has just appeared.
    func hasSeen(_ approval: ApprovalRequest, now: ContinuousClock.Instant = .now) -> Bool {
        guard let seen, seen.id == approval.id, seen.isWhole else { return false }
        return now - seen.since >= ApprovalGuard.delay
    }

    func closeSide() {
        if let openApproval {
            closedApproval = openApproval
            self.openApproval = nil
            // What stays is the card, which may not show all of it.
            seen = nil
        } else {
            side = nil
        }
    }

    var hasSide: Bool { sessionID != nil && (side != nil || openApproval != nil) }
}

/// How the parts of a window share its width.
struct WindowSpace: Equatable {
    static let sidebar: CGFloat = 260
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
        sidebar = showsSidebar ? Self.sidebar : 0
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
