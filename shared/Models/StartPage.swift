import Foundation

/// What the page before the first word shows: the start page of the Mac and a new session on the iPhone decide the
/// same here. Nothing on it has to be chosen first. Whoever has it open writes, presses Return, and it works.
enum StartPage {
    // MARK: - Who

    enum Somebody: Equatable, Sendable {
        /// Still finding out. The page looks as if there were somebody, because nearly always there is.
        case looking
        case ready(Worker)
        /// In place of the starting points stands one choice: a plan or a free model.
        case nobody

        var worker: Worker? { if case let .ready(worker) = self { worker } else { nil } }
    }

    /// - Parameter hasLoaded: the list of agents and models has been here once.
    static func somebody(_ worker: Worker?, agents: [AgentInfo], hasLoaded: Bool) -> Somebody {
        if let worker { return .ready(worker) }
        return hasLoaded && !agents.contains { $0.state == .checking } ? .nobody : .looking
    }

    /// A plan that many people have already, under the name they know it by.
    struct Plan: Identifiable, Equatable, Sendable {
        let agent: AgentInfo
        /// "ChatGPT", for whom "Codex" says nothing.
        let name: String

        var id: String { agent.id }
        /// What it works through, or why it cannot. That it is not installed or not signed in says the button beside it.
        func note(on device: AgentInfo.Device = .this) -> String {
            // Its program needs no mention where that has the same name.
            let program = name == agent.name ? nil : agent.name
            switch agent.state {
            case .checking: return Copy.Agents.checking
            case .tooOld, .problem: return agent.problem ?? ""
            case .missing where agent.install == nil: return Copy.StartPage.notInstalled(program)
            // Some can only be signed in to where they are, so a phone says where that is.
            case .signedOut where device == .phone && !agent.canSignIn(on: device): return Copy.StartPage.signInOnMac(program)
            case .missing: return program.map(Copy.StartPage.with) ?? Copy.StartPage.notInstalled(nil)
            case .signedOut: return program.map(Copy.StartPage.with) ?? Copy.StartPage.notSignedIn
            case .ready: return program.map(Copy.StartPage.with) ?? ""
            }
        }
    }

    private static let known = ["claude": "Claude", "codex": "ChatGPT", "antigravity": "Google"]

    /// The three that nearly everybody has one of, and whatever else is on the Mac already. The ones that only need a
    /// sign-in come first.
    static func plans(_ agents: [AgentInfo]) -> [Plan] {
        let own = agents.filter { $0.kind == .builtin && $0.placeID == nil && $0.parentID == nil }
        let shown = FirstStartState.agentPriority.compactMap { id in own.first { $0.id == id } }
            + own.filter { !FirstStartState.agentPriority.contains($0.id) && $0.state != .missing }
        let steps = shown.map { $0.state == .missing ? 1 : 0 }
        return zip(shown, steps).enumerated()
            .sorted { ($0.element.1, $0.offset) < ($1.element.1, $1.offset) }
            .map { Plan(agent: $0.element.0, name: known[$0.element.0.id] ?? $0.element.0.name) }
    }

    /// Why the models that are already here do not help. Nobody should have to wonder why theirs was not taken.
    static func tooLarge(_ models: [ModelInfo]) -> String? {
        let large = models.filter { $0.state == .tooLarge }
        guard !large.isEmpty, !models.contains(where: { $0.state == .downloading }) else { return nil }
        return Copy.StartPage.tooLarge(large.map(\.displayName))
    }

    /// Only one of them is filled: what is nearest to working. Where somebody has begun one already, that stays it, and
    /// nothing else asks for a click.
    enum Nearest: Equatable, Sendable { case plan(String), model }

    static func nearest(_ plans: [Plan], canGetModel: Bool, isGettingModel: Bool = false) -> Nearest? {
        if let plan = plans.first(where: { $0.agent.signIn?.hasFailed == false }) { return .plan(plan.id) }
        if isGettingModel { return .model }
        if let plan = plans.first(where: { $0.agent.state == .signedOut && $0.agent.canSignIn() }) { return .plan(plan.id) }
        if canGetModel { return .model }
        return plans.first { $0.agent.state == .missing }.map { .plan($0.id) }
    }

    // MARK: - Where

    /// Where the next one works until somebody chooses: where the newest one was begun. Nothing is ever changed in a
    /// folder that nobody has named, so without any it gets one of its own.
    static func folder(_ sessions: [SessionSummary]) -> String {
        guard let newest = sessions.filter({ !$0.isImportedPhone && $0.placeID == nil }).max(by: { $0.createdAt < $1.createdAt }),
              !newest.hasNoProject else { return WithoutProject.folder }
        return newest.copyOf ?? newest.workspacePath
    }

    // MARK: - What

    /// Something to begin with. It fills the box, and nothing starts by itself.
    struct Point: Identifiable, Equatable, Sendable {
        enum Does: Equatable, Sendable {
            /// The cursor stands behind it. Some end where the person goes on.
            case write(String)
            /// First asks which folder.
            case writeInFolder(String)
            /// Shows a session that waits already.
            case open(String)
        }

        let id: String
        let label: String
        /// Where something stands already, and why it is worth a look.
        var note: String?
        let does: Does

        /// Somebody has begun it already.
        var goesOn: Bool { ["open", "uncommitted"].contains(id) }

        /// The sign in front of it.
        var icon: Icon {
            switch id {
            case "open": .talk
            case "document", "summarize": .document
            case "table": .table
            case "app": .mac
            case "tidy", "organize", "empty_project": .folder
            case "plan": .plan
            case "uncommitted": .changes
            case "checks", "tests": .checks
            case "overview": .ask
            case "web_colors", "web_overview", "empty_web": .browser
            case "web_mobile": .phone
            case "empty_python": .terminal
            // Whatever a newer helper offers is something to write.
            default: .edit
            }
        }
    }

    /// What a page shows of them, under one heading: what goes on already, otherwise a few ideas. Never so many that
    /// somebody has to search, and never without saying what they are.
    struct Offer: Equatable, Sendable {
        let title: String
        let points: [Point]

        init?(_ points: [Point]) {
            let open = points.filter(\.goesOn)
            title = open.isEmpty ? Copy.StartPage.ideas : Copy.StartPage.goingOn
            self.points = Array(open.isEmpty ? points.prefix(3) : open.prefix(2))
            if self.points.isEmpty { return nil }
        }
    }

    static func points(in folder: String, starters: [FolderStarter], sessions: [SessionSummary]) -> [Point] {
        guard !WithoutProject.covers(folder) else { return forEverybody }
        let open = waiting(in: folder, sessions).map {
            Point(id: "open", label: $0.title, note: $0.work?.line.withoutMarks, does: .open($0.id))
        }
        return [open].compactMap { $0 } + starters.map { Point(id: $0.id, label: $0.label, does: .write($0.prompt)) }
    }

    /// What a project is about. An empty folder is about nothing yet, so it offers what anybody can make before a website.
    static func starters(_ found: FolderStartersResponse) -> [FolderStarter] {
        guard found.kind == .empty else { return found.starters }
        return forEverybody.compactMap { point in
            // An app of its own has nothing to do with this folder.
            guard point.id != "app", case let .write(words) = point.does else { return nil }
            return FolderStarter(id: point.id, label: point.label, prompt: words, mode: .agent)
        } + found.starters.prefix(1)
    }

    /// For a conversation in which nothing was said yet. Its folder stands already, so nothing here asks for another one.
    static func points(for session: SessionSummary, starters: [FolderStarter]) -> [Point] {
        points(in: session.hasNoProject ? WithoutProject.folder : session.workspacePath, starters: starters, sessions: []).filter {
            if case .write = $0.does { return true }
            return false
        }
    }

    /// Fills an empty box, or one that was filled from here. Nobody's own words are taken away for it.
    static func mayFill(_ text: String, with points: [Point]) -> Bool {
        text.isEmpty || points.contains { point in
            switch point.does {
            case let .write(words), let .writeInFolder(words): words == text
            case .open: false
            }
        }
    }

    /// What is highest in the list of this project and waits for the person.
    private static func waiting(in folder: String, _ sessions: [SessionSummary]) -> SessionSummary? {
        sessions
            .filter { ($0.copyOf ?? $0.workspacePath) == folder && $0.archivedAt == nil }
            .filter { [.needsYou, .ready].contains($0.work?.state) && $0.work?.reason != .new }
            .min { ($0.work?.order ?? 0, $1.updatedAt) < ($1.work?.order ?? 0, $0.updatedAt) }
    }

    private static var forEverybody: [Point] {
        [
            Point(id: "document", label: Copy.StartPage.document, does: .write(Copy.StartPage.documentText)),
            Point(id: "table", label: Copy.StartPage.table, does: .write(Copy.StartPage.tableText)),
            Point(id: "app", label: Copy.StartPage.app, does: .write(Copy.StartPage.appText)),
            Point(id: "tidy", label: Copy.StartPage.tidy, does: .writeInFolder(Copy.StartPage.tidyText)),
            Point(id: "plan", label: Copy.StartPage.plan, does: .write(Copy.StartPage.planText)),
        ]
    }
}
