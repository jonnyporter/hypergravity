import Foundation
import Testing
@testable import Shared

/// Who works, where a form asks for it: a comparison, a rule, a part of a plan, work for tonight.
struct ChooserFieldTests {
    private let claude = AgentInfo(id: "claude", name: "Claude Code", models: [
        .init(id: "opus", name: "Opus 5.6", efforts: [.low, .medium, .high, .max]), .init(id: "sonnet", name: "Sonnet 5.6"),
    ], defaultModel: "opus", usage: [.init(name: "Week", used: 0.4, resetsAt: 1_900_000_000)])
    private let codex = AgentInfo(id: "codex", name: "Codex", models: [
        .init(id: "gpt-6.3-astra", name: "GPT-6.3-Astra", efforts: [.low, .medium, .high, .xhigh]),
    ], defaultModel: "gpt-6.3-astra")
    private let signedOut = AgentInfo(id: "antigravity", name: "Antigravity", state: .signedOut)

    private func local(_ id: String, loaded: Bool = false, fits: Bool = true) -> ModelInfo {
        ModelInfo(
            id: id, displayName: id.uppercased(), architecture: "qwen3", quantFormat: "4bit", sizeBytes: 9_000_000_000,
            loaded: loaded, fitsInMemory: fits
        )
    }

    private var known: ModelChoices.Known {
        .init(agents: [claude, codex, signedOut], models: [local("large", fits: false), local("qwen", loaded: true), local("small")])
    }

    private let opus = Worker(agentID: "claude", modelID: "opus")
    private let sonnet = Worker(agentID: "claude", modelID: "sonnet")
    private let astra = Worker(agentID: "codex", modelID: "gpt-6.3-astra")

    // MARK: What a field says

    @Test func aFieldSaysTheModelAndWhoseItIs() throws {
        let picked = ModelChoices(known, chosen: [opus, Worker(modelID: "qwen")]).picked
        #expect(picked.map(\.name) == ["Opus 5.6", "QWEN"])
        #expect(picked.map(\.owner) == ["Claude Code", "This computer"])
        #expect(picked[0].row.left?.number == "60%")
        #expect(picked[0].spoken.hasPrefix("Opus 5.6, Claude Code, 60% left"))
    }

    @Test func nobodyIsNamedTwice() {
        let grok = AgentInfo(id: "grok", name: "Grok")
        let picked = ModelChoices(
            .init(agents: [grok]), chosen: [Worker(agentID: "grok", modelID: Worker.anyModel), Worker(modelID: Worker.anyModel)]
        ).picked
        #expect(picked.map(\.name) == ["Grok", "Model on this computer"])
        #expect(picked.map(\.owner) == [nil, nil])
    }

    @Test func whoIsGoneOrNotKnownYetStillHasAName() {
        let picked = ModelChoices(.init(), chosen: [astra], rules: .init(takesAgents: false)).picked
        #expect(picked.map(\.row.name) == ["Codex"])
        #expect(picked.map(\.name) == ["gpt-6.3-astra"])
    }

    // MARK: Taking one

    @Test func oneTakesThePlaceOfTheOther() {
        #expect(ModelChoices(known, chosen: [opus]).taking(astra) == [astra])
        #expect(ModelChoices(known, chosen: [opus]).taking(opus) == [opus])
        #expect(ModelChoices(known, chosen: []).taking(astra) == [astra])
    }

    @Test func severalAreAddedAndTakenAway() {
        func taking(_ worker: Worker, _ chosen: [Worker]) -> [Worker] {
            ModelChoices(known, chosen: chosen, rules: RaceDraft.rules).taking(worker)
        }
        #expect(taking(astra, [opus]) == [opus, astra])
        // The same agent can take part with two of its models.
        #expect(taking(sonnet, [opus]) == [opus, sonnet])
        #expect(taking(opus, [opus, astra]) == [astra])
        // "default" is the same model by another name.
        #expect(taking(opus, [Worker(agentID: "claude", modelID: Worker.anyModel), astra]) == [astra])
        #expect(taking(Worker(modelID: "qwen"), [opus, sonnet, astra]) == [opus, sonnet, astra])
    }

    @Test func aLevelForSeveralIsOneThatAllOfThemHave() {
        #expect(ModelChoices(known, chosen: [opus]).levels([:]) == [.low, .medium, .high, .max])
        #expect(ModelChoices(known, chosen: [opus, astra], rules: RaceDraft.rules).levels([:]) == [.low, .medium, .high])
        #expect(ModelChoices(known, chosen: [opus, Worker(modelID: "qwen")], rules: RaceDraft.rules).levels(["qwen": [.none, .on]]) == [])
        #expect(ModelChoices(known, chosen: []).levels([:]) == [])
        #expect(ModelChoices(known, chosen: [opus, astra], rules: RaceDraft.rules).chosenName == "All of them")
        #expect(ModelChoices(known, chosen: [opus]).chosenName == "Opus 5.6")
    }

    // MARK: Models of this Mac only, and any of them

    @Test func theMenuBarHasOnlyTheModelsOfThisMac() {
        let recent = [Worker(modelID: "qwen"), Worker(modelID: "small")]
        let all = ModelChoices(.init(agents: [claude], models: known.models, recent: recent), chosen: [], rules: .init(takesAgents: false))
        #expect(all.rows.map(\.who) == [.thisMac])
        #expect(ModelChooserState.opened(all).who(all) == .thisMac)
    }

    @Test func aRuleCanLeaveTheModelOpen() {
        let any = Worker(modelID: Worker.anyModel)
        let page = ModelChoices(known, chosen: [any], rules: .init(takesAnyModel: true)).page(.thisMac)
        #expect(page.choices.map(\.name) == ["Default", "QWEN", "SMALL"])
        #expect(page.choices.map(\.isChosen) == [true, false, false])
        #expect(page.choices.map(\.worker).first == any)
        // Also before a model is there, since the rule runs some other day.
        let empty = ModelChoices(.init(noModels: "No models"), chosen: [opus], rules: .init(takesAnyModel: true)).page(.thisMac)
        #expect(empty.choices.map(\.name) == ["Default"])
        #expect(empty.empty == nil)
        // Work that begins now needs one.
        #expect(!ModelChoices(known, chosen: []).page(.thisMac).choices.contains { $0.worker == any })
    }

    @Test func aRuleKeepsWhoAndHowHard() {
        var who = RuleWho(agent: "", model: "")
        #expect(who.worker == Worker(modelID: Worker.anyModel))
        #expect(who.level == .medium)
        who.worker = astra
        who.level = .high
        #expect(who == RuleWho(agent: "codex", model: "gpt-6.3-astra", effort: "high"))
    }

    // MARK: Going on with a summary

    @Test func whoGoesOnWithASummary() {
        let empty = AgentInfo(id: "grok", name: "Grok", usage: [.init(name: "Week", used: 1, resetsAt: 1_900_000_000)])
        let address = AgentInfo(id: "api:own", name: "Own", models: [.init(id: "m", name: "M")], kind: .api)
        var known = known
        known.agents += [empty, address]
        let all = ModelChoices(known, chosen: [sonnet], now: Date(timeIntervalSince1970: 1_798_459_200))
        #expect(all.heir(.agent("codex")) == astra)
        #expect(all.heir(.thisMac) == Worker(modelID: "qwen"))
        // Nobody hands over to themselves, and the helper would refuse all of these.
        #expect(all.heir(.agent("claude")) == nil)
        #expect(all.heir(.agent("antigravity")) == nil)
        #expect(all.heir(.agent("grok")) == nil)
        #expect(all.heir(.agent("api:own")) == nil)
        #expect(all.heir(.recent) == nil)
        #expect(ModelChoices(known, chosen: []).heir(.agent("codex")) == nil)
        #expect(ModelChoices(.init(models: [local("large", fits: false)]), chosen: [opus]).heir(.thisMac) == nil)
    }

    // MARK: How high the sheet is

    @MainActor @Test func theSheetIsAsHighAsItsLongestList() {
        func height(_ known: ModelChoices.Known, _ chosen: Worker? = nil) -> CGFloat {
            let dials = ModelDials(chosen, models: known.models, agents: known.agents, localEfforts: [:],
                                   effort: .constant(.medium), length: .constant(0), isFast: .constant(false))
            return ModelChooserSheet.height(ModelChoices(known, chosen: chosen.map { [$0] } ?? []), dials: dials, desk: ChooserDesk())
        }
        let many = ModelChoices.Known(agents: [claude], models: (0..<17).map { local("model \($0)") })
        let row = ChooserLook.sheet.row
        // The same for every agent, so that nothing moves from one to the next.
        #expect(height(many, opus) == height(.init(agents: [claude], models: Array(many.models.prefix(8))), opus))
        #expect(height(many, opus) - height(known, opus) == 3.5 * row)
        #expect(height(many, opus) < 700)
        // Before anything is known it is as high as it will most likely be.
        #expect(height(.init(), opus) == ModelChooserSheet.usualHeight())
        #expect(height(.init(), opus) == height(.init(agents: [claude], models: (0..<5).map { local("model \($0)") }), opus))
    }

    // MARK: A comparison

    @Test func aComparisonBeginsWithWhoeverIsThere() {
        #expect(RaceDraft.able(known) == [opus, astra, Worker(modelID: "qwen")])
        var draft = RaceDraft(prompt: "Fix")
        draft.fill(known, first: Worker(modelID: "small"))
        #expect(draft.workers == [Worker(modelID: "small"), opus])
        // What somebody chose stays when the list comes again.
        draft.workers = [sonnet, opus]
        draft.fill(known, first: astra)
        #expect(draft.workers == [sonnet, opus])
        // Whoever has gone makes room for the next one.
        draft.workers = [Worker(agentID: "antigravity", modelID: "x"), Worker(modelID: "large"), astra]
        draft.fill(known)
        #expect(draft.workers == [astra, opus])
        // The model on another computer can't take part here.
        draft.workers = []
        draft.fill(known, first: Worker(agentID: "claude", modelID: "sonnet", placeID: "studio"))
        #expect(draft.workers == [opus, astra])
        draft.fill(.init())
        #expect(draft.workers.isEmpty)
    }

    @Test func aComparisonSaysWhyItCanNotStart() {
        var draft = RaceDraft(prompt: "Fix", workers: [opus, astra])
        #expect(draft.problem(isGitRepo: true) == nil)
        #expect(draft.problem(isGitRepo: false, isSupported: false) == Copy.Workers.racesUnavailable)
        #expect(draft.problem(isGitRepo: false) == Copy.Workers.raceNeedsGit)
        draft.workers = [opus]
        #expect(draft.problem(isGitRepo: true) == Copy.Workers.raceNeedTwoAgents)
        draft.workers = [opus, opus]
        #expect(draft.problem(isGitRepo: true) == Copy.Workers.raceNeedTwoAgents)
        draft.workers = [opus, sonnet, astra]
        #expect(draft.problem(isGitRepo: true) == nil)
        draft.workers.append(Worker(modelID: "qwen"))
        #expect(draft.problem(isGitRepo: true) == Copy.Workers.raceNeedTwoAgents)
        draft = RaceDraft(prompt: "  \n", workers: [opus, astra])
        #expect(draft.problem(isGitRepo: true) == Copy.Workers.racePromptRequired)
    }

    @Test func aComparisonSendsModelsAndLevel() throws {
        let draft = RaceDraft(prompt: " Add retry ", workers: [opus, sonnet], effort: .high)
        let request = draft.request(project: "/work/harbor-api", mode: .auto)
        #expect(request.prompt == "Add retry")
        #expect(request.agentMode == .agent)
        #expect(request.agents.map(\.modelID) == ["opus", "sonnet"])
        let sent = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(request)) as? [String: Any])
        #expect(sent["reasoning_effort"] as? String == "high")
        #expect(sent["agent_mode"] as? String == "agent")
    }

    // MARK: A part of a plan, and tonight

    @Test func aPartOfAPlanTakesAgentAndModel() {
        var part = GroupSummary.Part(id: "p1", title: "Parse", agentID: "claude", modelID: "opus")
        #expect(part.worker == opus)
        part.worker = astra
        #expect(part.agentID == "codex")
        #expect(part.modelID == "gpt-6.3-astra")
        // Nothing of the one before stays behind.
        part.worker = Worker(modelID: "qwen")
        #expect((part.agentID, part.modelID) == (Worker.local, "qwen"))
    }

    @Test func tonightKeepsWhoeverIsChosen() {
        func agent(_ worker: Worker?) -> String? { NightTaskCreateRequest(project: "/work/app", prompt: "Fix", worker: worker).preferredAgent }
        func model(_ worker: Worker) -> String? {
            NightTaskCreateRequest(project: "/work/app", prompt: "Fix", worker: worker).preferredModel
        }
        #expect(model(Worker(agentID: "helper", modelID: "fast")) == "fast")
        #expect(model(Worker(agentID: "helper", modelID: Worker.anyModel)) == nil)
        #expect(model(Worker(modelID: "qwen")) == nil)
        #expect(model(Worker(agentID: "helper", modelID: "fast", placeID: "studio")) == nil)
        #expect(agent(astra) == "codex")
        #expect(agent(Worker(modelID: "qwen")) == Worker.local)
        #expect(agent(nil) == nil)
        #expect(agent(Worker(agentID: Worker.phone, modelID: "phone")) == nil)
        #expect(agent(Worker(agentID: "claude", modelID: "opus", placeID: "studio")) == nil)
    }
}
