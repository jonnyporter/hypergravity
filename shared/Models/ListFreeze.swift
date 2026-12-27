import Foundation

/// Separates displayed slot order from live session updates so rows never jump under a pointer
/// or finger. Existing rows update in place while new arrivals queue in `pending`.
struct ListFreeze: Equatable, Sendable {
    enum Reason: Hashable, Sendable {
        case hover
        case scrolling
        case interacting
        case editing
        case menu
    }

    static let cooldown: TimeInterval = 1.5

    private struct SlotGroup: Equatable, Sendable {
        let id: String
        let kind: SessionGroups.Group.Kind
        var state: Work.State
        let title: String
        var sessionIDs: [String]
    }

    private(set) var reasons: Set<Reason> = []
    private(set) var cooldownUntil: Date?
    private var slots: [SlotGroup]?
    private var slotOrder: ListOrder?
    /// Sessions that arrived or woke while the list was frozen.
    private(set) var pending: [SessionSummary] = []
    private(set) var pendingCount = 0

    func isFrozen(at now: Date = Date()) -> Bool {
        if !reasons.isEmpty { return true }
        if let cooldownUntil { return now < cooldownUntil }
        return false
    }

    mutating func begin(_ reason: Reason) {
        reasons.insert(reason)
    }

    mutating func end(_ reason: Reason, at now: Date = Date(), withCooldown: Bool = true) {
        reasons.remove(reason)
        if withCooldown {
            touch(at: now)
        }
    }

    /// Extends the 1.5 s cooldown after a click, tap, or scroll ends.
    mutating func touch(at now: Date = Date()) {
        let until = now.addingTimeInterval(Self.cooldown)
        if let existing = cooldownUntil {
            cooldownUntil = max(existing, until)
        } else {
            cooldownUntil = until
        }
    }

    /// Applies `live` order right away and clears queued updates. Active freeze reasons stay on.
    mutating func reorder(with live: SessionGroups) {
        slots = live.groups.map {
            SlotGroup(
                id: $0.id,
                kind: $0.kind,
                state: $0.state,
                title: $0.title,
                sessionIDs: $0.sessions.map(\.id)
            )
        }
        slotOrder = live.order
        pending = []
        pendingCount = 0
        cooldownUntil = nil
    }

    /// Applies a user-initiated change for `sessionID` (such as pin, later, archive, unarchive, or
    /// bring back) without flushing queued background arrivals or reordering unrelated rows.
    mutating func applyUserChange(_ live: SessionGroups, sessionID: String) {
        guard var frozen = slots, slotOrder == live.order else {
            let savedCooldown = cooldownUntil
            reorder(with: live)
            cooldownUntil = savedCooldown
            return
        }

        for index in frozen.indices {
            frozen[index].sessionIDs.removeAll { $0 == sessionID }
        }
        frozen.removeAll { $0.sessionIDs.isEmpty }

        var liveStateByID: [String: Work.State] = [:]
        for workState in Work.State.allCases {
            for session in live[workState] {
                liveStateByID[session.id] = workState
            }
        }

        if let targetGroupIndex = live.groups.firstIndex(where: { $0.sessions.contains(where: { $0.id == sessionID }) }) {
            let targetGroup = live.groups[targetGroupIndex]
            if let frozenIndex = frozen.firstIndex(where: { $0.id == targetGroup.id }) {
                let liveIDs = targetGroup.sessions.map(\.id)
                let livePos = liveIDs.firstIndex(of: sessionID) ?? liveIDs.count
                let insertAt = frozen[frozenIndex].sessionIDs.firstIndex { existingID in
                    guard let existingPos = liveIDs.firstIndex(of: existingID) else { return false }
                    return existingPos > livePos
                } ?? frozen[frozenIndex].sessionIDs.endIndex
                frozen[frozenIndex].sessionIDs.insert(sessionID, at: insertAt)
            } else {
                let initialState: Work.State
                switch targetGroup.kind {
                case let .state(state):
                    initialState = state
                case .pinned, .project:
                    initialState = Self.topState(
                        for: [sessionID],
                        fallback: targetGroup.state,
                        liveStateByID: liveStateByID
                    )
                }
                let newGroup = SlotGroup(
                    id: targetGroup.id,
                    kind: targetGroup.kind,
                    state: initialState,
                    title: targetGroup.title,
                    sessionIDs: [sessionID]
                )
                let liveGroupIndices = Dictionary(
                    uniqueKeysWithValues: live.groups.enumerated().map { ($0.element.id, $0.offset) }
                )
                let insertAt = frozen.firstIndex { existing in
                    if live.order == .state {
                        return Self.stateGroupRank(existing.kind) > Self.stateGroupRank(newGroup.kind)
                    }
                    guard let existingPos = liveGroupIndices[existing.id] else { return false }
                    return existingPos > targetGroupIndex
                } ?? frozen.endIndex
                frozen.insert(newGroup, at: insertAt)
            }
        }

        for index in frozen.indices {
            switch frozen[index].kind {
            case .state:
                break
            case .pinned, .project:
                frozen[index].state = Self.topState(
                    for: frozen[index].sessionIDs,
                    fallback: frozen[index].state,
                    liveStateByID: liveStateByID
                )
            }
        }

        if frozen.isEmpty {
            slots = nil
            pending = []
            pendingCount = 0
            return
        }
        slots = frozen
        reconcilePending(frozen: frozen, live: live)
    }

    /// Returns the groups to show for `live`. When frozen, existing rows stay in their slots with
    /// live data, absent sessions drop out, and new arrivals wait in `pending`.
    mutating func display(_ live: SessionGroups, at now: Date = Date()) -> [SessionGroups.Group] {
        if !isFrozen(at: now) || slots == nil || slots?.isEmpty == true || slotOrder != live.order {
            reorder(with: live)
            return live.groups
        }
        guard var frozen = slots else {
            reorder(with: live)
            return live.groups
        }

        var liveByID: [String: SessionSummary] = [:]
        var liveNonDoneIDs = Set<String>()
        for group in live.groups {
            liveNonDoneIDs.formUnion(group.nonDoneIDs)
            for session in group.sessions {
                liveByID[session.id] = session
            }
        }

        var result: [SessionGroups.Group] = []
        for index in frozen.indices {
            frozen[index].sessionIDs.removeAll { liveByID[$0] == nil }
            let sessions = frozen[index].sessionIDs.compactMap { liveByID[$0] }
            guard !sessions.isEmpty else { continue }
            result.append(SessionGroups.Group(
                id: frozen[index].id,
                kind: frozen[index].kind,
                state: frozen[index].state,
                title: frozen[index].title,
                sessions: sessions,
                order: live.order,
                nonDoneIDs: liveNonDoneIDs.intersection(frozen[index].sessionIDs)
            ))
        }
        frozen.removeAll { $0.sessionIDs.isEmpty }
        if frozen.isEmpty {
            if live.groups.isEmpty {
                slots = nil
                pending = []
                pendingCount = 0
                return []
            }
            reorder(with: live)
            return live.groups
        }
        slots = frozen
        reconcilePending(frozen: frozen, live: live)
        return result
    }

    private mutating func reconcilePending(frozen: [SlotGroup], live: SessionGroups) {
        var liveGroupByID: [String: String] = [:]
        for group in live.groups {
            for session in group.sessions {
                liveGroupByID[session.id] = group.id
            }
        }
        let placedIDs = Set(frozen.flatMap(\.sessionIDs))
        let newArrivals = live.all.filter { !placedIDs.contains($0.id) }
        pending = newArrivals
        let movedCount = Self.movedCount(
            frozen: frozen,
            live: live,
            liveGroupByID: liveGroupByID,
            placedIDs: placedIDs
        )
        pendingCount = newArrivals.count + movedCount
    }

    private static func stateGroupRank(_ kind: SessionGroups.Group.Kind) -> Int {
        switch kind {
        case .state(.needsYou): return 0
        case .pinned: return 1
        case .state(.ready): return 2
        case .state(.working): return 3
        case .state(.done): return 4
        case .project: return 5
        }
    }

    private static func stateRank(_ state: Work.State) -> Int {
        switch state {
        case .needsYou: return 0
        case .ready: return 1
        case .working: return 2
        case .done: return 3
        }
    }

    private static func topState(
        for sessionIDs: [String],
        fallback: Work.State,
        liveStateByID: [String: Work.State]
    ) -> Work.State {
        sessionIDs.compactMap { liveStateByID[$0] }.min { stateRank($0) < stateRank($1) } ?? fallback
    }

    private static func movedCount(
        frozen: [SlotGroup],
        live: SessionGroups,
        liveGroupByID: [String: String],
        placedIDs: Set<String>
    ) -> Int {
        var moved = 0
        for group in frozen {
            for id in group.sessionIDs {
                if let liveGroupID = liveGroupByID[id], liveGroupID != group.id {
                    moved += 1
                }
            }
            let liveGroup = live.groups.first { $0.id == group.id }
            let groupSet = Set(group.sessionIDs)
            let liveExisting = liveGroup?.sessions.map(\.id).filter {
                placedIDs.contains($0) && groupSet.contains($0)
            } ?? []
            let liveIndex = Dictionary(uniqueKeysWithValues: liveExisting.enumerated().map { ($0.element, $0.offset) })
            let positions = group.sessionIDs.compactMap { liveIndex[$0] }
            moved += positions.count - longestIncreasingLength(positions)
        }
        return moved
    }

    /// Patience-sorting LIS length in O(n log n) so large Done groups stay fast.
    private static func longestIncreasingLength(_ values: [Int]) -> Int {
        var tails: [Int] = []
        tails.reserveCapacity(values.count)
        for value in values {
            var low = 0
            var high = tails.count
            while low < high {
                let mid = (low + high) / 2
                if tails[mid] < value {
                    low = mid + 1
                } else {
                    high = mid
                }
            }
            if low == tails.count {
                tails.append(value)
            } else {
                tails[low] = value
            }
        }
        return tails.count
    }
}

/// Guards inline row actions against accidental presses right after a row or action changes.
struct RowActionGuard: Equatable, Sendable {
    struct Key: Hashable, Sendable {
        let sessionID: String
        let why: String
        let asksID: String?
        let action: String
        let alsoAsks: [String]

        init(
            sessionID: String,
            why: String,
            asksID: String?,
            action: String,
            alsoAsks: [String] = []
        ) {
            self.sessionID = sessionID
            self.why = why
            self.asksID = asksID
            self.action = action
            self.alsoAsks = alsoAsks.sorted()
        }

        init(
            session: SessionSummary,
            action: Work.Action,
            approval: ApprovalRequest? = nil,
            question: UserQuestion? = nil,
            alsoAsks: [String] = []
        ) {
            self.init(
                sessionID: session.id,
                why: session.work?.why ?? "",
                asksID: approval?.id ?? question?.id ?? session.work?.asks?.id,
                action: action.rawValue,
                alsoAsks: alsoAsks
            )
        }
    }

    private struct Slot: Hashable, Sendable {
        let sessionID: String
        let action: String
    }

    private struct Entry: Equatable, Sendable {
        let key: Key
        let armedAt: ContinuousClock.Instant
    }

    static let delay = ApprovalGuard.delay

    private var entries: [Slot: Entry] = [:]

    /// Updates one `(sessionID, action)` slot without clearing sibling buttons. Changing `why`,
    /// `asksID`, or the sorted `alsoAsks` set resets its 600 ms guard.
    mutating func update(
        sessionID: String,
        why: String,
        asksID: String?,
        action: Work.Action?,
        alsoAsks: [String] = [],
        now: ContinuousClock.Instant = .now
    ) {
        guard let action else {
            clear(sessionID: sessionID)
            return
        }
        update(
            Key(
                sessionID: sessionID,
                why: why,
                asksID: asksID,
                action: action.rawValue,
                alsoAsks: alsoAsks
            ),
            now: now
        )
    }

    mutating func update(_ next: Key, now: ContinuousClock.Instant = .now) {
        let slot = Slot(sessionID: next.sessionID, action: next.action)
        if let existing = entries[slot], existing.key == next {
            return
        }
        entries[slot] = Entry(key: next, armedAt: now + Self.delay)
    }

    mutating func clear(sessionID: String, action: Work.Action? = nil) {
        if let action {
            entries[Slot(sessionID: sessionID, action: action.rawValue)] = nil
        } else {
            entries = entries.filter { $0.key.sessionID != sessionID }
        }
    }

    /// Returns whether `action` may run at `now`. `stop` skips the guard delay.
    func allows(_ action: Work.Action, for key: Key, at now: ContinuousClock.Instant = .now) -> Bool {
        if action == .stop { return true }
        guard key.action == action.rawValue else { return false }
        let slot = Slot(sessionID: key.sessionID, action: key.action)
        guard let entry = entries[slot], entry.key == key else { return false }
        return now >= entry.armedAt
    }

    func allows(
        sessionID: String,
        why: String,
        asksID: String?,
        action: Work.Action,
        alsoAsks: [String] = [],
        at now: ContinuousClock.Instant = .now
    ) -> Bool {
        if action == .stop { return true }
        return allows(
            action,
            for: Key(
                sessionID: sessionID,
                why: why,
                asksID: asksID,
                action: action.rawValue,
                alsoAsks: alsoAsks
            ),
            at: now
        )
    }
}

/// Decides which inline controls are safe and allowed for a session row.
enum ListRowActions: Equatable, Sendable {
    struct ApprovalPlan: Equatable, Sendable {
        let approval: ApprovalRequest
        let canApproveInline: Bool
        let allowTitle: String
        let refuseTitle: String
        let alwaysTitle: String?
        /// Matching pending sandboxed commands in the same project (excluding `approval.id`, max 50).
        let alsoAsks: [String]
        let sameCommandNote: String?
        /// Exact command text to render when `work.line` leaves it out.
        let exactCommand: String?
    }

    enum QuestionLayout: Equatable, Sendable {
        case pills([String], offersOther: Bool)
        case stacked([String], offersOther: Bool)
        case inlineField
        case openForm(title: String)
    }

    struct QuestionPlan: Equatable, Sendable {
        let question: UserQuestion
        let layout: QuestionLayout

        var allowsCustomInput: Bool {
            question.allowCustom || question.choices.isEmpty
        }

        var offersOther: Bool {
            switch layout {
            case let .pills(_, offersOther), let .stacked(_, offersOther):
                return offersOther
            case .inlineField, .openForm:
                return false
            }
        }
    }

    struct WorkPlan: Equatable, Sendable {
        let next: Work.Step?
        let also: [Work.Step]
        let note: String?
        let showsStop: Bool
    }

    case approval(ApprovalPlan)
    case question(QuestionPlan)
    case secret
    case work(WorkPlan)
    case none

    static let maxInlineOptionLength = 24
    static let maxInlinePills = 3
    static let maxStackedOptions = 4
    static let maxBatchApprovals = 50

    /// Archiving is blocked while work (agent run, checks, or merge) is in progress.
    static func canArchive(_ session: SessionSummary) -> Bool {
        session.work.map { $0.state != .working } ?? !session.isActive
    }

    static func guardKey(
        for session: SessionSummary,
        action: Work.Action,
        approval: ApprovalRequest? = nil,
        question: UserQuestion? = nil,
        alsoAsks: [String] = []
    ) -> RowActionGuard.Key {
        RowActionGuard.Key(
            session: session,
            action: action,
            approval: approval,
            question: question,
            alsoAsks: alsoAsks
        )
    }

    static func resolve(
        for session: SessionSummary,
        approval: ApprovalRequest? = nil,
        question: UserQuestion? = nil,
        sameInProject: [PendingWork.SameCommand] = [],
        lineReason: String = ""
    ) -> ListRowActions {
        if let approval {
            let text = ApprovalText(approval)
            let canApprove = text.canApproveFromCard(approval)
            let known = session.work.flatMap {
                $0.reason == .approval && ($0.asks == nil || $0.asks?.id == approval.id) ? $0 : nil
            }
            let matches: [PendingWork.SameCommand]
            if canApprove, text.isCommand {
                var seen = Set([approval.id])
                matches = Array(sameInProject.filter { seen.insert($0.id).inserted }.prefix(maxBatchApprovals))
            } else {
                matches = []
            }
            let note: String?
            if matches.count == 1 {
                note = Copy.List.sameCommandOne(matches[0].title)
            } else if matches.count > 1 {
                note = Copy.List.sameCommandMany(matches.count)
            } else {
                note = nil
            }
            let allowTitle: String
            if !canApprove {
                allowTitle = Copy.Row.look
            } else if matches.isEmpty {
                allowTitle = known?.offers(.allow)?.title ?? Copy.Row.allow
            } else {
                allowTitle = Copy.List.allowAll(matches.count + 1)
            }
            return .approval(ApprovalPlan(
                approval: approval,
                canApproveInline: canApprove,
                allowTitle: allowTitle,
                refuseTitle: known?.offers(.refuse)?.title ?? Copy.Row.refuse,
                alwaysTitle: canApprove && text.isCommand ? known?.offers(.alwaysAllow)?.title : nil,
                alsoAsks: matches.map(\.id),
                sameCommandNote: note,
                exactCommand: canApprove ? text.command(besides: lineReason) : nil
            ))
        }

        if let question {
            let known = session.work.flatMap {
                $0.reason == .question && ($0.asks == nil || $0.asks?.id == question.id) ? $0 : nil
            }
            let choices = question.choices
            let layout: QuestionLayout
            if choices.isEmpty {
                layout = .inlineField
            } else if choices.count <= maxInlinePills && choices.allSatisfy({ $0.count <= maxInlineOptionLength }) {
                layout = .pills(choices, offersOther: question.allowCustom)
            } else if !question.allowCustom && choices.count <= maxStackedOptions {
                // Keep all options directly tappable instead of hiding them behind Other or deadlocking.
                layout = .stacked(choices, offersOther: false)
            } else {
                layout = .openForm(title: known?.offers(.answer)?.title ?? Copy.Row.answer)
            }
            return .question(QuestionPlan(question: question, layout: layout))
        }

        if session.work?.reason == .secret {
            return .secret
        }

        // Suppress stale work actions while waiting for an approval or question payload.
        if session.isWaiting {
            return .none
        }

        if let work = session.work {
            // Wait for the approval or question payload before showing inline action buttons.
            if work.reason == .approval || work.reason == .question {
                return .none
            }
            let next = work.next.flatMap { $0.action == nil ? nil : $0 }
            let also = work.also.filter { $0.action != nil }
            let note = next?.note.flatMap { work.line.contains($0) ? nil : $0 }
            let offersStop = next?.action == .stop || also.contains { $0.action == .stop }
            let showsStop = offersStop || (session.isActive && work.reason != .landing)
            if next == nil && also.isEmpty && !showsStop {
                return .none
            }
            return .work(WorkPlan(next: next, also: also, note: note, showsStop: showsStop))
        }

        if session.isActive {
            return .work(WorkPlan(next: nil, also: [], note: nil, showsStop: true))
        }
        return .none
    }
}

/// Tracks the 6-second undo strip and holds deferred delete `kept`/`note` until expiry.
struct ListUndo: Equatable, Sendable {
    static let duration: TimeInterval = 6

    enum Action: Equatable, Sendable {
        case project(ProjectMove)
        case folder(previous: String)
        case pin(previous: Bool)
        case later(previous: String?, isOff: Bool = false)
        case archive(previous: Bool)
        case delete(kept: String?, note: String?)
    }

    struct Entry: Equatable, Sendable {
        let token: Int
        let sessionID: String
        let title: String
        let action: Action
        let expiresAt: Date

        var summary: String {
            let verb: String
            switch action {
            case let .project(move): verb = move.verb
            case .folder: verb = Copy.List.movedVerb
            case let .pin(previous):
                verb = previous ? Copy.List.unpinnedVerb : Copy.List.pinnedVerb
            case let .later(_, isOff):
                verb = isOff ? Copy.List.broughtBackVerb : Copy.List.laterVerb
            case let .archive(previous):
                verb = previous ? Copy.List.unarchivedVerb : Copy.List.archivedVerb
            case .delete:
                verb = Copy.List.deletedVerb
            }
            return Copy.List.undidMove(verb, title)
        }

        var receipt: String {
            let verb: String
            switch action {
            case let .project(move): verb = move.inverse.verb
            case let .pin(previous): verb = previous ? Copy.List.pinnedVerb : Copy.List.unpinnedVerb
            case let .archive(previous): verb = previous ? Copy.List.archivedVerb : Copy.List.unarchivedVerb
            case let .later(previous, _): verb = previous == nil ? Copy.List.broughtBackVerb : Copy.List.laterVerb
            case .delete, .folder: verb = Copy.List.broughtBackVerb
            }
            return Copy.List.undidMove(verb, title)
        }

        var deferredDeleteNotice: Outcome? {
            guard case let .delete(kept, note) = action, kept != nil || note != nil else { return nil }
            return Outcome(kept: kept, note: note)
        }
    }

    struct Outcome: Equatable, Sendable {
        let kept: String?
        let note: String?
    }

    private var receipt: String?
    private var completedAt: Date?
    var completed: String? {
        guard let completedAt, Date().timeIntervalSince(completedAt) < 3 else { return nil }
        return receipt
    }
    private(set) var current: Entry?
    private(set) var isUndoing = false
    private var nextToken = 0
    private var inFlight: [Int: Entry] = [:]

    var isActive: Bool { isActive(at: Date()) }

    func isActive(at now: Date) -> Bool {
        guard let current else { return false }
        return now < current.expiresAt
    }

    /// Starts a new undo window and returns any deferred delete notices that can no longer be
    /// undone (a displaced non-in-flight delete, or the new entry when `serverDeadline <= now`).
    @discardableResult
    mutating func push(
        sessionID: String,
        title: String,
        action: Action,
        now: Date = Date(),
        serverDeadline: Date? = nil
    ) -> [Outcome] {
        receipt = nil
        var notices: [Outcome] = []
        if let existing = current, inFlight[existing.token] == nil, let notice = existing.deferredDeleteNotice {
            notices.append(notice)
        }
        current = nil
        isUndoing = false

        var expiresAt = now.addingTimeInterval(Self.duration)
        if let serverDeadline {
            expiresAt = min(expiresAt, serverDeadline)
        }
        nextToken += 1
        let entry = Entry(
            token: nextToken,
            sessionID: sessionID,
            title: title,
            action: action,
            expiresAt: expiresAt
        )
        guard expiresAt > now else {
            if let notice = entry.deferredDeleteNotice {
                notices.append(notice)
            }
            return notices
        }
        current = entry
        return notices
    }

    mutating func beginUndo(at now: Date = Date()) -> Entry? {
        guard !isUndoing, let current, now < current.expiresAt else { return nil }
        isUndoing = true
        inFlight[current.token] = current
        return current
    }

    /// Finishes the undo identified by `token`, discarding its deferred delete notice without
    /// touching any newer entry.
    mutating func finishUndo(_ token: Int) {
        inFlight.removeValue(forKey: token)
        guard current?.token == token else { return }
        receipt = current?.receipt
        completedAt = Date()
        current = nil
        isUndoing = false
    }

    /// Marks the undo identified by `token` as failed. If it is still current it stays visible
    /// for retry; if it was displaced by a newer action, returns its deferred delete notice.
    @discardableResult
    mutating func failUndo(_ token: Int) -> Outcome? {
        let entry = inFlight.removeValue(forKey: token)
        if current?.token == token {
            isUndoing = false
            return nil
        }
        return entry?.deferredDeleteNotice
    }

    /// Merges non-nil `kept`/`note` fields from a late `session_purged` notice without clearing
    /// values already recorded for that session.
    mutating func updateDeleteNotice(sessionID: String, kept: String?, note: String?) {
        func merged(_ entry: Entry) -> Entry {
            guard entry.sessionID == sessionID, case let .delete(existingKept, existingNote) = entry.action else {
                return entry
            }
            return Entry(
                token: entry.token,
                sessionID: entry.sessionID,
                title: entry.title,
                action: .delete(kept: kept ?? existingKept, note: note ?? existingNote),
                expiresAt: entry.expiresAt
            )
        }
        if let entry = current {
            current = merged(entry)
        }
        for (token, entry) in inFlight {
            inFlight[token] = merged(entry)
        }
    }

    /// Clears the entry once its deadline passes and returns any deferred delete `kept`/`note`.
    @discardableResult
    mutating func expire(at now: Date = Date()) -> Outcome? {
        guard !isUndoing, let entry = current, inFlight[entry.token] == nil, now >= entry.expiresAt else {
            return nil
        }
        current = nil
        return entry.deferredDeleteNotice
    }

    @discardableResult
    mutating func dismiss() -> Outcome? {
        guard let entry = current else { return nil }
        current = nil
        isUndoing = false
        guard inFlight[entry.token] == nil else { return nil }
        return entry.deferredDeleteNotice
    }
}
