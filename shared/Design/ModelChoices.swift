import Foundation

// Everything that is decided where somebody chooses who does the work, without a view: who stands where, how much each
// of them has left, which models are shown and what about them, what a search finds, and what the keys do.

// MARK: - What is left

/// What is left of an agent's plan, or of the memory of this Mac: a part of a ring, a short number, and a sentence that
/// says when it starts over.
struct WhatIsLeft: Equatable, Sendable {
    /// How much of the ring is drawn, 0...1. `nil` where nobody knows.
    var share: Double?
    /// "62%" or "26 GB".
    var number: String?
    /// "62% left, resets today at 4:00 PM"
    var line: String?
    /// The other limits of the same plan, a line each.
    var others: [String] = []
    /// Nothing is left, or hardly anything.
    var isLow = false

    /// Percent from which on it is a warning.
    static let low = 10

    init(share: Double? = nil, number: String? = nil, line: String? = nil, others: [String] = [], isLow: Bool = false) {
        self.share = share
        self.number = number
        self.line = line
        self.others = others
        self.isLow = isLow
    }

    /// The limit that is reached first is the one that ends the work, so that one makes the ring. What counts for one
    /// model only says nothing about the others and stands in the lines below.
    init(plan row: PlanLimits.Row, now: Date = .now, calendar: Calendar = .current, locale: Locale? = nil) {
        let all = [row.main] + row.others
        let whole = all.filter(\.isOfThePlan)
        let spans = whole.isEmpty ? all : whole
        let first = spans.enumerated().min {
            (Self.percent($0.element) ?? 101, $0.offset) < (Self.percent($1.element) ?? 101, $1.offset)
        }?.element ?? row.main
        let percent = Self.percent(first)
        share = percent.map { Double($0) / 100 }
        // After it has started over nobody has counted yet.
        number = first.amount == .startedOver ? nil : percent.map(Copy.Limits.percent)
        isLow = percent.map { $0 <= Self.low } ?? false
        line = Self.line(first, isNamed: spans.count > 1, now: now, calendar: calendar, locale: locale)
        func moment(_ time: Double, _ form: PlanLimits.MomentForm) -> String {
            PlanLimits.moment(time, now: now, calendar: calendar, locale: locale, form: form)
        }
        others = all.filter { $0 != first && $0.amount != .noNumbers }
            .map { Self.line($0, isNamed: true, now: now, calendar: calendar, locale: locale) }
            + [row.lastsUntil.map { Copy.Limits.lastsUntil(moment($0, .sentence)) },
               row.asOf.map { Copy.Limits.asOf(moment($0, .since)) }].compactMap { $0 }
    }

    /// What models can have of the memory: all that the Mac and its apps do not need themselves.
    init(memory: MemoryShare) {
        let room = memory.isModelKnown ? memory.model + memory.free : memory.free
        share = min(max(room / memory.total, 0), 1)
        number = MemoryWords.gigabytes(room)
        line = Copy.Chooser.roomForModels(MemoryWords.gigabytes(room))
    }

    var spoken: String? {
        let lines = ([line] + others).compactMap { $0 }
        return lines.isEmpty ? nil : lines.joined(separator: ". ")
    }

    static func percent(_ span: PlanLimits.Span) -> Int? {
        switch span.amount {
        case let .used(percent): return 100 - percent
        case .usedUp: return 0
        case .startedOver: return 100
        case .noNumbers: return nil
        }
    }

    private static func line(
        _ span: PlanLimits.Span, isNamed: Bool, now: Date, calendar: Calendar, locale: Locale?
    ) -> String {
        let value: String
        switch span.amount {
        case let .used(percent): value = Copy.Chooser.left(100 - percent)
        case .usedUp: value = PlanReading.usedUp
        case .startedOver: value = PlanReading.startedOver
        case .noNumbers: return Copy.Chooser.limitUnknown
        }
        let line = isNamed ? Copy.Limits.named(span.title, value) : value
        guard let resets = span.resetsAt else { return line }
        return Copy.Limits.resetsAfter(
            line, PlanLimits.moment(resets, now: now, calendar: calendar, locale: locale, form: .sentence)
        )
    }
}

// MARK: - Words

/// What the maker says about a model, made short enough for a line in a list.
enum ModelPurpose {
    /// "Sonnet 5.6 · Best for everyday tasks." says "Best for everyday tasks" beside the name "Sonnet 5.6".
    static func words(_ said: String?, beside names: [String?] = []) -> String? {
        guard let said else { return nil }
        var parts = said.split(whereSeparator: { $0 == "·" || $0 == "•" || $0 == "|" || $0.isNewline })
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
        let names = names.compactMap { $0?.lowercased() }.filter { !$0.isEmpty }
        if parts.count > 1, names.contains(where: { parts[0].lowercased().hasPrefix($0) || $0.hasPrefix(parts[0].lowercased()) }) {
            parts.removeFirst()
        }
        var words = parts.joined(separator: ", ")
        if let end = words.range(of: ". ") { words = String(words[..<end.lowerBound]) }
        words = trimmed(words)
        guard let first = words.first, !names.contains(words.lowercased()) else { return nil }
        return first.uppercased() + words.dropFirst()
    }

    /// The same words, each time shorter, always where a thought ends. The first that has room is shown, so that nothing
    /// breaks off in the middle.
    static func cuts(of words: String) -> [String] {
        var found = shorter(words)
        // "Frontier model for complex coding" is good for complex coding. What comes before says little.
        if let good = words.range(of: " for ") {
            let what = String(words[good.upperBound...])
            if saysLittle(words[..<good.lowerBound]), let first = what.first {
                found = found.filter { $0.contains(" for ") } + shorter(first.uppercased() + what.dropFirst())
            } else {
                let before = trimmed(String(words[..<good.lowerBound]))
                if before.contains(" ") { found.append(before) }
            }
        }
        return found.enumerated().filter { found.firstIndex(of: $0.element) == $0.offset }.map(\.element)
    }

    private static func saysLittle(_ words: Substring) -> Bool {
        let words = words.lowercased().split { !$0.isLetter }
        let empty: Set<Substring> = ["best", "good", "great", "ideal", "optimized", "built", "made", "designed", "suited", "tuned"]
        return words.contains("model") || words.contains("models") || (words.first.map(empty.contains) ?? true)
    }

    /// Without its last part, then without the last two, as long as more than one word is left.
    private static func shorter(_ words: String) -> [String] {
        var found = [words], rest = words[...]
        while found.count < 5, let cut = ends.compactMap({ rest.range(of: $0, options: .backwards)?.lowerBound }).max() {
            rest = rest[..<cut]
            let next = trimmed(String(rest))
            guard next.contains(" ") else { break }
            if next != found.last { found.append(next) }
        }
        return found
    }

    private static let ends = [", ", "; ", " (", " that ", " while "]

    private static func trimmed(_ words: String) -> String {
        var words = words.trimmingCharacters(in: CharacterSet(charactersIn: " .,;:"))
        // "coding, research, and" once the last of three has gone.
        for word in [" and", " or", ", and"] where words.hasSuffix(word) { words.removeLast(word.count) }
        return words.trimmingCharacters(in: CharacterSet(charactersIn: " .,;:"))
    }
}

/// What the button says on which somebody chooses: the model, then what else was chosen for it. Never the agent as well,
/// since the model tells who it is.
struct ChosenWords: Equatable, Sendable {
    /// More letters than that push the other choices off the line.
    static let mostLetters = 30

    var model: String
    /// "Medium", or "Medium, Fast". Stays readable.
    var rest: String?

    var text: String { [model, rest].compactMap { $0 }.joined(separator: ", ") }

    /// A long name without its middle: the beginning says which model it is, the end which kind of it.
    var short: String { Self.cut(model, to: Self.mostLetters) }

    static func cut(_ name: String, to most: Int) -> String {
        guard name.count > most, most > 2 else { return name }
        let tail = (most - 1) / 2, head = most - 1 - tail
        return name.prefix(head).trimmingCharacters(in: .whitespaces) + "…"
            + name.suffix(tail).trimmingCharacters(in: .whitespaces)
    }

    init(model: String, rest: String? = nil) {
        self.model = model
        self.rest = rest
    }

    init(model: String, levels: [ReasoningEffort], effort: ReasoningEffort, isFast: Bool = false) {
        self.model = model
        let line = EffortLine(levels: levels, effort: effort)
        let words = [line.isShown ? line.short : nil, isFast ? Copy.Chooser.fast : nil].compactMap { $0 }
        rest = words.isEmpty ? nil : words.joined(separator: ", ")
    }
}

extension Worker {
    /// The model by the name a person knows it by, and only without one the agent.
    func modelName(models: [ModelInfo], agents: [AgentInfo]) -> String {
        guard !isLocal, let agent = agents.first(where: { $0.id == agentID }) else {
            return shortName(models: models, agents: agents)
        }
        guard let model = agent.models.first(where: { agent.uses($0, for: self) }) else {
            return modelID == Worker.anyModel || modelID.isEmpty ? agent.displayName : modelID
        }
        return model.id == Worker.anyModel ? model.standsFor ?? agent.displayName : model.name
    }

    /// What the faster service of the plan costs with this model, as its maker says it. `nil` where there is none.
    func fastPrice(agents: [AgentInfo]) -> String? {
        guard !isLocal, let agent = agents.first(where: { $0.id == agentID }) else { return nil }
        return agent.models.first { agent.uses($0, for: self) }?.fastDescription
    }

    /// The levels to choose from. None while the agent can't work.
    func levels(models: [ModelInfo], agents: [AgentInfo], localEfforts: [String: [ReasoningEffort]]) -> [ReasoningEffort] {
        if !isLocal, agents.first(where: { $0.id == agentID })?.problem != nil { return [] }
        return efforts(models: models, agents: agents, localEfforts: localEfforts)
    }

    /// The same model of the same agent, whichever of its names was used.
    func isSame(as other: Worker, agents: [AgentInfo]) -> Bool {
        guard agentID == other.agentID else { return false }
        if modelID == other.modelID { return true }
        guard !isLocal, let agent = agents.first(where: { $0.id == agentID }) else { return false }
        return agent.models.contains { agent.uses($0, for: self) && agent.uses($0, for: other) }
    }
}

// MARK: - How hard it thinks

/// The levels of a model as stops on a line, from the fastest to the deepest.
struct EffortLine: Equatable, Sendable {
    let levels: [ReasoningEffort]
    /// The level somebody chose. The model may not have it, then the nearest one counts.
    let effort: ReasoningEffort

    /// Only one level is nothing to choose from.
    var isShown: Bool { levels.count > 1 }

    var chosen: ReasoningEffort? { effort.nearest(in: levels) }
    var index: Int { chosen.flatMap(levels.firstIndex) ?? 0 }

    /// "Medium". The level that is none says so.
    var word: String { Self.word(chosen) }

    static func word(_ level: ReasoningEffort?) -> String {
        guard let level else { return "" }
        return level == ReasoningEffort.none ? Copy.Chooser.noThinking : level.word
    }

    /// It only can think or not, which is a switch and no line.
    var isSwitch: Bool { levels.count == 2 && Set(levels) == [.none, .on] }

    /// Away from the line, where "On" and "Off" would say nothing.
    var short: String? {
        guard let chosen, chosen != ReasoningEffort.none else { return nil }
        return isSwitch ? Copy.Chooser.thinking : chosen.word
    }

    /// 0...1 along the line.
    func place(of index: Int) -> Double {
        levels.count > 1 ? Double(index) / Double(levels.count - 1) : 0
    }

    func level(at place: Double) -> ReasoningEffort? {
        guard !levels.isEmpty else { return nil }
        let index = (min(max(place, 0), 1) * Double(levels.count - 1)).rounded()
        return levels[Int(index)]
    }

    /// The next one in a direction, or `nil` at the end of the line.
    func moved(by step: Int) -> ReasoningEffort? {
        let next = index + step
        return isShown && levels.indices.contains(next) ? levels[next] : nil
    }
}

// MARK: - Who and which model

/// The two sides of the chooser: who can do the work, and with which model.
struct ModelChoices: Equatable, Sendable {
    /// One on the left side, or in the row on top on the phone.
    enum Who: Hashable, Sendable {
        case recent
        case agent(String)
        /// The models on the Mac itself.
        case thisMac

        case computer(String)

        init(_ worker: Worker) {
            if let id = worker.lender { self = .computer(id) }
            else { self = worker.isLocal ? .thisMac : .agent(worker.agentID) }
        }
    }

    /// What is known right now. All of it may still be missing: the chooser opens with what there is and fills in.
    struct Known: Equatable, Sendable {
        var agents: [AgentInfo] = []
        /// On this Mac, together with those that are still downloading.
        var models: [ModelInfo] = []
        /// What the helper has counted, for an agent that has not told its limit yet.
        var usage: [WorkerEntry] = []
        var memory: MemoryShare?
        /// The latest first.
        var recent: [Worker] = []
        /// A sentence that belongs to one of them, such as a hint that its limit runs out.
        var hints: [Who: String] = [:]
        /// Said where this Mac has no models.
        var noModels: String?
    }

    struct Rules: Equatable, Sendable {
        /// While it works only another model of the same agent can take over.
        var isWorking = false
        /// Off where only one of the two makes sense.
        var takesAgents = true
        var takesModels = true
        /// Work can wait for a model that is still downloading.
        var takesDownloads = false
        /// Somebody is asked first, so that a model can be tried that does not fit.
        var takesTooLarge = false
        /// A model on this Mac can be left open, for work that begins some other day.
        var takesAnyModel = false
        /// How many can be chosen at once, where several do the same work.
        var most = 1

        var takesSeveral: Bool { most > 1 }
    }

    /// The one thing to do before an agent can work.
    enum Need: Equatable, Sendable {
        case signIn, install, update, check

        var word: String {
            switch self {
            case .signIn: return Copy.Agents.signIn
            case .install: return Copy.Install.install
            case .update: return Copy.Agents.updateAgent
            case .check: return Copy.Chooser.check
            }
        }
    }

    struct Row: Identifiable, Equatable, Sendable {
        let who: Who
        let name: String
        var left: WhatIsLeft?
        var need: Need?
        /// Somebody is still being asked for it.
        var isLooking = false
        /// What is chosen stands behind this one.
        var holdsChosen = false
        var isWindows = false

        var id: Who { who }

        var spoken: String {
            [name, isLooking ? Copy.Transcript.labelLoading : need?.word ?? left?.spoken]
                .compactMap { $0 }.joined(separator: ", ")
        }
    }

    /// One model that can be chosen.
    struct Choice: Identifiable, Equatable, Sendable {
        let worker: Worker
        let name: String
        /// What it is good for, or how it stands on this Mac.
        var note: String?
        /// The same in fewer words, for where there is less room.
        var shortNote: String?
        /// At the right: how large it is.
        var size: String?
        var isInMemory = false
        /// Nothing is left of the limit that counts for this one.
        var isUsedUp = false
        var isChosen = false
        var canTake = true

        var id: Worker { worker }

        var spoken: String { [name, note, size].compactMap { $0 }.joined(separator: ", ") }

        /// What can stand beside the name. The first that has room is taken.
        var notes: [String] {
            guard let note else { return [] }
            let cuts = ModelPurpose.cuts(of: note)
            return cuts + [shortNote].compactMap { $0 }.filter { !cuts.contains($0) }
        }
    }

    /// The right side for one on the left.
    struct Page: Equatable, Sendable {
        let who: Who
        /// Above the models: what is left, or why nothing can be chosen here now.
        var line: String?
        var choices: [Choice] = []
        /// Behind one line below them: older versions, or what is too large for this Mac.
        var folded: [Choice] = []
        var foldTitle = ""
        /// It can't work yet. Said instead of models.
        var setup: AgentInfo?
        /// Said where there are no models.
        var empty: String?
        /// Below the models.
        var hints: [String] = []
        var isLooking = false

        /// How many lines it takes while nothing is unfolded.
        var lines: Int { choices.count + (folded.isEmpty ? 0 : 1) }

        /// A list of nothing but one line that hides all of it helps nobody.
        fileprivate mutating func unfoldIfAlone() {
            guard choices.isEmpty else { return }
            swap(&choices, &folded)
        }
    }

    /// One that is chosen, as a line in a form says it.
    struct Picked: Identifiable, Equatable, Sendable {
        let worker: Worker
        /// Who it is, with the ring.
        let row: Row
        /// The model, or the agent where nobody named one.
        let name: String
        /// Whose model it is, unless the name says so already.
        var owner: String?

        var id: Worker { worker }

        var spoken: String { [name, owner, row.left?.spoken].compactMap { $0 }.joined(separator: ", ") }
    }

    /// What a search found of one agent.
    struct Found: Identifiable, Equatable, Sendable {
        let row: Row
        let choices: [Choice]

        var id: Who { row.who }
    }

    let known: Known
    let rules: Rules
    /// The one that is chosen, or several where they do the same work side by side.
    let chosen: [Worker]
    let rows: [Row]
    private let limits: [String: WhatIsLeft]
    /// Models of an agent of which a limit of their own has nothing left, by the word it calls them.
    private let usedUp: [String: Set<String>]

    /// Fewer recent choices than that say nothing that the list does not.
    static let fewestRecent = 2
    static let mostRecent = 6
    /// Agents that are not there at all take no more room than this. The others stand behind one line.
    static let mostMissing = 3

    init(
        _ known: Known, chosen: [Worker], rules: Rules = Rules(), now: Date = .now,
        calendar: Calendar = .current, locale: Locale? = nil
    ) {
        self.known = known
        self.chosen = chosen
        self.rules = rules
        let plans = PlanLimits(agents: known.agents, workers: known.usage, now: now).rows
        limits = Dictionary(plans.map {
            ($0.id, WhatIsLeft(plan: $0, now: now, calendar: calendar, locale: locale))
        }, uniquingKeysWith: { first, _ in first })
        usedUp = Dictionary(plans.map { row in
            (row.id, Set(([row.main] + row.others).filter { $0.amount == .usedUp }.compactMap(\.onlyModel)))
        }, uniquingKeysWith: { first, _ in first })
        rows = Self.rows(known, chosen: chosen, rules: rules, limits: limits)
    }

    // MARK: Who

    private static func rows(
        _ known: Known, chosen: [Worker], rules: Rules, limits: [String: WhatIsLeft]
    ) -> [Row] {
        let held = Set(chosen.map { Who($0) })
        var able: [Row] = [], others: [Row] = []

        func add(_ agent: AgentInfo) {
            var row = Row(who: .agent(agent.id), name: agent.displayName, left: limits[agent.id])
            row.holdsChosen = held.contains(row.who)
            row.isLooking = agent.state == .checking
            row.need = agent.need
            if row.need == nil { able.append(row) } else { others.append(row) }
        }

        // Among the models of one Mac the last ones stand on top anyway.
        if rules.takesAgents, recentWorkers(known, rules: rules).count >= fewestRecent {
            able.append(Row(who: .recent, name: Copy.Chooser.recent))
        }
        // What is chosen has its place on the left before anybody has told who else there is, and also when it is gone.
        for case let .agent(id) in chosen.map(Who.init) where rules.takesAgents {
            guard !known.agents.contains(where: { $0.id == id }), !able.contains(where: { $0.who == .agent(id) }) else { continue }
            var row = Row(who: .agent(id), name: AgentInfo.name(of: id, in: known.agents), holdsChosen: true)
            row.isLooking = known.agents.isEmpty
            able.append(row)
        }
        if rules.takesAgents {
            // Somebody's own addresses stand below the programs.
            for agent in known.agents where agent.kind != .api { add(agent) }
            for agent in known.agents where agent.kind == .api { add(agent) }
        }
        if rules.takesModels {
            var row = Row(who: .thisMac, name: Copy.Places.local())
            row.holdsChosen = held.contains(.thisMac)
            row.left = known.memory.map { WhatIsLeft(memory: $0) }
            able.append(row)
            var shown = Set<String>()
            for model in known.models {
                guard let name = model.computer, let id = Worker(modelID: model.id).lender,
                      shown.insert(id).inserted else { continue }
                able.append(Row(who: .computer(id), name: name, holdsChosen: held.contains(.computer(id)),
                                isWindows: model.computerOS == "windows"))
            }
        }
        // Signing in is a click, so those come before what has to be installed first.
        let missing = others.filter { $0.need == .install }
        return able + others.filter { $0.need != .install } + missing
    }

    func row(_ who: Who) -> Row? { rows.first { $0.who == who } }

    /// Work stays on the computer it is on, whoever goes on with it.
    private var place: String? { chosen.first?.placeID }

    /// In the order somebody saw first, so that nothing changes its place while they look at it. What is new comes last.
    func rows(in order: [Who]) -> [Row] {
        let places = Dictionary(order.enumerated().map { ($0.element, $0.offset) }, uniquingKeysWith: { first, _ in first })
        return rows.enumerated().sorted {
            (places[$0.element.who] ?? order.count, $0.offset) < (places[$1.element.who] ?? order.count, $1.offset)
        }.map(\.element)
    }

    // MARK: Which model

    /// Why nothing of this one can be chosen now.
    func hindrance(_ who: Who) -> String? {
        guard who != .recent, let current = chosen.first, !rules.takesSeveral else { return nil }
        return rules.isWorking && who != Who(current) ? Copy.Screen.labelYouCanSwitchAgentsAfterThisWork : nil
    }

    /// What the level is set for.
    var chosenName: String {
        guard chosen.count < 2 else { return Copy.Chooser.allOfThem }
        return chosen.first.map { $0.modelName(models: known.models, agents: known.agents) } ?? ""
    }

    /// The levels to choose from. With several side by side those that every one of them has.
    func levels(_ localEfforts: [String: [ReasoningEffort]]) -> [ReasoningEffort] {
        let all = chosen.map { $0.levels(models: known.models, agents: known.agents, localEfforts: localEfforts) }
        return all.first.map { first in first.filter { level in all.allSatisfy { $0.contains(level) } } } ?? []
    }

    var picked: [Picked] {
        chosen.map { worker in
            let who = Who(worker)
            let row = row(who) ?? Row(who: who, name: AgentInfo.name(of: worker.agentID, in: known.agents))
            let name = worker.modelName(models: known.models, agents: known.agents)
            let isNamed = worker.isLocal ? worker.modelID != Worker.anyModel : name != row.name
            return Picked(worker: worker, row: row, name: name, owner: isNamed ? row.name : nil)
        }
    }

    /// What is chosen after somebody has taken one: that one, or where several work side by side the same ones with it, or
    /// without it if it was one of them.
    func taking(_ worker: Worker) -> [Worker] {
        guard rules.takesSeveral else { return [worker] }
        let rest = chosen.filter { !$0.isSame(as: worker, agents: known.agents) }
        guard rest.count == chosen.count else { return rest }
        return rest.count < rules.most ? rest + [worker] : rest
    }

    /// Who could go on from this list with a summary, instead of the whole conversation. Nobody hands over to themselves, and
    /// the helper refuses an address of one's own and an agent whose limit is used up.
    func heir(_ who: Who) -> Worker? {
        guard let current = chosen.first, Who(current) != who else { return nil }
        switch who {
        case .recent, .computer: return nil
        case let .agent(id):
            guard let agent = known.agents.first(where: { $0.id == id }), agent.state == .ready, agent.kind != .api else { return nil }
            return row(who)?.left?.share == 0 ? nil : agent.worker
        case .thisMac:
            let here = known.models.filter { $0.computer == nil }
            return (here.first(where: \.loaded) ?? here.first(where: \.isLoadedOrFits)).map { Worker(modelID: $0.id) }
        }
    }

    /// How many models there are, of everybody.
    var count: Int {
        rows.filter { $0.who != .recent && $0.need == nil }.map { row in
            let page = page(row.who)
            return page.choices.count + page.folded.count
        }.reduce(0, +)
    }

    func page(_ who: Who) -> Page {
        var page: Page
        switch who {
        case .recent:
            page = Page(who: who)
            page.choices = Self.recentWorkers(known, rules: rules).compactMap(recentChoice)
        case let .agent(id):
            page = agentPage(who, known.agents.first { $0.id == id })
        case .thisMac:
            page = localModels(who)
        case let .computer(id):
            page = Page(who: who)
            if let row = row(who) { page.hints = [Copy.Chooser.borrowFrom(row.name)] }
            page.choices = known.models.compactMap { model in
                guard model.computer != nil, Worker(modelID: model.id).lender == id else { return nil }
                var item = choice(model, who: who)
                item.canTake = model.isLoadedOrFits && canTake(who, isChosen: item.isChosen)
                item.note = model.loaded ? Copy.Chooser.inMemory : model.line
                return item
            }
        }
        if let reason = hindrance(who) { page.line = reason }
        if let hint = known.hints[who] { page.hints.insert(hint, at: 0) }
        return page
    }

    private func agentPage(_ who: Who, _ agent: AgentInfo?) -> Page {
        var page = Page(who: who)
        guard let agent else {
            // It is chosen, and the list that tells more is still on its way.
            page.isLooking = known.agents.isEmpty
            if !page.isLooking { page.choices = chosen.filter { Who($0) == who }.map(noLongerListed) }
            return page
        }
        page.isLooking = agent.state == .checking
        guard agent.need == nil else {
            if agent.kind == .api {
                page.empty = AgentRowSummary(agent).endpointDetail ?? agent.problem
            } else {
                page.setup = agent
            }
            return page
        }
        page.line = limits[agent.id]?.line
        if agent.kind == .api { page.line = AgentRowSummary(agent).endpointMeta }
        // One that names no models still has the one it takes by itself.
        let models = agent.models.isEmpty ? [AgentInfo.Model(id: agent.defaultModel, name: agent.displayName)] : agent.models
        let all = models.map { choice($0, of: agent, who: who) }
        page.choices = zip(models, all).filter { !$0.0.isOlder }.map(\.1)
        page.folded = zip(models, all).filter { $0.0.isOlder }.map(\.1)
        page.foldTitle = Copy.Models.olderVersions
        page.unfoldIfAlone()
        // A model that its agent no longer names stays visible where it is in use.
        if let lost = chosen.first(where: { Who($0) == who }), !agent.models.isEmpty, !all.contains(where: \.isChosen) {
            page.choices.insert(noLongerListed(lost), at: 0)
        }
        return page
    }

    private func noLongerListed(_ worker: Worker) -> Choice {
        Choice(worker: worker, name: worker.modelName(models: known.models, agents: known.agents), note: Copy.Chooser.notListed, isChosen: true)
    }

    private func choice(_ model: AgentInfo.Model, of agent: AgentInfo, who: Who) -> Choice {
        let worker = Worker(agentID: agent.id, modelID: model.id, placeID: place)
        var choice = Choice(worker: worker, name: model.name)
        if model.id == Worker.anyModel {
            choice = Choice(worker: worker, name: Copy.Models.defaultTag)
            choice.note = model.standsFor.map(Copy.Chooser.rightNow)
                ?? ModelPurpose.words(model.purpose, beside: [model.name]) ?? Copy.Chooser.itsPick
        } else {
            choice.note = ModelPurpose.words(model.purpose, beside: [model.name])
                ?? (model.id == agent.defaultModel && agent.models.count > 1 ? Copy.Models.defaultTag : nil)
        }
        choice.isChosen = chosen.contains { Who($0) == who && agent.uses(model, for: $0) }
        choice.canTake = canTake(who, isChosen: choice.isChosen)
        let name = (model.standsFor ?? model.name).lowercased()
        if usedUp[agent.id]?.contains(where: name.contains) == true {
            choice.isUsedUp = true
            choice.note = PlanReading.usedUp
        }
        return choice
    }

    private func canTake(_ who: Who, isChosen: Bool) -> Bool {
        guard hindrance(who) == nil else { return false }
        return isChosen || !rules.takesSeveral || chosen.count < rules.most
    }

    private func localModels(_ who: Who) -> Page {
        var page = Page(who: who, line: row(who)?.left?.line)
        let models = known.models.filter { $0.computer == nil }
        let ready = models.filter(\.isLoadedOrFits)
        let first = ready.filter(\.loaded), later = ready.filter { !$0.loaded }
        let arriving = models.filter { $0.state == .downloading }
        let rest = models.filter { !$0.isLoadedOrFits && $0.state != .downloading }
        page.choices = (first + later + arriving).map { choice($0, who: who) }
        page.folded = rest.map { choice($0, who: who) }
        page.foldTitle = rest.allSatisfy { $0.state == .tooLarge || !$0.fitsInMemory }
            ? Copy.Chooser.tooLarge(rest.count) : Copy.Chooser.notUsable(rest.count)
        page.unfoldIfAlone()
        if rules.takesAnyModel {
            let any = Worker(modelID: Worker.anyModel)
            page.choices.insert(Choice(
                worker: any, name: Copy.Models.defaultTag, note: Copy.Chooser.anyModel, isChosen: chosen.contains { $0.isLocal && $0.modelID == any.modelID }
            ), at: 0)
        } else if models.isEmpty {
            page.empty = known.noModels
        }
        // The place where a chosen model waits for its download can be gone from the list for a moment.
        if let lost = chosen.first(where: { Who($0) == who }), !models.isEmpty,
           !(page.choices + page.folded).contains(where: \.isChosen), !lost.modelID.isEmpty {
            page.choices.insert(Choice(worker: lost, name: PathWords.name(lost.modelID), isChosen: true), at: 0)
        }
        return page
    }

    private func choice(_ model: ModelInfo, who: Who) -> Choice {
        let id = model.state == .downloading ? model.downloadID.map { "download:\($0)" } ?? model.id : model.id
        var choice = Choice(worker: Worker(modelID: id, placeID: place), name: model.displayName)
        choice.isInMemory = model.loaded
        choice.size = model.sizeText.isEmpty ? nil : model.sizeText
        if model.loaded {
            choice.note = known.memory?.isModelMostlyOnDisk == true
                ? Copy.Screen.labelLoadedFirstReplyTakesLonger : Copy.Chooser.inMemory
            choice.shortNote = Copy.Chooser.inMemory
        } else if model.state != .ready || !model.fitsInMemory || model.fit == .tight {
            // Of the others there is nothing to say. That they fit is what somebody expects.
            let isTight = model.fit == .tight && model.state == .ready
            choice.note = isTight && model.line?.isEmpty != false ? Copy.Chooser.tight : ModelRowWords.stateLine(for: model)
            if isTight { choice.shortNote = Copy.Chooser.tight }
        }
        choice.isChosen = chosen.contains { $0.isLocal && ($0.modelID == id || $0.modelID == model.id) }
        let isUsable: Bool
        switch model.state {
        case .loaded, .loading: isUsable = true
        case .ready: isUsable = model.fitsInMemory || rules.takesTooLarge
        case .tooLarge: isUsable = rules.takesTooLarge
        case .downloading: isUsable = rules.takesDownloads && model.downloadID != nil
        case .incomplete, .driveMissing, .noAccess, .unsupported: isUsable = false
        }
        choice.canTake = (isUsable || choice.isChosen) && canTake(who, isChosen: choice.isChosen)
        return choice
    }

    // MARK: What was used last

    private static func recentWorkers(_ known: Known, rules: Rules) -> [Worker] {
        var found: [Worker] = []
        for worker in known.recent where found.count < mostRecent && !worker.isPhone {
            guard worker.isLocal ? rules.takesModels : rules.takesAgents,
                  isThere(worker, known), !found.contains(where: { $0.isSame(as: worker, agents: known.agents) }) else { continue }
            found.append(worker)
        }
        return found
    }

    private static func isThere(_ worker: Worker, _ known: Known) -> Bool {
        if worker.isLocal { return known.models.contains { $0.id == worker.modelID && $0.isLoadedOrFits } }
        guard let agent = known.agents.first(where: { $0.id == worker.agentID }), agent.state == .ready else { return false }
        return agent.models.contains { agent.uses($0, for: worker) }
    }

    private func recentChoice(_ worker: Worker) -> Choice? {
        let who = Who(worker)
        let page = page(who)
        guard var choice = (page.choices + page.folded).first(where: { choice in
            choice.worker.isSame(as: worker, agents: known.agents)
        }) else { return nil }
        // Here it matters whose model it is, and not what it is good for.
        choice = Choice(
            worker: choice.worker, name: worker.modelName(models: known.models, agents: known.agents),
            note: choice.isUsedUp ? choice.note : row(who)?.name, isUsedUp: choice.isUsedUp, isChosen: choice.isChosen, canTake: choice.canTake
        )
        return choice
    }

    // MARK: Search

    /// Every word has to be in the name of the model or of its agent. Signs between letters and digits don't count, so
    /// "gpt63" finds "GPT-6.3". "mini" finds what is called Mini and not every Gemini, unless there is nothing else.
    func search(_ query: String) -> [Found] {
        let words = query.split(whereSeparator: \.isWhitespace).map { SearchedName(String($0)).letters }.filter { !$0.isEmpty }
        guard !words.isEmpty else { return [] }
        let found = found(words) { $0.hasWord(startingWith: $1) }
        return found.isEmpty ? self.found(words) { $0.contains($1) } : found
    }

    private func found(_ words: [[Character]], _ isIn: (SearchedName, [Character]) -> Bool) -> [Found] {
        rows.filter { $0.who != .recent }.compactMap { row in
            let agent = SearchedName(fields(of: row))
            let left = words.filter { !isIn(agent, $0) }
            if row.need != nil { return left.isEmpty ? Found(row: row, choices: []) : nil }
            let page = page(row.who)
            let choices = (page.choices + page.folded).filter { choice in
                let said = SearchedName(fields(of: choice, in: row.who))
                return left.allSatisfy { isIn(said, $0) }
            }
            return choices.isEmpty ? nil : Found(row: row, choices: choices)
        }
    }

    /// An address of one's own is also found by where it leads.
    private func fields(of row: Row) -> String {
        guard case let .agent(id) = row.who, let agent = known.agents.first(where: { $0.id == id }), agent.kind == .api else {
            return row.name
        }
        return [row.name, agent.baseURLHost, agent.endpointProtocol?.displayName].compactMap { $0 }.joined(separator: " ")
    }

    private func fields(of choice: Choice, in who: Who) -> String {
        var fields = [choice.name, choice.worker.modelID]
        if choice.worker.isLocal, let model = known.models.first(where: { $0.id == choice.worker.modelID }) {
            fields += [model.architecture, model.paramsLabel, model.quantFormat]
        } else if case let .agent(id) = who,
                  let model = known.agents.first(where: { $0.id == id })?.models.first(where: { $0.id == choice.worker.modelID }) {
            fields += [model.standsFor, model.name].compactMap { $0 }
        }
        return fields.joined(separator: " ")
    }
}

/// A name without the signs between its letters and digits, and where in it a word begins: after a sign, between letters
/// and digits, and at a capital in the middle.
private struct SearchedName {
    private(set) var letters: [Character] = []
    private var starts: Set<Int> = []

    init(_ name: String) {
        var last: Character?
        for character in name {
            defer { last = character }
            guard character.isLetter || character.isNumber else { continue }
            let isStart = last.map { last in
                if !last.isLetter, !last.isNumber { return true }
                return last.isNumber != character.isNumber || (last.isLowercase && character.isUppercase)
            } ?? true
            if isStart { starts.insert(letters.count) }
            letters += Self.plain(character)
        }
    }

    /// Without its accent, and small. Nearly all names have only plain letters, which need no asking.
    private static func plain(_ character: Character) -> String {
        if character.isASCII { return character.lowercased() }
        return String(character).folding(options: [.caseInsensitive, .diacriticInsensitive, .widthInsensitive], locale: nil)
    }

    func hasWord(startingWith word: [Character]) -> Bool { starts.contains { isAt($0, word) } }
    func contains(_ word: [Character]) -> Bool { letters.indices.contains { isAt($0, word) } }

    private func isAt(_ start: Int, _ word: [Character]) -> Bool { letters[start...].starts(with: word) }
}

extension AgentInfo {
    /// What has to be done before it can work, or `nil` when it can, or when nobody knows yet.
    var need: ModelChoices.Need? {
        // An address of one's own has a key, nobody signs in or installs something there.
        if kind == .api { return state == .ready || state == .checking ? nil : .check }
        switch state {
        case .ready, .checking: return nil
        case .signedOut: return .signIn
        case .missing: return .install
        case .tooOld: return .update
        case .problem: return .check
        }
    }
}

private extension ModelInfo {
    var isLoadedOrFits: Bool {
        switch state {
        case .loaded, .loading: return true
        case .ready: return loaded || fitsInMemory
        default: return loaded
        }
    }
}

// MARK: - What somebody does with it

/// Where somebody is in the chooser: what they typed, whose models they look at, and which line the keys stand on.
struct ModelChooserState: Equatable, Sendable {
    enum Spot: Hashable, Sendable {
        case model(Worker)
        /// The line that older versions stand behind.
        case fold(ModelChoices.Who)
    }

    enum Outcome: Equatable, Sendable {
        case nothing
        case take(Worker)
        case close
    }

    private(set) var query = ""
    private(set) var shown: ModelChoices.Who?
    private(set) var spot: Spot?
    private(set) var unfolded: Set<ModelChoices.Who> = []
    /// Who stood where when it opened, and who could not work yet.
    private(set) var order: [ModelChoices.Who] = []
    private(set) var waiting: Set<ModelChoices.Who> = []
    /// Agents that are not installed, beyond the first few.
    var showsMissing = false
    /// How much a model on this Mac can keep in mind takes the place of the list while somebody chooses it.
    var showsLength = false

    var isSearching: Bool { !query.trimmingCharacters(in: .whitespaces).isEmpty }

    // MARK: What is seen

    /// The left side: who can work, then who can't yet, and how many more could be installed. Someone who has just signed in
    /// stays where they stood.
    func rows(_ choices: ModelChoices) -> (able: [ModelChoices.Row], others: [ModelChoices.Row], hidden: Int) {
        let rows = choices.rows(in: order).filter { $0.who != .recent || order.contains(.recent) }
        let able = rows.filter { !waiting.contains($0.who) }, others = rows.filter { waiting.contains($0.who) }
        guard !showsMissing, others.count > ModelChoices.mostMissing else { return (able, others, 0) }
        let seen = others.enumerated().filter { index, row in
            index < ModelChoices.mostMissing || row.need != .install || row.holdsChosen || row.who == shown
        }.map(\.element)
        return (able, seen, others.count - seen.count)
    }

    private func walk(_ choices: ModelChoices) -> [ModelChoices.Row] {
        let rows = rows(choices)
        return rows.able + rows.others
    }

    /// Whose models stand on the right side.
    func who(_ choices: ModelChoices) -> ModelChoices.Who? {
        if let who = shown ?? choices.chosen.first.map({ ModelChoices.Who($0) }) { return who }
        // Nothing is chosen, so whoever has something to choose. When nobody has, the first who needs only a click.
        let rows = choices.rows.filter { $0.who != .recent }
        return (rows.first { !choices.page($0.who).choices.isEmpty } ?? rows.first { $0.need == .signIn } ?? rows.first)?.who
    }

    func isUnfolded(_ who: ModelChoices.Who) -> Bool { unfolded.contains(who) }

    /// Everything the keys can stand on, in the order it is seen.
    func spots(_ choices: ModelChoices) -> [Spot] {
        if isSearching { return choices.search(query).flatMap(\.choices).filter(\.canTake).map { .model($0.worker) } }
        guard let who = who(choices) else { return [] }
        return spots(choices.page(who))
    }

    private func spots(_ page: ModelChoices.Page) -> [Spot] {
        var spots = page.choices.filter(\.canTake).map { Spot.model($0.worker) }
        guard !page.folded.isEmpty else { return spots }
        spots.append(.fold(page.who))
        if isUnfolded(page.who) { spots += page.folded.filter(\.canTake).map { .model($0.worker) } }
        return spots
    }

    // MARK: What happens

    static func opened(_ choices: ModelChoices) -> ModelChooserState {
        var state = ModelChooserState()
        state.open(choices)
        return state
    }

    /// The chosen one is what somebody sees first, also when it is an older version.
    mutating func open(_ choices: ModelChoices) {
        self = ModelChooserState()
        arrange(choices)
        shown = who(choices)
        standOnChosen(choices)
    }

    private mutating func arrange(_ choices: ModelChoices) {
        order = choices.rows.map(\.who)
        waiting = Set(choices.rows.filter { $0.need != nil }.map(\.who))
    }

    /// More has become known. What is already seen keeps its place.
    mutating func fill(_ choices: ModelChoices) {
        let knewAgents = order.contains { if case .agent = $0 { return true } else { return false } }
        if knewAgents {
            for row in choices.rows where row.who != .recent && !order.contains(row.who) {
                order.append(row.who)
                if row.need != nil { waiting.insert(row.who) }
            }
        } else {
            arrange(choices)
        }
        if shown == nil { shown = who(choices) }
        if spot == nil { standOnChosen(choices) }
    }

    private mutating func standOnChosen(_ choices: ModelChoices) {
        guard let shown else { return }
        let page = choices.page(shown)
        if page.folded.contains(where: \.isChosen) { unfolded.insert(shown) }
        let chosen = (page.choices + page.folded).first(where: \.isChosen)
        spot = (chosen ?? page.choices.first(where: \.canTake)).map { .model($0.worker) }
    }

    /// Someone points at an agent, or goes there with the keys. Nothing is chosen by that.
    mutating func look(at who: ModelChoices.Who, _ choices: ModelChoices) {
        guard shown != who || isSearching else { return }
        query = ""
        shown = who
        showsLength = false
        standOnChosen(choices)
    }

    mutating func stand(on spot: Spot?) { self.spot = spot }

    /// Somebody has taken a model. Out of a search the way leads back to the list it stands in, so that the keys can go on
    /// to how hard it thinks.
    mutating func took(_ worker: Worker, _ choices: ModelChoices) {
        guard isSearching, !choices.rules.takesSeveral else {
            spot = .model(worker)
            return
        }
        query = ""
        let who = ModelChoices.Who(worker)
        shown = who
        if choices.page(who).folded.contains(where: { $0.worker == worker }) { unfolded.insert(who) }
        spot = .model(worker)
    }

    mutating func type(_ text: String, _ choices: ModelChoices) {
        let wasSearching = isSearching
        query = text
        showsLength = false
        if isSearching {
            let spots = spots(choices)
            if !wasSearching || !spots.contains(where: { $0 == spot }) { spot = spots.first }
        } else if wasSearching {
            standOnChosen(choices)
        }
    }

    mutating func toggle(_ who: ModelChoices.Who) {
        if unfolded.remove(who) == nil { unfolded.insert(who) }
        spot = .fold(who)
    }

    /// Up and down. Past the last model of one agent comes the first of the next, so that everything can be reached
    /// without the pointer.
    mutating func move(_ step: Int, _ choices: ModelChoices) {
        guard step != 0 else { return }
        let spots = spots(choices)
        if let index = spots.firstIndex(where: { $0 == spot }) {
            if spots.indices.contains(index + step) {
                spot = spots[index + step]
                return
            }
        } else if !spots.isEmpty {
            spot = step > 0 ? spots.first : spots.last
            return
        }
        guard !isSearching, let who = who(choices) else { return }
        let rows = walk(choices)
        guard var index = rows.firstIndex(where: { $0.who == who }) else { return }
        while rows.indices.contains(index + step.signum()) {
            index += step.signum()
            let next = self.spots(choices.page(rows[index].who))
            guard let target = step > 0 ? next.first : next.last else { continue }
            shown = rows[index].who
            showsLength = false
            spot = target
            return
        }
    }

    /// From one agent to the next, also to those that can't work yet.
    mutating func moveWho(_ step: Int, _ choices: ModelChoices) {
        let rows = walk(choices)
        guard let first = rows.first else { return }
        guard let who = who(choices), let index = rows.firstIndex(where: { $0.who == who }) else {
            look(at: first.who, choices)
            return
        }
        let next = min(max(index + step, 0), rows.count - 1)
        if next != index { look(at: rows[next].who, choices) }
    }

    /// Return chooses. On what is chosen already it says that somebody is done.
    mutating func enter(_ choices: ModelChoices) -> Outcome {
        guard let spot, spots(choices).contains(spot) else { return .nothing }
        switch spot {
        case let .fold(who):
            toggle(who)
            return .nothing
        case let .model(worker):
            let isChosen = choices.chosen.contains { $0.isSame(as: worker, agents: choices.known.agents) }
            return isChosen && !choices.rules.takesSeveral ? .close : .take(worker)
        }
    }

    /// Escape takes back what was typed first, and closes only then.
    mutating func escape(_ choices: ModelChoices) -> Outcome {
        if showsLength {
            showsLength = false
            return .nothing
        }
        guard query.isEmpty else {
            type("", choices)
            return .nothing
        }
        return .close
    }
}

// MARK: - The pointer

/// On the way from an agent to its models the pointer crosses other agents. Those are not meant.
struct PointerAim: Equatable, Sendable {
    private struct Point: Equatable, Sendable {
        let x: Double, y: Double, time: Double
    }

    /// Long enough to know a direction, short enough to notice when it changes.
    private static let memory = 0.12
    /// Somebody who rests on an agent for this long means it, wherever the pointer came from.
    static let rest: Duration = .milliseconds(140)

    private var points: [Point] = []

    mutating func moved(x: Double, y: Double, at time: Double) {
        points.removeAll { time - $0.time > Self.memory || $0.time > time }
        points.append(Point(x: x, y: y, time: time))
    }

    mutating func left() { points = [] }

    /// Whether it goes on to the models if it moves on like this. They begin at `edge` and are `height` high.
    func isOnItsWay(to edge: Double, height: Double) -> Bool {
        guard let first = points.first, let last = points.last else { return false }
        let dx = last.x - first.x
        guard dx > 1, last.x < edge else { return false }
        let arrival = last.y + (last.y - first.y) / dx * (edge - last.x)
        return (0...max(height, 0)).contains(arrival)
    }
}
