import Foundation
import Testing
@testable import Shared

struct AgentAdditiveDecodingTests {
    @Test func legacyPayloadUsesOlderHelperDefaults() throws {
        let data = Data(#"{"id":"claude","name":"Claude Code","state":"ready","detail":null,"models":[]}"#.utf8)
        let agent = try JSONDecoder().decode(AgentInfo.self, from: data)

        #expect(agent.kind == .builtin)
        #expect(agent.parentID == nil)
        #expect(agent.label == nil)
        #expect(agent.endpointProtocol == nil)
        #expect(agent.baseURL == nil)
        #expect(agent.baseURLHost == nil)
        #expect(!agent.hasKey)
        #expect(agent.updateCommand == nil)
        #expect(!agent.supportsHelpers)
        #expect(agent.displayName == "Claude Code")
        #expect(agent.standing == Copy.Agents.ready)
    }

    @Test func decodesCustomEndpointPayloadFromContract() throws {
        let json = """
        {
          "id": "api:openrouter",
          "name": "OpenRouter",
          "kind": "api",
          "state": "ready",
          "protocol": "openai",
          "base_url": "https://openrouter.ai/api/v1",
          "has_key": true,
          "default_model": "anthropic/claude-sonnet-4",
          "models": [{"id": "anthropic/claude-sonnet-4", "name": "Claude Sonnet 4", "efforts": []}],
          "notes": []
        }
        """
        let agent = try JSONDecoder().decode(AgentInfo.self, from: Data(json.utf8))

        #expect(agent.id == "api:openrouter")
        #expect(agent.kind == .api)
        #expect(agent.endpointProtocol == .openai)
        #expect(agent.endpointProtocol?.displayName == "OpenAI")
        #expect(agent.baseURL == "https://openrouter.ai/api/v1")
        #expect(agent.baseURLHost == "openrouter.ai")
        #expect(agent.hasKey)
        #expect(agent.standing == Copy.Agents.endpointKeySaved)
        #expect(agent.defaultModel == "anthropic/claude-sonnet-4")

        let roundTripped = try JSONDecoder().decode(AgentInfo.self, from: JSONEncoder().encode(agent))
        #expect(roundTripped == agent)
    }

    @Test func endpointWithoutKeyAndAnthropicProtocol() throws {
        let missingKey = try Made.decode(AgentInfo.self, [
            "id": "api:anthropic-proxy",
            "name": "Proxy",
            "kind": "api",
            "state": "ready",
            "protocol": "anthropic",
            "base_url": "https://proxy.example.com/v1",
            "has_key": false,
        ])

        #expect(missingKey.endpointProtocol == .anthropic)
        #expect(missingKey.endpointProtocol?.displayName == "Anthropic")
        #expect(missingKey.baseURLHost == "proxy.example.com")
        #expect(!missingKey.hasKey)
        #expect(missingKey.standing == Copy.Agents.endpointKeyMissing)
    }

    @Test func decodesAccountAndACPPayloads() throws {
        let account = try Made.decode(AgentInfo.self, [
            "id": "claude:work",
            "name": "Claude Code",
            "kind": "account",
            "parent_id": "claude",
            "label": "Work",
            "state": "ready",
            "plan": "Team",
            "update_command": "claude update",
            "supports_helpers": true,
        ])

        #expect(account.kind == .account)
        #expect(account.parentID == "claude")
        #expect(account.label == "Work")
        #expect(account.displayName == "Claude Code, Work")
        #expect(account.standing == Copy.Agents.ready("Team"))
        #expect(account.updateCommand == "claude update")
        #expect(account.supportsHelpers)

        let alreadyLabeled = AgentInfo(id: "claude:work", name: "Claude Code, Work", kind: .account, parentID: "claude", label: "Work")
        #expect(alreadyLabeled.displayName == "Claude Code, Work")

        let acp = try Made.decode(AgentInfo.self, [
            "id": "acp:my-acp",
            "name": "My ACP",
            "kind": "acp",
            "state": "ready",
            "update_command": "my-acp update",
        ])

        #expect(acp.kind == .acp)
        #expect(acp.updateCommand == "my-acp update")
        #expect(!acp.supportsHelpers)
    }

    @Test func handlesUnknownOrMalformedNewFieldsAndSanitizesBaseURL() throws {
        let sanitized = try Made.decode(AgentInfo.self, [
            "id": "api:dirty",
            "name": "Dirty",
            "kind": "api",
            "state": "ready",
            "base_url": "https://user:secret@example.com/api/v1?key=abc#frag",
            "has_key": true,
        ])
        #expect(sanitized.baseURL == "https://example.com/api/v1")
        #expect(sanitized.baseURLHost == "example.com")

        let loopback = try Made.decode(AgentInfo.self, [
            "id": "api:local",
            "name": "Local",
            "kind": "api",
            "state": "ready",
            "base_url": "http://127.0.0.1:8080/v1",
            "has_key": false,
        ])
        #expect(loopback.baseURL == "http://127.0.0.1:8080/v1")
        #expect(loopback.baseURLHost == "127.0.0.1")

        let unknown = try Made.decode(AgentInfo.self, [
            "id": "future:one",
            "name": "Future",
            "kind": "quantum",
            "parent_id": "   ",
            "label": "",
            "protocol": "grpc",
            "base_url": "ftp://example.com",
            "has_key": "yes",
            "update_command": 42,
            "supports_helpers": "true",
        ])
        #expect(unknown.kind == .builtin)
        #expect(unknown.parentID == nil)
        #expect(unknown.label == nil)
        #expect(unknown.endpointProtocol == nil)
        #expect(unknown.baseURL == nil)
        #expect(!unknown.hasKey)
        #expect(unknown.updateCommand == nil)
        #expect(!unknown.supportsHelpers)
    }

    @Test func agentAndWorkerNamesIncludeAccountLabelsAndBuiltInFallbacks() {
        let work = AgentInfo(id: "claude:work", name: "Claude Code", models: [.init(id: "opus", name: "Opus")], kind: .account, parentID: "claude", label: "Work")
        #expect(AgentInfo.name(of: "claude:work", in: [work]) == "Claude Code, Work")
        #expect(Worker(agentID: "claude:work", modelID: "opus").name(models: [], agents: [work]) == "Claude Code, Work, Opus")
        #expect(Worker(agentID: "claude:work", modelID: "default").shortName(models: [], agents: [work]) == "Claude Code, Work")
        #expect(AgentInfo.name(of: "opencode", in: []) == "OpenCode")
        #expect(AgentInfo.name(of: "kiro", in: []) == "Kiro")
        #expect(AgentInfo.name(of: "copilot", in: []) == "GitHub Copilot")
        #expect(AgentInfo.name(of: "grok", in: []) == "Grok Build")
    }

    @Test func memberwiseInitSanitizesBaseURLAndTrimsBlankFields() {
        let dirty = AgentInfo(
            id: "api:dirty",
            name: "Dirty",
            kind: .api,
            parentID: "   ",
            label: "  ",
            baseURL: "https://user:secret@example.com/api/v1?key=abc#frag",
            updateCommand: "\n "
        )
        #expect(dirty.parentID == nil)
        #expect(dirty.label == nil)
        #expect(dirty.displayName == "Dirty")
        #expect(dirty.baseURL == "https://example.com/api/v1")
        #expect(dirty.baseURLHost == "example.com")
        #expect(dirty.updateCommand == nil)

        let badScheme = AgentInfo(id: "api:bad", name: "Bad", kind: .api, baseURL: "ftp://example.com")
        #expect(badScheme.baseURL == nil)

        let account = AgentInfo(id: "claude:work", name: "Claude Code", kind: .account, label: "   ")
        #expect(account.label == nil)
        #expect(account.displayName == "Claude Code")

        let picker = WorkerPickerModel(agents: [dirty], query: "secret")
        #expect(picker.isEmpty)
        #expect(WorkerPickerModel(agents: [dirty], query: "abc").isEmpty)
    }

    @Test func problemUsesDisplayNameForLabeledAccounts() {
        func account(_ state: AgentInfo.State, detail: String? = nil) -> AgentInfo {
            AgentInfo(id: "claude:work", name: "Claude Code", state: state, detail: detail, kind: .account, parentID: "claude", label: "Work")
        }
        #expect(account(.checking).problem == "Checking Claude Code, Work")
        #expect(account(.missing).problem == "Claude Code, Work isn’t installed on your Mac.")
        #expect(account(.signedOut).problem == "Claude Code, Work isn’t signed in on your Mac.")
        #expect(account(.signedOut, detail: "").problem == "Claude Code, Work isn’t signed in on your Mac.")
        #expect(account(.tooOld).problem == "Claude Code, Work is too old for Hypergravity. Update it on your Mac.")
        #expect(account(.problem).problem == "Claude Code, Work isn’t responding.")
        #expect(account(.problem, detail: "Needs login.").problem == "Needs login.")
        #expect(account(.ready).problem == nil)
    }
}

struct WorkerPickerModelTests {
    private let localModels = [
        ModelInfo(id: "mlx/qwen3-14b", displayName: "Qwen3 14B", architecture: "qwen3", paramsLabel: "14B", quantFormat: "MLX"),
        ModelInfo(id: "gguf/gemma-9b", displayName: "Gemma 9B", architecture: "gemma2", paramsLabel: "9B", quantFormat: "GGUF"),
    ]

    private func sampleAgents() -> [AgentInfo] {
        [
            AgentInfo(id: "claude", name: "Claude Code", models: [.init(id: "opus", name: "Opus")]),
            AgentInfo(id: "codex", name: "Codex", models: [.init(id: "gpt-5", name: "GPT-5")]),
            AgentInfo(id: "antigravity", name: "Antigravity", models: [.init(id: "fast", name: "Fast")]),
            AgentInfo(id: "opencode", name: "OpenCode", models: [.init(id: "default", name: "Its default")], kind: .builtin),
            AgentInfo(id: "claude:work", name: "Claude Code", models: [.init(id: "sonnet", name: "Sonnet")], kind: .account, parentID: "claude", label: "Work"),
            AgentInfo(
                id: "api:openrouter",
                name: "OpenRouter",
                models: [.init(id: "anthropic/claude-sonnet-4", name: "Claude Sonnet 4", efforts: [])],
                kind: .api,
                endpointProtocol: .openai,
                baseURL: "https://openrouter.ai/api/v1",
                hasKey: true
            ),
        ]
    }

    @Test func layoutAndSearchFollowChoiceThresholds() {
        let all = sampleAgents()

        let empty = WorkerPickerModel(agents: [])
        #expect(empty.totalCount == 1)
        #expect(empty.layout == .segments)
        #expect(empty.usesSegments)
        #expect(!empty.showsSearch)
        #expect(empty.segmentIDs == ["local"])

        let fourTotal = WorkerPickerModel(agents: Array(all.prefix(3)))
        #expect(fourTotal.totalCount == 4)
        #expect(fourTotal.layout == .segments)
        #expect(!fourTotal.showsSearch)
        #expect(fourTotal.segmentIDs == ["local", "claude", "codex", "antigravity"])

        let fiveTotal = WorkerPickerModel(agents: Array(all.prefix(4)))
        #expect(fiveTotal.totalCount == 5)
        #expect(fiveTotal.layout == .groupedList)
        #expect(!fiveTotal.usesSegments)
        #expect(!fiveTotal.showsSearch)

        let sixTotal = WorkerPickerModel(agents: Array(all.prefix(5)))
        #expect(sixTotal.totalCount == 6)
        #expect(sixTotal.layout == .groupedList)
        #expect(!sixTotal.showsSearch)

        let sevenTotal = WorkerPickerModel(agents: all)
        #expect(sevenTotal.totalCount == 7)
        #expect(sevenTotal.layout == .groupedList)
        #expect(sevenTotal.showsSearch)
    }

    @Test func groupsOrderAndOmitEmptySections() {
        let all = sampleAgents()
        let macPicker = WorkerPickerModel(agents: all, models: localModels, device: .mac)
        #expect(macPicker.groups.map(\.kind) == [.local, .agents, .endpoints])
        #expect(macPicker.groups.map(\.title) == ["This Mac", "Agents", "Custom endpoints"])
        #expect(macPicker.groups[0].entries == [.local(models: localModels)])
        #expect(macPicker.groups[1].entries.map(\.id) == ["claude", "codex", "antigravity", "opencode", "claude:work"])
        #expect(macPicker.groups[2].entries.map(\.id) == ["api:openrouter"])

        let phonePicker = WorkerPickerModel(agents: Array(all.prefix(5)), models: localModels, device: .phone)
        #expect(phonePicker.groups.map(\.kind) == [.local, .agents])
        #expect(phonePicker.groups.map(\.title) == ["Your Mac", "Agents"])
    }

    @Test func searchMatchesAgentsAccountsEndpointsHostsProtocolsAndModels() {
        var picker = WorkerPickerModel(agents: sampleAgents(), models: localModels, device: .mac)

        picker.query = "   "
        #expect(picker.groups.count == 3)
        #expect(picker.visibleEntries.count == 7)

        picker.query = "work"
        #expect(picker.visibleEntries.map(\.id) == ["claude:work"])
        #expect(picker.groups.map(\.kind) == [.agents])

        picker.query = "openrouter.ai"
        #expect(picker.visibleEntries.map(\.id) == ["api:openrouter"])
        #expect(picker.groups.map(\.kind) == [.endpoints])

        picker.query = "openai"
        #expect(picker.visibleEntries.map(\.id) == ["api:openrouter"])

        picker.query = "opus"
        #expect(picker.visibleEntries.map(\.id) == ["claude"])
        if case let .agent(_, matched)? = picker.visibleEntries.first {
            #expect(matched.map(\.id) == ["opus"])
        } else {
            Issue.record("expected matching agent entry for opus")
        }

        picker.query = "qwen3"
        #expect(picker.groups.map(\.kind) == [.local])
        if case let .local(matched)? = picker.visibleEntries.first {
            #expect(matched.map(\.id) == ["mlx/qwen3-14b"])
        } else {
            Issue.record("expected matching local entry for qwen3")
        }

        picker.query = "your mac"
        #expect(picker.groups.map(\.kind) == [.local])

        picker.query = "no-such-agent-xyz"
        #expect(picker.isEmpty)
        #expect(picker.groups.isEmpty)
        #expect(picker.layout == .groupedList)
        #expect(picker.showsSearch)
    }

    @Test func handlesTwoHundredChoicesAndSelectionLockWhileWorking() {
        var agents: [AgentInfo] = []
        for index in 0..<199 {
            let kind: AgentInfo.Kind
            switch index % 4 {
            case 0: kind = .builtin
            case 1: kind = .account
            case 2: kind = .acp
            default: kind = .api
            }
            agents.append(
                AgentInfo(
                    id: "\(kind.rawValue):\(index)",
                    name: "Worker \(index)",
                    models: [.init(id: "model-\(index)", name: "Model \(index)", efforts: [])],
                    kind: kind,
                    label: kind == .account ? "Team \(index)" : nil,
                    endpointProtocol: kind == .api ? .anthropic : nil,
                    baseURL: kind == .api ? "https://endpoint-\(index).example.com/v1" : nil,
                    hasKey: kind == .api
                )
            )
        }

        let picker = WorkerPickerModel(agents: agents, models: localModels, device: .mac)
        #expect(picker.totalCount == 200)
        #expect(picker.layout == .groupedList)
        #expect(picker.showsSearch)
        #expect(picker.visibleEntries.count == 200)
        #expect(picker.groups[0].entries.count == 1)
        #expect(picker.groups[1].entries.count == 150)
        #expect(picker.groups[2].entries.count == 49)

        let filtered = WorkerPickerModel(agents: agents, models: localModels, device: .mac, query: "model-195")
        #expect(filtered.visibleEntries.map(\.id) == ["api:195"])
        #expect(filtered.groups.map(\.kind) == [.endpoints])

        let current = Worker(agentID: "account:1", modelID: "model-1")
        #expect(picker.canSelect(entryID: "account:1", currentWorker: current, isWorking: true))
        #expect(!picker.canSelect(entryID: "api:195", currentWorker: current, isWorking: true))
        #expect(!picker.canSelect(entryID: "account:1", currentWorker: nil, isWorking: true))
        #expect(picker.canSelect(entryID: "account:1", currentWorker: nil, isWorking: false))
        #expect(picker.canSelect(entryID: "api:195", currentWorker: current, isWorking: false))

        #expect(WorkerPickerModel(agents: agents, models: localModels, device: .mac, query: "v1").isEmpty)
        #expect(WorkerPickerModel(agents: agents, models: localModels, device: .mac, query: "https").isEmpty)

        let versionedClaude = AgentInfo(id: "claude", name: "Claude Code", version: "2.1.352")
        let versionSearch = WorkerPickerModel(agents: [versionedClaude], models: localModels, device: .mac, query: "3")
        #expect(versionSearch.groups.map(\.kind) == [.local])
        if case let .local(matched)? = versionSearch.visibleEntries.first {
            #expect(matched.map(\.id) == ["mlx/qwen3-14b"])
        } else {
            Issue.record("expected only qwen3 to match query 3")
        }
    }
}

struct ToolCallHelperDecodingTests {
    @Test func decodesParentCallIDAndHelperNameWithOlderHelperDefaults() throws {
        let older = try JSONDecoder().decode(
            ToolCallItem.self,
            from: Data(#"{"id":"t1","name":"read_file","arguments_json":"{\"path\":\"a.swift\"}","status":"completed"}"#.utf8)
        )
        #expect(older.parentCallID == nil)
        #expect(older.helperName == nil)

        let child = try JSONDecoder().decode(
            ToolCallItem.self,
            from: Data(#"{"id":"t2","name":"read_file","arguments_json":"{\"path\":\"b.swift\"}","status":"running","parent_call_id":"t1","helper_name":"Explorer"}"#.utf8)
        )
        #expect(child.parentCallID == "t1")
        #expect(child.helperName == "Explorer")

        let roundTripped = try JSONDecoder().decode(ToolCallItem.self, from: JSONEncoder().encode(child))
        #expect(roundTripped == child)

        let messy = try Made.decode(ToolCallItem.self, [
            "id": "t3",
            "name": "search_files",
            "status": "completed",
            "parent_call_id": "   ",
            "helper_name": 123,
        ])
        #expect(messy.parentCallID == nil)
        #expect(messy.helperName == nil)
    }

    @Test func serverEventPreservesHelperFields() throws {
        let eventJSON = """
        {
          "type": "tool_call_started",
          "message_id": "m1",
          "tool_call": {
            "id": "child-1",
            "name": "run_command",
            "arguments_json": "{\\"command\\":\\"pytest\\"}",
            "status": "running",
            "parent_call_id": "parent-1",
            "helper_name": "Tester"
          }
        }
        """
        let event = try JSONDecoder().decode(ServerEvent.self, from: Data(eventJSON.utf8))
        guard case let .toolCallStarted(messageID, toolCall) = event else {
            Issue.record("expected toolCallStarted event")
            return
        }
        #expect(messageID == "m1")
        #expect(toolCall.parentCallID == "parent-1")
        #expect(toolCall.helperName == "Tester")
    }
}

struct WorkersCopyTests {
    @Test func draftCopyFollowsVoiceRulesAndPluralization() {
        #expect(Copy.Agents.subAgentsSummary(agents: 1, steps: 1) == "1 other agent, 1 step")
        #expect(Copy.Agents.subAgentsSummary(agents: 2, steps: 7) == "2 other agents, 7 steps")
        #expect(
            Copy.Agents.outOfDate(name: "OpenCode", version: "1.2.0", command: "opencode upgrade")
                == "OpenCode 1.2.0 is older than recommended. Run `opencode upgrade` in Terminal to update."
        )
        #expect(
            Copy.Agents.endpointTestFailed("The request timed out.")
                == "Couldn’t reach endpoint: The request timed out. Key stays saved."
        )
        #expect(
            Copy.Agents.endpointTestFailed("  The request timed out. \n")
                == "Couldn’t reach endpoint: The request timed out. Key stays saved."
        )
        #expect(Copy.Agents.endpointTestFailed("") == "Couldn’t reach endpoint. Key stays saved.")
        #expect(Copy.Agents.endpointTestFailed("   \n") == "Couldn’t reach endpoint. Key stays saved.")
        #expect(Copy.Agents.endpointTestFailed(".") == "Couldn’t reach endpoint. Key stays saved.")
        #expect(
            Copy.Agents.endpointTestFailed("timed out...")
                == "Couldn’t reach endpoint: timed out.... Key stays saved."
        )

        let samples = [
            Copy.Agents.manage,
            Copy.Agents.manageOnMac,
            Copy.Agents.addAccount,
            Copy.Agents.addAccountHeading,
            Copy.Agents.addAccountNote,
            Copy.Agents.accountUnsupported,
            Copy.Agents.removeAccountQuestion("Claude Code, Work"),
            Copy.Agents.remove,
            Copy.Agents.customACPHeading,
            Copy.Agents.addACP,
            Copy.Agents.acpProbeNote,
            Copy.Agents.acpProbeFailed,
            Copy.Agents.customEndpointsHeading,
            Copy.Agents.addEndpoint,
            Copy.Agents.endpointKeySaved,
            Copy.Agents.endpointKeyMissing,
            Copy.Agents.endpointKeyNote,
            Copy.Agents.endpointURLError,
            Copy.Agents.testConnection,
            Copy.Agents.checkingConnection,
            Copy.Agents.endpointTestFailed("timed out"),
            Copy.Agents.removeEndpointQuestion("OpenRouter"),
            Copy.Agents.emptyEndpointKey,
            Copy.Agents.externalAgentsHeading,
            Copy.Agents.externalAgentsOff,
            Copy.Agents.externalAgentsOn,
            Copy.Agents.copySetup,
            Copy.Agents.resetAccessKey,
            Copy.Agents.outOfDate(name: "OpenCode", version: "1.2.0", command: "opencode upgrade"),
            Copy.Agents.subAgentsSummary(agents: 2, steps: 7),
            Copy.Agents.subAgentStopped,
            Copy.Agents.pickerSearch,
            Copy.Agents.pickerLocal(on: .mac),
            Copy.Agents.pickerLocal(on: .phone),
            Copy.Agents.pickerAgents,
            Copy.Agents.pickerEndpoints,
            Copy.Agents.pickerNoMatch,
            Copy.Agents.olderHelper,
            Copy.Agents.mcpOutsideProject,
            Copy.Agents.mcpMergeApproval("main"),
            Copy.Agents.removeRunningBlock,
        ]

        for text in samples {
            #expect(!text.isEmpty)
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("--"))
            #expect(!text.contains("!"))
            #expect(!text.contains("'"))
            #expect(!text.contains("\u{00B7}"))
            #expect(!text.contains("|"))
            #expect(!text.localizedCaseInsensitiveContains("token"))
            #expect(!text.localizedCaseInsensitiveContains("context"))
            #expect(!text.localizedCaseInsensitiveContains("server"))
            #expect(!text.localizedCaseInsensitiveContains("helpers"))
            #expect(!text.localizedCaseInsensitiveContains("please"))
            #expect(!text.localizedCaseInsensitiveContains("successfully"))
        }
    }
}
