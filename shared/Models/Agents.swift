import Foundation

/// Who works in a session: a model on this Mac, or another agent with one of its own models.
struct Worker: Equatable, Hashable, Sendable {
    static let local = "local"
    static let phone = "phone"
    /// The model an agent takes when nobody chose one.
    static let anyModel = "default"

    var agentID = Worker.local
    var modelID: String
    /// Nil for this Mac, otherwise the ID of the remote place running this worker.
    var placeID: String? = nil

    var isLocal: Bool { agentID == Worker.local }
    var isOnThisMac: Bool { placeID == nil || placeID == PlaceInfo.localID }

    var isPhone: Bool { agentID == Worker.phone }
}

/// One of the other agents that can work here: Claude Code, Codex or Antigravity. It is the
/// program the person has installed, with their own sign-in.
struct AgentInfo: Codable, Identifiable, Equatable, Sendable {
    /// What kind of agent entry this represents.
    enum Kind: String, Codable, Equatable, Hashable, Sendable {
        case builtin
        case account
        case acp
        case api
    }

    /// Wire format spoken by a custom HTTP endpoint.
    enum EndpointProtocol: String, Codable, Equatable, Hashable, Sendable {
        case openai
        case anthropic

        var displayName: String {
            switch self {
            case .openai: return "OpenAI"
            case .anthropic: return Copy.Screen.labelAnthropic
            }
        }
    }

    enum State: String, Codable, Sendable {
        case checking, ready, missing, problem
        case signedOut = "signed_out"
        case tooOld = "too_old"
    }

    /// What someone has in the hand. Signing in opens a page on the Mac and shows a code on the phone.
    enum Device: String, Codable, Sendable {
        case mac, phone

        #if os(macOS)
        static let this = Device.mac
        #else
        static let this = Device.phone
        #endif
    }

    struct Install: Codable, Equatable, Sendable {
        var page: String?
        var command: String?
    }

    /// Someone is signing in right now, or it did not work out.
    struct SignIn: Codable, Equatable, Sendable {
        /// "starting", "waiting" or "failed"
        let state: String
        var on: String?
        var link: String?
        var code: String?
        var line: String?

        var hasFailed: Bool { state == "failed" }
    }

    struct Model: Codable, Identifiable, Equatable, Sendable {
        let id: String
        let name: String
        /// How long it can be told to think, from least to most. Empty when it cannot be told.
        let efforts: [ReasoningEffort]
        /// The level it begins with by itself, or `nil` when the agent does not tell.
        let defaultEffort: ReasoningEffort?
        /// True for an earlier version, shown below the others behind "Older versions".
        let isOlder: Bool
        /// Only for the entry "default": the name of the model behind it right now.
        let standsFor: String?
        var fastDescription: String? = nil
        /// What its maker says it is good for. `nil` from an older helper, or when the maker says nothing.
        let purpose: String?
        /// True when this model accepts recorded audio input clips.
        let acceptsAudio: Bool

        enum CodingKeys: String, CodingKey {
            case id, name, efforts
            case defaultEffort = "default_effort"
            case isOlder = "is_older"
            case standsFor = "stands_for"
            case fastDescription = "fast_description"
            case purpose = "description"
            case acceptsAudio = "accepts_audio"
        }

        init(
            id: String,
            name: String,
            efforts: [ReasoningEffort] = ReasoningEffort.fallbackLevels,
            defaultEffort: ReasoningEffort? = nil,
            isOlder: Bool = false,
            standsFor: String? = nil,
            fastDescription: String? = nil,
            purpose: String? = nil,
            acceptsAudio: Bool = false
        ) {
            self.id = id
            self.name = name
            self.efforts = efforts
            self.defaultEffort = defaultEffort
            self.isOlder = isOlder
            self.standsFor = standsFor
            self.fastDescription = fastDescription
            self.purpose = purpose
            self.acceptsAudio = acceptsAudio
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            id = try c.decode(String.self, forKey: .id)
            name = try c.decode(String.self, forKey: .name)
            efforts = ReasoningEffort.unique(c.kindly(all: .efforts))
            fastDescription = c.kindly(.fastDescription)
            let rawDefault = (c.kindly(.defaultEffort) as String?)?
                .trimmingCharacters(in: .whitespacesAndNewlines)
            defaultEffort = (rawDefault?.isEmpty == false) ? ReasoningEffort(rawValue: rawDefault!) : nil
            isOlder = c.kindly(.isOlder) ?? false
            let rawStandsFor = (c.kindly(.standsFor) as String?)?
                .trimmingCharacters(in: .whitespacesAndNewlines)
            standsFor = (rawStandsFor?.isEmpty == false) ? rawStandsFor : nil
            purpose = AgentInfo.nonEmpty(c.kindly(.purpose))
            acceptsAudio = c.kindly(.acceptsAudio) ?? false
        }
    }

    /// How much of what the person's plan allows is used, as the agent itself says it.
    struct Usage: Codable, Equatable, Sendable {
        let name: String
        /// 0...1
        let used: Double
        let resetsAt: Double?

        enum CodingKeys: String, CodingKey {
            case name, used
            case resetsAt = "resets_at"
        }

        func words(now: Date = .now, calendar: Calendar = .current) -> String {
            PlanLimits.line(PlanLimits.span(self, now: now.timeIntervalSince1970), now: now, calendar: calendar)
        }
    }

    let id: String
    let name: String
    let state: State
    let detail: String?
    let version: String?
    let models: [Model]
    let defaultModel: String
    let usage: [Usage]
    /// For Terminal: signs in, or updates it.
    var command: String?
    var install: Install?
    /// Where a button can sign in. `nil` from an older helper, which does not know either.
    var signInOn: [String]?
    /// Its program asks questions while it signs in. The app on this Mac shows them and passes the answers on.
    var signInAsks = false
    var signIn: SignIn?
    /// The app of its maker that it is a part of, such as "ChatGPT".
    var foundIn: String?
    var plan: String?
    /// What does not fit although it works, a sentence each.
    var notes: [String] = []
    var kind: Kind = .builtin
    /// Base agent ID for secondary accounts, such as `"claude"`.
    var parentID: String?
    /// Optional account label shown after the agent name, such as `"Work"`.
    var label: String?
    var endpointProtocol: EndpointProtocol?
    /// Sanitized endpoint origin and path prefix, without credentials, query, or fragment.
    var baseURL: String?
    var hasKey = false
    var canCheckUpdate: Bool? = nil
    var updateCommand: String?
    var supportsHelpers = false
    /// Set when this agent belongs to a remote place rather than this Mac.
    var placeID: String? = nil
    var placeName: String? = nil

    enum CodingKeys: String, CodingKey {
        case id, name, state, detail, version, models, usage, command, install, plan, notes
        case defaultModel = "default_model"
        case signInOn = "sign_in_on"
        case signInAsks = "sign_in_asks"
        case signIn = "sign_in"
        case foundIn = "found_in"
        case kind
        case parentID = "parent_id"
        case label
        case endpointProtocol = "protocol"
        case baseURL = "base_url"
        case hasKey = "has_key"
        case canCheckUpdate = "can_check_update"
        case updateCommand = "update_command"
        case supportsHelpers = "supports_helpers"
        case placeID = "place_id"
        case placeName = "place_name"
    }

    init(
        id: String,
        name: String,
        state: State = .ready,
        detail: String? = nil,
        version: String? = nil,
        models: [Model] = [],
        defaultModel: String = Worker.anyModel,
        usage: [Usage] = [],
        command: String? = nil,
        install: Install? = nil,
        signInOn: [String]? = nil,
        signInAsks: Bool = false,
        signIn: SignIn? = nil,
        foundIn: String? = nil,
        plan: String? = nil,
        notes: [String] = [],
        kind: Kind = .builtin,
        parentID: String? = nil,
        label: String? = nil,
        endpointProtocol: EndpointProtocol? = nil,
        baseURL: String? = nil,
        hasKey: Bool = false,
        updateCommand: String? = nil,
        supportsHelpers: Bool = false,
        placeID: String? = nil,
        placeName: String? = nil
    ) {
        self.id = id
        self.name = name
        self.state = state
        self.detail = detail
        self.version = version
        self.models = models
        self.defaultModel = defaultModel
        self.usage = usage
        self.command = command
        self.install = install
        self.signInOn = signInOn
        self.signInAsks = signInAsks
        self.signIn = signIn
        self.foundIn = foundIn
        self.plan = plan
        self.notes = notes
        self.kind = kind
        self.parentID = Self.nonEmpty(parentID)
        self.label = Self.nonEmpty(label)
        self.endpointProtocol = endpointProtocol
        self.baseURL = Self.sanitizedBaseURL(baseURL)
        self.hasKey = hasKey
        self.updateCommand = Self.nonEmpty(updateCommand)
        self.supportsHelpers = supportsHelpers
        self.placeID = Self.nonEmpty(placeID)
        self.placeName = Self.nonEmpty(placeName)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decode(String.self, forKey: .name)
        state = (try? c.decode(State.self, forKey: .state)) ?? .problem
        detail = try c.decodeIfPresent(String.self, forKey: .detail)
        version = try c.decodeIfPresent(String.self, forKey: .version)
        models = try c.decodeIfPresent([Model].self, forKey: .models) ?? []
        defaultModel = try c.decodeIfPresent(String.self, forKey: .defaultModel) ?? Worker.anyModel
        usage = (try? c.decodeIfPresent([Usage].self, forKey: .usage)) ?? []
        command = try? c.decodeIfPresent(String.self, forKey: .command)
        install = try? c.decodeIfPresent(Install.self, forKey: .install)
        signInOn = try? c.decodeIfPresent([String].self, forKey: .signInOn)
        signInAsks = c.kindly(.signInAsks) ?? false
        signIn = try? c.decodeIfPresent(SignIn.self, forKey: .signIn)
        foundIn = try? c.decodeIfPresent(String.self, forKey: .foundIn)
        plan = try? c.decodeIfPresent(String.self, forKey: .plan)
        notes = (try? c.decodeIfPresent([String].self, forKey: .notes)) ?? []
        kind = (c.kindly(.kind) as String?).flatMap(Kind.init(rawValue:)) ?? .builtin
        parentID = Self.nonEmpty(c.kindly(.parentID))
        label = Self.nonEmpty(c.kindly(.label))
        endpointProtocol = (c.kindly(.endpointProtocol) as String?).flatMap(EndpointProtocol.init(rawValue:))
        baseURL = Self.sanitizedBaseURL(c.kindly(.baseURL))
        hasKey = c.kindly(.hasKey) ?? false
        canCheckUpdate = c.kindly(.canCheckUpdate)
        updateCommand = Self.nonEmpty(c.kindly(.updateCommand))
        supportsHelpers = c.kindly(.supportsHelpers) ?? false
        placeID = Self.nonEmpty(c.kindly(.placeID))
        placeName = Self.nonEmpty(c.kindly(.placeName))
    }

    fileprivate static func nonEmpty(_ raw: String?) -> String? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }

    /// Drops credentials, query parameters, and fragments even if an older or buggy helper sends them.
    private static func sanitizedBaseURL(_ raw: String?) -> String? {
        guard let trimmed = nonEmpty(raw),
              var components = URLComponents(string: trimmed),
              let scheme = components.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              let host = components.host, !host.isEmpty else {
            return nil
        }
        components.scheme = scheme
        components.user = nil
        components.password = nil
        components.query = nil
        components.fragment = nil
        return components.url?.absoluteString
    }

    /// Agent name with optional account label, avoiding a duplicate suffix if already formatted.
    var displayName: String {
        guard let label, !label.isEmpty, !name.hasSuffix(", \(label)") else { return name }
        return "\(name), \(label)"
    }

    /// Host part of `baseURL` for compact endpoint rows.
    var baseURLHost: String? {
        guard let baseURL, let host = URLComponents(string: baseURL)?.host, !host.isEmpty else {
            return nil
        }
        return host
    }

    /// Its first choice, for someone who has not chosen.
    var worker: Worker { Worker(agentID: id, modelID: defaultModel, placeID: placeID) }

    /// Current models first, then earlier versions behind one quiet row, keeping the helper's order.
    struct ModelSections: Equatable, Sendable {
        let current: [Model]
        let older: [Model]

        var hasOlder: Bool { !older.isEmpty }
    }

    var modelSections: ModelSections {
        ModelSections(
            current: models.filter { !$0.isOlder },
            older: models.filter(\.isOlder)
        )
    }

    func uses(_ model: Model, for worker: Worker) -> Bool {
        worker.agentID == id && (worker.modelID == model.id || (worker.modelID == Worker.anyModel && model.id == defaultModel))
    }

    /// True when `worker` points to one of this agent's earlier versions.
    func usesOlderModel(for worker: Worker?) -> Bool {
        guard let worker else { return false }
        return models.contains { $0.isOlder && uses($0, for: worker) }
    }

    /// Quiet word at the right of a model row: what "default" stands for, or "Default" on the default model.
    func trailingWord(for model: Model) -> String? {
        if let standsFor = model.standsFor, !standsFor.isEmpty {
            return standsFor
        }
        if model.id == defaultModel && model.id != Worker.anyModel {
            return Copy.Models.defaultTag
        }
        return nil
    }

    /// Why it cannot be chosen, or `nil` if it can.
    var setupProblem: String? {
        if state == .signedOut {
            // The sentence of the helper is for Terminal, and there is a button for it here.
            if help() == .answer { return Copy.Screen.labelIsnTSignedInOnYourMac(displayName) }
            if detail?.isEmpty != false, case let .copy(command) = help() {
                return Copy.PullRequest.notSignedIn(host: displayName, command: command)
            }
        }
        return problem
    }

    var needsSetupHeading: Bool {
        signIn != nil || setupProblem?.localizedCaseInsensitiveContains(name) != true
    }

    var problem: String? {
        switch state {
        case .ready: return nil
        case .checking: return Copy.Screen.labelChecking("\(displayName)")
        case .missing, .signedOut, .tooOld, .problem:
            if let detail, !detail.isEmpty { return detail }
        }
        switch state {
        case .missing: return Copy.Screen.labelIsnTInstalledOnYourMac("\(displayName)")
        case .signedOut: return Copy.Screen.labelIsnTSignedInOnYourMac("\(displayName)")
        case .tooOld: return Copy.Screen.labelIsTooOldForHypergravityUpdateIt("\(displayName)")
        default: return Copy.Screen.labelIsnTResponding("\(displayName)")
        }
    }

    /// What is said while someone signs in, or why that failed. The Mac's own sentence is about the
    /// page or the code, and only the device where someone began has these.
    func signInWords(on device: Device = .this) -> String? {
        guard let signIn else { return nil }
        if !signIn.hasFailed, let place = signIn.on, place != device.rawValue { return Copy.Agents.elsewhere(from: device) }
        return signIn.line
    }

    /// The one thing that helps.
    enum Help: Equatable, Sendable {
        case signIn
        /// The same, with the questions of its own program answered in place.
        case answer
        /// A command for Terminal.
        case copy(String)
        /// The page of its maker.
        case get(URL)
    }

    /// Nothing where only the sentence says what to do: a command and a page to get it are for the Mac.
    func help(on device: Device = .this) -> Help? {
        let forTerminal = device == .mac ? command.flatMap { $0.isEmpty ? nil : Help.copy($0) } : nil
        let page = device == .mac ? install?.page.flatMap(URL.init(string:)).flatMap { $0.scheme == "https" ? Help.get($0) : nil } : nil
        switch state {
        case .checking, .ready, .problem: return nil
        case .signedOut:
            if signInOn?.contains(device.rawValue) == true { return .signIn }
            return signInAsks && device == .mac && placeID == nil ? .answer : forTerminal
        case .missing: return page
        case .tooOld: return forTerminal ?? page
        }
    }

    /// A button here signs in, whichever way its program goes about it.
    func canSignIn(on device: Device = .this) -> Bool { [.signIn, .answer].contains(help(on: device)) }

    /// The helper notices by itself when someone has signed in or installed it.
    var looksByItself: Bool { signInOn != nil }

    /// "Ready, Max, from the ChatGPT app" or "Custom, key saved". `nil` where the problem says it.
    var standing: String? {
        switch state {
        case .checking: return Copy.Agents.checking
        case .ready:
            if kind == .api {
                return hasKey ? Copy.Agents.endpointKeySaved : Copy.Agents.endpointKeyMissing
            }
            if kind == .builtin, (id == "pi" || id == "muse"), let limit = notes.first {
                return limit
            }
            let ready = plan.map { Copy.Agents.ready($0) } ?? Copy.Agents.ready
            return foundIn.map { "\(ready), \(Copy.Agents.inside($0))" } ?? ready
        case .signedOut, .missing, .tooOld, .problem: return nil
        }
    }

    /// What someone should know before choosing it.
    static func note(_ name: String) -> String {
        Copy.Validation.usesInstalledOnYourMacWith("\(name)")
    }

    static func name(of id: String, in agents: [AgentInfo]) -> String {
        if let known = agents.first(where: { $0.id == id }) { return known.displayName }
        switch id {
        case "claude": return "Claude Code"
        case "codex": return "Codex"
        case "antigravity": return Copy.Screen.labelAntigravity
        case "opencode": return "OpenCode"
        case "pi": return "Pi"
        case "muse": return "Muse Code"
        case "fx": return "fx"
        case "kiro": return Copy.Screen.labelKiro
        case "copilot": return Copy.Screen.labelGithubCopilot
        case "grok": return Copy.Screen.labelGrokBuild
        case "phone": return "iPhone"
        default: return id
        }
    }
}

/// Pure presentation model for the worker picker on Mac and iPhone.
/// Four or fewer total choices keep `SegmentRow`; five or more switch to a grouped list,
/// with search enabled above six choices.
struct WorkerPickerModel: Equatable, Sendable {
    enum Layout: Equatable, Sendable {
        case segments
        case groupedList
    }

    enum GroupKind: String, CaseIterable, Identifiable, Equatable, Sendable {
        case local
        case agents
        case endpoints

        var id: String { rawValue }

        func title(on device: AgentInfo.Device = .this) -> String {
            switch self {
            case .local: return Copy.Agents.pickerLocal(on: device)
            case .agents: return Copy.Agents.pickerAgents
            case .endpoints: return Copy.Agents.pickerEndpoints
            }
        }
    }

    enum Entry: Identifiable, Equatable, Sendable {
        case local(models: [ModelInfo])
        case agent(AgentInfo, matchedModels: [AgentInfo.Model])

        var id: String {
            switch self {
            case .local: return Worker.local
            case let .agent(agent, _): return agent.id
            }
        }

        var isLocal: Bool {
            if case .local = self { return true }
            return false
        }

        var agent: AgentInfo? {
            if case let .agent(agent, _) = self { return agent }
            return nil
        }

        func title(on device: AgentInfo.Device = .this) -> String {
            switch self {
            case .local: return Copy.Places.local(on: device)
            case let .agent(agent, _): return agent.displayName
            }
        }
    }

    struct Group: Identifiable, Equatable, Sendable {
        let kind: GroupKind
        let title: String
        let entries: [Entry]

        var id: GroupKind { kind }
    }

    static let segmentLimit = 4
    static let searchThreshold = 6

    let agents: [AgentInfo]
    let models: [ModelInfo]
    let device: AgentInfo.Device
    var query: String

    init(
        agents: [AgentInfo],
        models: [ModelInfo] = [],
        device: AgentInfo.Device = .this,
        query: String = ""
    ) {
        self.agents = agents
        self.models = models
        self.device = device
        self.query = query
    }

    /// This Mac plus every agent and custom endpoint.
    var totalCount: Int { 1 + agents.count }

    /// Based on unfiltered totalCount so typing a query never switches layouts mid-search.
    var layout: Layout {
        totalCount <= Self.segmentLimit ? .segments : .groupedList
    }

    var usesSegments: Bool { layout == .segments }

    /// Based on unfiltered totalCount so narrowing results never hides the search field.
    var showsSearch: Bool { totalCount > Self.searchThreshold }

    var segmentIDs: [String] { [Worker.local] + agents.map(\.id) }

    var trimmedQuery: String { query.trimmingCharacters(in: .whitespacesAndNewlines) }

    var groups: [Group] {
        let needle = trimmedQuery
        var result: [Group] = []

        if let localEntry = filteredLocal(matching: needle) {
            result.append(Group(kind: .local, title: GroupKind.local.title(on: device), entries: [localEntry]))
        }

        var agentEntries: [Entry] = []
        var endpointEntries: [Entry] = []
        for agent in agents {
            guard let entry = filteredAgent(agent, matching: needle) else { continue }
            if agent.kind == .api {
                endpointEntries.append(entry)
            } else {
                agentEntries.append(entry)
            }
        }

        if !agentEntries.isEmpty {
            result.append(Group(kind: .agents, title: GroupKind.agents.title(on: device), entries: agentEntries))
        }
        if !endpointEntries.isEmpty {
            result.append(Group(kind: .endpoints, title: GroupKind.endpoints.title(on: device), entries: endpointEntries))
        }
        return result
    }

    var visibleEntries: [Entry] { groups.flatMap(\.entries) }

    var isEmpty: Bool { groups.isEmpty }

    func canSelect(entryID: String, currentWorker: Worker?, isWorking: Bool) -> Bool {
        guard isWorking else { return true }
        return currentWorker.map { entryID == $0.agentID } ?? false
    }

    private func filteredLocal(matching needle: String) -> Entry? {
        guard !needle.isEmpty else { return .local(models: models) }
        let localNames = [
            Copy.Agents.pickerLocal(on: .mac),
            Copy.Agents.pickerLocal(on: .phone),
            Worker.local,
        ]
        if localNames.contains(where: { $0.localizedStandardContains(needle) }) {
            return .local(models: models)
        }
        let matchingModels = models.filter { model in
            [model.displayName, model.id, model.architecture, model.paramsLabel, model.quantFormat]
                .contains { $0.localizedStandardContains(needle) }
        }
        return matchingModels.isEmpty ? nil : .local(models: matchingModels)
    }

    private func filteredAgent(_ agent: AgentInfo, matching needle: String) -> Entry? {
        guard !needle.isEmpty else { return .agent(agent, matchedModels: agent.models) }
        let fields: [String?] = [
            agent.displayName,
            agent.name,
            agent.label,
            agent.id,
            agent.parentID,
            agent.foundIn,
            agent.plan,
            agent.endpointProtocol?.displayName,
            agent.endpointProtocol?.rawValue,
            agent.baseURLHost,
        ]
        if fields.contains(where: { $0?.localizedStandardContains(needle) == true }) {
            return .agent(agent, matchedModels: agent.models)
        }
        let matchingModels = agent.models.filter { model in
            [model.name, model.id, model.standsFor]
                .contains { $0?.localizedStandardContains(needle) == true }
        }
        return matchingModels.isEmpty ? nil : .agent(agent, matchedModels: matchingModels)
    }
}

extension Worker {
    private static func normalizedPlaceID(_ raw: String?) -> String? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines),
              !trimmed.isEmpty,
              trimmed != PlaceInfo.localID else {
            return nil
        }
        return trimmed
    }

    private func matchesPlace(of agent: AgentInfo) -> Bool {
        Self.normalizedPlaceID(agent.placeID) == Self.normalizedPlaceID(placeID)
    }

    private func matchingAgent(in agents: [AgentInfo]) -> AgentInfo? {
        agents.first { $0.id == agentID && matchesPlace(of: $0) }
    }

    /// The session can arrive before the list of available agents.
    func modeAgent(in agents: [AgentInfo]) -> AgentInfo? {
        guard !isLocal else { return nil }
        if let known = matchingAgent(in: agents) { return known }
        var agent = AgentInfo(id: agentID, name: AgentInfo.name(of: agentID, in: []))
        if agentID.hasPrefix("api:") { agent.kind = .api }
        return agent
    }

    /// "Claude Code, Opus", or the name of the model on this Mac.
    func name(models: [ModelInfo], agents: [AgentInfo]) -> String {
        if isLocal {
            guard isOnThisMac else { return PathWords.name(modelID) }
            if let name = models.first(where: { $0.id == modelID })?.displayName { return name }
            // "local" stands where nobody has named one. It is no word to show.
            return modelID.isEmpty || modelID == Worker.local ? Copy.Screen.labelThisMac : PathWords.name(modelID)
        }
        let matched = matchingAgent(in: agents)
        let agent = matched?.displayName ?? AgentInfo.name(of: agentID, in: [])
        guard modelID != Worker.anyModel, !modelID.isEmpty else { return agent }
        let model = matched?.models.first { $0.id == modelID }?.name ?? modelID
        return "\(agent), \(model)"
    }

    /// Appends the remote place name when this worker runs on another computer.
    func name(models: [ModelInfo], agents: [AgentInfo], placeName: String?) -> String {
        let base = name(models: models, agents: agents)
        guard !isOnThisMac, let placeName = placeName?.trimmingCharacters(in: .whitespacesAndNewlines),
              !placeName.isEmpty, !base.hasSuffix(", \(placeName)") else {
            return base
        }
        return Copy.Places.remoteModelLabel(model: base, place: placeName)
    }

    /// Only the model, or only the agent where nobody chose a model.
    func shortName(models: [ModelInfo], agents: [AgentInfo]) -> String {
        if isLocal { return name(models: models, agents: agents) }
        let matched = matchingAgent(in: agents)
        guard modelID != Worker.anyModel, !modelID.isEmpty else {
            return matched?.displayName ?? AgentInfo.name(of: agentID, in: [])
        }
        return matched?.models.first { $0.id == modelID }?.name ?? modelID
    }

    /// Short label tagged with the remote place name when running on another computer.
    func shortName(models: [ModelInfo], agents: [AgentInfo], placeName: String?) -> String {
        let base = shortName(models: models, agents: agents)
        guard !isOnThisMac, let placeName = placeName?.trimmingCharacters(in: .whitespacesAndNewlines),
              !placeName.isEmpty, !base.hasSuffix(", \(placeName)") else {
            return base
        }
        return Copy.Places.remoteModelLabel(model: base, place: placeName)
    }

    /// Thinking levels accepted by this worker, from least to most. Empty when nobody can choose.
    func efforts(
        models: [ModelInfo],
        agents: [AgentInfo],
        localEfforts: [String: [ReasoningEffort]] = [:]
    ) -> [ReasoningEffort] {
        if isLocal {
            guard isOnThisMac else { return [] }
            if let listed = localEfforts[modelID] {
                return listed
            }
            guard models.contains(where: { $0.id == modelID }) else { return [] }
            return ReasoningEffort.fallbackLevels
        }
        guard let agent = matchingAgent(in: agents),
              let model = agent.models.first(where: { agent.uses($0, for: self) }) else {
            return []
        }
        return model.efforts
    }

    /// Whether someone can say how long it thinks. Kept for existing callers; new code uses `efforts`.
    func takesEffort(agents: [AgentInfo]) -> Bool {
        guard !isLocal else { return true }
        guard let agent = matchingAgent(in: agents),
              let model = agent.models.first(where: { agent.uses($0, for: self) }) else { return true }
        return !model.efforts.isEmpty
    }

    /// Who should work in the next session: the agent that worked last, otherwise what this Mac
    /// has, otherwise any agent that is ready.
    static func suggested(sessions: [SessionSummary], agents: [AgentInfo], local: String?) -> Worker? {
        let ready = agents.filter { $0.state == .ready }
        if let last = sessions.max(by: { $0.updatedAt < $1.updatedAt })?.worker,
           !last.isLocal,
           ready.contains(where: { $0.id == last.agentID && last.matchesPlace(of: $0) }) {
            return last
        }
        return local.map { Worker(modelID: $0) } ?? ready.first?.worker
    }

    func seesPictures(models: [ModelInfo]) -> Bool {
        !isLocal || models.first { $0.id == modelID }?.isVision ?? true
    }

    func acceptsAudio(agents: [AgentInfo], models: [ModelInfo] = []) -> Bool {
        guard !isPhone else { return false }
        if isLocal { return models.first { $0.id == modelID }?.acceptsAudio == true }
        guard let agent = matchingAgent(in: agents),
              let model = agent.models.first(where: { agent.uses($0, for: self) }) else {
            return false
        }
        return model.acceptsAudio
    }
}

extension SessionSummary {
    var worker: Worker {
        get { Worker(agentID: agentID, modelID: modelID, placeID: placeID) }
        set {
            agentID = newValue.agentID
            modelID = newValue.modelID
            if newValue.placeID != placeID {
                placeName = nil
            }
            placeID = newValue.placeID
        }
    }
}

struct AgentsResponse: Codable, Sendable {
    let agents: [AgentInfo]
    let supportsManagement: Bool?

    enum CodingKeys: String, CodingKey {
        case agents
        case supportsManagement = "supports_management"
    }
}

// MARK: - The work in a folder

/// Where the work of a session stands in git.
struct GitState: Codable, Equatable, Sendable {
    struct PullRequest: Codable, Equatable, Sendable {
        let url: String
        let number: Int
        let state: String
        let title: String
    }

    let isRepo: Bool
    let branch: String?
    let mainBranch: String?
    let hasCommits: Bool
    let remote: String?
    let unpushed: Int
    let aheadOfMain: Int
    let behind: Int
    let lastCommit: String?
    let isOwnCopy: Bool
    /// For a copy of its own: the branch of the folder it was made from, and what that lacks.
    let originalBranch: String?
    let aheadOfOriginal: Int?
    let canOpenPullRequest: Bool
    let pullRequest: PullRequest?

    enum CodingKeys: String, CodingKey {
        case isRepo = "is_repo"
        case branch
        case mainBranch = "main_branch"
        case hasCommits = "has_commits"
        case remote
        case unpushed
        case aheadOfMain = "ahead_of_main"
        case behind
        case lastCommit = "last_commit"
        case isOwnCopy = "is_own_copy"
        case originalBranch = "original_branch"
        case aheadOfOriginal = "ahead_of_original"
        case canOpenPullRequest = "can_open_pull_request"
        case pullRequest = "pull_request"
    }

    var isOnMain: Bool { branch != nil && branch == mainBranch }

    /// What has to be there before a pull request can be opened.
    enum RequestNeed: Equatable, Sendable {
        case gitHub, commit, commits
        case branch(from: String)

        /// Why it does not go yet.
        var words: String {
            switch self {
            case .gitHub: return Copy.Git.noGitHub
            case .commit: return Copy.Git.commitFirst
            case .commits: return Copy.Git.nothingToAsk
            case let .branch(main): return Copy.Git.branchFirst(main)
            }
        }
    }

    /// The first thing that is missing. `nil` where one can be opened, or is open already.
    func requestNeed(hasChanges: Bool) -> RequestNeed? {
        if pullRequest != nil { return nil }
        guard remote?.hasPrefix("github.com/") == true else { return .gitHub }
        // Before the commit, so that the main branch gets none.
        if isOnMain, let branch { return .branch(from: branch) }
        guard canOpenPullRequest else { return .gitHub }
        if hasChanges { return .commit }
        return aheadOfMain == 0 ? .commits : nil
    }

    /// The branch that could take what was done in the copy.
    var bringsBackInto: String? { aheadOfOriginal ?? 0 > 0 ? originalBranch : nil }

    /// What comes next for the work in this folder, for a page with one filled button.
    enum Next: Equatable, Sendable {
        case branch, commit, push, pullRequest, nothing
        case bringBack(into: String)
    }

    /// - Parameter isForRequest: someone wants a pull request, so whatever is missing for it comes
    ///   first.
    func next(hasChanges: Bool, isForRequest: Bool = false) -> Next {
        if isForRequest, case .branch = requestNeed(hasChanges: hasChanges) { return .branch }
        if hasChanges { return .commit }
        if canOpenPullRequest, pullRequest == nil, aheadOfMain > 0 { return .pullRequest }
        if unpushedWords != nil { return .push }
        return bringsBackInto.map { Next.bringBack(into: $0) } ?? .nothing
    }

    /// "2 commits are only on your Mac."
    var unpushedWords: String? {
        guard remote != nil, unpushed > 0 else { return nil }
        return Copy.Screen.labelOnlyOnYourMac(unpushed, "\(CountWords.commits(unpushed))")
    }
}

struct CommitAnswer: Codable, Equatable, Sendable {
    let commit: String
    let pushed: String?
}

struct Restore: Codable, Equatable, Sendable {
    struct File: Codable, Equatable, Identifiable, Sendable {
        var id: String { path }
        let path: String
        let change: String

        var isRemoved: Bool { change == "removed" }
    }

    struct Repository: Codable, Equatable, Sendable {
        let name: String
        let error: String?
    }

    let files: [File]
    var repos: [Repository]?

    var problem: String? {
        let issues = (repos ?? []).compactMap { repo in repo.error.map { "\(repo.name)\n\($0)" } }
        return issues.isEmpty ? nil : issues.joined(separator: "\n")
    }

    /// "Restores 3 files and removes 1 that was created later."
    var words: String {
        let removed = files.filter(\.isRemoved).count
        let back = files.count - removed
        switch (back, removed) {
        case (0, 0): return Copy.Screen.labelFilesAlreadyMatchThatPointNothingTo
        case (_, 0): return Copy.Screen.labelRestores("\(CountWords.files(back))")
        case (0, _): return Copy.Screen.labelRemovesThatCreatedLater(removed, "\(CountWords.files(removed))")
        default: return Copy.Screen.labelRestoresAndRemovesThatCreatedLater(removed, "\(CountWords.files(back))", "\(CountWords.number(removed))")
        }
    }

    var removesFiles: Bool { files.contains(where: \.isRemoved) }

    /// What the button says, so that nobody removes a file with a harmless word.
    var action: String {
        let removed = files.filter(\.isRemoved).count
        let back = files.count - removed
        switch (back, removed) {
        case (_, 0): return Copy.Screen.labelRestore2("\(CountWords.files(back))")
        case (0, _): return Copy.Screen.labelRemove2("\(CountWords.files(removed))")
        default: return Copy.Screen.labelRestoreRemove("\(CountWords.number(back))", "\(CountWords.number(removed))")
        }
    }
}

extension APIClient {
    func turnWorkers(_ id: String) async throws -> [TurnWorker] {
        struct Choices: Decodable {
            let turnWorkers: [TurnWorker]?
            enum CodingKeys: String, CodingKey { case turnWorkers = "turn_workers" }
        }
        let result: Choices = try await send(method: "GET", path: "/api/agents",
                                             queryItems: [URLQueryItem(name: "for_message", value: id)], timeout: 10)
        return result.turnWorkers ?? []
    }

    /// The other agents on the Mac. None from a helper that does not know them.
    ///
    /// - Parameter inView: as long as a list of them can be seen. Only then the Mac looks whether
    ///   someone has signed in somewhere else.
    func fetchAgents(again: Bool = false, inView: Bool = false) async throws -> [AgentInfo] {
        try await fetchAgentsResponse(again: again, inView: inView).agents
    }

    func fetchAgentsResponse(again: Bool = false, inView: Bool = false) async throws -> AgentsResponse {
        let query = [("again", again), ("in_view", inView), ("installable", true)].filter(\.1).map { URLQueryItem(name: $0.0, value: "true") }
        do {
            return try await send(method: "GET", path: "/api/agents", queryItems: query, timeout: 15)
        } catch let error as APIError where error.statusCode == 404 {
            return AgentsResponse(agents: [], supportsManagement: false)
        }
    }

    /// Opens the page of its maker on the Mac, or brings a code for the phone.
    func signIn(agent id: String, on device: AgentInfo.Device = .this) async throws -> AgentInfo {
        struct Body: Encodable { let on: AgentInfo.Device }
        return try await send(method: "POST", path: "/api/agents/\(id)/sign-in", body: Body(on: device), timeout: 40)
    }

    /// Also takes away why it did not work out.
    func stopSigningIn(agent id: String) async throws -> AgentInfo {
        try await send(method: "DELETE", path: "/api/agents/\(id)/sign-in", timeout: 20)
    }

    func fetchGit(sessionID: String, withPullRequest: Bool = false) async throws -> GitState {
        let query = withPullRequest ? [URLQueryItem(name: "pull_request", value: "true")] : []
        return try await send(method: "GET", path: "/api/sessions/\(sessionID)/git", queryItems: query, timeout: 25)
    }

    func commit(sessionID: String, message: String, push: Bool) async throws -> CommitAnswer {
        struct Body: Encodable { let message: String; let push: Bool }
        return try await send(
            method: "POST", path: "/api/sessions/\(sessionID)/git/commit", body: Body(message: message, push: push), timeout: 900
        )
    }

    func push(sessionID: String) async throws {
        struct Answer: Decodable { let pushed: String }
        let _: Answer = try await send(method: "POST", path: "/api/sessions/\(sessionID)/git/push", timeout: 320)
    }

    /// Merges the work of its own copy into the folder it was made from.
    func bringBack(sessionID: String) async throws -> String {
        struct Answer: Decodable { let into: String }
        let answer: Answer = try await send(method: "POST", path: "/api/sessions/\(sessionID)/git/bring-back", timeout: 620)
        return answer.into
    }

    func makeBranch(sessionID: String, name: String) async throws -> String {
        struct Body: Encodable { let name: String }
        struct Answer: Decodable { let branch: String }
        let answer: Answer = try await send(
            method: "POST", path: "/api/sessions/\(sessionID)/git/branch", body: Body(name: name), timeout: 30
        )
        return answer.branch
    }

    func openPullRequest(sessionID: String, title: String, body: String, isDraft: Bool) async throws -> GitState.PullRequest {
        struct Body: Encodable { let title: String; let body: String; let draft: Bool }
        return try await send(
            method: "POST", path: "/api/sessions/\(sessionID)/git/pull-request",
            body: Body(title: title, body: body, draft: isDraft), timeout: 400
        )
    }

    /// What putting the files back to before a message would change.
    func lookBack(sessionID: String, messageID: String) async throws -> Restore {
        try await send(
            method: "GET", path: "/api/sessions/\(sessionID)/restore",
            queryItems: [URLQueryItem(name: "message_id", value: messageID)], timeout: 40
        )
    }

    @discardableResult
    func goBack(sessionID: String, messageID: String) async throws -> Restore {
        struct Body: Encodable {
            let messageID: String
            enum CodingKeys: String, CodingKey { case messageID = "message_id" }
        }
        return try await send(
            method: "POST", path: "/api/sessions/\(sessionID)/restore", body: Body(messageID: messageID), timeout: 120
        )
    }
}
