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
