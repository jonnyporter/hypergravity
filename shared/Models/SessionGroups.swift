import Foundation

/// How the session list groups rows.
enum ListOrder: String, Codable, CaseIterable, Identifiable, Sendable {
    case state
    case project

    var id: String { rawValue }

    var title: String {
        switch self {
        case .state: return Copy.List.byState
        case .project: return Copy.List.byProject
        }
    }
}

/// The sessions by how they stand (first what needs a person) or by project.
struct SessionGroups: Equatable, Sendable {
    /// The groups include translated headings and plan summaries.
    @MainActor
    final class Cache {
        private var language: String?
        private var value: SessionGroups?
        private var kept: [String: Work] = [:]

        func invalidate() { value = nil }

        /// A working row can change its line without moving or changing a split plan.
        func changed(from old: [SessionSummary], to new: [SessionSummary]) {
            guard value != nil else { return }
            guard old.count == new.count else { return invalidate() }
            for (before, after) in zip(old, new) where before != after {
                var updated = before
                updated.work = after.work
                guard updated == after, !before.isArchived, !before.isLater,
                      before.work?.state == .working, after.work?.state == .working,
                      before.work?.order == after.work?.order,
                      before.work?.group == nil, after.work?.group == nil,
                      value?.replaceWorkingRow(after) == true else { return invalidate() }
            }
        }

        func groups(
            order: ListOrder, kept: [String: Work] = [:], build: () -> SessionGroups
        ) -> SessionGroups {
            let tag = AppLanguage.current
            if let value, value.order == order, self.kept == kept, language == tag { return value }
            language = tag
            let updated = build()
            self.kept = kept
            value = updated
            return updated
        }
    }

    /// One roof row grouping linked split-plan parts across the session list.
    struct PlanRoof: Equatable, Identifiable, Sendable {
        let id: String
        let title: String
        let state: Work.State
        let summary: String
        let sessions: [SessionSummary]
        let totalParts: Int
    }

    /// Row displayed inside a group when split-plan parts fold under one roof.
    enum Entry: Equatable, Identifiable, Sendable {
        case session(SessionSummary)
        case plan(PlanRoof)

        var id: String {
            switch self {
            case let .session(session): return "session:\(session.id)"
            case let .plan(roof): return "plan:\(roof.id)"
            }
        }
    }

    struct Group: Equatable, Identifiable, Sendable {
        enum Kind: Hashable, Sendable {
            case state(Work.State)
            case pinned
            case project(String)
        }

        let id: String
        let kind: Kind
        /// For state groups, that state; for pinned or project groups, the highest-urgency state inside.
        let state: Work.State
        let title: String
        var sessions: [SessionSummary]
        let order: ListOrder
        /// IDs whose effective state (including `kept`) is not `.done`.
        let nonDoneIDs: Set<String>

        init(
            id: String,
            kind: Kind,
            state: Work.State,
            title: String,
            sessions: [SessionSummary],
            order: ListOrder = .state,
            nonDoneIDs: Set<String>? = nil
        ) {
            self.id = id
            self.kind = kind
            self.state = state
            self.title = title
            self.sessions = sessions
            self.order = order
            if let nonDoneIDs {
                self.nonDoneIDs = nonDoneIDs
            } else {
                self.nonDoneIDs = Set(sessions.compactMap { session in
                    let isNonDone = session.work.map { $0.state != .done } ?? (session.isWaiting || session.isActive)
                    return isNonDone ? session.id : nil
                })
            }
        }

        var count: Int { sessions.count }

        /// Whether any row is hidden when folded with nothing extra kept open.
        var hidesSome: Bool { hidesSome(with: nil) }

        /// Whether any row is hidden when folded while keeping `openID` visible.
        func hidesSome(with openID: String? = nil) -> Bool {
            few(with: openID).count < sessions.count
        }

        /// The newest few rows, keeping `openID`, plus pinned and non-`done` sessions in `By project`.
        func few(with openID: String? = nil) -> [SessionSummary] {
            let limit: Int
            let isProject: Bool
            switch kind {
            case .state(.done):
                limit = SessionGroups.fewDone
                isProject = false
            case .project:
                limit = SessionGroups.fewPerProject
                isProject = true
            case .state, .pinned:
                return sessions
            }
            guard sessions.count > limit else { return sessions }
            let keptIDs = Set(sessions.prefix(limit).map(\.id))
            return sessions.filter { session in
                if keptIDs.contains(session.id) || session.id == openID { return true }
                if isProject {
                    return session.pinned || nonDoneIDs.contains(session.id)
                }
                return false
            }
        }
    }

    /// So many of what is done are shown until someone asks for the rest.
    static let fewDone = 5
    /// So many rows per project are shown in `By project` until someone asks for the rest.
    static let fewPerProject = 3
    /// At most this many sessions show in the menu bar panel.
    static let mostInMenuBar = 5

    let order: ListOrder
    private(set) var groups: [Group] = []
    /// Split-plan groups built from all active sessions, ordered by worst state then recency.
    private(set) var planRoofs: [PlanRoof] = []
    private var roofByID: [String: PlanRoof] = [:]
    /// Active sessions put aside until a wake time or until they need you.
    private(set) var later: [SessionSummary] = []
    /// Archived sessions, newest first.
    private(set) var archived: [SessionSummary] = []
    /// All active (non-later, non-archived) sessions indexed by state, regardless of `order`.
    private var byState: [Work.State: [SessionSummary]] = [:]

    private mutating func replaceWorkingRow(_ row: SessionSummary) -> Bool {
        guard let index = byState[.working]?.firstIndex(where: { $0.id == row.id }) else { return false }
        for i in groups.indices {
            if let j = groups[i].sessions.firstIndex(where: { $0.id == row.id }) {
                groups[i].sessions[j] = row
                byState[.working]?[index] = row
                return true
            }
        }
        return false
    }

    /// - Parameters:
    ///   - sessions: all sessions to organize.
    ///   - kept: how a session stood when someone opened it. It keeps its place in the
    ///     list while it is being read, so that it does not move away under the pointer.
    ///   - order: whether to group by state or by project.
    init(_ sessions: [SessionSummary], kept: [String: Work] = [:], order: ListOrder = .state, projects: [ProjectRow] = []) {
        self.order = order
        let sessions = sessions.filter { !$0.helpsUnseen }
        archived = sessions.filter(\.isArchived).sorted {
            (($0.archivedAt ?? $0.updatedAt), $0.id) > (($1.archivedAt ?? $1.updatedAt), $1.id)
        }
        later = Self.orderedLater(sessions.filter(\.isLater), parse: TimestampFormatter.parse)

        let active = sessions.filter { !$0.isArchived && !$0.isLater }
        // An older helper knows three states, under the names they had.
        let knows = active.contains { $0.work != nil }
        func place(_ session: SessionSummary) -> Work? {
            guard let work = session.work else { return nil }
            guard let old = kept[session.id], old.state == .ready, work.state == .done, old.why == work.why else { return work }
            return old
        }
        let places = Dictionary(active.compactMap { session in place(session).map { (session.id, $0) } }, uniquingKeysWith: { first, _ in first })
        func sessionState(of session: SessionSummary) -> Work.State {
            places[session.id]?.state ?? session.plainState
        }
        func byOrderThenTime(_ a: SessionSummary, _ b: SessionSummary) -> Bool {
            let (oa, ob) = (places[a.id]?.order ?? .max, places[b.id]?.order ?? .max)
            return oa == ob ? (a.updatedAt, a.id) > (b.updatedAt, b.id) : oa < ob
        }

        let sorted = active.sorted(by: byOrderThenTime)
        for workState in Work.State.displayOrder {
            let these = sorted.filter { sessionState(of: $0) == workState }
            if !these.isEmpty { byState[workState] = these }
        }

        switch order {
        case .state:
            if let needsYou = byState[.needsYou] {
                groups.append(Group(
                    id: "state:\(Work.State.needsYou.rawValue)",
                    kind: .state(.needsYou),
                    state: .needsYou,
                    title: knows ? Work.State.needsYou.title : Work.State.needsYou.oldTitle,
                    sessions: needsYou,
                    order: .state
                ))
            }
            let pinned = active
                .filter { $0.pinned && sessionState(of: $0) != .needsYou }
                .sorted { a, b in
                    let (sa, sb) = (sessionState(of: a).rank, sessionState(of: b).rank)
                    return sa == sb ? byOrderThenTime(a, b) : sa < sb
                }
            if !pinned.isEmpty {
                let topState = pinned.map(sessionState(of:)).min { $0.rank < $1.rank } ?? .ready
                groups.append(Group(
                    id: "pinned",
                    kind: .pinned,
                    state: topState,
                    title: Copy.List.pinned,
                    sessions: pinned,
                    order: .state
                ))
            }
            for workState in [Work.State.ready, .working, .done] {
                let these = (byState[workState] ?? []).filter { !$0.pinned }
                guard !these.isEmpty else { continue }
                groups.append(Group(
                    id: "state:\(workState.rawValue)",
                    kind: .state(workState),
                    state: workState,
                    title: knows ? workState.title : workState.oldTitle,
                    sessions: these,
                    order: .state
                ))
            }

        case .project:
            let bucketed = Dictionary(grouping: active) {
                $0.hasNoProject ? WithoutProject.folder : Self.normalizedProjectPath($0.effectiveProjectPath)
            }
            let archived = Set(projects.filter { $0.archived }.map { Self.normalizedProjectPath($0.path) })
            let pinned = Set(projects.filter { $0.pinned }.map { "project:" + Self.normalizedProjectPath($0.path) })
            let projectGroups: [Group] = bucketed.compactMap { path, members in
                let ordered = members.sorted { a, b in
                    let (sa, sb) = (sessionState(of: a), sessionState(of: b))
                    let aNeeds = sa == .needsYou
                    let bNeeds = sb == .needsYou
                    if aNeeds != bNeeds { return aNeeds }
                    if a.pinned != b.pinned { return a.pinned }
                    if sa.rank != sb.rank { return sa.rank < sb.rank }
                    return byOrderThenTime(a, b)
                }
                let topState = ordered.map(sessionState(of:)).min { $0.rank < $1.rank } ?? .done
                if archived.contains(path), topState != .needsYou { return nil }
                let nonDone = Set(ordered.filter { sessionState(of: $0) != .done }.map(\.id))
                return Group(
                    id: "project:\(path)",
                    kind: .project(path),
                    state: topState,
                    title: Self.projectName(for: path),
                    sessions: ordered,
                    order: .project,
                    nonDoneIDs: nonDone
                )
            }
            let ranked = projectGroups.map { group in
                (group: group, recent: group.sessions.lazy.map(\.updatedAt).max() ?? "", name: group.title.lowercased())
            }
            groups = ranked.sorted { a, b in
                if (a.group.state == .needsYou) != (b.group.state == .needsYou) { return a.group.state == .needsYou }
                if pinned.contains(a.group.id) != pinned.contains(b.group.id) { return pinned.contains(a.group.id) }
                if a.group.state != b.group.state { return a.group.state.rank < b.group.state.rank }
                if a.recent != b.recent { return a.recent > b.recent }
                return (a.name, a.group.id) < (b.name, b.group.id)
            }.map(\.group)
        }

        let groupedPlans = Dictionary(grouping: active.filter { $0.work?.group != nil }) { $0.work!.group!.id }
        planRoofs = groupedPlans.compactMap { groupID, members in
            let ordered = members.sorted { a, b in
                let pa = a.work?.group?.part ?? 0
                let pb = b.work?.group?.part ?? 0
                if pa != pb { return pa < pb }
                return (a.updatedAt, a.id) > (b.updatedAt, b.id)
            }
            guard let first = ordered.first, let meta = first.work?.group else { return nil }
            let worstState = ordered.map(sessionState(of:)).min { $0.rank < $1.rank } ?? .done
            let maxOf = ordered.compactMap { $0.work?.group?.of }.max() ?? ordered.count
            let title = ordered.compactMap { $0.work?.group?.title }.first { !$0.isEmpty } ?? meta.title
            let summary = Self.planSummary(for: ordered, stateOf: sessionState(of:))
            return PlanRoof(
                id: groupID,
                title: title.isEmpty ? first.title : title,
                state: worstState,
                summary: summary,
                sessions: ordered,
                totalParts: max(maxOf, ordered.count)
            )
        }.sorted { a, b in
            if a.state.rank != b.state.rank { return a.state.rank < b.state.rank }
            let aRecent = a.sessions.map(\.updatedAt).max() ?? ""
            let bRecent = b.sessions.map(\.updatedAt).max() ?? ""
            if aRecent != bRecent { return aRecent > bRecent }
            return (a.title.lowercased(), a.id) < (b.title.lowercased(), b.id)
        }
        roofByID = Dictionary(uniqueKeysWithValues: planRoofs.map { ($0.id, $0) })
    }

    /// Parse each date once, even if it is compared with many others.
    static func newest(_ sessions: [SessionSummary], limit: Int, parse: (String) -> Date?) -> [SessionSummary] {
        let dated = sessions.filter { !$0.isArchived }.map { (session: $0, date: parse($0.updatedAt)) }
        return dated.sorted { a, b in
            switch (a.date, b.date) {
            case let (ad?, bd?) where ad != bd: return ad > bd
            case (_?, nil): return true
            case (nil, _?): return false
            default:
                if a.session.updatedAt != b.session.updatedAt { return a.session.updatedAt > b.session.updatedAt }
                return a.session.id < b.session.id
            }
        }.prefix(max(0, limit)).map(\.session)
    }

    static func orderedLater(_ sessions: [SessionSummary], parse: (String) -> Date?) -> [SessionSummary] {
        let dated = sessions.map { (session: $0, date: $0.laterUntil.flatMap(parse)) }
        return dated.sorted { a, b in
            switch (a.date, b.date) {
            case let (ad?, bd?) where ad != bd: return ad < bd
            case (_?, nil): return true
            case (nil, _?): return false
            default: return (a.session.updatedAt, a.session.id) > (b.session.updatedAt, b.session.id)
            }
        }.map(\.session)
    }

    func planRoof(id: String) -> PlanRoof? { roofByID[id] }

    /// Groups that still contain at least one visible entry after split-plan folding.
    var visibleGroups: [Group] { visibleGroups(with: nil) }

    /// Groups that still contain at least one visible entry after folding while keeping `openID` visible.
    func visibleGroups(with openID: String? = nil) -> [Group] {
        groups.filter { !entries(in: $0, with: openID).isEmpty }
    }

    /// Whether any visual entry in `group` is hidden when folded while keeping `openID` visible.
    func hidesEntries(in group: Group, with openID: String? = nil) -> Bool {
        entries(in: group, with: openID).count < allEntries(in: group).count
    }

    /// Collapses split-plan parts in `group` into one roof entry under the plan's worst state,
    /// then applies `fewDone` / `fewPerProject` limits to the folded entries.
    func entries(in group: Group, with openID: String? = nil, expanded: Bool = false) -> [Entry] {
        let folded = allEntries(in: group)
        if expanded { return folded }
        let limit: Int
        let isProject: Bool
        switch group.kind {
        case .state(.done):
            limit = SessionGroups.fewDone
            isProject = false
        case .project:
            limit = SessionGroups.fewPerProject
            isProject = true
        case .state, .pinned:
            return folded
        }
        guard folded.count > limit else { return folded }
        let keptIDs = Set(folded.prefix(limit).map(\.id))
        return folded.filter { entry in
            if keptIDs.contains(entry.id) { return true }
            switch entry {
            case let .session(session):
                if session.id == openID { return true }
                return isProject && (session.pinned || group.nonDoneIDs.contains(session.id))
            case let .plan(roof):
                if let openID, roof.sessions.contains(where: { $0.id == openID }) { return true }
                return isProject && (roof.state != .done || roof.sessions.contains(where: \.pinned))
            }
        }
    }

    private func allEntries(in group: Group) -> [Entry] {
        var result: [Entry] = []
        var emittedPlans: Set<String> = []
        for session in group.sessions {
            guard let groupID = session.work?.group?.id, let roof = roofByID[groupID] else {
                result.append(.session(session))
                continue
            }
            guard Self.shouldShow(roof, in: group.kind) else { continue }
            if emittedPlans.insert(groupID).inserted {
                result.append(.plan(roof))
            }
        }
        return result
    }

    static func shouldShow(_ roof: PlanRoof, in kind: Group.Kind) -> Bool {
        switch kind {
        case .project:
            return true
        case .pinned:
            return roof.state != .needsYou && roof.sessions.contains(where: \.pinned)
        case let .state(bucket):
            let belongsInPinned = roof.state != .needsYou && roof.sessions.contains(where: \.pinned)
            return !belongsInPinned && roof.state == bucket
        }
    }

    static func planSummary(for sessions: [SessionSummary]) -> String {
        planSummary(for: sessions) { session in session.work?.state ?? session.plainState }
    }

    private static func planSummary(for sessions: [SessionSummary], stateOf: (SessionSummary) -> Work.State) -> String {
        var working = 0
        var waitingNames: [String] = []
        var needsYou = 0
        var ready = 0
        var done = 0
        for session in sessions {
            let state = stateOf(session)
            if state == .working, let waitsFor = session.work?.group?.waitsFor, !waitsFor.isEmpty {
                waitingNames.append(waitsFor)
                continue
            }
            switch state {
            case .working: working += 1
            case .needsYou: needsYou += 1
            case .ready: ready += 1
            case .done: done += 1
            }
        }
        var parts: [String] = []
        if working > 0 { parts.append(Copy.Summary.working(working)) }
        if waitingNames.count == 1 {
            parts.append(Copy.Summary.waitsFor(waitingNames[0]))
        } else if waitingNames.count > 1 {
            parts.append(Copy.Summary.waiting(waitingNames.count))
        }
        if needsYou > 0 {
            parts.append(Copy.Summary.needsYou(needsYou))
        }
        if ready > 0 { parts.append(Copy.Summary.ready(ready)) }
        if done > 0 { parts.append(Copy.Summary.done(done)) }
        return AppLanguage.current == "en" ? parts.joined(separator: ", ") : parts.formatted(.list(type: .and).locale(AppLanguage.locale))
    }

    /// As they stand in the list, for the number keys and arrow navigation.
    var all: [SessionSummary] { groups.flatMap(\.sessions) }

    subscript(_ state: Work.State) -> [SessionSummary] { byState[state] ?? [] }

    var waiting: [SessionSummary] { self[.needsYou] }

    /// Up to 5 active sessions in priority order (`Needs you`, `Ready`, `Working`).
    /// Never includes `Done`, `Later`, or `Archived`.
    var menuBarSessions: [SessionSummary] {
        Array((self[.needsYou] + self[.ready] + self[.working]).prefix(Self.mostInMenuBar))
    }

    /// The one after the current one among those that need you, starting over at the end.
    func nextWaiting(after id: String?) -> SessionSummary? {
        let waiting = waiting
        guard let id, let index = waiting.firstIndex(where: { $0.id == id }) else { return waiting.first }
        return waiting[(index + 1) % waiting.count]
    }

    private static func normalizedProjectPath(_ path: String) -> String {
        var trimmed = path
        while trimmed.count > 1, trimmed.hasSuffix("/") {
            trimmed.removeLast()
        }
        return trimmed.isEmpty ? "/" : trimmed
    }

    private static func projectName(for path: String) -> String {
        if path == WithoutProject.folder { return Copy.Screen.labelNoFolder }
        let trimmed = path.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        if trimmed.isEmpty { return "/" }
        let name = (path as NSString).lastPathComponent
        return name.isEmpty ? path : name
    }
}

extension Work.State {
    fileprivate static let displayOrder: [Work.State] = [.needsYou, .ready, .working, .done]

    fileprivate var rank: Int {
        switch self {
        case .needsYou: return 0
        case .ready: return 1
        case .working: return 2
        case .done: return 3
        }
    }

    var title: String {
        switch self {
        case .needsYou: return Copy.List.needsYou
        case .ready: return Copy.List.ready
        case .working: return Copy.List.working
        case .done: return Copy.List.done
        }
    }

    fileprivate var oldTitle: String {
        switch self {
        case .needsYou: return Copy.Screen.labelNeedsYou
        case .done: return Copy.Screen.labelEarlier
        case .ready, .working: return title
        }
    }
}

extension SessionSummary {
    /// It asks something and cannot go on without an answer.
    var isWaiting: Bool {
        hasPendingApproval || hasPendingQuestion || activeState == .waitingApproval || activeState == .waitingAnswer
    }

    /// Since when something is under way, for a clock that runs. `nil` while nothing is, also while
    /// it waits for an answer.
    var runsSince: Date? {
        switch work?.reason {
        case .checking?: return work?.checks?.at.flatMap(TimestampFormatter.parse)
        case .landing?: return work?.landing?.at.flatMap(TimestampFormatter.parse)
        default: return isActive && !isWaiting ? activeStartedAt.flatMap(TimestampFormatter.parse) : nil
        }
    }

    /// It needs the model that is loaded on the Mac right now.
    var usesLoadedModel: Bool { isActive && worker.isLocal }

    /// As far as it can be told without `work`.
    fileprivate var plainState: Work.State { isWaiting ? .needsYou : isActive ? .working : .done }

    var mark: StatusMark.Kind {
        if let work { return work.mark }
        if isWaiting { return .waiting }
        if isActive { return .working }
        if case let .ended(ending) = RunState(session: self), ending.offersToGoOn { return .unfinished }
        return .done
    }
}

/// Header subtitle formatting for sessions spanning two or more repositories.
enum MultiRepoHeaderText {
    static func multiRepoCount(in work: Work?) -> Int? {
        guard let count = work?.repos?.count, count >= 2 else { return nil }
        return count
    }

    static func subtitle(place: String, isInCopy: Bool, repoCount: Int) -> String? {
        guard repoCount >= 2 else { return nil }
        return isInCopy
            ? Copy.Multi.inCopy(place, count: repoCount)
            : Copy.Multi.plainHeader(place, count: repoCount)
    }

    static func suffix(workerName: String, fast: Bool = false, isInCopy: Bool, repoCount: Int) -> String {
        let name = workerName.trimmingCharacters(in: .whitespacesAndNewlines)
        let worker = [name, fast ? Copy.Agents.speedFast : ""].filter { !$0.isEmpty }.joined(separator: " · ")
        let base = worker.isEmpty ? "" : ", \(worker)"
        return subtitle(place: base, isInCopy: isInCopy, repoCount: repoCount)
            ?? (isInCopy ? Copy.Head.inOwnCopy(base) : base)
    }

    /// Without a project there is no name to begin with, so who works stands alone.
    static func alone(workerName: String, fast: Bool = false) -> String {
        String(suffix(workerName: workerName, fast: fast, isInCopy: false, repoCount: 1).dropFirst(2))
    }
}

/// The line under a title in a list: why the session stands where it stands, then the folder it
/// works in, which goes first where there is no room.
struct SessionLine: Equatable, Sendable {
    /// Code stands between backticks.
    let reason: String
    private(set) var stackedReason: String?
    var folder: String?

    /// - Parameters:
    ///   - approval: what is open, where it is known better than from the list.
    ///   - question: the same.
    init(_ session: SessionSummary, approval: ApprovalRequest? = nil, question: UserQuestion? = nil) {
        let work = session.work
        if session.isWaiting {
            folder = session.projectName
            if let approval {
                let isKnown = work?.reason == .approval && (work?.asks == nil || work?.asks?.id == approval.id)
                reason = isKnown && work?.line.isEmpty == false ? work!.line : ApprovalText(approval).line
            } else if let question {
                reason = question.question.inOneLine
            } else if let work, !work.line.isEmpty {
                // It says what it asks, or that it goes on already. The flag comes a moment later.
                reason = work.line
            } else {
                reason = session.hasPendingQuestion ? Copy.List.asks : Copy.Row.waits
            }
        } else if let work, !work.line.isEmpty {
            reason = work.line
            folder = session.projectName
        } else if let guardLine = work?.guard?.line, !guardLine.isEmpty {
            reason = guardLine
            folder = session.projectName
        } else if session.isActive {
            let focus = session.currentFocus?.inOneLine ?? ""
            if let step = session.planSteps.first(where: { $0.status == .inProgress }) {
                reason = step.title
            } else {
                reason = session.activeState == .runningTool && !focus.isEmpty ? focus : session.activeState.workWords
            }
        } else {
            var ending: String?
            if case let .ended(run) = RunState(session: session) { ending = run.short }
            if let name = session.projectName {
                reason = ending.map { Copy.Summary.ended(name, $0) } ?? Copy.Summary.notStarted(name)
                stackedReason = reason.replacingOccurrences(of: name + ", ", with: name + "\n", options: .anchored)
            } else {
                reason = ending.map { $0.prefix(1).uppercased() + $0.dropFirst() } ?? Copy.Summary.notStartedAlone
            }
        }
    }

    /// For help tags and VoiceOver.
    var plain: String { [reason.withoutMarks, folder].compactMap { $0 }.joined(separator: ", ") }
}
