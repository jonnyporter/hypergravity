import Foundation
import Testing
@testable import Shared

/// Who does the work: what is left, who stands where, which models, what a search finds, and what the keys do.
struct ModelChoicesTests {
    @Test func loadingIsSpokenAlongsideTheAgentName() {
        let row = ModelChoices.Row(who: .agent("sample"), name: "Sample", isLooking: true)
        #expect(row.spoken == "Sample, " + Copy.Transcript.labelLoading)
    }

    @Test func borrowedModelsStayInTheirOwnGroups() throws {
        let host = String(repeating: "z", count: 43)
        let id = "far:\(host):\(String(repeating: "x", count: 43))"
        let other = "far:\(String(repeating: "y", count: 43)):\(host)"
        let reply = """
        [{"id":"tower","kind":"mac","name":"Tower","os":"windows","models":[
          {"id":"m","borrowed":{"id":"\(id)","place_name":"Tower","display_name":"Coder","efforts":["low","high"]}}]},
         {"id":"older","kind":"mac","name":"Older","models":[{"id":"m"}]},
         {"id":"studio","kind":"mac","name":"Studio","models":[
          {"id":"m","borrowed":{"id":"\(other)","place_name":"Studio","display_name":"Coder","state":"unsupported","line":"Offline"}}]}]
        """
        let places = try JSONDecoder().decode([PlaceInfo].self, from: Data(reply.utf8))
        let models = [local("m", "Coder")] + places.borrowedModels
        let active = Worker(modelID: id)
        let choices = choices(.init(models: models), [active])
        #expect(choices.rows.map(\.name).suffix(2) == ["Tower", "Studio"])
        #expect(choices.row(.computer(host))?.isWindows == true)
        #expect(choices.page(.computer(host)).hints.contains(Copy.Chooser.borrowFrom("Tower")))
        #expect(choices.rows.last?.isWindows == false)
        #expect(choices.page(.thisMac).choices.map(\.worker.modelID) == ["m"])
        let selected = try #require(choices.page(.computer(host)).choices.first)
        #expect(selected.worker == active && selected.worker.isOnThisMac)
        #expect(selected.canTake && selected.isChosen)
        #expect(choices.levels([:]) == [.low, .high])
        let offline = try #require(choices.search("Studio Coder").first?.choices.first)
        #expect(offline.note == "Offline" && !offline.canTake)
        #expect(choices.chosenName.contains("Tower"))
    }

    @Test func staleLoadedModelOnOfflineComputerCannotBeChosen() throws {
        let host = String(repeating: "a", count: 43)
        let id = "far:\(host):\(String(repeating: "b", count: 43))"
        var model = ModelInfo(id: id, displayName: "Writer", loaded: true)
        model.computer = "Studio"
        let place = PlaceInfo(id: "studio", name: "Studio", state: .offline, route: "lan",
                              models: [PlaceModel(id: "m", name: "Writer", loaded: true, borrowed: model)])
        let page = choices(.init(models: [place].borrowedModels), []).page(.computer(host))
        let item = try #require(page.choices.first)
        #expect(!item.canTake)
        #expect(item.note == Copy.Places.offline)
        #expect(PlacesScreenState.computerSubtitle(for: place) == Copy.Places.offline)
    }

    typealias Who = ModelChoices.Who
    typealias Spot = ModelChooserState.Spot

    // Monday, December 28, 2026, 12:00 UTC
    private let now = Date(timeIntervalSince1970: 1_798_459_200)
    private let utc: Calendar = {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        return calendar
    }()
    private let english = Locale(identifier: "en_US")

    private func inHours(_ hours: Double) -> Double { now.timeIntervalSince1970 + hours * 3600 }

    private var claude: AgentInfo {
        AgentInfo(id: "claude", name: "Claude Code", models: [
            .init(id: "default", name: "Its default", standsFor: "Opus 5.6"),
            .init(id: "opus", name: "Opus 5.6", purpose: "Opus 5.6 · Most capable for complex work"),
            .init(id: "sonnet", name: "Sonnet 5.6", purpose: "Best for everyday tasks"),
            .init(id: "claude-opus-4-8", name: "Opus 4.8", isOlder: true),
        ], defaultModel: "default", usage: [
            .init(name: "5 hours", used: 0.38, resetsAt: inHours(4)), .init(name: "Week", used: 0.2, resetsAt: inHours(70)),
        ], plan: "Max")
    }

    private var codex: AgentInfo {
        AgentInfo(id: "codex", name: "Codex", models: [
            .init(id: "gpt-6.3-astra", name: "GPT-6.3-Astra", defaultEffort: .medium, fastDescription: "2x speed, increased usage"),
            .init(id: "gpt-6-luna", name: "GPT-6-Luna", efforts: [.low, .high]),
        ], defaultModel: "gpt-6.3-astra", usage: [.init(name: "Week", used: 0.95, resetsAt: inHours(30))])
    }

    private var endpoint: AgentInfo {
        AgentInfo(
            id: "api:router", name: "Router", models: [.init(id: "some/model", name: "Some Model", efforts: [])],
            kind: .api, endpointProtocol: .openai, baseURL: "https://router.example/v1", hasKey: true
        )
    }

    private func local(
        _ id: String, _ name: String, loaded: Bool = false, state: ModelState? = nil, fits: Bool = true, fit: ModelFit? = nil,
        download: String? = nil, line: String? = nil
    ) -> ModelInfo {
        ModelInfo(
            id: id, displayName: name, architecture: "qwen3", quantFormat: "MLX 4bit", sizeBytes: 17_000_000_000, loaded: loaded,
            fitsInMemory: fits, state: state, line: line, fit: fit, downloadID: download
        )
    }

    private func choices(
        _ known: ModelChoices.Known, _ chosen: [Worker] = [], _ rules: ModelChoices.Rules = .init()
    ) -> ModelChoices {
        ModelChoices(known, chosen: chosen, rules: rules, now: now, calendar: utc, locale: english)
    }

    private func plain(_ line: String?) -> String? { line?.replacingOccurrences(of: "\u{202f}", with: " ") }

    // MARK: What is left

    @Test func theLimitThatIsReachedFirstMakesTheRing() throws {
        let row = try #require(PlanLimits(agents: [claude], now: now).rows.first)
        let left = WhatIsLeft(plan: row, now: now, calendar: utc, locale: english)
        #expect(left.share == 0.62)
        #expect(left.number == "62%")
        #expect(plain(left.line) == "5 hours: 62% left, resets today at 4:00 PM")
        #expect(left.others.map { plain($0) } == ["Week: 80% left, resets Thu, Dec 31, 10:00 AM"])
        #expect(!left.isLow)
    }

    @Test func aSingleLimitNeedsNoName() throws {
        let row = try #require(PlanLimits(agents: [codex], now: now).rows.first)
        let left = WhatIsLeft(plan: row, now: now, calendar: utc, locale: english)
        #expect(plain(left.line) == "5% left, resets tomorrow at 6:00 PM")
        #expect(left.isLow)
        #expect(left.others.isEmpty)
    }

    @Test func aLimitOfOneModelSaysNothingAboutThePlan() throws {
        var agent = claude
        agent = AgentInfo(id: "claude", name: "Claude Code", models: agent.models, defaultModel: "default", usage: [
            .init(name: "seven day opus", used: 1, resetsAt: inHours(30)), .init(name: "Week", used: 0.5, resetsAt: inHours(30)),
        ])
        let all = choices(.init(agents: [agent]))
        #expect(all.row(.agent("claude"))?.left?.number == "50%")
        #expect(all.row(.agent("claude"))?.left?.isLow == false)
        #expect(all.row(.agent("claude"))?.left?.others.first?.hasPrefix("Week, Opus: Used up") == true)
        let page = all.page(.agent("claude"))
        #expect(page.choices.map(\.isUsedUp) == [true, true, false])
        #expect(page.choices[1].note == "Used up")
        #expect(page.folded.map(\.isUsedUp) == [true])
    }

    @Test func limitsNobodyKnowsAndLimitsThatStartedOver() throws {
        func left(_ usage: [AgentInfo.Usage]) throws -> WhatIsLeft {
            let agent = AgentInfo(id: "claude", name: "Claude Code", usage: usage)
            return WhatIsLeft(plan: try #require(PlanLimits(agents: [agent], now: now).rows.first), now: now, calendar: utc, locale: english)
        }
        let unknown = try left([])
        #expect(unknown.share == nil)
        #expect(unknown.number == nil)
        #expect(unknown.line == "Plan usage not reported")
        #expect(!unknown.isLow)

        let over = try left([.init(name: "Week", used: 0.9, resetsAt: inHours(-1))])
        #expect(over.share == 1)
        #expect(over.number == nil)
        #expect(over.line == "Limit reset")

        let gone = try left([.init(name: "Week", used: 1, resetsAt: inHours(2)), .init(name: "5 hours", used: 0.1, resetsAt: nil)])
        #expect(gone.share == 0)
        #expect(gone.number == "0%")
        #expect(plain(gone.line) == "Week: Used up, resets today at 2:00 PM")
        #expect(gone.isLow)
    }

    @Test func memoryIsWhatModelsCanHave() throws {
        let share = try #require(MemoryShare(total: 64, model: 20, free: 12))
        let left = WhatIsLeft(memory: share)
        #expect(left.share == 0.5)
        #expect(left.number == "32 GB")
        #expect(left.line == "32 GB of memory for models")
    }

    // MARK: Words

    @Test(arguments: [
        ("Opus 5.6 · Most capable for complex work", "Most capable for complex work"),
        ("Sonnet 5.6", nil),
        ("frontier model for coding. Slower than others.", "Frontier model for coding"),
        ("Opus for long sessions · Billed as extra usage · $5/$25 per Mtok", "Opus for long sessions, Billed as extra usage, $5/$25 per Mtok"),
        ("  ", nil),
        (nil, nil),
    ] as [(String?, String?)])
    func purposeLeavesOutTheNameAndTheRest(_ said: String?, _ words: String?) {
        #expect(ModelPurpose.words(said, beside: ["Opus 5.6", "Sonnet 5.6"]) == words)
    }

    @Test func purposeIsCutWhereAThoughtEnds() {
        #expect(ModelPurpose.cuts(of: "Frontier model for complex coding, research, and real-world work") == [
            "Frontier model for complex coding, research, and real-world work",
            "Frontier model for complex coding, research",
            "Frontier model for complex coding",
            "Complex coding, research, and real-world work",
            "Complex coding, research",
            "Complex coding",
        ])
        #expect(ModelPurpose.cuts(of: "Small, fast, and cost-efficient model for simpler tasks") == [
            "Small, fast, and cost-efficient model for simpler tasks", "Simpler tasks",
        ])
        #expect(ModelPurpose.cuts(of: "Optimized for coding") == ["Optimized for coding", "Coding"])
        // What comes before says something here, and half of what follows would say nothing.
        #expect(ModelPurpose.cuts(of: "Most capable for your hardest and longest-running tasks") == [
            "Most capable for your hardest and longest-running tasks", "Most capable",
        ])
        #expect(ModelPurpose.cuts(of: "Fastest for quick answers") == ["Fastest for quick answers"])
        #expect(ModelPurpose.cuts(of: "Ultra-fast coding model") == ["Ultra-fast coding model"])
        #expect(ModelPurpose.cuts(of: "Fast") == ["Fast"])
    }

    @Test func namesAndWhatIsSaidShareTheLine() {
        func names(_ width: Double, _ names: Double, _ notes: Double) -> Double { NameAndNote.column(width, names: names, notes: notes, gap: 10) }
        // Room for both.
        #expect(names(300, 100, 150) == 100)
        // What is said can be cut to fit, the name goes first.
        #expect(names(300, 160, 400) == 160)
        // Both are long.
        #expect(names(300, 280, 400) == 170)
        // The other side needs little, so a long name gets the rest.
        #expect(names(300, 280, 60) == 230)
        #expect(names(300, 280, 0) == 300)
        #expect(names(5, 280, 400) == 0)
        // The line with the check mark has less room, and its column still stands under the others.
        #expect(NameAndNote.column(300, names: 280, notes: 400, gap: 10, spare: 0) == NameAndNote.column(322, names: 280, notes: 400, gap: 10, spare: 22))
    }

    @Test func theButtonSaysModelAndLevel() {
        let levels: [ReasoningEffort] = [.low, .medium, .high]
        #expect(ChosenWords(model: "GPT-6.3-Astra", levels: levels, effort: .medium).text == "GPT-6.3-Astra, Medium")
        #expect(ChosenWords(model: "GPT-6.3-Astra", levels: levels, effort: .medium, isFast: true).text == "GPT-6.3-Astra, Medium, Fast")
        #expect(ChosenWords(model: "Haiku", levels: [], effort: .medium).text == "Haiku")
        #expect(ChosenWords(model: "Gemma", levels: [.none, .on], effort: .on).text == "Gemma, Thinking")
        #expect(ChosenWords(model: "Gemma", levels: [.none, .on], effort: .none).text == "Gemma")
        #expect(ChosenWords(model: "Qwen", levels: [.none, .low, .medium], effort: .none).text == "Qwen")
    }

    @Test func aLongNameLosesItsMiddle() {
        let name = "Qwen3-Coder-Next-80B-A3B-Instruct-Abliterated-MLX-DWQ-4bit"
        let words = ChosenWords(model: name, rest: "High")
        #expect(words.short.count <= ChosenWords.mostLetters)
        #expect(words.short.hasPrefix("Qwen3-Coder"))
        #expect(words.short.hasSuffix("DWQ-4bit"))
        #expect(words.text == name + ", High")
        #expect(ChosenWords(model: "Opus 5.6").short == "Opus 5.6")
    }

    @Test func aWorkerIsCalledByItsModel() {
        let agents = [claude, codex]
        #expect(Worker(agentID: "claude", modelID: "default").modelName(models: [], agents: agents) == "Opus 5.6")
        #expect(Worker(agentID: "codex", modelID: "default").modelName(models: [], agents: agents) == "GPT-6.3-Astra")
        #expect(Worker(agentID: "claude", modelID: "new-one").modelName(models: [], agents: agents) == "new-one")
        #expect(Worker(agentID: "claude", modelID: "default").modelName(models: [], agents: []) == "Claude Code")
        #expect(Worker(modelID: "q").modelName(models: [local("q", "Qwen3 32B")], agents: agents) == "Qwen3 32B")
    }

    // MARK: How hard it thinks

    @Test func levelsAreStopsOnALine() {
        let line = EffortLine(levels: [.low, .medium, .high, .xhigh, .max], effort: .high)
        #expect(line.isShown)
        #expect(!line.isSwitch)
        #expect(line.index == 2)
        #expect(line.levels.indices.map(line.place) == [0, 0.25, 0.5, 0.75, 1])
        #expect(line.level(at: 0.6) == .high)
        #expect(line.level(at: 0.7) == .xhigh)
        #expect(line.level(at: -3) == .low)
        #expect(line.level(at: 9) == .max)
        #expect(line.moved(by: 1) == .xhigh)
        #expect(EffortLine(levels: line.levels, effort: .max).moved(by: 1) == nil)
        #expect(EffortLine(levels: line.levels, effort: .low).moved(by: -1) == nil)
    }

    @Test func aLevelTheModelLacksCountsAsTheNearest() {
        let line = EffortLine(levels: [.low, .high], effort: .max)
        #expect(line.chosen == .high)
        #expect(line.word == "High")
        #expect(line.moved(by: -1) == .low)
    }

    @Test func noLineWithoutAChoice() {
        #expect(!EffortLine(levels: [], effort: .medium).isShown)
        #expect(!EffortLine(levels: [.medium], effort: .medium).isShown)
        #expect(EffortLine(levels: [.none, .on], effort: .on).isSwitch)
        #expect(EffortLine(levels: [.none, .low, .high], effort: .none).word == "No thinking")
    }

    @Test func whatCanBeSetFollowsTheWorker() {
        let agents = [claude, codex]
        #expect(Worker(agentID: "codex", modelID: "default").fastPrice(agents: agents) == "2x speed, increased usage")
        #expect(Worker(agentID: "codex", modelID: "gpt-6-luna").fastPrice(agents: agents) == nil)
        #expect(Worker(modelID: "q").fastPrice(agents: agents) == nil)
        #expect(Worker(agentID: "codex", modelID: "gpt-6-luna").levels(models: [], agents: agents, localEfforts: [:]) == [.low, .high])
        let away = AgentInfo(id: "codex", name: "Codex", state: .signedOut, models: codex.models)
        #expect(Worker(agentID: "codex", modelID: "gpt-6-luna").levels(models: [], agents: [away], localEfforts: [:]).isEmpty)
        #expect(Worker(modelID: "q").levels(models: [], agents: [], localEfforts: ["q": [.none, .on]]) == [.none, .on])
    }

    // MARK: Who

    @Test func whoCanWorkStandsFirst() {
        let all = choices(.init(agents: [
            AgentInfo(id: "grok", name: "Grok", state: .missing), endpoint, claude,
            AgentInfo(id: "antigravity", name: "Antigravity", state: .signedOut), codex,
            AgentInfo(id: "copilot", name: "Copilot", state: .tooOld), AgentInfo(id: "fx", name: "FX", state: .problem),
        ]), [Worker(agentID: "codex", modelID: "gpt-6-luna")])
        #expect(all.rows.map(\.name) == [
            "Claude Code", "Codex", "Router", "This computer", "Antigravity", "Copilot", "FX", "Grok",
        ])
        #expect(all.rows.map(\.need) == [nil, nil, nil, nil, .signIn, .update, .check, .install])
        #expect(all.rows.filter(\.holdsChosen).map(\.who) == [.agent("codex")])
        #expect(all.row(.agent("codex"))?.spoken.hasPrefix("Codex, 5% left") == true)
        #expect(all.row(.agent("antigravity"))?.spoken == "Antigravity, Sign in")
    }

    @Test func onlyOneKindWhereTheOtherMakesNoSense() {
        let known = ModelChoices.Known(agents: [claude], models: [local("q", "Qwen")])
        #expect(choices(known, [], .init(takesAgents: false)).rows.map(\.who) == [.thisMac])
        #expect(choices(known, [], .init(takesModels: false)).rows.map(\.who) == [.agent("claude")])
    }

    @Test func recentNeedsTwoThatDiffer() {
        let opus = Worker(agentID: "claude", modelID: "opus")
        var known = ModelChoices.Known(agents: [claude, codex], models: [local("q", "Qwen3 32B")])
        known.recent = [opus, opus, opus]
        #expect(choices(known).row(.recent) == nil)

        known.recent = [
            opus, Worker(modelID: "gone"), Worker(agentID: Worker.phone, modelID: "x"),
            Worker(agentID: "codex", modelID: "default"), Worker(agentID: "codex", modelID: "gpt-6.3-astra"),
            Worker(modelID: "q"), Worker(agentID: "grok", modelID: "default"),
        ]
        let all = choices(known, [Worker(modelID: "q")])
        #expect(all.rows.first?.who == .recent)
        let page = all.page(.recent)
        #expect(page.choices.map(\.name) == ["Opus 5.6", "GPT-6.3-Astra", "Qwen3 32B"])
        #expect(page.choices.map(\.note) == ["Claude Code", "Codex", "This computer"])
        #expect(page.choices.map(\.isChosen) == [false, false, true])
        #expect(page.choices.allSatisfy { !$0.isInMemory })
    }

    // MARK: Which model

    @Test func modelsOfAnAgent() {
        let all = choices(.init(agents: [claude]), [Worker(agentID: "claude", modelID: "sonnet")])
        let page = all.page(.agent("claude"))
        #expect(page.choices.map(\.name) == ["Default", "Opus 5.6", "Sonnet 5.6"])
        #expect(page.choices.map(\.note) == ["Opus 5.6 right now", "Most capable for complex work", "Best for everyday tasks"])
        #expect(page.choices.map(\.isChosen) == [false, false, true])
        #expect(page.folded.map(\.name) == ["Opus 4.8"])
        #expect(page.foldTitle == "Older versions")
        #expect(plain(page.line) == "5 hours: 62% left, resets today at 4:00 PM")
        #expect(page.lines == 4)
    }

    @Test func theDefaultModelSaysSoOnlyWhereItsMakerSaysNothing() {
        let page = choices(.init(agents: [codex])).page(.agent("codex"))
        #expect(page.choices.map(\.note) == ["Default", nil])
    }

    @Test func aModelThatIsNoLongerListedStaysVisible() {
        let page = choices(.init(agents: [codex]), [Worker(agentID: "codex", modelID: "gpt-5")]).page(.agent("codex"))
        #expect(page.choices.map(\.name) == ["gpt-5", "GPT-6.3-Astra", "GPT-6-Luna"])
        #expect(page.choices[0].isChosen)
        #expect(page.choices[0].note == "No longer listed")
    }

    @Test func anAgentThatIsGoneStillSaysWhatIsChosen() {
        let all = choices(.init(agents: [claude]), [Worker(agentID: "claude:old", modelID: "opus")])
        #expect(all.rows.map(\.who) == [.agent("claude:old"), .agent("claude"), .thisMac])
        #expect(all.rows[0].holdsChosen)
        #expect(!all.rows[0].isLooking)
        let page = all.page(.agent("claude:old"))
        #expect(!page.isLooking)
        #expect(page.choices.map(\.name) == ["opus"])
        #expect(page.choices.map(\.note) == ["No longer listed"])
        #expect(choices(.init(), [Worker(agentID: "codex", modelID: "x")]).rows.map(\.name) == ["Codex", "This computer"])
        #expect(choices(.init(), [Worker(agentID: "codex", modelID: "x")]).rows.map(\.isLooking) == [true, false])
    }

    @Test func anAgentWithoutModelsAndOneThatIsNotKnownYet() {
        let quiet = AgentInfo(id: "pi", name: "Pi")
        #expect(choices(.init(agents: [quiet])).page(.agent("pi")).choices.map(\.name) == ["Default"])
        let page = choices(.init(), [Worker(agentID: "codex", modelID: "x")]).page(.agent("codex"))
        #expect(page.isLooking)
        #expect(page.choices.isEmpty)
    }

    @Test func onlyOlderModelsAreNotHiddenBehindALine() {
        let agent = AgentInfo(id: "codex", name: "Codex", models: [.init(id: "a", name: "A", isOlder: true)])
        let page = choices(.init(agents: [agent])).page(.agent("codex"))
        #expect(page.choices.map(\.name) == ["A"])
        #expect(page.folded.isEmpty)
    }

    @Test func whoCannotWorkYetShowsWhatHelps() {
        let away = AgentInfo(id: "codex", name: "Codex", state: .signedOut)
        #expect(choices(.init(agents: [away])).page(.agent("codex")).setup == away)
        let keyless = AgentInfo(id: "api:x", name: "X", state: .problem, detail: "The key was refused.", kind: .api)
        let page = choices(.init(agents: [keyless])).page(.agent("api:x"))
        #expect(page.setup == nil)
        #expect(page.empty == "The key was refused.")
    }

    @Test func modelsOnThisMac() {
        let all = choices(.init(models: [
            local("big", "Big", fits: false), local("a", "Alpha"), local("t", "Tight", fit: .tight, line: "Fits if you close other apps"),
            local("on", "Loaded", loaded: true), local("part", "Part", state: .incomplete, line: "Download stopped, missing files"),
            local("d", "Coming", state: .downloading, download: "7", line: "45%"),
        ]), [Worker(modelID: "a")])
        let page = all.page(.thisMac)
        #expect(page.choices.map(\.name) == ["Loaded", "Alpha", "Tight", "Coming"])
        #expect(page.choices.map(\.note) == ["In memory", nil, "Fits if you close other apps", "45%"])
        // Nothing is said twice, a view that takes the first with room could not tell them apart.
        #expect(page.choices[0].notes == ["In memory"])
        #expect(page.choices[2].notes == ["Fits if you close other apps", "Tight fit"])
        #expect(choices(.init(models: [local("t", "Tight", fit: .tight)])).page(.thisMac).choices[0].notes == ["Tight fit"])
        #expect(page.choices.map(\.canTake) == [true, true, true, false])
        #expect(page.choices.map(\.isChosen) == [false, true, false, false])
        #expect(page.folded.map(\.name) == ["Big", "Part"])
        #expect(page.folded.allSatisfy { !$0.canTake })
        #expect(page.foldTitle == "2 not ready to use")
        #expect(page.choices[1].size == ModelRowWords.sizeText(bytes: 17_000_000_000))
    }

    @Test func workCanWaitForADownload() {
        let known = ModelChoices.Known(models: [local("d", "Coming", state: .downloading, download: "7")])
        let page = choices(known, [Worker(modelID: "download:7")], .init(takesDownloads: true)).page(.thisMac)
        #expect(page.choices.map(\.worker) == [Worker(modelID: "download:7")])
        #expect(page.choices[0].canTake)
        #expect(page.choices[0].isChosen)
    }

    @Test func nothingFitsAndNothingIsThere() {
        let page = choices(.init(models: [local("big", "Big", fits: false)])).page(.thisMac)
        #expect(page.choices.map(\.name) == ["Big"])
        #expect(page.choices[0].canTake == false)
        #expect(choices(.init(models: [local("big", "Big", fits: false)]), [], .init(takesTooLarge: true)).page(.thisMac).choices[0].canTake)
        let none = choices(.init(noModels: "No models found.")).page(.thisMac)
        #expect(none.empty == "No models found.")
    }

    @Test func whileItWorksOnlyTheSameAgentGoesOn() {
        let all = choices(
            .init(agents: [claude, codex], models: [local("q", "Qwen")]), [Worker(agentID: "claude", modelID: "opus")], .init(isWorking: true)
        )
        #expect(all.page(.agent("claude")).choices.allSatisfy { $0.canTake })
        let other = all.page(.agent("codex"))
        #expect(other.choices.allSatisfy { !$0.canTake })
        #expect(other.line == Copy.Screen.labelYouCanSwitchAgentsAfterThisWork)
        #expect(all.page(.thisMac).choices.allSatisfy { !$0.canTake })
    }

    @Test func severalDoTheSameWork() {
        let chosen = [Worker(agentID: "claude", modelID: "opus"), Worker(agentID: "codex", modelID: "gpt-6-luna")]
        let known = ModelChoices.Known(agents: [claude, codex])
        let full = choices(known, chosen, .init(most: 2))
        #expect(full.rows.filter(\.holdsChosen).count == 2)
        #expect(full.page(.agent("claude")).choices.map(\.canTake) == [false, true, false])
        #expect(choices(known, chosen, .init(most: 3)).page(.agent("claude")).choices.allSatisfy { $0.canTake })
    }

    @Test func workStaysOnItsComputer() {
        let chosen = Worker(agentID: "claude", modelID: "opus", placeID: "studio")
        let page = choices(.init(agents: [claude]), [chosen]).page(.agent("claude"))
        #expect(page.choices.allSatisfy { $0.worker.placeID == "studio" })
        #expect(page.choices.map(\.isChosen) == [false, true, false])
    }

    // MARK: Search

    @Test func aSearchLooksThroughAllOfThem() {
        let all = choices(.init(
            agents: [claude, codex, AgentInfo(id: "grok", name: "Grok", state: .missing)], models: [local("mlx/qwen3-32b", "Qwen3 32B")]
        ))
        func found(_ query: String) -> [String] { all.search(query).flatMap { group in [group.row.name] + group.choices.map(\.name) } }
        #expect(found("gpt63") == ["Codex", "GPT-6.3-Astra"])
        #expect(found("opus") == ["Claude Code", "Default", "Opus 5.6", "Opus 4.8"])
        #expect(found("5.6") == ["Claude Code", "Default", "Opus 5.6", "Sonnet 5.6"])
        #expect(found("claude sonnet") == ["Claude Code", "Sonnet 5.6"])
        #expect(found("codex") == ["Codex", "GPT-6.3-Astra", "GPT-6-Luna"])
        #expect(found("QWEN mlx") == ["This computer", "Qwen3 32B"])
        #expect(found("grok") == ["Grok"])
        #expect(found("nothing like it").isEmpty)
        #expect(found(" - ").isEmpty)
    }

    @Test func aSearchKnowsWhereAWordBegins() {
        let gemini = AgentInfo(id: "gemini", name: "Antigravity", state: .ready, models: [
            .init(id: "neon", name: "Gemini 4 Neon"), .init(id: "helium", name: "Gemini 4 Helium"),
        ])
        let all = choices(.init(agents: [gemini], models: [
            local("a", "Phi-5 Mini"), local("b", "DeepSeek R2"), local("c", "Qwen3.5 35B"), local("d", "Müller 7B"),
        ]))
        func found(_ query: String) -> [String] { all.search(query).flatMap(\.choices).map(\.name) }
        #expect(found("mini") == ["Phi-5 Mini"])
        #expect(found("gemini") == ["Gemini 4 Neon", "Gemini 4 Helium"])
        #expect(found("seek") == ["DeepSeek R2"])
        #expect(found("3.5") == ["Qwen3.5 35B"])
        #expect(found("5b") == ["Qwen3.5 35B"])
        #expect(found("muller") == ["Müller 7B"])
        // Nothing begins like that, so what has it in the middle is better than nothing.
        #expect(found("uller") == ["Müller 7B"])
    }

    @Test func aSearchFindsAccountsAndAddressesOfOnesOwn() {
        let work = AgentInfo(
            id: "claude:work", name: "Claude Code", version: "2.1.352", models: [.init(id: "sonnet", name: "Sonnet")], kind: .account,
            parentID: "claude", label: "Work"
        )
        let all = choices(.init(agents: [claude, work, endpoint], models: [local("mlx/qwen3-14b", "Qwen3 14B")]))
        func found(_ query: String) -> [String] { all.search(query).map(\.row.name) }
        #expect(found("work") == ["Claude Code, Work"])
        #expect(found("router.example") == ["Router"])
        #expect(found("openai") == ["Router"])
        #expect(found("this computer") == ["This computer"])
        #expect(found("   ").isEmpty)
        // What everybody has, and what nobody sees, finds nothing.
        #expect(found("https").isEmpty)
        #expect(found("v1").isEmpty)
        #expect(found("352").isEmpty)
    }

    @Test func twoHundredAgentsKeepTheirOrderAndTheirRules() {
        let agents = (0..<199).map { index in
            AgentInfo(
                id: "acp:\(index)", name: "Helper \(index)",
                models: (0..<10).map { .init(id: "m\(index)-size\($0)", name: "Model \(index) Size \($0)") }, kind: .acp
            )
        }
        let current = Worker(agentID: "acp:7", modelID: "m7-size3")
        let all = choices(.init(agents: agents, models: [local("qwen", "Qwen3 14B")]), [current])
        #expect(all.rows.count == 200)
        #expect(all.search("helper 195").map(\.row.name) == ["Helper 195"])
        #expect(all.search("size 9").count == 199)
        let working = choices(.init(agents: agents), [current], .init(isWorking: true))
        #expect(working.page(.agent("acp:7")).choices.allSatisfy { $0.canTake })
        #expect(!working.page(.agent("acp:195")).choices.contains { $0.canTake })
    }

    // MARK: Keys

    private func opened(_ known: ModelChoices.Known, _ chosen: [Worker] = [], _ rules: ModelChoices.Rules = .init()) -> (ModelChooserState, ModelChoices) {
        let all = choices(known, chosen, rules)
        var state = ModelChooserState()
        state.open(all)
        return (state, all)
    }

    private func claudes(_ model: String) -> Spot { .model(Worker(agentID: "claude", modelID: model)) }
    private func codexes(_ model: String) -> Spot { .model(Worker(agentID: "codex", modelID: model)) }

    @Test func theChosenOneIsWhatSomebodySeesFirst() {
        let (state, _) = opened(.init(agents: [claude, codex]), [Worker(agentID: "codex", modelID: "gpt-6-luna")])
        #expect(state.shown == .agent("codex"))
        #expect(state.spot == codexes("gpt-6-luna"))

        let (older, _) = opened(.init(agents: [claude]), [Worker(agentID: "claude", modelID: "claude-opus-4-8")])
        #expect(older.isUnfolded(.agent("claude")))
        #expect(older.spot == claudes("claude-opus-4-8"))

        let (none, _) = opened(.init(agents: [claude]))
        #expect(none.shown == .agent("claude"))
        #expect(none.spot == claudes("default"))

        // Nobody can work yet: what helps is seen at once, and not an empty list.
        let away = [AgentInfo(id: "grok", name: "Grok", state: .missing), AgentInfo(id: "codex", name: "Codex", state: .signedOut)]
        #expect(opened(.init(agents: away)).0.shown == .agent("codex"))
        #expect(opened(.init(agents: away, models: [local("q", "Qwen")])).0.shown == .thisMac)
        #expect(opened(.init(agents: Array(away.prefix(1)))).0.shown == .thisMac)
    }

    @Test func upAndDownReachEverything() {
        var (state, all) = opened(.init(agents: [claude, codex], models: [local("q", "Qwen")]), [Worker(agentID: "claude", modelID: "sonnet")])
        state.move(1, all)
        #expect(state.spot == .fold(.agent("claude")))
        state.move(1, all)
        #expect(state.shown == .agent("codex"))
        #expect(state.spot == codexes("gpt-6.3-astra"))
        state.move(1, all)
        state.move(1, all)
        #expect(state.shown == .thisMac)
        #expect(state.spot == .model(Worker(modelID: "q")))
        state.move(1, all)
        #expect(state.spot == .model(Worker(modelID: "q")))
        state.move(-1, all)
        #expect(state.shown == .agent("codex"))
        #expect(state.spot == codexes("gpt-6-luna"))
        // The chosen one stays chosen while somebody looks around.
        #expect(all.chosen == [Worker(agentID: "claude", modelID: "sonnet")])
    }

    @Test func keysPassOverWhatCanNotBeTaken() {
        var (state, all) = opened(
            .init(agents: [claude, codex], models: [local("big", "Big", fits: false)]), [Worker(agentID: "claude", modelID: "sonnet")],
            .init(isWorking: true)
        )
        state.move(1, all)
        state.move(1, all)
        #expect(state.shown == .agent("claude"))
        #expect(state.spot == .fold(.agent("claude")))
    }

    @Test func fromOneAgentToTheNext() {
        let grok = AgentInfo(id: "grok", name: "Grok", state: .missing)
        var (state, all) = opened(.init(agents: [grok, claude, codex]), [Worker(agentID: "claude", modelID: "sonnet")])
        state.moveWho(1, all)
        #expect(state.shown == .agent("codex"))
        state.moveWho(1, all)
        state.moveWho(1, all)
        #expect(state.shown == .agent("grok"))
        #expect(state.spot == nil)
        state.moveWho(1, all)
        #expect(state.shown == .agent("grok"))
        state.moveWho(-3, all)
        #expect(state.shown == .agent("claude"))
        #expect(state.spot == claudes("sonnet"))
    }

    @Test func returnChoosesAndThenCloses() {
        var (state, all) = opened(.init(agents: [claude, codex]), [Worker(agentID: "claude", modelID: "sonnet")])
        #expect(state.enter(all) == .close)
        state.move(-1, all)
        #expect(state.enter(all) == .take(Worker(agentID: "claude", modelID: "opus")))
        state.move(1, all)
        state.move(1, all)
        #expect(state.enter(all) == .nothing)
        #expect(state.isUnfolded(.agent("claude")))
        state.move(1, all)
        #expect(state.spot == claudes("claude-opus-4-8"))
    }

    @Test func returnTakesOneMoreWhereSeveralAreChosen() {
        var (state, all) = opened(.init(agents: [codex]), [Worker(agentID: "codex", modelID: "gpt-6-luna")], .init(most: 3))
        #expect(state.enter(all) == .take(Worker(agentID: "codex", modelID: "gpt-6-luna")))
    }

    @Test func typingLeadsToTheFirstThatIsFound() {
        var (state, all) = opened(.init(agents: [claude, codex]), [Worker(agentID: "claude", modelID: "sonnet")])
        state.type("lu", all)
        #expect(state.isSearching)
        #expect(state.spot == codexes("gpt-6-luna"))
        #expect(state.enter(all) == .take(Worker(agentID: "codex", modelID: "gpt-6-luna")))
        state.took(Worker(agentID: "codex", modelID: "gpt-6-luna"), all)
        #expect(!state.isSearching)
        #expect(state.shown == .agent("codex"))
        #expect(state.spot == codexes("gpt-6-luna"))
    }

    @Test func anOlderOneFromASearchIsSeenInItsList() {
        var (state, all) = opened(.init(agents: [claude, codex]), [Worker(agentID: "codex", modelID: "gpt-6-luna")])
        state.type("4.8", all)
        state.took(Worker(agentID: "claude", modelID: "claude-opus-4-8"), all)
        #expect(state.isUnfolded(.agent("claude")))
    }

    @Test func escapeTakesBackWhatWasTypedFirst() {
        var (state, all) = opened(.init(agents: [claude, codex]), [Worker(agentID: "claude", modelID: "sonnet")])
        state.type("luna", all)
        #expect(state.escape(all) == .nothing)
        #expect(state.query.isEmpty)
        #expect(state.spot == claudes("sonnet"))
        state.showsLength = true
        #expect(state.escape(all) == .nothing)
        #expect(!state.showsLength)
        #expect(state.escape(all) == .close)
    }

    @Test func whatIsSeenKeepsItsPlaceWhenMoreIsKnown() {
        let chosen = [Worker(agentID: "codex", modelID: "gpt-6-luna")]
        var (state, _) = opened(.init(), chosen)
        #expect(state.shown == .agent("codex"))
        #expect(state.spot == nil)

        let away = AgentInfo(id: "claude", name: "Claude Code", state: .signedOut)
        var all = choices(.init(agents: [codex, away]), chosen)
        state.fill(all)
        #expect(state.rows(all).able.map(\.name) == ["Codex", "This computer"])
        #expect(state.rows(all).others.map(\.name) == ["Claude Code"])
        #expect(state.spot == codexes("gpt-6-luna"))

        // Signed in, and one more is found: nobody moves.
        all = choices(.init(agents: [endpoint, claude, codex]), chosen)
        state.fill(all)
        #expect(state.rows(all).able.map(\.name) == ["Codex", "This computer", "Router"])
        #expect(state.rows(all).others.map(\.name) == ["Claude Code"])
        #expect(state.rows(all).others.first?.need == nil)
    }

    @Test func manyThatCouldBeInstalledTakeLittleRoom() {
        let missing = (1...7).map { AgentInfo(id: "m\($0)", name: "M\($0)", state: .missing) }
        let away = AgentInfo(id: "codex", name: "Codex", state: .signedOut)
        var (state, all) = opened(.init(agents: missing + [claude, away]))
        #expect(state.rows(all).others.map(\.name) == ["Codex", "M1", "M2"])
        #expect(state.rows(all).hidden == 5)
        state.showsMissing = true
        #expect(state.rows(all).others.count == 8)
        #expect(state.rows(all).hidden == 0)
    }

    // MARK: The pointer

    @Test func thePointerOnItsWayToTheModelsPassesOthers() {
        var aim = PointerAim()
        #expect(!aim.isOnItsWay(to: 180, height: 400))
        aim.moved(x: 100, y: 60, at: 10)
        aim.moved(x: 120, y: 90, at: 10.03)
        #expect(aim.isOnItsWay(to: 180, height: 400))
        // Down the list, and not over to the models.
        aim.left()
        aim.moved(x: 100, y: 60, at: 11)
        aim.moved(x: 100.5, y: 120, at: 11.05)
        #expect(!aim.isOnItsWay(to: 180, height: 400))
        // So steep that it would leave the chooser.
        aim.left()
        aim.moved(x: 100, y: 60, at: 12)
        aim.moved(x: 104, y: 140, at: 12.05)
        #expect(!aim.isOnItsWay(to: 180, height: 400))
        // What was long ago says nothing.
        aim.moved(x: 104, y: 141, at: 14)
        #expect(!aim.isOnItsWay(to: 180, height: 400))
    }

    // MARK: Between the app and the helper

    @Test func whatTheMakerSaysIsReadAndMayBeMissing() throws {
        let json = #"[{"id":"a","name":"A","description":" Fast "},{"id":"b","name":"B"},{"id":"c","name":"C","description":7}]"#
        let models = try JSONDecoder().decode([AgentInfo.Model].self, from: Data(json.utf8))
        #expect(models.map(\.purpose) == ["Fast", nil, nil])
    }

    @Test func fastIsOnlySentWhenItIsWanted() throws {
        func sent(_ fast: Bool) throws -> [String: Any] {
            let request = CreateSessionRequest(
                title: nil, workspacePath: "/p", agentID: "codex", modelID: "m", reasoningEffort: .low, agentMode: .auto,
                contextLength: 0, autoApprove: false, fast: fast
            )
            return try #require(try JSONSerialization.jsonObject(with: JSONEncoder().encode(request)) as? [String: Any])
        }
        let fast = try sent(true), usual = try sent(false)
        #expect(fast["fast"] as? Bool == true)
        #expect(usual["fast"] == nil)
    }

    @Test func adviceStandsBesideWhoItIsAbout() {
        var answer = WorkersResponse()
        #expect(answer.hints.isEmpty)
        answer.advice = WorkerAdvice(worker: Worker.local, plan: "claude", line: "Claude Code runs out today.")
        answer.settings.suggestLocalWhenLow = true
        #expect(answer.hints == [.thisMac: "Claude Code runs out today.", .agent("claude"): "Claude Code runs out today."])
        answer.settings.suggestLocalWhenLow = false
        #expect(answer.hints.isEmpty)
    }
}
