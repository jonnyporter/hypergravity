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
        #expect(macPicker.groups.map(\.title) == ["Models on this Mac", "Agents", "Custom endpoints"])
        #expect(macPicker.groups[0].entries == [.local(models: localModels)])
        #expect(macPicker.groups[1].entries.map(\.id) == ["claude", "codex", "antigravity", "opencode", "claude:work"])
        #expect(macPicker.groups[2].entries.map(\.id) == ["api:openrouter"])

        let phonePicker = WorkerPickerModel(agents: Array(all.prefix(5)), models: localModels, device: .phone)
        #expect(phonePicker.groups.map(\.kind) == [.local, .agents])
        #expect(phonePicker.groups.map(\.title) == ["Models on your Mac", "Agents"])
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
                == "Endpoint test failed: The request timed out. Key stays saved."
        )
        #expect(
            Copy.Agents.endpointTestFailed("  The request timed out. \n")
                == "Endpoint test failed: The request timed out. Key stays saved."
        )
        #expect(Copy.Agents.endpointTestFailed("") == "Endpoint test failed. Key stays saved.")
        #expect(Copy.Agents.endpointTestFailed("   \n") == "Endpoint test failed. Key stays saved.")
        #expect(Copy.Agents.endpointTestFailed(".") == "Endpoint test failed. Key stays saved.")
        #expect(
            Copy.Agents.endpointTestFailed("timed out...")
                == "Endpoint test failed: timed out.... Key stays saved."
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
            Copy.Agents.notSignedIn,
            Copy.Agents.notInstalled,
            Copy.Agents.outOfDateLabel,
            Copy.Agents.unavailable,
            Copy.Agents.detailHint,
            Copy.Agents.removedFromMac,
            Copy.Agents.accountField,
            Copy.Agents.typeField,
            Copy.Agents.customACPType,
            Copy.Agents.protocolField,
            Copy.Agents.hostField,
            Copy.Agents.keyField,
            Copy.Agents.keySaved,
            Copy.Agents.keyMissing,
            Copy.Agents.endpointKeyMissingNote,
            Copy.Agents.versionField,
            Copy.Agents.planField,
            Copy.Agents.foundInField,
            Copy.Agents.usageHeading,
            Copy.Agents.modelsHeading,
            Copy.Agents.installedAgentsHeading,
            Copy.Agents.accountMakerLabel,
            Copy.Agents.accountLabelField,
            Copy.Agents.accountLabelPlaceholder,
            Copy.Agents.addingAccount,
            Copy.Agents.acpNameField,
            Copy.Agents.acpCommandField,
            Copy.Agents.acpArgsField,
            Copy.Agents.acpArgsPlaceholder,
            Copy.Agents.addingACP,
            Copy.Agents.endpointNameField,
            Copy.Agents.endpointNamePlaceholder,
            Copy.Agents.endpointProtocolField,
            Copy.Agents.endpointURLField,
            Copy.Agents.endpointURLPlaceholder,
            Copy.Agents.endpointModelField,
            Copy.Agents.endpointModelPlaceholder,
            Copy.Agents.endpointExtraModelsField,
            Copy.Agents.endpointExtraModelsPlaceholder,
            Copy.Agents.endpointKeyField,
            Copy.Agents.endpointKeyKeepPlaceholder,
            Copy.Agents.endpointKeyNewPlaceholder,
            Copy.Agents.endpointClearKey,
            Copy.Agents.endpointTestOK,
            Copy.Agents.endpointTestOKModels(1),
            Copy.Agents.endpointTestOKModels(3),
            Copy.Agents.editEndpoint,
            Copy.Agents.editEndpointHeading,
            Copy.Agents.save,
            Copy.Agents.saving,
            Copy.Agents.add,
            Copy.Agents.externalAgentsOffState,
            Copy.Agents.externalAgentsOnState(1),
            Copy.Agents.externalAgentsOnState(5),
            Copy.Agents.externalAgentsClients(1),
            Copy.Agents.externalAgentsClients(2),
            Copy.Agents.externalAgentsResetTitle,
            Copy.Agents.externalAgentsResetQuestion,
            Copy.Agents.externalAgentsResetDone,
            Copy.Agents.externalAgentsNoSetup,
            Copy.Agents.noCustomACPYet,
            Copy.Agents.noCustomEndpointsYet,
            Copy.Agents.accountLabelRequired,
            Copy.Agents.acpNameRequired,
            Copy.Agents.acpCommandRequired,
            Copy.Agents.endpointNameRequired,
            Copy.Agents.endpointModelRequired,
            Copy.Agents.endpointKeyRequired,
            Copy.Agents.pickerBack,
            Copy.Agents.pickerClearSearch,
            Copy.Agents.notConnected,
            Copy.Agents.tryAgain,
            Copy.Agents.mcpDisconnected,
            Copy.Agents.endpointTestFailedNoKey("HTTP 401 unauthorized"),
            Copy.Agents.endpointTestFailedNoKey(""),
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

struct PhoneAgentsPresentationTests {
    @Test func statusLabelsAndRowNotesCoverAllStatesAndUnconnectedEndpoints() {
        let readyClaude = AgentInfo(id: "claude", name: "Claude Code", state: .ready, plan: "Max")
        #expect(Copy.Agents.statusLabel(for: readyClaude) == "Ready, Max")
        #expect(Copy.Agents.rowNote(for: readyClaude, on: .phone) == nil)
        #expect(!Copy.Agents.showsSetup(for: readyClaude))
        #expect(!Copy.Agents.showsFilledSignIn(for: readyClaude, on: .phone))

        let checking = AgentInfo(id: "opencode", name: "OpenCode", state: .checking)
        #expect(Copy.Agents.statusLabel(for: checking) == "Checking status")
        #expect(Copy.Agents.rowNote(for: checking, on: .phone) == nil)
        #expect(!Copy.Agents.showsSetup(for: checking))

        let codexSignedOut = AgentInfo(
            id: "codex",
            name: "Codex",
            state: .signedOut,
            detail: "Codex isn’t signed in on your Mac.",
            signInOn: ["mac", "phone"]
        )
        #expect(Copy.Agents.statusLabel(for: codexSignedOut) == "Not signed in")
        #expect(Copy.Agents.rowNote(for: codexSignedOut, on: .phone) == "Codex isn’t signed in on your Mac.")
        #expect(Copy.Agents.showsSetup(for: codexSignedOut))
        #expect(Copy.Agents.showsFilledSignIn(for: codexSignedOut, on: .phone))
        #expect(Copy.Agents.showsFilledSignIn(for: codexSignedOut, on: .mac))
        #expect(Copy.Agents.footerNote(for: codexSignedOut) == nil)

        let macOnlySignedOut = AgentInfo(id: "antigravity", name: "Antigravity", state: .signedOut, signInOn: ["mac"])
        #expect(Copy.Agents.showsFilledSignIn(for: macOnlySignedOut, on: .mac))
        #expect(!Copy.Agents.showsFilledSignIn(for: macOnlySignedOut, on: .phone))

        let phoneOnlySignedOut = AgentInfo(id: "codex", name: "Codex", state: .signedOut, signInOn: ["phone"])
        #expect(Copy.Agents.showsFilledSignIn(for: phoneOnlySignedOut, on: .phone))
        #expect(!Copy.Agents.showsFilledSignIn(for: phoneOnlySignedOut, on: .mac))

        let waitingPhone = AgentInfo(
            id: "codex",
            name: "Codex",
            state: .signedOut,
            signInOn: ["mac", "phone"],
            signIn: .init(state: "waiting", on: "phone", link: "https://auth.openai.com/codex/device", code: "ABCD-1234", line: "Enter this code on OpenAI.")
        )
        #expect(Copy.Agents.rowNote(for: waitingPhone, on: .phone) == "Enter this code on OpenAI.")
        #expect(Copy.Agents.showsFilledSignIn(for: waitingPhone, on: .phone))
        #expect(!Copy.Agents.showsFilledSignIn(for: waitingPhone, on: .mac))

        let waitingMac = AgentInfo(
            id: "codex",
            name: "Codex",
            state: .signedOut,
            signInOn: ["mac", "phone"],
            signIn: .init(state: "waiting", on: "mac", link: "https://auth.openai.com", code: nil, line: "Finish on Mac.")
        )
        #expect(Copy.Agents.rowNote(for: waitingMac, on: .phone) == Copy.Agents.elsewhere(from: .phone))
        #expect(!Copy.Agents.showsFilledSignIn(for: waitingMac, on: .phone))

        let failedPhone = AgentInfo(
            id: "codex",
            name: "Codex",
            state: .signedOut,
            signInOn: ["mac", "phone"],
            signIn: .init(state: "failed", on: "phone", link: nil, code: nil, line: "Timed out.")
        )
        #expect(Copy.Agents.showsSetup(for: failedPhone))
        #expect(Copy.Agents.showsFilledSignIn(for: failedPhone, on: .phone))

        let unsafeLink = AgentInfo(
            id: "codex",
            name: "Codex",
            state: .signedOut,
            signInOn: ["phone"],
            signIn: .init(state: "waiting", on: "phone", link: "http://example.com", code: "ABCD-1234", line: "Unsafe link.")
        )
        #expect(!Copy.Agents.showsFilledSignIn(for: unsafeLink, on: .phone))

        let missing = AgentInfo(id: "grok", name: "Grok Build", state: .missing)
        #expect(Copy.Agents.statusLabel(for: missing) == "Not installed")
        #expect(Copy.Agents.showsSetup(for: missing))
        #expect(!Copy.Agents.showsFilledSignIn(for: missing, on: .phone))

        let tooOld = AgentInfo(id: "opencode", name: "OpenCode", state: .tooOld, version: "1.0.0", updateCommand: "opencode upgrade")
        #expect(Copy.Agents.statusLabel(for: tooOld) == "Out of date")
        #expect(Copy.Agents.outOfDateNote(for: tooOld) == "OpenCode 1.0.0 is older than recommended. Run `opencode upgrade` in Terminal to update.")

        let tooOldWithDetail = AgentInfo(
            id: "opencode",
            name: "OpenCode",
            state: .tooOld,
            detail: "Run `opencode upgrade` in Terminal.",
            version: "1.0.0",
            updateCommand: "opencode upgrade"
        )
        #expect(Copy.Agents.outOfDateNote(for: tooOldWithDetail) == nil)
        #expect(Copy.Agents.outOfDateNote(for: readyClaude) == nil)

        // Endpoints stay guarded before live endpoint management and remote driver exist.
        let endpointReady = AgentInfo(
            id: "api:openrouter",
            name: "OpenRouter",
            state: .ready,
            kind: .api,
            endpointProtocol: .openai,
            baseURL: "https://user:secret@openrouter.ai/api/v1?key=abc",
            hasKey: true
        )
        #expect(Copy.Agents.statusLabel(for: endpointReady) == "Custom, key saved")
        #expect(Copy.Agents.rowNote(for: endpointReady, on: .phone) == "OpenAI, openrouter.ai")
        #expect(!Copy.Agents.showsSetup(for: endpointReady))
        #expect(Copy.Agents.footerNote(for: endpointReady) == Copy.Agents.endpointKeyNote)

        let endpointUnavailable = AgentInfo(
            id: "api:openrouter",
            name: "OpenRouter",
            state: .problem,
            detail: "Custom endpoints aren’t available yet.",
            kind: .api,
            endpointProtocol: .openai,
            baseURL: "https://openrouter.ai/api/v1",
            hasKey: true
        )
        #expect(Copy.Agents.statusLabel(for: endpointUnavailable) == "Unavailable")
        #expect(Copy.Agents.rowNote(for: endpointUnavailable, on: .phone) == "OpenAI, openrouter.ai. Custom endpoints aren’t available yet.")
        #expect(Copy.Agents.problemLine(for: endpointUnavailable) == "Custom endpoints aren’t available yet.")
        #expect(!Copy.Agents.showsSetup(for: endpointUnavailable))
        #expect(Copy.Agents.footerNote(for: endpointUnavailable) == Copy.Agents.endpointKeyNote)

        let endpointMissingKey = AgentInfo(
            id: "api:proxy",
            name: "Proxy",
            state: .problem,
            detail: nil,
            kind: .api,
            endpointProtocol: .anthropic,
            baseURL: "https://proxy.example.com/v1",
            hasKey: false
        )
        #expect(Copy.Agents.statusLabel(for: endpointMissingKey) == "Custom, key missing")
        #expect(Copy.Agents.rowNote(for: endpointMissingKey, on: .phone) == "Anthropic, proxy.example.com. No API key is saved for this endpoint.")
        #expect(Copy.Agents.problemLine(for: endpointMissingKey) == "No API key is saved for this endpoint.")
        #expect(!Copy.Agents.showsSetup(for: endpointMissingKey))
    }

    @Test func detailFactsAndFooterNotesHandleBuiltInAccountACPAndAPI() {
        let account = AgentInfo(
            id: "claude:work",
            name: "Claude Code",
            state: .ready,
            version: "2.1.352",
            foundIn: nil,
            plan: "Team",
            kind: .account,
            parentID: "claude",
            label: "Work"
        )
        #expect(Copy.Agents.detailFacts(for: account) == [
            .init(id: "account", title: "Account", value: "Work"),
            .init(id: "version", title: "Version", value: "2.1.352", isMono: true),
            .init(id: "plan", title: "Plan", value: "Team"),
        ])
        #expect(Copy.Agents.footerNote(for: account) == "Uses Claude Code, Work installed on your Mac with your account and plan.")

        let acp = AgentInfo(id: "acp:my-acp", name: "My ACP", state: .ready, version: "0.4.0", kind: .acp)
        #expect(Copy.Agents.detailFacts(for: acp) == [
            .init(id: "type", title: "Type", value: "Custom ACP agent"),
            .init(id: "version", title: "Version", value: "0.4.0", isMono: true),
        ])
        #expect(Copy.Agents.footerNote(for: acp) == nil)

        let api = AgentInfo(
            id: "api:openrouter",
            name: "OpenRouter",
            state: .ready,
            kind: .api,
            endpointProtocol: .openai,
            baseURL: "https://user:pw@openrouter.ai/api/v1?api_key=hidden#top",
            hasKey: true
        )
        #expect(Copy.Agents.detailFacts(for: api) == [
            .init(id: "protocol", title: "Protocol", value: "OpenAI"),
            .init(id: "host", title: "Host", value: "openrouter.ai", isMono: true),
            .init(id: "key", title: "Key", value: "Saved"),
        ])
        #expect(Copy.Agents.footerNote(for: api) == Copy.Agents.endpointKeyNote)
    }

    @Test func pickerSelectionAndRowSummariesHandleRemovedAgentsAndEndpoints() {
        let localModel = ModelInfo(id: "mlx/qwen3-14b", displayName: "Qwen3 14B")
        let claude = AgentInfo(
            id: "claude",
            name: "Claude Code",
            state: .ready,
            models: [.init(id: "opus", name: "Opus"), .init(id: "sonnet", name: "Sonnet")],
            plan: "Max"
        )
        let codex = AgentInfo(id: "codex", name: "Codex", state: .signedOut, detail: "Codex isn’t signed in on your Mac.")
        let endpointReady = AgentInfo(
            id: "api:openrouter",
            name: "OpenRouter",
            state: .ready,
            models: [.init(id: "a", name: "Model A"), .init(id: "b", name: "Model B")],
            kind: .api,
            endpointProtocol: .openai,
            baseURL: "https://openrouter.ai/api/v1",
            hasKey: true
        )
        let endpointNoKey = AgentInfo(
            id: "api:proxy",
            name: "Proxy",
            state: .problem,
            kind: .api,
            endpointProtocol: .anthropic,
            baseURL: "https://proxy.example.com/v1",
            hasKey: false
        )
        let endpointPending = AgentInfo(
            id: "api:pending",
            name: "Pending",
            state: .problem,
            detail: "Not ready yet.",
            kind: .api,
            endpointProtocol: .openai,
            baseURL: "https://pending.example.com/v1",
            hasKey: true
        )

        #expect(Copy.Agents.resolvedSelection(requested: "claude:removed", currentWorker: Worker(agentID: "claude", modelID: "opus"), agents: [claude]) == "claude")
        #expect(Copy.Agents.resolvedSelection(requested: "claude:removed", currentWorker: Worker(agentID: "codex:removed", modelID: "default"), agents: [claude]) == Worker.local)
        #expect(Copy.Agents.resolvedSelection(requested: Worker.local, currentWorker: Worker(agentID: "claude", modelID: "opus"), agents: [claude]) == Worker.local)

        let localEntry = WorkerPickerModel.Entry.local(models: [localModel])
        #expect(Copy.Agents.pickerRowNote(for: localEntry, isSearching: false) == nil)
        #expect(Copy.Agents.pickerRowNote(for: localEntry, isSearching: true) == "Qwen3 14B")
        #expect(Copy.Agents.pickerRowTrailing(for: localEntry) == nil)

        let claudeEntry = WorkerPickerModel.Entry.agent(claude, matchedModels: [.init(id: "opus", name: "Opus")])
        #expect(Copy.Agents.pickerRowNote(for: claudeEntry, isSearching: false) == "Ready, Max")
        #expect(Copy.Agents.pickerRowNote(for: claudeEntry, isSearching: true) == "Opus")
        #expect(Copy.Agents.pickerRowTrailing(for: claudeEntry) == nil)

        let codexEntry = WorkerPickerModel.Entry.agent(codex, matchedModels: [])
        #expect(Copy.Agents.pickerRowNote(for: codexEntry, isSearching: false) == "Codex isn’t signed in on your Mac.")
        #expect(Copy.Agents.pickerRowTrailing(for: codexEntry) == "Not signed in")

        let readyAPI = WorkerPickerModel.Entry.agent(endpointReady, matchedModels: [.init(id: "a", name: "Model A")])
        #expect(Copy.Agents.pickerRowNote(for: readyAPI, isSearching: false) == "OpenAI, openrouter.ai")
        #expect(Copy.Agents.pickerRowNote(for: readyAPI, isSearching: true) == "OpenAI, openrouter.ai, Model A")
        #expect(Copy.Agents.pickerRowTrailing(for: readyAPI) == "Custom, key saved")

        let noKeyAPI = WorkerPickerModel.Entry.agent(endpointNoKey, matchedModels: [])
        #expect(Copy.Agents.pickerRowNote(for: noKeyAPI, isSearching: false) == "Anthropic, proxy.example.com. No API key is saved for this endpoint.")
        #expect(Copy.Agents.pickerRowTrailing(for: noKeyAPI) == "Custom, key missing")

        let pendingAPI = WorkerPickerModel.Entry.agent(endpointPending, matchedModels: [])
        #expect(Copy.Agents.pickerRowNote(for: pendingAPI, isSearching: false) == "OpenAI, pending.example.com. Not ready yet.")
        #expect(Copy.Agents.pickerRowTrailing(for: pendingAPI) == "Custom, key saved")
    }

    @Test func filledSetupAndFlatModelListStaySafeDuringSearch() {
        let ready = AgentInfo(id: "claude", name: "Claude Code", state: .ready)
        let codexA = AgentInfo(id: "codex:a", name: "Codex", state: .signedOut, signInOn: ["mac", "phone"], kind: .account, parentID: "codex", label: "A")
        let codexB = AgentInfo(id: "codex:b", name: "Codex", state: .signedOut, signInOn: ["mac", "phone"], kind: .account, parentID: "codex", label: "B")
        let missing = AgentInfo(id: "grok", name: "Grok Build", state: .missing)

        #expect(Copy.Agents.showsFilledSetup(in: [ready, codexA], for: codexA, on: .phone))
        #expect(!Copy.Agents.showsFilledSetup(in: [codexA, codexB], for: codexA, on: .phone))
        #expect(!Copy.Agents.showsFilledSetup(in: [codexA, codexB], for: codexB, on: .phone))
        #expect(!Copy.Agents.showsFilledSetup(in: [codexA, missing], for: codexA, on: .phone))

        #expect(!Copy.Agents.usesFlatModelList(isFiltered: false, matchedCount: 1, totalCount: 5))
        #expect(!Copy.Agents.usesFlatModelList(isFiltered: true, matchedCount: 5, totalCount: 5))
        #expect(Copy.Agents.usesFlatModelList(isFiltered: true, matchedCount: 2, totalCount: 5))
    }

    @Test func legacyAgentWithoutNewFieldsRendersSafely() throws {
        let legacy = try JSONDecoder().decode(
            AgentInfo.self,
            from: Data(#"{"id":"claude","name":"Claude Code","state":"signed_out","detail":"Sign in in Terminal.","models":[]}"#.utf8)
        )
        #expect(Copy.Agents.statusLabel(for: legacy) == "Not signed in")
        #expect(Copy.Agents.rowNote(for: legacy, on: .phone) == "Sign in in Terminal.")
        #expect(Copy.Agents.showsSetup(for: legacy))
        #expect(!Copy.Agents.showsFilledSignIn(for: legacy, on: .phone))
        #expect(Copy.Agents.detailFacts(for: legacy).isEmpty)
        #expect(Copy.Agents.outOfDateNote(for: legacy) == nil)
        #expect(Copy.Agents.footerNote(for: legacy) == nil)
    }
}

struct AgentManagementRequestsTests {
    @Test func updateEndpointHandlesClearKeyAndNeverSendsEmptyAPIKey() throws {
        let keepResult = UpdateEndpointRequest.make(
            name: "OpenRouter",
            endpointProtocol: .openai,
            baseURL: "https://openrouter.ai/api/v1/",
            defaultModel: "anthropic/claude-sonnet-4",
            extraModelsText: "openai/gpt-5\nanthropic/claude-sonnet-4, openai/gpt-5",
            apiKey: "   ",
            clearKey: false
        )
        guard case let .success(keep) = keepResult else {
            Issue.record("expected keep-key update request")
            return
        }
        let keepObject = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(keep)) as? [String: Any])
        #expect(keepObject["name"] as? String == "OpenRouter")
        #expect(keepObject["protocol"] as? String == "openai")
        #expect(keepObject["base_url"] as? String == "https://openrouter.ai/api/v1")
        #expect(keepObject["extra_models"] as? [String] == ["openai/gpt-5"])
        #expect(keepObject["api_key"] == nil)
        #expect(keepObject["clear_key"] == nil)

        let clearResult = UpdateEndpointRequest.make(
            name: "OpenRouter",
            endpointProtocol: .openai,
            baseURL: "https://openrouter.ai/api/v1",
            defaultModel: "anthropic/claude-sonnet-4",
            extraModelsText: "",
            apiKey: "sk-live-secret-should-drop",
            clearKey: true
        )
        guard case let .success(clearing) = clearResult else {
            Issue.record("expected clear-key update request")
            return
        }
        let clearObject = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(clearing)) as? [String: Any])
        #expect(clearObject["clear_key"] as? Bool == true)
        #expect(clearObject["api_key"] == nil)
        #expect(!String(describing: clearing).contains("sk-live-secret-should-drop"))

        let replaceResult = UpdateEndpointRequest.make(
            name: "OpenRouter",
            endpointProtocol: .anthropic,
            baseURL: "https://proxy.example.com/v1",
            defaultModel: "claude-sonnet-4",
            extraModelsText: "",
            apiKey: "  sk-new-secret-value  ",
            clearKey: false
        )
        guard case let .success(replacing) = replaceResult else {
            Issue.record("expected replace-key update request")
            return
        }
        let replaceObject = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(replacing)) as? [String: Any])
        #expect(replaceObject["api_key"] as? String == "sk-new-secret-value")
        #expect(replaceObject["clear_key"] == nil)
        #expect(!String(describing: replacing).contains("sk-new-secret-value"))
        #expect(!String(reflecting: replacing).contains("sk-new-secret-value"))
    }

    @Test func addEndpointRedactsSecretAndValidatesFields() throws {
        let missingKey = AddEndpointRequest.make(
            name: "OpenRouter",
            endpointProtocol: .openai,
            baseURL: "https://openrouter.ai/api/v1",
            defaultModel: "model-a",
            extraModelsText: "",
            apiKey: "  "
        )
        #expect(missingKey == .failure(.keyRequired))

        let created = AddEndpointRequest.make(
            name: " OpenRouter ",
            endpointProtocol: .openai,
            baseURL: "openrouter.ai/api/v1/",
            defaultModel: "model-a",
            extraModelsText: "model-b, model-a\nmodel-c",
            apiKey: "sk-super-secret"
        )
        guard case let .success(request) = created else {
            Issue.record("expected valid add endpoint request")
            return
        }
        #expect(request.name == "OpenRouter")
        #expect(request.baseURL == "https://openrouter.ai/api/v1")
        #expect(request.extraModels == ["model-b", "model-c"])
        #expect(!String(describing: request).contains("sk-super-secret"))
        #expect(!String(reflecting: request).contains("sk-super-secret"))

        let object = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(request)) as? [String: Any])
        #expect(object["api_key"] as? String == "sk-super-secret")
        #expect(object["protocol"] as? String == "openai")
    }

    @Test func endpointURLValidatorAllowsSafeURLsAndRejectsUnsafeWithoutEchoing() {
        #expect(EndpointURLValidator.validate("https://openrouter.ai/api/v1/") == .success("https://openrouter.ai/api/v1"))
        #expect(EndpointURLValidator.validate("openrouter.ai/api/v1") == .success("https://openrouter.ai/api/v1"))
        #expect(EndpointURLValidator.validate("http://127.0.0.1:11434/v1") == .success("http://127.0.0.1:11434/v1"))
        #expect(EndpointURLValidator.validate("http://localhost:8080/v1") == .success("http://localhost:8080/v1"))
        #expect(EndpointURLValidator.validate("http://[::1]:8080/v1") == .success("http://[::1]:8080/v1"))
        #expect(EndpointURLValidator.validate("http://[::ffff:127.0.0.1]:8080/v1") == .success("http://[::ffff:127.0.0.1]:8080/v1"))

        let badInputs = [
            "",
            "   ",
            "http://example.com/v1",
            "ftp://example.com/v1",
            "https://user:secretpass@example.com/v1",
            "https://example.com/v1?key=secretval",
            "https://example.com/v1?",
            "https://example.com/v1#fragsecret",
            "https://example.com/v1#",
            "https://example.com/api/../v2",
            "https://example.com/api/%2e%2e/v2",
            "https://example.com:99999/v1",
            "https://example.com\\evil",
            "//example.com/v1",
            "https://[fe80::1%25en0]/v1",
        ]
        for raw in badInputs {
            let result = EndpointURLValidator.validate(raw)
            #expect(result == .failure(.invalidURL))
            if case let .failure(error) = result {
                #expect(error.message == Copy.Agents.endpointURLError)
                #expect(!error.message.contains("secretpass"))
                #expect(!error.message.contains("secretval"))
                #expect(!error.message.contains("fragsecret"))
            }
        }
    }

    @Test func accountAndACPRequestsAndParsersWork() {
        #expect(AddAccountRequest.make(kind: "antigravity", label: "Work") == .failure(.accountUnsupported))
        #expect(AddAccountRequest.make(kind: "claude", label: "  ") == .failure(.accountLabelRequired))
        #expect(AddAccountRequest.make(kind: "claude", label: " Work ") == .success(AddAccountRequest(kind: "claude", label: "Work")))

        #expect(AddACPRequest.make(name: " ", command: "/bin/agent", argsText: "") == .failure(.acpNameRequired))
        #expect(AddACPRequest.make(name: "My ACP", command: " ", argsText: "") == .failure(.acpCommandRequired))
        #expect(
            AddACPRequest.make(name: " My ACP ", command: " /opt/bin/my-acp ", argsText: "acp --profile \"my work\" 'two words'")
                == .success(AddACPRequest(name: "My ACP", command: "/opt/bin/my-acp", args: ["acp", "--profile", "my work", "two words"]))
        )
        #expect(ExtraModelsParser.parse("a, b\nc\nb\n a ", excluding: "a") == ["b", "c"])
    }

    @Test func decodesEndpointTestAndDeleteResponses() throws {
        let ok = try JSONDecoder().decode(
            EndpointTestResponse.self,
            from: Data(#"{"ok":true,"models":["m1","m2"],"detail":null}"#.utf8)
        )
        #expect(ok.statusMessage == "Connection worked, 2 models found.")

        let okNoModels = try JSONDecoder().decode(EndpointTestResponse.self, from: Data(#"{"ok":true}"#.utf8))
        #expect(okNoModels.statusMessage == "Connection worked.")

        let failed = try JSONDecoder().decode(
            EndpointTestResponse.self,
            from: Data(#"{"ok":false,"detail":"HTTP 401 unauthorized."}"#.utf8)
        )
        #expect(failed.statusMessage == "Endpoint test failed: HTTP 401 unauthorized. Key stays saved.")

        let deleted = try JSONDecoder().decode(
            DeleteAgentResponse.self,
            from: Data(#"{"deleted":true,"env_dir":"/tmp/accounts/work"}"#.utf8)
        )
        #expect(deleted.deleted)
        #expect(deleted.envDir == "/tmp/accounts/work")

        #expect(failed.statusMessage(hasKey: false) == "Endpoint test failed: HTTP 401 unauthorized.")
        #expect(EndpointTestResponse(ok: false, detail: "").statusMessage(hasKey: false) == "Endpoint test failed.")
        let verbatim = EndpointTestResponse(ok: false, rawMessage: Copy.Agents.olderHelper)
        #expect(verbatim.statusMessage(hasKey: true) == Copy.Agents.olderHelper)
        #expect(verbatim.statusMessage(hasKey: false) == Copy.Agents.olderHelper)
        let offline = EndpointTestResponse(ok: false, rawMessage: "Couldn’t reach your Mac.")
        #expect(offline.statusMessage(hasKey: true) == "Couldn’t reach your Mac.")
    }
}

struct ExternalMCPAndRouteGuardTests {
    @Test func externalMCPStateDecodesLegacyAndLivePayloads() throws {
        let minimal = try JSONDecoder().decode(ExternalMCPState.self, from: Data(#"{}"#.utf8))
        #expect(!minimal.enabled)
        #expect(minimal.port == nil)
        #expect(minimal.connectedClients == 0)
        #expect(minimal.tools.isEmpty)
        #expect(minimal.configSnippet == nil)
        #expect(!minimal.canCopySetup)
        #expect(minimal.standingText == "Off")
        #expect(minimal.noteText == Copy.Agents.externalAgentsOff)

        let enabledJSON = """
        {
          "enabled": true,
          "port": 49152,
          "connected_clients": 2,
          "tools": ["check_clash", "run_checks", "make_checkpoint", "ask_person", "bring_in"],
          "config_snippet": "hyg mcp"
        }
        """
        let enabled = try JSONDecoder().decode(ExternalMCPState.self, from: Data(enabledJSON.utf8))
        #expect(enabled.enabled)
        #expect(enabled.port == 49152)
        #expect(enabled.connectedClients == 2)
        #expect(enabled.tools.count == 5)
        #expect(enabled.canCopySetup)
        #expect(enabled.standingText == "On, 5 tools")
        #expect(enabled.noteText == Copy.Agents.externalAgentsOn)

        let enabledNoSnippet = ExternalMCPState(enabled: true, tools: ["check_clash"], configSnippet: "  ")
        #expect(!enabledNoSnippet.canCopySetup)
        #expect(enabledNoSnippet.standingText == "On, 1 tool")

        let nullEnabled = try JSONDecoder().decode(ExternalMCPRotateResponse.self, from: Data(#"{"enabled":null}"#.utf8))
        #expect(nullEnabled.state == nil)
        let shortRotate = try JSONDecoder().decode(ExternalMCPRotateResponse.self, from: Data(#"{"rotated":true}"#.utf8))
        #expect(shortRotate.state == nil)
        let fullRotate = try JSONDecoder().decode(ExternalMCPRotateResponse.self, from: Data(enabledJSON.utf8))
        #expect(fullRotate.state == enabled)
    }

    @Test func routeMissingGuardOnlyTriggersOnUnregisteredRoutes() {
        #expect(AgentManagementSupport.isRouteMissing(APIError.serverError(statusCode: 404, message: "")))
        #expect(AgentManagementSupport.isRouteMissing(APIError.serverError(statusCode: 404, message: "Not Found")))
        #expect(AgentManagementSupport.isRouteMissing(APIError.serverError(statusCode: 404, message: " not found \n")))
        #expect(AgentManagementSupport.isRouteMissing(APIError.serverError(statusCode: 405, message: "Method Not Allowed")))

        #expect(!AgentManagementSupport.isRouteMissing(APIError.serverError(statusCode: 404, message: "Account not found.")))
        #expect(!AgentManagementSupport.isRouteMissing(APIError.serverError(statusCode: 409, message: Copy.Agents.removeRunningBlock)))
        #expect(!AgentManagementSupport.isRouteMissing(APIError.serverError(statusCode: 400, message: "Invalid URL.")))
        #expect(!AgentManagementSupport.isRouteMissing(APIError.forbidden("Local only.")))
        #expect(!AgentManagementSupport.isRouteMissing(APIError.networkError("offline")))

        #expect(
            AgentManagementSupport.errorMessage(for: APIError.serverError(statusCode: 404, message: "Not Found"))
                == Copy.Agents.olderHelper
        )
        #expect(
            AgentManagementSupport.errorMessage(for: APIError.serverError(statusCode: 409, message: Copy.Agents.removeRunningBlock))
                == Copy.Agents.removeRunningBlock
        )
        #expect(
            AgentManagementSupport.errorMessage(for: APIError.networkError("offline"), fallback: Copy.Agents.acpProbeFailed)
                == "Couldn’t reach your Mac."
        )
        #expect(
            AgentManagementSupport.errorMessage(for: APIError.unauthorized, fallback: Copy.Agents.acpProbeFailed)
                == APIError.unauthorized.errorDescription
        )
        #expect(
            AgentManagementSupport.errorMessage(
                for: APIError.refused(
                    "Busy now.",
                    Work(
                        state: .working,
                        why: "writing",
                        line: "Working",
                        next: nil,
                        asks: nil,
                        changes: nil,
                        checks: nil,
                        clash: nil,
                        main: nil,
                        request: nil,
                        limit: nil,
                        landing: nil
                    )
                ),
                fallback: Copy.Agents.acpProbeFailed
            ) == "Busy now."
        )
        #expect(
            AgentManagementSupport.errorMessage(for: APIError.forbidden(""), fallback: Copy.Agents.acpProbeFailed)
                == APIError.forbidden("").errorDescription
        )
        #expect(
            AgentManagementSupport.errorMessage(for: APIError.serverError(statusCode: 500, message: ""), fallback: Copy.Agents.acpProbeFailed)
                == Copy.Agents.acpProbeFailed
        )
    }

    @Test func managementSupportGroupsEntriesAndChecksAccountEligibility() {
        let agents = [
            AgentInfo(id: "claude", name: "Claude Code"),
            AgentInfo(id: "antigravity", name: "Antigravity"),
            AgentInfo(id: "claude:work", name: "Claude Code", kind: .account, parentID: "claude", label: "Work"),
            AgentInfo(id: "opencode:work", name: "OpenCode", kind: .account, parentID: "opencode", label: "Work"),
            AgentInfo(id: "orphan:none", name: "Custom", kind: .account, parentID: nil, label: "Extra"),
            AgentInfo(id: "acp:my", name: "My ACP", kind: .acp),
            AgentInfo(id: "api:or", name: "OpenRouter", kind: .api, hasKey: true),
        ]
        #expect(AgentManagementSupport.installedAgents(in: agents).map(\.id) == ["claude", "antigravity"])
        #expect(AgentManagementSupport.accounts(for: "claude", in: agents).map(\.id) == ["claude:work"])
        #expect(AgentManagementSupport.accounts(for: "antigravity", in: agents).isEmpty)
        #expect(AgentManagementSupport.orphanedAccounts(in: agents).map(\.id) == ["opencode:work", "orphan:none"])
        #expect(AgentManagementSupport.customACPAgents(in: agents).map(\.id) == ["acp:my"])
        #expect(AgentManagementSupport.customEndpoints(in: agents).map(\.id) == ["api:or"])
        #expect(AgentManagementSupport.supportsAccounts("claude"))
        #expect(AgentManagementSupport.supportsAccounts("codex"))
        #expect(AgentManagementSupport.supportsAccounts("opencode"))
        #expect(AgentManagementSupport.supportsAccounts("kiro"))
        #expect(AgentManagementSupport.supportsAccounts("copilot"))
        #expect(!AgentManagementSupport.supportsAccounts("antigravity"))
        #expect(!AgentManagementSupport.supportsAccounts("grok"))
        #expect(AgentManagementSupport.pathSegment("claude:work") == "claude:work")
    }
}

struct AgentRowSummaryAndPickerNavigationTests {
    @Test func rowSummaryFormatsAccountsEndpointsAndOutOfDateNotes() {
        let work = AgentInfo(
            id: "claude:work",
            name: "Claude Code",
            state: .ready,
            plan: "Team",
            kind: .account,
            parentID: "claude",
            label: "Work"
        )
        let workSummary = AgentRowSummary(work)
        #expect(workSummary.title == "Claude Code, Work")
        #expect(workSummary.standing == "Ready, Team")
        #expect(!workSummary.showsSetup)

        let unreadyEndpoint = AgentInfo(
            id: "api:openrouter",
            name: "OpenRouter",
            state: .problem,
            detail: "Endpoint runs arrive in a later update.",
            kind: .api,
            endpointProtocol: .openai,
            baseURL: "https://openrouter.ai/api/v1",
            hasKey: true
        )
        let endpointSummary = AgentRowSummary(unreadyEndpoint)
        #expect(endpointSummary.standing == Copy.Agents.endpointKeySaved)
        #expect(endpointSummary.endpointMeta == "OpenAI, openrouter.ai")
        #expect(endpointSummary.endpointDetail == "Endpoint runs arrive in a later update.")
        #expect(!endpointSummary.showsSetup)

        let missingKeyEndpoint = AgentInfo(id: "api:local", name: "Local", state: .problem, kind: .api, hasKey: false)
        let missingKeySummary = AgentRowSummary(missingKeyEndpoint)
        #expect(missingKeySummary.standing == Copy.Agents.endpointKeyMissing)
        #expect(missingKeySummary.endpointDetail == "Local isn’t responding.")

        let emptyDetailEndpoint = AgentInfo(id: "api:empty", name: "Empty", state: .signedOut, detail: "  ", kind: .api, hasKey: true)
        #expect(AgentRowSummary(emptyDetailEndpoint).endpointDetail == "Empty isn’t signed in on your Mac.")

        let oldNoCommand = AgentInfo(
            id: "opencode",
            name: "OpenCode",
            state: .tooOld,
            version: "1.2.0",
            updateCommand: "opencode upgrade"
        )
        let oldSummary = AgentRowSummary(oldNoCommand)
        #expect(oldSummary.showsUpdateCopy)
        #expect(
            oldSummary.outOfDateNote
                == "OpenCode 1.2.0 is older than recommended. Run `opencode upgrade` in Terminal to update."
        )

        let oldWithCommand = AgentInfo(
            id: "opencode",
            name: "OpenCode",
            state: .tooOld,
            detail: "OpenCode is too old.",
            version: "1.2.0",
            command: "opencode upgrade",
            updateCommand: "opencode upgrade"
        )
        let oldCommandSummary = AgentRowSummary(oldWithCommand)
        #expect(!oldCommandSummary.showsUpdateCopy)
        #expect(oldCommandSummary.outOfDateNote == nil)
    }

    @Test func pickerNavigationHandlesEscapeArrowsEnterAndWorkingLock() {
        #expect(PickerNavigation.escapeAction(hasQuery: true, isDrilledIn: false) == .clearSearch)
        #expect(PickerNavigation.escapeAction(hasQuery: true, isDrilledIn: true) == .clearSearch)
        #expect(PickerNavigation.escapeAction(hasQuery: false, isDrilledIn: true) == .back)
        #expect(PickerNavigation.escapeAction(hasQuery: false, isDrilledIn: false) == .close)

        let entries: [WorkerPickerModel.Entry] = [
            .local(models: []),
            .agent(AgentInfo(id: "claude", name: "Claude Code"), matchedModels: []),
            .agent(AgentInfo(id: "codex", name: "Codex"), matchedModels: []),
        ]

        #expect(PickerNavigation.initialHighlight(current: "codex", workerAgentID: "claude", in: entries) == "codex")
        #expect(PickerNavigation.initialHighlight(current: "gone", workerAgentID: "claude", in: entries) == "claude")
        #expect(PickerNavigation.initialHighlight(current: "gone", workerAgentID: "other", in: entries) == "local")
        #expect(PickerNavigation.initialHighlight(current: nil, workerAgentID: "other", in: [entries[2]]) == "codex")
        #expect(PickerNavigation.initialHighlight(current: "codex", workerAgentID: "claude", in: []) == nil)

        #expect(PickerNavigation.moveHighlight(current: nil, in: [], offset: 1) == nil)
        #expect(PickerNavigation.moveHighlight(current: nil, in: entries, offset: 1) == "local")
        #expect(PickerNavigation.moveHighlight(current: nil, in: entries, offset: -1) == "codex")
        #expect(PickerNavigation.moveHighlight(current: "local", in: entries, offset: -1) == "local")
        #expect(PickerNavigation.moveHighlight(current: "local", in: entries, offset: 1) == "claude")
        #expect(PickerNavigation.moveHighlight(current: "codex", in: entries, offset: 1) == "codex")

        let current = Worker(agentID: "claude", modelID: "default")
        #expect(PickerNavigation.enterAction(entries: entries, highlightedID: "codex", currentWorker: current, isWorking: true) == nil)
        #expect(PickerNavigation.enterAction(entries: entries, highlightedID: "claude", currentWorker: current, isWorking: true)?.id == "claude")
        #expect(PickerNavigation.enterAction(entries: entries, highlightedID: "codex", currentWorker: current, isWorking: false)?.id == "codex")
        #expect(PickerNavigation.enterAction(entries: [], highlightedID: nil, currentWorker: current, isWorking: false) == nil)
    }
}

struct DailyUsageTests {
    @Test func modelTokensAndEstimatesSurviveDecoding() throws {
        let payload = Data(#"""
        {"by_day":[{"day":"2026-12-01","tokens_in":5},{"day":"2026-12-02","by_model":[
            {"model_id":"small","tokens_in":10,"tokens_out":3,"tokens_cached":5,"estimated_usd":0.12}
        ]}]}
        """#.utf8)
        let cost = try JSONDecoder().decode(WorkerCost.self, from: payload)
        #expect(cost.byDay[0].models.isEmpty)
        let model = try #require(cost.byDay[1].models.first)
        #expect(model.id == "small")
        #expect(model.line(isLocal: false).contains("50%"))
        #expect(model.line(isLocal: false).contains("about"))
        #expect(model.line(isLocal: false).contains("3 written"))
    }
}
