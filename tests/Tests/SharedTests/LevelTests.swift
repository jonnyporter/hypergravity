import CoreGraphics
import Foundation
import Testing
@testable import Shared

struct LevelTests {
    @Test func placesStayInsideTheVisiblePage() {
        #expect(PagePlace.scrollOffset(-12, content: 900, visible: 360, inset: 27) == -27)
        #expect(PagePlace.scrollOffset(200, content: 900, visible: 360, inset: 27) == 173)
        #expect(PagePlace.scrollOffset(850, content: 900, visible: 360, inset: 27) == 513)
        #expect(PagePlace.scrollOffset(120, content: 200, visible: 360, inset: 0) == 0)
    }

    @Test func windowFitFollowsEachResize() {
        var fit = WindowFit()
        for size in [CGSize(width: 320, height: 568), CGSize(width: 466, height: 678), CGSize(width: 678, height: 466)] {
            fit.size = size
            #expect(fit.sidebar == nil)
        }
        for size in [CGSize(width: 669, height: 951), CGSize(width: 951, height: 669), CGSize(width: 1024, height: 768)] {
            fit.size = size
            #expect((fit.sidebar ?? 0) >= 220)
            fit.largeText = true
            #expect(fit.sidebar == nil)
            fit.largeText = false
        }
        // Half open like a book: the bar of the system stands at the right, so the fold is not
        // in the middle of what is left.
        fit = WindowFit(size: CGSize(width: 867, height: 648), fold: CGRect(x: 455, y: 0, width: 40, height: 648))
        #expect(!fit.across)
        #expect(fit.sidebar == 455)
        #expect(fit.pageWidth == 372)
        #expect(fit.gap == 40)
        #expect(fit.above == nil && fit.below == nil)
        #expect(fit.readingHeight(available: 648) == nil)
        fit.largeText = true
        #expect(fit.sidebar == nil)
        #expect(fit.pageWidth == 372)
        // And like a laptop: reading above, writing below, or both above the keyboard.
        fit = WindowFit(size: CGSize(width: 669, height: 835), fold: CGRect(x: 0, y: 373, width: 669, height: 40))
        #expect(fit.across)
        #expect(fit.sidebar == nil && fit.pageWidth == nil)
        #expect(fit.above == 373)
        #expect(fit.below == 422)
        #expect(fit.gap == 40)
        #expect(fit.readingHeight(available: 835) == 373)
        #expect(fit.readingHeight(available: 535) == 373)
        #expect(fit.readingHeight(available: 480) == nil)
    }

    @Test func onlyOfferedModelsShowFast() throws {
        let json = """
        {"id":"codex","state":"ready","name":"Codex","models":[
            {"id":"new","name":"New","fast_description":"2x speed, increased usage"},
            {"id":"other","name":"Other"}
        ]}
        """
        let agent = try JSONDecoder().decode(AgentInfo.self, from: Data(json.utf8))
        #expect(agent.models.map(\.fastDescription) == ["2x speed, increased usage", nil])
    }
    @Test func restrictedTextAgentsShowTheirLimitInTheRow() throws {
        let json = """
        {"id":"pi","name":"Pi","state":"ready","notes":["Text only"]}
        """
        let agent = try JSONDecoder().decode(AgentInfo.self, from: Data(json.utf8))
        #expect(agent.standing == "Text only")
    }

    // MARK: - Decoding old and new answers

    @Test func decodesOldAgentAnswerWithoutNewFields() throws {
        let json = """
        {
          "id": "claude",
          "name": "Claude Code",
          "state": "ready",
          "default_model": "default",
          "models": [
            {"id": "default", "name": "Its default", "efforts": ["low", "medium", "high", "xhigh"]},
            {"id": "haiku", "name": "Haiku", "efforts": []},
            {"id": "bare", "name": "Bare"}
          ]
        }
        """
        let agent = try JSONDecoder().decode(AgentInfo.self, from: Data(json.utf8))
        #expect(agent.models.count == 3)
        #expect(agent.models[0].efforts == [.low, .medium, .high, .xhigh])
        #expect(agent.models[0].defaultEffort == nil)
        #expect(agent.models[0].isOlder == false)
        #expect(agent.models[0].standsFor == nil)
        #expect(agent.models[1].efforts.isEmpty)
        #expect(agent.models[2].efforts.isEmpty)
    }

    @Test func decodesNewAgentAnswerWithVersionsStandsForOlderAndUnknownLevels() throws {
        let json = """
        {
          "id": "claude",
          "name": "Claude Code",
          "state": "ready",
          "default_model": "default",
          "models": [
            {
              "id": "default",
              "name": "Its default",
              "efforts": ["low", "medium", "high", "xhigh", "max"],
              "default_effort": "high",
              "is_older": false,
              "stands_for": "Opus 5.5"
            },
            {
              "id": "opus-5-5",
              "name": "Opus 5.5",
              "efforts": ["low", "medium", "high", "xhigh", "max", "cosmic", "low", "", 7],
              "default_effort": "cosmic",
              "is_older": false,
              "stands_for": null
            },
            {
              "id": "claude-haiku-4-5",
              "name": "Haiku 4.5",
              "efforts": [],
              "default_effort": null,
              "is_older": true,
              "stands_for": null
            }
          ]
        }
        """
        let agent = try JSONDecoder().decode(AgentInfo.self, from: Data(json.utf8))
        #expect(agent.models[0].standsFor == "Opus 5.5")
        #expect(agent.models[0].defaultEffort == .high)
        #expect(agent.models[0].isOlder == false)
        #expect(agent.models[1].efforts == [.low, .medium, .high, .xhigh, .max, ReasoningEffort("cosmic")])
        #expect(agent.models[1].defaultEffort == ReasoningEffort("cosmic"))
        #expect(agent.models[2].efforts.isEmpty)
        #expect(agent.models[2].isOlder == true)
    }

    @Test func decodesOldAndNewModelsCatalogAnswers() throws {
        let oldJSON = """
        {
          "models": [
            {"id": "muse", "display_name": "Muse Glimmer", "size_bytes": 1000, "loaded": false, "fits_in_memory": true}
          ]
        }
        """
        let oldCatalog = try JSONDecoder().decode(ModelsCatalog.self, from: Data(oldJSON.utf8))
        #expect(oldCatalog.response.models.count == 1)
        #expect(oldCatalog.modelEfforts.isEmpty)
        #expect(oldCatalog.places.isEmpty)
        #expect(
            Worker(modelID: "muse").efforts(
                models: oldCatalog.response.models,
                agents: [],
                localEfforts: oldCatalog.modelEfforts
            ) == [.low, .medium, .high, .xhigh]
        )

        let newJSON = """
        {
          "models": [
            {"id": "gemma4", "display_name": "Gemma 4", "efforts": ["none", "on"]},
            {"id": "inkling2", "display_name": "Inkling 2", "efforts": ["none", "minimal", "low", "medium", "high", "xhigh", "max"]},
            {"id": "flint", "display_name": "Flint", "efforts": []},
            {"id": "future", "display_name": "Future", "efforts": ["low", "deep"]}
          ],
          "places": [
            {"path": "/Users/sam/Models", "name": "Hypergravity", "kind": "own", "state": "there", "models": 2},
            {"path": "/Volumes/Media/Models", "name": "Media", "kind": "added", "state": "drive_silent", "line": "Drive not responding, Media"},
            {"path": "/Volumes/Archive/Models", "name": "Archive", "kind": "added", "state": "drive_missing", "line": "Drive disconnected, Archive"},
            {"path": "/Users/sam/Desktop/Models", "name": "Desktop", "kind": "added", "state": "no_access", "line": "macOS doesn’t allow access to this folder."},
            {"path": "/Volumes/Vault/Models", "name": "Vault", "kind": "added", "state": "locked", "line": "Drive locked, Vault"}
          ],
          "engines": {"llama": {"there": true}, "mlx": {"there": true}},
          "looking": false
        }
        """
        let catalog = try JSONDecoder().decode(ModelsCatalog.self, from: Data(newJSON.utf8))
        #expect(catalog.modelEfforts["gemma4"] == [.none, .on])
        #expect(catalog.modelEfforts["inkling2"] == [.none, .minimal, .low, .medium, .high, .xhigh, .max])
        #expect(catalog.modelEfforts["flint"] == [])
        #expect(catalog.modelEfforts["future"] == [.low, ReasoningEffort("deep")])

        #expect(catalog.places.map(\.state) == [.there, .driveSilent, .driveMissing, .noAccess, .other("locked")])
        #expect(catalog.places[1].problemLine == "Drive not responding, Media")
        #expect(catalog.places[4].problemLine == "Drive locked, Vault")

        #expect(Worker(modelID: "gemma4").efforts(models: catalog.response.models, agents: [], localEfforts: catalog.modelEfforts) == [.none, .on])
        #expect(Worker(modelID: "flint").efforts(models: catalog.response.models, agents: [], localEfforts: catalog.modelEfforts).isEmpty)
        #expect(Worker(modelID: "missing").efforts(models: catalog.response.models, agents: [], localEfforts: catalog.modelEfforts).isEmpty)
        #expect(Worker(modelID: "future").efforts(models: catalog.response.models, agents: [], localEfforts: catalog.modelEfforts) == [.low, ReasoningEffort("deep")])
    }

    @Test func reasoningEffortAndSessionSummaryPreserveUnknownWords() throws {
        let custom = ReasoningEffort("turbo")
        let encoded = try JSONEncoder().encode(custom)
        #expect(String(data: encoded, encoding: .utf8) == "\"turbo\"")
        let decoded = try JSONDecoder().decode(ReasoningEffort.self, from: encoded)
        #expect(decoded == custom)
        #expect(decoded.word == "Turbo")

        let sessionJSON = """
        {
          "id": "s1",
          "title": "Check levels",
          "model_id": "gpt-6.3-astra",
          "agent_id": "codex",
          "workspace_path": "/Users/sam/Work",
          "mode": "agent",
          "reasoning_effort": "persistent",
          "context_length": 0,
          "auto_approve": false,
          "status": "idle",
          "created_at": "2026-12-25T10:00:00Z",
          "updated_at": "2026-12-25T10:00:00Z",
          "message_count": 0
        }
        """
        let persistentSession = try JSONDecoder().decode(SessionSummary.self, from: Data(sessionJSON.utf8))
        #expect(persistentSession.reasoningEffort == .persistent)

        let unknownSessionJSON = sessionJSON.replacingOccurrences(of: "\"persistent\"", with: "\"cosmic\"")
        let unknownSession = try JSONDecoder().decode(SessionSummary.self, from: Data(unknownSessionJSON.utf8))
        #expect(unknownSession.reasoningEffort == ReasoningEffort("cosmic"))

        let emptyEffortJSON = sessionJSON.replacingOccurrences(of: "\"persistent\"", with: "\"\"")
        let fallbackSession = try JSONDecoder().decode(SessionSummary.self, from: Data(emptyEffortJSON.utf8))
        #expect(fallbackSession.reasoningEffort == .medium)
    }

    // MARK: - Nearest rule for every row of the contract table

    @Test func nearestMatchesContractForEveryModelRow() {
        let claudeFive: [ReasoningEffort] = [.low, .medium, .high, .xhigh, .max]
        let opus46: [ReasoningEffort] = [.low, .medium, .high, .max]
        let noneAtAll: [ReasoningEffort] = []
        let codexAstra: [ReasoningEffort] = [.low, .medium, .high, .xhigh, .max, .ultra, .persistent]
        let codexSol: [ReasoningEffort] = [.low, .medium, .high, .xhigh, .max, .ultra]
        let codexLuna: [ReasoningEffort] = [.low, .medium, .high, .xhigh, .max]
        let agNeonHelium: [ReasoningEffort] = [.low, .medium, .high, .xhigh]
        let agCarbonClaude: [ReasoningEffort] = [.low, .medium, .high]
        let museGlimmer: [ReasoningEffort] = [.low, .medium, .high, .xhigh]
        let qwen35: [ReasoningEffort] = [.none, .low, .medium, .xhigh]
        let binaryThinking: [ReasoningEffort] = [.none, .on]
        let inkling2: [ReasoningEffort] = [.none, .minimal, .low, .medium, .high, .xhigh, .max]

        // 1. Five levels: low through max
        #expect(ReasoningEffort.none.nearest(in: claudeFive) == .low)
        #expect(ReasoningEffort.on.nearest(in: claudeFive) == .low)
        #expect(ReasoningEffort.minimal.nearest(in: claudeFive) == .low)
        for level in claudeFive {
            #expect(level.nearest(in: claudeFive) == level)
        }
        #expect(ReasoningEffort.ultra.nearest(in: claudeFive) == .max)
        #expect(ReasoningEffort.persistent.nearest(in: claudeFive) == .max)

        // 2. Four levels with a gap between high and max
        #expect(ReasoningEffort.none.nearest(in: opus46) == .low)
        #expect(ReasoningEffort.low.nearest(in: opus46) == .low)
        #expect(ReasoningEffort.medium.nearest(in: opus46) == .medium)
        #expect(ReasoningEffort.high.nearest(in: opus46) == .high)
        #expect(ReasoningEffort.xhigh.nearest(in: opus46) == .max)
        #expect(ReasoningEffort.max.nearest(in: opus46) == .max)
        #expect(ReasoningEffort.ultra.nearest(in: opus46) == .max)
        #expect(ReasoningEffort.persistent.nearest(in: opus46) == .max)

        // 3. Empty level list
        for level in ReasoningEffort.knownOrder {
            #expect(level.nearest(in: noneAtAll) == nil)
        }

        // 4. Seven levels: low through persistent
        #expect(ReasoningEffort.none.nearest(in: codexAstra) == .low)
        #expect(ReasoningEffort.minimal.nearest(in: codexAstra) == .low)
        for level in codexAstra {
            #expect(level.nearest(in: codexAstra) == level)
        }
        #expect(ReasoningEffort("cosmic").nearest(in: codexAstra) == .persistent)

        // 5. Six levels: low through ultra
        for level in codexSol {
            #expect(level.nearest(in: codexSol) == level)
        }
        #expect(ReasoningEffort.persistent.nearest(in: codexSol) == .ultra)
        #expect(ReasoningEffort.none.nearest(in: codexSol) == .low)

        // 6. Five levels: low through max
        for level in codexLuna {
            #expect(level.nearest(in: codexLuna) == level)
        }
        #expect(ReasoningEffort.ultra.nearest(in: codexLuna) == .max)
        #expect(ReasoningEffort.persistent.nearest(in: codexLuna) == .max)

        // 7. Four levels: low through xhigh
        for level in agNeonHelium {
            #expect(level.nearest(in: agNeonHelium) == level)
        }
        #expect(ReasoningEffort.none.nearest(in: agNeonHelium) == .low)
        #expect(ReasoningEffort.max.nearest(in: agNeonHelium) == .xhigh)
        #expect(ReasoningEffort.persistent.nearest(in: agNeonHelium) == .xhigh)

        // 8. Three levels: low through high
        for level in agCarbonClaude {
            #expect(level.nearest(in: agCarbonClaude) == level)
        }
        #expect(ReasoningEffort.xhigh.nearest(in: agCarbonClaude) == .high)
        #expect(ReasoningEffort.max.nearest(in: agCarbonClaude) == .high)
        #expect(ReasoningEffort.persistent.nearest(in: agCarbonClaude) == .high)

        // 9. Empty level list for an agent without effort control
        #expect(ReasoningEffort.high.nearest(in: noneAtAll) == nil)

        // 10. Four local levels: low through xhigh
        for level in museGlimmer {
            #expect(level.nearest(in: museGlimmer) == level)
        }
        #expect(ReasoningEffort.none.nearest(in: museGlimmer) == .low)
        #expect(ReasoningEffort.max.nearest(in: museGlimmer) == .xhigh)

        // 11. Four local levels with gaps: none, low, medium, xhigh
        #expect(ReasoningEffort.none.nearest(in: qwen35) == ReasoningEffort.none)
        #expect(ReasoningEffort.on.nearest(in: qwen35) == .low)
        #expect(ReasoningEffort.minimal.nearest(in: qwen35) == .low)
        #expect(ReasoningEffort.low.nearest(in: qwen35) == .low)
        #expect(ReasoningEffort.medium.nearest(in: qwen35) == .medium)
        #expect(ReasoningEffort.high.nearest(in: qwen35) == .xhigh)
        #expect(ReasoningEffort.xhigh.nearest(in: qwen35) == .xhigh)
        #expect(ReasoningEffort.max.nearest(in: qwen35) == .xhigh)
        #expect(ReasoningEffort.persistent.nearest(in: qwen35) == .xhigh)

        // 12. Binary local thinking: none and on
        #expect(ReasoningEffort.none.nearest(in: binaryThinking) == ReasoningEffort.none)
        for level in ReasoningEffort.knownOrder where level != .none {
            #expect(level.nearest(in: binaryThinking) == .on)
        }
        #expect(ReasoningEffort("cosmic").nearest(in: binaryThinking) == .on)

        // 13. Seven local levels: none through max
        for level in inkling2 {
            #expect(level.nearest(in: inkling2) == level)
        }
        #expect(ReasoningEffort.on.nearest(in: inkling2) == .minimal)
        #expect(ReasoningEffort.ultra.nearest(in: inkling2) == .max)
        #expect(ReasoningEffort.persistent.nearest(in: inkling2) == .max)

        // 14. Empty local level list
        #expect(ReasoningEffort.medium.nearest(in: noneAtAll) == nil)

        // Unknown word offered by an agent matches itself and acts as highest if listed last.
        let withUnknown: [ReasoningEffort] = [.low, .medium, ReasoningEffort("deep")]
        #expect(ReasoningEffort("deep").nearest(in: withUnknown) == ReasoningEffort("deep"))
        #expect(ReasoningEffort.high.nearest(in: withUnknown) == ReasoningEffort("deep"))
    }

    @Test func workerEffortsResolvesDefaultAliasAgentModelsAndLocalModels() {
        let claude = AgentInfo(
            id: "claude",
            name: "Claude Code",
            models: [
                .init(id: "default", name: "Its default", efforts: [.low, .medium, .high, .xhigh, .max], standsFor: "Opus 5.5"),
                .init(id: "opus-4-6", name: "Opus 4.6", efforts: [.low, .medium, .high, .max], isOlder: true),
                .init(id: "haiku-4-5", name: "Haiku 4.5", efforts: [], isOlder: true),
            ],
            defaultModel: "default"
        )
        let codex = AgentInfo(
            id: "codex",
            name: "Codex",
            models: [
                .init(id: "gpt-6.3-astra", name: "GPT-6.3-Astra", efforts: [.low, .medium, .high, .xhigh, .max, .ultra, .persistent]),
            ],
            defaultModel: "gpt-6.3-astra"
        )
        let gemma = ModelInfo(id: "gemma-4", displayName: "Gemma 4")
        let flint = ModelInfo(id: "flint", displayName: "Flint")

        #expect(Worker(agentID: "claude", modelID: "default").efforts(models: [], agents: [claude, codex]) == [.low, .medium, .high, .xhigh, .max])
        #expect(Worker(agentID: "claude", modelID: "opus-4-6").efforts(models: [], agents: [claude, codex]) == [.low, .medium, .high, .max])
        #expect(Worker(agentID: "claude", modelID: "haiku-4-5").efforts(models: [], agents: [claude, codex]).isEmpty)
        #expect(Worker(agentID: "codex", modelID: "default").efforts(models: [], agents: [claude, codex]).count == 7)
        #expect(
            Worker(modelID: "gemma-4").efforts(
                models: [gemma, flint],
                agents: [],
                localEfforts: ["gemma-4": [.none, .on], "flint": []]
            ) == [.none, .on]
        )
        #expect(
            Worker(modelID: "flint").efforts(
                models: [gemma, flint],
                agents: [],
                localEfforts: ["gemma-4": [.none, .on], "flint": []]
            ).isEmpty
        )
    }

    // MARK: - Chooser form and width rules

    @Test func chooserSelectsRowOrTwoRowsForZeroThroughSevenLevels() {
        // Smallest iPhone (375 pt) minus 2 * 20 pt side margins minus 6 pt container padding = 329 pt.
        let smallPhoneWidth: CGFloat = 329
        let phoneMin = EffortChooserModel.buttonMinWidth(for: .phone)
        let macMin = EffortChooserModel.buttonMinWidth(for: .mac)

        #expect(EffortChooserModel.form(for: [], in: smallPhoneWidth, minWidth: phoneMin) == .none)
        #expect(EffortChooserModel.slotHeight(for: 0) == 0)

        // 2 levels: Off, On
        #expect(EffortChooserModel.form(for: [30, 28], in: smallPhoneWidth, minWidth: phoneMin) == .row)

        // 3 levels: Low, Medium, High
        #expect(EffortChooserModel.form(for: [34, 60, 38], in: smallPhoneWidth, minWidth: phoneMin) == .row)

        // 4 levels: Low, Medium, High, Extra high fits on one line at full font on a 375 pt iPhone.
        #expect(EffortChooserModel.form(for: [34, 60, 38, 73], in: smallPhoneWidth, minWidth: phoneMin) == .row)
        #expect(EffortChooserModel.form(for: [30, 34, 60, 73], in: smallPhoneWidth, minWidth: phoneMin) == .row)

        // 4 levels that do not fit at full font drop to the two-row form.
        #expect(EffortChooserModel.form(for: [84, 86, 84, 92], in: smallPhoneWidth, minWidth: phoneMin) == .twoRows)
        // 4 levels where a short word would shrink below the 44 pt iPhone touch target drop to two rows on iPhone.
        #expect(EffortChooserModel.form(for: [28, 95, 95, 95], in: smallPhoneWidth, minWidth: phoneMin) == .twoRows)
        #expect(EffortChooserModel.form(for: [28, 95, 95, 95], in: smallPhoneWidth, minWidth: macMin) == .row)

        // 5, 6, and 7 levels always use equal-sized buttons in two rows.
        #expect(EffortChooserModel.form(for: [34, 60, 38, 73, 35], in: smallPhoneWidth, minWidth: phoneMin) == .twoRows)
        let fiveGrid = EffortChooserModel.gridMetrics(count: 5, in: smallPhoneWidth)
        #expect(fiveGrid.columns == 3)
        #expect(fiveGrid.rows == 2)
        #expect(abs(fiveGrid.cellWidth - 107) < 0.01)

        #expect(EffortChooserModel.form(for: [34, 60, 38, 73, 35, 42], in: smallPhoneWidth, minWidth: phoneMin) == .twoRows)
        let sixGrid = EffortChooserModel.gridMetrics(count: 6, in: smallPhoneWidth)
        #expect(sixGrid.columns == 3)
        #expect(sixGrid.rows == 2)

        #expect(EffortChooserModel.form(for: [34, 60, 38, 73, 35, 42, 71], in: smallPhoneWidth, minWidth: phoneMin) == .twoRows)
        let sevenGrid = EffortChooserModel.gridMetrics(count: 7, in: smallPhoneWidth)
        #expect(sevenGrid.columns == 4)
        #expect(sevenGrid.rows == 2)
        #expect(abs(sevenGrid.cellWidth - 79.25) < 0.01)

        // Models with levels share one slot height so switching between 1-row and 2-row models does not jump.
        let expectedSlot = EffortChooserModel.slotHeight(for: 5)
        #expect(expectedSlot == 98)
        for count in [2, 3, 4, 5, 6, 7] {
            #expect(EffortChooserModel.slotHeight(for: count) == expectedSlot)
        }
    }

    // MARK: - Versions, older models, stands_for, and names with commas

    @Test func desktopOpusSelectionCanDifferFromTheDefault() throws {
        let json = """
        {
          "id": "claude", "name": "Claude Code", "state": "ready", "found_in": "Claude",
          "default_model": "default",
          "models": [
            {"id": "default", "name": "Its default", "stands_for": "Opus 5.5"},
            {"id": "opus", "name": "Opus 5.6"},
            {"id": "sonnet", "name": "Sonnet 5.6"},
            {"id": "claude-opus-5-5", "name": "Opus 5.5", "is_older": true}
          ]
        }
        """
        let agent = try JSONDecoder().decode(AgentInfo.self, from: Data(json.utf8))
        let choice = Worker(agentID: "claude", modelID: "opus")
        #expect(agent.foundIn == "Claude")
        #expect(agent.modelSections.current.map(\.name) == ["Its default", "Opus 5.6", "Sonnet 5.6"])
        #expect(agent.trailingWord(for: agent.models[0]) == "Opus 5.5")
        #expect(agent.models.filter { agent.uses($0, for: choice) }.map(\.name) == ["Opus 5.6"])
        #expect(choice.shortName(models: [], agents: [agent]) == "Opus 5.6")
    }

    @Test func ordersOlderVersionsSeparatelyAndShowsStandsForAndDefault() {
        let claude = AgentInfo(
            id: "claude",
            name: "Claude Code",
            models: [
                .init(id: "default", name: "Its default", standsFor: "Opus 5.5"),
                .init(id: "opus", name: "Opus 5.5"),
                .init(id: "sonnet", name: "Sonnet 5.5"),
                .init(id: "haiku", name: "Haiku 5.5"),
                .init(id: "fable", name: "Fable 5.2"),
                .init(id: "fable-5-1", name: "Fable 5.1", isOlder: true),
                .init(id: "sonnet-5", name: "Sonnet 5", isOlder: true),
                .init(id: "opus-4-6", name: "Opus 4.6", isOlder: true),
                .init(id: "haiku-4-5", name: "Haiku 4.5", efforts: [], isOlder: true),
            ],
            defaultModel: "default"
        )
        let codex = AgentInfo(
            id: "codex",
            name: "Codex",
            models: [
                .init(id: "gpt-6.3-astra", name: "GPT-6.3-Astra"),
                .init(id: "gpt-6-sol", name: "GPT-6-Sol"),
                .init(id: "gpt-6-luna", name: "GPT-6-Luna"),
            ],
            defaultModel: "gpt-6.3-astra"
        )

        let sections = claude.modelSections
        #expect(sections.current.map(\.name) == ["Its default", "Opus 5.5", "Sonnet 5.5", "Haiku 5.5", "Fable 5.2"])
        #expect(sections.older.map(\.name) == ["Fable 5.1", "Sonnet 5", "Opus 4.6", "Haiku 4.5"])
        #expect(sections.hasOlder)
        #expect(!codex.modelSections.hasOlder)

        // Older disclosure stays closed for current models and opens for older ones.
        #expect(!claude.usesOlderModel(for: Worker(agentID: "claude", modelID: "default")))
        #expect(!claude.usesOlderModel(for: Worker(agentID: "claude", modelID: "opus")))
        #expect(claude.usesOlderModel(for: Worker(agentID: "claude", modelID: "opus-4-6")))
        #expect(claude.usesOlderModel(for: Worker(agentID: "claude", modelID: "haiku-4-5")))
        #expect(!claude.usesOlderModel(for: Worker(agentID: "codex", modelID: "opus-4-6")))

        // Trailing quiet words: `stands_for` on "Its default", "Default" on the default model.
        #expect(claude.trailingWord(for: claude.models[0]) == "Opus 5.5")
        #expect(claude.trailingWord(for: claude.models[1]) == nil)
        #expect(codex.trailingWord(for: codex.models[0]) == Copy.Models.defaultTag)
        #expect(codex.trailingWord(for: codex.models[1]) == nil)
    }

    @Test func workerNamesKeepVersionsAndCommasIntact() {
        let claude = AgentInfo(
            id: "claude",
            name: "Claude Code",
            models: [
                .init(id: "opus", name: "Opus 5.5"),
                .init(id: "preview", name: "Opus 5.5, preview"),
            ]
        )
        let local = ModelInfo(id: "qwen", displayName: "Qwen 3.5, 27B")

        let opus = Worker(agentID: "claude", modelID: "opus")
        #expect(opus.name(models: [local], agents: [claude]) == "Claude Code, Opus 5.5")
        #expect(opus.shortName(models: [local], agents: [claude]) == "Opus 5.5")

        let withComma = Worker(agentID: "claude", modelID: "preview")
        #expect(withComma.name(models: [local], agents: [claude]) == "Claude Code, Opus 5.5, preview")
        #expect(withComma.shortName(models: [local], agents: [claude]) == "Opus 5.5, preview")

        let localWithComma = Worker(modelID: "qwen")
        #expect(localWithComma.name(models: [local], agents: [claude]) == "Qwen 3.5, 27B")
        #expect(localWithComma.shortName(models: [local], agents: [claude]) == "Qwen 3.5, 27B")
    }

    // MARK: - Empty model list and unreadable places

    @Test func emptyListExplainsEveryPlaceStateAndOnlyNamesLMStudioWhenUsed() {
        let there = ListedPlace(
            place: ModelPlace(path: "/Users/sam/Models", name: "Hypergravity", kind: .own, state: .there),
            state: .there
        )
        let missing = ListedPlace(
            place: ModelPlace(path: "/Volumes/Media/Models", name: "Media", kind: .added, state: .driveMissing, line: "Drive disconnected, Media"),
            state: .driveMissing
        )
        let silent = ListedPlace(
            place: ModelPlace(path: "/Volumes/Media/Models", name: "Media", kind: .added, state: .there, line: "Drive not responding, Media"),
            state: .driveSilent
        )
        let denied = ListedPlace(
            place: ModelPlace(path: "/Users/sam/Desktop/Models", name: "Desktop", kind: .added, state: .noAccess, line: "macOS doesn’t allow access to this folder."),
            state: .noAccess
        )
        let future = ListedPlace(
            place: ModelPlace(path: "/Volumes/Vault/Models", name: "Vault", kind: .added, state: .there, line: "Drive locked, Vault"),
            state: .other("locked")
        )
        let futureNoLine = ListedPlace(
            place: ModelPlace(path: "/Volumes/Vault/Models", name: "Vault", kind: .added, state: .there, line: nil),
            state: .other("locked")
        )
        // A healthy `.there` place with an informational line is not treated as an error.
        let healthyWithLine = ListedPlace(
            place: ModelPlace(path: "/Users/sam/Models", name: "Hypergravity", kind: .own, state: .there, line: "2 models")
        )
        #expect(healthyWithLine.state == .there)
        #expect(healthyWithLine.problemLine == nil)

        // Before the first `/api/models` load completes, both apps show Looking instead of No models.
        let unloadedPhone = ModelListNotice.make(modelsCount: 0, places: [], usesLMStudio: false, lmStudioOnline: false, hasLoaded: false, device: .phone)
        let unloadedMac = ModelListNotice.make(modelsCount: 0, places: [], usesLMStudio: false, lmStudioOnline: false, hasLoaded: false, device: .mac)
        #expect(unloadedPhone.emptyLine == Copy.Models.looking)
        #expect(unloadedMac.emptyLine == Copy.Models.looking)

        // All places `there` with built-in engines: says no models, never mentions LM Studio even when offline.
        let ownPhone = ModelListNotice.make(modelsCount: 0, places: [there], usesLMStudio: false, lmStudioOnline: false, device: .phone)
        #expect(!ownPhone.hasPlaceIssues)
        #expect(ownPhone.accessHelp == nil)
        #expect(!ownPhone.showsOpenSetting)
        #expect(ownPhone.emptyLine == Copy.Models.noModels(on: .phone))
        #expect(ownPhone.emptyLine?.contains("LM Studio") == false)

        // LM Studio is named only when the helper runs models with LM Studio and it is closed.
        let lmsPhone = ModelListNotice.make(modelsCount: 0, places: [there], usesLMStudio: true, lmStudioOnline: false, device: .phone)
        #expect(lmsPhone.emptyLine == Copy.Models.lmStudioClosed(on: .phone))
        let lmsMac = ModelListNotice.make(modelsCount: 0, places: [there], usesLMStudio: true, lmStudioOnline: false, device: .mac)
        #expect(lmsMac.emptyLine == Copy.Models.lmStudioClosed(on: .mac))
        let lmsOnline = ModelListNotice.make(modelsCount: 0, places: [there], usesLMStudio: true, lmStudioOnline: true, device: .phone)
        #expect(lmsOnline.emptyLine == Copy.Models.noModels(on: .phone))

        // `drive_missing`: shows its line, no permission prompt sentence, never says no models.
        let missingNotice = ModelListNotice.make(modelsCount: 0, places: [there, missing], usesLMStudio: true, lmStudioOnline: false, device: .phone)
        #expect(missingNotice.placeLines == ["Drive disconnected, Media"])
        #expect(missingNotice.accessHelp == nil)
        #expect(!missingNotice.showsOpenSetting)
        #expect(missingNotice.emptyLine == nil)

        // `drive_silent`: shows line + permission help; Mac also gets the Privacy & Security setting button.
        let silentPhone = ModelListNotice.make(modelsCount: 0, places: [there, silent], usesLMStudio: true, lmStudioOnline: false, device: .phone)
        #expect(silentPhone.placeLines == ["Drive not responding, Media"])
        #expect(silentPhone.accessHelp?.contains("Mac’s screen") == true)
        #expect(!silentPhone.showsOpenSetting)
        #expect(silentPhone.emptyLine == nil)

        let silentMac = ModelListNotice.make(modelsCount: 0, places: [there, silent], usesLMStudio: false, lmStudioOnline: false, device: .mac)
        #expect(silentMac.placeLines == ["Drive not responding, Media"])
        #expect(silentMac.accessHelp?.contains("Privacy & Security, Files & Folders") == true)
        #expect(silentMac.showsOpenSetting)
        #expect(silentMac.emptyLine == nil)

        // `no_access`: shows line + permission help on both apps, setting button on Mac only.
        let deniedPhone = ModelListNotice.make(modelsCount: 0, places: [denied], usesLMStudio: false, lmStudioOnline: false, device: .phone)
        #expect(deniedPhone.placeLines == ["macOS doesn’t allow access to this folder."])
        #expect(deniedPhone.accessHelp != nil)
        #expect(!deniedPhone.showsOpenSetting)
        #expect(deniedPhone.emptyLine == nil)

        let deniedMac = ModelListNotice.make(modelsCount: 0, places: [denied], usesLMStudio: false, lmStudioOnline: false, device: .mac)
        #expect(deniedMac.placeLines == ["macOS doesn’t allow access to this folder."])
        #expect(deniedMac.accessHelp != nil)
        #expect(deniedMac.showsOpenSetting)
        #expect(deniedMac.emptyLine == nil)

        // Unknown future place state still shows its line (or a fallback if `line` is nil) and suppresses the empty-list fallback.
        let futureNotice = ModelListNotice.make(modelsCount: 0, places: [future], usesLMStudio: false, lmStudioOnline: false, device: .phone)
        #expect(futureNotice.placeLines == ["Drive locked, Vault"])
        #expect(futureNotice.accessHelp == nil)
        #expect(futureNotice.emptyLine == nil)

        let futureNoLineNotice = ModelListNotice.make(modelsCount: 0, places: [futureNoLine], usesLMStudio: false, lmStudioOnline: false, device: .mac)
        #expect(futureNoLineNotice.hasPlaceIssues)
        #expect(futureNoLineNotice.placeLines == ["\(Copy.Models.placeUnavailable), Vault"])
        #expect(futureNoLineNotice.emptyLine == nil)

        // Unreadable places still appear above models that were found in other folders.
        let partialMac = ModelListNotice.make(modelsCount: 2, places: [there, silent], usesLMStudio: false, lmStudioOnline: false, device: .mac)
        #expect(partialMac.placeLines == ["Drive not responding, Media"])
        #expect(partialMac.accessHelp != nil)
        #expect(partialMac.showsOpenSetting)
        #expect(partialMac.emptyLine == nil)

        // Live polling keeps refreshing `/api/models` while any place is not `there`, even when other models exist.
        let listedModel = ModelInfo(id: "internal", displayName: "Internal", sizeBytes: 1_000)
        #expect(
            ModelListNotice.shouldPollModels(
                models: [listedModel],
                places: [there, silent],
                hasLoaded: true,
                isLooking: false,
                hasModelChange: false,
                needsSync: false
            )
        )
        #expect(
            !ModelListNotice.shouldPollModels(
                models: [listedModel],
                places: [there],
                hasLoaded: true,
                isLooking: false,
                hasModelChange: false,
                needsSync: false
            )
        )

        // `usesLMStudio` turns on only when the helper runs models with LM Studio.
        let ownEngines = ["llama": EngineStatus(there: true)]
        #expect(!ModelListNotice.usesLMStudio(engines: [:], runWith: nil, hasLoadedModels: false))
        #expect(ModelListNotice.usesLMStudio(engines: [:], runWith: nil, hasLoadedModels: true))
        #expect(!ModelListNotice.usesLMStudio(engines: ownEngines, runWith: nil, hasLoadedModels: true))
        #expect(!ModelListNotice.usesLMStudio(engines: ownEngines, runWith: .own, hasLoadedModels: true))
        #expect(ModelListNotice.usesLMStudio(engines: ownEngines, runWith: .lmstudio, hasLoadedModels: true))
    }

    @Test @MainActor func modelsWorkKeepsCatalogEffortsPlacesAndLMStudioFlag() async throws {
        let helper = MadeUpModels()
        let work = ModelsWork(helper)
        #expect(!work.usesLMStudio)

        let json = """
        {
          "models": [
            {"id": "gemma4", "display_name": "Gemma 4", "efforts": ["none", "on"]}
          ],
          "places": [
            {"path": "/Volumes/Media/Models", "name": "Media", "kind": "added", "state": "drive_silent", "line": "Drive not responding, Media"}
          ],
          "engines": {"llama": {"there": true}},
          "looking": false
        }
        """
        let catalog = try JSONDecoder().decode(ModelsCatalog.self, from: Data(json.utf8))
        work.take(catalog)

        #expect(work.modelEfforts["gemma4"] == [.none, .on])
        #expect(work.listedPlaces.map(\.state) == [.driveSilent])
        #expect(!work.usesLMStudio)

        // A stale background settings read cannot overwrite a newer `changeSettings` write.
        let staleVersion = work.settingsVersion
        await work.changeSettings(ModelSettingsChange(runWith: .lmstudio))
        #expect(work.usesLMStudio)
        work.take(ModelSettings(runWith: .own), ifVersion: staleVersion)
        #expect(work.usesLMStudio)
        work.take(ModelSettings(runWith: .own), ifVersion: work.settingsVersion)
        #expect(!work.usesLMStudio)

        // Taking a plain ModelsResponse clears stale efforts from earlier catalogs.
        work.take(ModelsResponse(models: [], places: [], engines: ["llama": EngineStatus(there: true)], looking: false))
        #expect(work.modelEfforts.isEmpty)
    }

    @Test func newCopyFollowsVoiceRules() {
        let lines = [
            Copy.Models.thinkingEffort,
            Copy.Models.olderVersions,
            Copy.Models.defaultTag,
            Copy.Models.driveSilent,
            Copy.Models.placeUnavailable,
            Copy.Models.noModels(on: .mac),
            Copy.Models.noModels(on: .phone),
            Copy.Models.lmStudioClosed(on: .mac),
            Copy.Models.lmStudioClosed(on: .phone),
            Copy.Models.placeAccessHelp(forDrive: true, on: .mac),
            Copy.Models.placeAccessHelp(forDrive: true, on: .phone),
            Copy.Models.placeAccessHelp(forDrive: false, on: .mac),
            Copy.Models.placeAccessHelp(forDrive: false, on: .phone),
        ]
        for line in lines {
            #expect(!line.isEmpty)
            #expect(!line.contains("\u{2014}"))
            #expect(!line.contains("--"))
            #expect(!line.contains("!"))
            #expect(!line.contains("'"))
        }
    }
}

@Test func aModelNobodyNamedIsNotCalledLocal() {
    #expect(Worker(agentID: Worker.local, modelID: Worker.local).name(models: [], agents: []) == Copy.Screen.labelThisMac)
    #expect(Worker(agentID: Worker.local, modelID: "").shortName(models: [], agents: []) == Copy.Screen.labelThisMac)
}
