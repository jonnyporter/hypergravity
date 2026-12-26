import Foundation
import Testing
@testable import Shared

// MARK: - Rights and policy

struct RightsPolicyTests {
    @Test func unknownRightsDecodeAndFailClosed() throws {
        let decoded = try JSONDecoder().decode(DeviceRights.self, from: Data(#""superadmin""#.utf8))
        #expect(decoded == .unknown)
        #expect(decoded.rank == 0)
        #expect(decoded.label == Copy.Places.rightsUnknown)
        #expect(decoded.note == Copy.Places.rightsUnknownNote)
        #expect(decoded.label != Copy.Places.rightsLookOnly)
        #expect(RightsPolicy.allows(.unknown, scope: .public))
        #expect(!RightsPolicy.allows(.unknown, scope: .guest))
        #expect(!RightsPolicy.allows(.unknown, scope: .look))
        #expect(!RightsPolicy.allows(.unknown, scope: .answer))
        #expect(!RightsPolicy.allows(.unknown, scope: .all))
        #expect(!RightsPolicy.allows(.unknown, scope: .macOnly))
    }

    @Test func scopeMatrixMatchesContract() {
        #expect(RightsPolicy.allows(.guest, scope: .public))
        #expect(RightsPolicy.allows(.guest, scope: .guest))
        #expect(!RightsPolicy.allows(.guest, scope: .look))
        #expect(!RightsPolicy.allows(.guest, scope: .answer))
        #expect(!RightsPolicy.allows(.guest, scope: .all))
        #expect(!RightsPolicy.allows(.guest, scope: .macOnly))

        #expect(!RightsPolicy.allows(.look, scope: .guest))
        #expect(RightsPolicy.allows(.look, scope: .look))
        #expect(!RightsPolicy.allows(.look, scope: .answer))
        #expect(!RightsPolicy.allows(.look, scope: .all))
        #expect(!RightsPolicy.allows(.look, scope: .macOnly))

        #expect(RightsPolicy.allows(.answer, scope: .look))
        #expect(RightsPolicy.allows(.answer, scope: .answer))
        #expect(!RightsPolicy.allows(.answer, scope: .all))
        #expect(!RightsPolicy.allows(.answer, scope: .macOnly))

        #expect(RightsPolicy.allows(.all, scope: .look))
        #expect(RightsPolicy.allows(.all, scope: .answer))
        #expect(RightsPolicy.allows(.all, scope: .all))
        #expect(!RightsPolicy.allows(.all, scope: .macOnly))

        #expect(RightsPolicy.allows(.macOnly, scope: .look))
        #expect(RightsPolicy.allows(.macOnly, scope: .answer))
        #expect(RightsPolicy.allows(.macOnly, scope: .all))
        #expect(RightsPolicy.allows(.macOnly, scope: .macOnly))
    }

    @Test func gatesKeysApprovalsEventsSuggestionsAndTerminal() {
        #expect(!RightsPolicy.canViewKeys(.guest))
        #expect(!RightsPolicy.canViewKeys(.look))
        #expect(!RightsPolicy.canViewKeys(.answer))
        #expect(RightsPolicy.canViewKeys(.all))
        #expect(RightsPolicy.canViewKeys(.macOnly))

        #expect(!RightsPolicy.canDecide(.approve, rights: .look))
        #expect(RightsPolicy.canDecide(.approve, rights: .answer))
        #expect(RightsPolicy.canDecide(.reject, rights: .answer))
        #expect(!RightsPolicy.canDecide(.approveSession, rights: .answer))
        #expect(!RightsPolicy.canDecide(.approveAlways, rights: .answer))
        #expect(!RightsPolicy.canDecide(.approveHook, rights: .answer))
        #expect(RightsPolicy.canDecide(.approveAlways, rights: .all))
        #expect(RightsPolicy.canDecide(.approveHook, rights: .macOnly))

        #expect(RightsPolicy.canAllow(.showChanges, rights: .look))
        #expect(!RightsPolicy.canAllow(.allow, rights: .look))
        #expect(RightsPolicy.canAllow(.allow, rights: .answer))
        #expect(RightsPolicy.canAllow(.refuse, rights: .answer))
        #expect(RightsPolicy.canAllow(.stop, rights: .answer))
        #expect(RightsPolicy.canAllow(.answer, rights: .answer))
        #expect(!RightsPolicy.canAllow(.alwaysAllow, rights: .answer))
        #expect(!RightsPolicy.canAllow(.land, rights: .answer))
        #expect(RightsPolicy.canAllow(.alwaysAllow, rights: .all))
        #expect(RightsPolicy.canAllow(.land, rights: .all))

        #expect(RightsPolicy.canSend(.ping, rights: .look))
        #expect(!RightsPolicy.canSend(.stopGeneration, rights: .look))
        #expect(RightsPolicy.canSend(.stopGeneration, rights: .answer))
        #expect(RightsPolicy.canSend(.questionAnswer(questionID: "q1", answer: "yes"), rights: .answer))
        #expect(RightsPolicy.canSend(.approvalDecision(approvalID: "a1", decision: .approve), rights: .answer))
        #expect(!RightsPolicy.canSend(.approvalDecision(approvalID: "a1", decision: .approveAlways), rights: .answer))
        #expect(!RightsPolicy.canSend(.sendMessage(content: "hi", images: []), rights: .answer))
        #expect(!RightsPolicy.canSend(.steer(content: "wait", mode: .queue, images: []), rights: .answer))
        #expect(RightsPolicy.canSend(.sendMessage(content: "hi", images: []), rights: .all))
        #expect(RightsPolicy.canSend(.loadModel(modelID: "m", contextLength: 4096), rights: .all))

        #expect(!RightsPolicy.canDismissSuggestion(.look))
        #expect(RightsPolicy.canDismissSuggestion(.answer))
        #expect(!RightsPolicy.canAcceptSuggestion(.answer))
        #expect(RightsPolicy.canAcceptSuggestion(.all))
        #expect(!RightsPolicy.canManageGuests(.answer))
        #expect(RightsPolicy.canManageGuests(.all))
        #expect(!RightsPolicy.canMoveSession(.answer))
        #expect(RightsPolicy.canMoveSession(.all))
        #expect(!RightsPolicy.canForwardPort(.answer))
        #expect(RightsPolicy.canForwardPort(.all))
        #expect(!RightsPolicy.canChangeRights(.all))
        #expect(RightsPolicy.canChangeRights(.macOnly))
        #expect(!RightsPolicy.canManagePlaces(.all))
        #expect(RightsPolicy.canManagePlaces(.macOnly))

        #expect(!RightsPolicy.canUseTerminal(.answer, allowTerminal: true))
        #expect(!RightsPolicy.canUseTerminal(.all, allowTerminal: false))
        #expect(RightsPolicy.canUseTerminal(.all, allowTerminal: true))
        #expect(RightsPolicy.canUseTerminal(.macOnly, allowTerminal: false))

        #expect(RightsPolicy.isValidAssignment(.look))
        #expect(RightsPolicy.isValidAssignment(.answer))
        #expect(RightsPolicy.isValidAssignment(.all))
        #expect(!RightsPolicy.isValidAssignment(.macOnly))
        #expect(!RightsPolicy.isValidAssignment(.guest))
        #expect(!RightsPolicy.isValidAssignment(.unknown))
    }
}

// MARK: - Canonical remote

struct CanonicalRemoteTests {
    @Test(arguments: [
        ("https://github.com/Sam/Hypergravity.git", "github.com/Sam/Hypergravity"),
        ("https://GITHUB.COM:443/Sam/Hypergravity.git/", "github.com/Sam/Hypergravity"),
        ("https://user:secret@github.com/Sam/Hypergravity/", "github.com/Sam/Hypergravity"),
        ("git@github.com:Sam/Hypergravity.git", "github.com/Sam/Hypergravity"),
        ("ssh://git@github.com:22/Sam/Hypergravity.git", "github.com/Sam/Hypergravity"),
        ("ssh://git@git.example.com:2222/team/repo.git", "git.example.com:2222/team/repo"),
        ("ssh://git@git.example.com:443/team/repo", "git.example.com/team/repo"),
        ("git@gitlab.com:group/subgroup/repo.git", "gitlab.com/group/subgroup/repo"),
        ("git://github.com/owner/repo.GIT", "github.com/owner/repo"),
        ("https://github.com//owner//repo.git///", "github.com/owner/repo"),
        ("https://github.com/owner/repo?token=secret#frag", "github.com/owner/repo"),
        ("ssh://[2001:DB8::1]:22/owner/repo.git", "[2001:db8::1]/owner/repo"),
        ("ssh://[2001:db8::1]:2222/owner/repo.git", "[2001:db8::1]:2222/owner/repo"),
        ("git@[2001:DB8::1]:owner/repo.git", "[2001:db8::1]/owner/repo"),
        ("https://github.com/owner/repo.myproject", "github.com/owner/repo.myproject"),
        ("git@github.com:2222/owner/repo", "github.com/2222/owner/repo"),
    ])
    func normalizesValidRemotes(input: String, expected: String) {
        #expect(CanonicalRemote.normalize(input) == expected)
    }

    @Test(arguments: [
        "",
        "   ",
        "/Users/sam/project",
        "file:///Users/sam/project",
        "./relative/repo",
        "../parent/repo",
        "github.com",
        "https://github.com/",
        "https://github.com/.git",
        "ssh://git@host:notaport/owner/repo",
        "git@:owner/repo",
        "https://github.com/owner/repo with space",
        "projects/app:v2",
        "C:\\Users\\sam\\repo",
        "C:/Users/sam/repo",
        "https://user:secret@github.com\\evil/owner/repo",
    ])
    func rejectsInvalidOrLocalPaths(input: String) {
        #expect(CanonicalRemote.normalize(input) == nil)
    }

    @Test func matchesEquivalentRemotes() {
        #expect(CanonicalRemote.matches("git@github.com:Sam/App.git", "https://GITHUB.COM:443/Sam/App/"))
        #expect(!CanonicalRemote.matches("git@github.com:Sam/App.git", "git@github.com:Sam/app.git"))
        #expect(!CanonicalRemote.matches(nil, "git@github.com:Sam/App.git"))
        #expect(!CanonicalRemote.matches("/Users/sam/App", "/Users/sam/App"))
    }
}

// MARK: - Decoding places, devices, moves, and guests

struct PlacesDecodingTests {
    @Test func decodesPlacesResponseKindlyAndTagsModelsAndAgents() throws {
        let json = """
        {
          "places": [
            {
              "id": "local",
              "name": "This Mac",
              "kind": "local",
              "state": "ready",
              "route": "local",
              "models": [{"id": "qwen-14b", "name": "Qwen3 14B", "loaded": true}]
            },
            {
              "id": "studio",
              "name": "Studio",
              "kind": "paired_mac",
              "state": "ready",
              "route": "relay",
              "os": "macOS",
              "arch": "arm64",
              "helper_version": "2.0.0",
              "models": [
                {"id": "qwen-32b", "name": "Qwen3 32B", "state": "loaded"},
                {"bad": true}
              ],
              "agents": [
                {"id": "codex", "name": "Codex", "state": "ready"},
                "corrupt"
              ],
              "preflight": {
                "os": "macOS",
                "arch": "arm64",
                "python_version": "3.12.4",
                "git_version": "2.45.0",
                "free_disk_gb": 22.4,
                "has_engine": true,
                "missing": []
              },
              "projects": [
                {"path": "/Users/sam/app", "remote": "git@github.com:Sam/App.git", "local_path": "/work/app"}
              ]
            },
            {
              "id": "build-box",
              "name": "build-box",
              "kind": "ssh",
              "state": "helper_missing",
              "host": "build-box",
              "os": "Linux",
              "arch": "x86_64",
              "missing": ["Codex", 42]
            },
            {
              "id": "future",
              "name": "Quantum",
              "kind": "cluster",
              "state": "warming"
            },
            {"broken_no_id": true}
          ]
        }
        """
        let decoded = try JSONDecoder().decode(PlacesResponse.self, from: Data(json.utf8))
        #expect(decoded.places.count == 4)

        let local = decoded.places[0]
        #expect(local.isLocal)
        #expect(local.models[0].displayLabel == "Qwen3 14B")

        let studio = decoded.places[1]
        #expect(studio.kind == .mac)
        #expect(studio.isReady)
        #expect(studio.routeSummary == "Paired Mac, Via relay")
        #expect(studio.freeDiskGB == 22.4)
        #expect(studio.models.count == 1)
        #expect(studio.models[0].isLoaded)
        #expect(studio.models[0].placeID == "studio")
        #expect(studio.models[0].displayLabel == "Qwen3 32B, Studio")
        #expect(studio.agents.count == 1)
        #expect(studio.agents[0].placeID == "studio")
        #expect(studio.agents[0].placeName == "Studio")
        #expect(studio.projects[0].canonicalRemote == "github.com/Sam/App")

        let ssh = decoded.places[2]
        #expect(ssh.kind == .ssh)
        #expect(ssh.state == .helperMissing)
        #expect(ssh.routeSummary == "SSH, Linux x86_64")
        #expect(ssh.missing == ["Codex"])
        #expect(ssh.disabledReason == "Codex")

        let future = decoded.places[3]
        #expect(future.kind == .unknown)
        #expect(future.state == .unknown)
        #expect(!future.isReady)
    }

    @Test func decodesDeviceIdentityAndLegacyDeviceDefaults() throws {
        let me = try Made.decode(DeviceIdentity.self, [
            "id": "dev-1",
            "kind": "phone",
            "rights": "answer",
            "route": "relay",
        ])
        #expect(me.id == "dev-1")
        #expect(me.kind == .phone)
        #expect(me.rights == .answer)
        #expect(me.routeLabel == "Via relay")
        #expect(!me.allowTerminal)

        let missingRightsMe = try Made.decode(DeviceIdentity.self, ["id": "dev-2"])
        #expect(missingRightsMe.rights == .unknown)
        #expect(DeviceIdentity.legacyDefault().rights == .all)

        let devices = try Made.decode(DevicesListResponse.self, [
            "devices": [
                [
                    "id": "legacy-phone",
                    "name": "iPhone",
                    "connected": true,
                    "route": "lan",
                ],
                [
                    "id": "mac-2",
                    "name": "Laptop",
                    "kind": "mac",
                    "connected": false,
                    "rights": "look",
                    "allow_terminal": true,
                ],
                [
                    "id": "future-dev",
                    "name": "Tablet",
                    "rights": "weird",
                ],
            ],
            "paired_before": false,
            "old_phone_here": false,
        ])
        #expect(devices.devices.count == 3)
        #expect(devices.devices[0].rights == .all)
        #expect(devices.devices[0].kind == .phone)
        #expect(devices.devices[0].stateLabel == "Same network")
        #expect(!devices.devices[0].allowTerminal)
        #expect(devices.devices[1].kind == .mac)
        #expect(devices.devices[1].rights == .look)
        #expect(devices.devices[1].stateLabel == "Offline")
        #expect(devices.devices[1].allowTerminal)
        #expect(devices.devices[2].rights == .unknown)
    }

    @Test func validatesPlaceTunnelLoopbackAndPorts() throws {
        #expect(PlaceTunnel.isValidForwardPort(5173))
        #expect(!PlaceTunnel.isValidForwardPort(80))
        #expect(!PlaceTunnel.isValidForwardPort(1023))
        #expect(!PlaceTunnel.isValidForwardPort(65536))
        #expect(!PlaceTunnel.isValidForwardPort(8765, helperPort: 8765))

        let valid = try Made.decode(PlaceTunnel.self, [
            "id": "t1",
            "place_id": "build-box",
            "port": 5173,
            "local_url": "http://127.0.0.1:54321",
        ])
        #expect(valid.remotePort == 5173)
        #expect(valid.localPort == 54321)

        #expect(throws: DecodingError.self) {
            try Made.decode(PlaceTunnel.self, [
                "id": "t2",
                "port": 5173,
                "local_url": "https://example.com:54321",
            ])
        }
    }

    @Test func decodesMovesSessionFieldsAndSuggestionsKindly() throws {
        let moving = try Made.session("s-move", with: [
            "place_id": "build-box",
            "place_name": "build-box",
            "held_by": "local",
            "epoch": 3,
            "move_id": "m-1",
            "move_state": "awaiting_finalize",
            "missing_env_keys": ["OPENAI_API_KEY"],
        ])
        #expect(moving.placeID == "build-box")
        #expect(moving.placeName == "build-box")
        #expect(moving.isMoving)
        #expect(!moving.isWritableHere)
        #expect(moving.move?.canForkHere == true)
        #expect(moving.move?.epoch == 3)
        #expect(moving.move?.missingEnvKeys == ["OPENAI_API_KEY"])

        let roundTripped = try JSONDecoder().decode(SessionSummary.self, from: JSONEncoder().encode(moving))
        #expect(roundTripped == moving)

        var withWorker = try Made.session("s-w")
        withWorker.worker = Worker(agentID: "codex", modelID: "gpt-5", placeID: "studio")
        #expect(withWorker.placeID == "studio")
        #expect(withWorker.worker.placeID == "studio")
        #expect(!withWorker.worker.isOnThisMac)
        #expect(withWorker.worker.name(models: [], agents: [AgentInfo(id: "codex", name: "Codex")], placeName: "Studio") == "Codex, gpt-5, Studio")

        let legacy = try Made.session("s-old")
        #expect(legacy.placeID == nil)
        #expect(legacy.move == nil)
        #expect(!legacy.isMoving)
        #expect(legacy.isWritableHere)

        let unknownFlat = try Made.session("s-unk-flat", with: [
            "held_by": "local",
            "move_state": "finalizing",
        ])
        #expect(unknownFlat.move?.moveState == .unknown)
        #expect(unknownFlat.move?.moveState.locksWrites == true)
        #expect(unknownFlat.move?.moveState.isInFlight == true)
        #expect(unknownFlat.isMoving)
        #expect(!unknownFlat.isWritableHere)

        let badTypeFlat = try Made.session("s-bad-flat", with: [
            "held_by": "local",
            "move_state": 123,
        ])
        #expect(badTypeFlat.move?.moveState == .unknown)
        #expect(!badTypeFlat.isWritableHere)

        let unknownNested = try Made.session("s-unk-nested", with: [
            "move": ["held_by": "local", "move_state": "finalizing"],
        ])
        #expect(unknownNested.move?.moveState == .unknown)
        #expect(!unknownNested.isWritableHere)

        let badTypeNested = try Made.session("s-bad-nested", with: [
            "move": ["held_by": "local", "move_state": 123],
        ])
        #expect(badTypeNested.move?.moveState == .unknown)
        #expect(!badTypeNested.isWritableHere)

        let corruptMove = try Made.session("s-corrupt", with: [
            "move": "corrupt",
        ])
        #expect(corruptMove.move?.moveState == .unknown)
        #expect(corruptMove.isMoving)
        #expect(!corruptMove.isWritableHere)

        let corruptDetail = try JSONDecoder().decode(
            SessionDetail.self,
            from: Data(#"{"session":{"id":"sd1","title":"T","model_id":"m","workspace_path":"/w"},"move":"corrupt"}"#.utf8)
        )
        #expect(corruptDetail.move?.moveState == .unknown)
        #expect(corruptDetail.move?.isWritable() == false)

        let badMoveReply = try Made.decode(MoveSessionResponse.self, ["move_state": 123])
        #expect(badMoveReply.moveState == .unknown)
        #expect(badMoveReply.moveState.locksWrites)

        var switching = try Made.session("s-switch", with: [
            "place_id": "studio",
            "place_name": "Studio",
        ])
        switching.worker = Worker(agentID: "codex", modelID: "gpt-5", placeID: "studio")
        #expect(switching.placeName == "Studio")
        switching.worker = Worker(agentID: "codex", modelID: "gpt-5", placeID: "build-box")
        #expect(switching.placeID == "build-box")
        #expect(switching.placeName == nil)
        switching.placeName = "build-box"
        switching.worker = Worker(modelID: "qwen-14b")
        #expect(switching.placeID == nil)
        #expect(switching.placeName == nil)

        let detailJSON = """
        {
          "session": {"id": "s1", "title": "Fix clash", "model_id": "m", "workspace_path": "/w"},
          "messages": [],
          "suggestions": [
            {"id": "sg1", "session_id": "s1", "label": "Sam", "text": "Try checking retry.py", "status": "pending"},
            {"id": "sg2", "session_id": "s1", "label": "", "text": "Already handled", "status": "accepted"},
            {"text": "missing id"}
          ]
        }
        """
        let detail = try JSONDecoder().decode(SessionDetail.self, from: Data(detailJSON.utf8))
        #expect(detail.suggestions.count == 2)
        #expect(detail.waitingSuggestions.count == 1)
        #expect(detail.suggestions[0].canAccept(rights: .all))
        #expect(!detail.suggestions[0].canAccept(rights: .answer))
        #expect(detail.suggestions[0].canDismiss(rights: .answer))
        #expect(!detail.suggestions[0].canDismiss(rights: .look))
        #expect(detail.suggestions[1].label == Copy.Places.guestFallback)
        #expect(GuestSuggestion.isValidText("Hi"))
        #expect(!GuestSuggestion.isValidText("   "))
        #expect(!GuestSuggestion.isValidText(String(repeating: "a", count: GuestSuggestion.maxTextLength + 1)))

        let create = try JSONDecoder().decode(
            CreateSessionRequest.self,
            from: JSONEncoder().encode(
                CreateSessionRequest(
                    title: "Remote",
                    workspacePath: "/work",
                    agentID: "codex",
                    modelID: "default",
                    reasoningEffort: .medium,
                    agentMode: .agent,
                    contextLength: 32768,
                    autoApprove: false,
                    placeID: "studio"
                )
            )
        )
        #expect(create.placeID == "studio")

        let legacyAgent = try Made.decode(AgentInfo.self, ["id": "codex", "name": "Codex", "state": "ready"])
        #expect(legacyAgent.placeID == nil)
        #expect(legacyAgent.placeName == nil)
    }

    @Test func workerLookupsAndSuggestedRespectPlaceID() throws {
        let localModels = [ModelInfo(id: "qwen-14b", displayName: "Local Qwen")]
        let localCodex = AgentInfo(
            id: "codex",
            name: "Codex",
            state: .ready,
            models: [.init(id: "gpt-5", name: "Local GPT-5", efforts: [.low, .medium])]
        )
        let remoteCodex = AgentInfo(
            id: "codex",
            name: "Codex",
            state: .ready,
            models: [.init(id: "gpt-5", name: "Remote GPT-5", efforts: [.high])],
            placeID: "build-box",
            placeName: "build-box"
        )
        let remoteSession = try Made.session(
            "s-remote",
            updated: "2026-12-26T12:00:00Z",
            with: ["agent_id": "codex", "model_id": "gpt-5", "place_id": "build-box"]
        )
        let localCodexSession = try Made.session(
            "s-local-codex",
            updated: "2026-12-26T12:00:00Z",
            with: ["agent_id": "codex", "model_id": "gpt-5", "place_id": "local"]
        )

        #expect(Worker.suggested(sessions: [remoteSession], agents: [localCodex], local: "qwen-14b") == Worker(modelID: "qwen-14b"))
        #expect(Worker.suggested(sessions: [remoteSession], agents: [localCodex, remoteCodex], local: "qwen-14b") == remoteSession.worker)
        #expect(Worker.suggested(sessions: [localCodexSession], agents: [localCodex], local: "qwen-14b") == localCodexSession.worker)
        #expect(remoteCodex.worker.placeID == "build-box")

        let remoteWorker = Worker(agentID: "codex", modelID: "gpt-5", placeID: "build-box")
        #expect(remoteWorker.name(models: localModels, agents: [localCodex]) == "Codex, gpt-5")
        #expect(remoteWorker.shortName(models: localModels, agents: [localCodex]) == "gpt-5")
        #expect(remoteWorker.efforts(models: localModels, agents: [localCodex]).isEmpty)
        #expect(remoteWorker.name(models: localModels, agents: [localCodex, remoteCodex]) == "Codex, Remote GPT-5")
        #expect(remoteWorker.shortName(models: localModels, agents: [localCodex, remoteCodex]) == "Remote GPT-5")
        #expect(remoteWorker.efforts(models: localModels, agents: [localCodex, remoteCodex]) == [.high])

        let remoteLocalModel = Worker(agentID: Worker.local, modelID: "qwen-14b", placeID: "build-box")
        #expect(remoteLocalModel.name(models: localModels, agents: [localCodex]) == "qwen-14b")
        #expect(remoteLocalModel.efforts(models: localModels, agents: [], localEfforts: ["qwen-14b": [.low, .high]]).isEmpty)
    }

    @Test func decodesGuestLinksAndRedactsSecretsInLogs() throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-26T00:00:00Z")!
        let links = try Made.decode(GuestLinksResponse.self, [
            "links": [
                [
                    "id": "g1",
                    "session_id": "s1",
                    "session_title": "Fix router clash",
                    "label": "Sam",
                    "created_at": "2026-12-25T00:00:00Z",
                    "expires_at": "2027-01-01T00:00:00Z",
                    "waiting_suggestions": 1,
                ],
                [
                    "id": "g2",
                    "session_id": "s2",
                    "expires_at": "2026-12-25T12:00:00Z",
                ],
                [
                    "id": "g3",
                    "session_id": "s3",
                    "expires_at": "2027-01-01T00:00:00Z",
                    "revoked_at": "2026-12-25T18:00:00Z",
                ],
                "corrupt",
            ],
        ])
        #expect(links.links.count == 3)
        #expect(links.links[0].expiryText(now: now) == "Expires in 6 days")
        #expect(links.links[1].isExpired(now: now))
        #expect(links.links[1].expiryText(now: now) == "Expired")
        #expect(links.links[2].isRevoked)
        #expect(links.links[2].expiryText(now: now) == "Revoked")

        let secret = "https://relay.example.com/guest#room123.proofXYZ.macABC.g1.psk999"
        let created = try Made.decode(CreatedGuestLink.self, [
            "id": "g1",
            "session_id": "s1",
            "expires_at": "2027-01-01T00:00:00Z",
            "url": secret,
        ])
        #expect(created.url == secret)
        #expect(!created.description.contains("proofXYZ"))
        #expect(!created.debugDescription.contains("psk999"))
        #expect(created.description.contains("redacted"))
        let mirroredGuest = created.customMirror.children.map { "\($0.value)" }.joined(separator: " ")
        #expect(!mirroredGuest.contains("psk999"))

        let pairing = try Made.decode(PlacesPairingCode.self, [
            "pairing_uri": "hypergravity://pair?invite=SECRET_INVITE",
            "seconds": 600,
            "kind": "mac",
            "rights": "look",
        ])
        #expect(pairing.kind == .mac)
        #expect(pairing.rights == .look)
        #expect(!pairing.description.contains("SECRET_INVITE"))
        #expect(!pairing.debugDescription.contains("SECRET_INVITE"))
        let mirroredPairing = pairing.customMirror.children.map { "\($0.value)" }.joined(separator: " ")
        #expect(!mirroredPairing.contains("SECRET_INVITE"))
    }
}

// MARK: - PlacePickerModel and 200-item folding

struct PlacePickerModelTests {
    private func makePlaces(count: Int) -> [PlaceInfo] {
        (0..<count).map { index in
            let isLocal = index == 0
            return PlaceInfo(
                id: isLocal ? PlaceInfo.localID : "place-\(index)",
                name: isLocal ? "This Mac" : "Computer \(index)",
                kind: isLocal ? .local : (index % 2 == 0 ? .mac : .ssh),
                state: index == 5 ? .helperMissing : .ready,
                route: isLocal ? "local" : (index % 2 == 0 ? "relay" : nil),
                host: index % 2 == 1 ? "box-\(index)" : nil,
                os: index % 2 == 1 ? "Linux" : "macOS",
                arch: index % 2 == 1 ? "x86_64" : "arm64",
                missing: index == 5 ? ["Codex"] : [],
                models: [PlaceModel(id: "m-\(index)", name: "Model \(index)", loaded: index == 1)],
                agents: [AgentInfo(id: "codex", name: "Codex", state: index == 5 ? .missing : .ready)]
            )
        }
    }

    @Test func searchAndFoldThresholdsMatchContract() {
        let six = PlacePickerModel(places: makePlaces(count: 6))
        #expect(!six.showsSearch)
        #expect(!six.fold.canToggle)
        #expect(six.visiblePlaces.count == 6)

        let seven = PlacePickerModel(places: makePlaces(count: 7))
        #expect(seven.showsSearch)
        #expect(!seven.fold.canToggle)

        let eight = PlacePickerModel(places: makePlaces(count: 8))
        #expect(eight.showsSearch)
        #expect(!eight.fold.canToggle)
        #expect(eight.visiblePlaces.count == 8)

        let nine = PlacePickerModel(places: makePlaces(count: 9))
        #expect(nine.showsSearch)
        #expect(nine.fold.canToggle)
        #expect(nine.visiblePlaces.count == 8)
        #expect(nine.fold.hiddenCount == 1)
        #expect(nine.fold.toggleTitle == "Show all 9")

        var expanded = nine
        expanded.isExpanded = true
        #expect(expanded.visiblePlaces.count == 9)
        #expect(expanded.fold.toggleTitle == "Show fewer")

        let nineWithLastSelected = PlacePickerModel(places: makePlaces(count: 9), selectedPlaceID: "place-8")
        #expect(nineWithLastSelected.visiblePlaces.count == 9)
        #expect(nineWithLastSelected.fold.hiddenCount == 0)
        #expect(!nineWithLastSelected.fold.canToggle)
        #expect(nineWithLastSelected.fold.toggleTitle == nil)

        var nineExpanded = nineWithLastSelected
        nineExpanded.isExpanded = true
        #expect(!nineExpanded.fold.canToggle)
        #expect(nineExpanded.fold.toggleTitle == nil)

        let tenWithNinthSelected = PlacePickerModel(places: makePlaces(count: 10), selectedPlaceID: "place-8")
        #expect(tenWithNinthSelected.visiblePlaces.count == 9)
        #expect(tenWithNinthSelected.fold.hiddenCount == 1)
        #expect(tenWithNinthSelected.fold.canToggle)
        #expect(tenWithNinthSelected.fold.toggleTitle == "Show all 10")
    }

    @Test func matchingModelsSearchesAllMatchingPlacesWhileQueryIsActive() {
        let local = PlaceInfo(
            id: PlaceInfo.localID,
            name: "This Mac",
            kind: .local,
            state: .ready,
            models: [PlaceModel(id: "q14", name: "Qwen3 14B", loaded: true)]
        )
        let studio = PlaceInfo(
            id: "studio",
            name: "Studio",
            kind: .mac,
            state: .ready,
            models: [PlaceModel(id: "q32", name: "Qwen3 32B", loaded: true)]
        )
        var picker = PlacePickerModel(places: [local, studio], selectedPlaceID: PlaceInfo.localID)
        #expect(picker.matchingModels.map(\.displayLabel) == ["Qwen3 14B"])

        picker.query = "Qwen3"
        #expect(picker.matchingModels.map(\.displayLabel) == ["Qwen3 14B", "Qwen3 32B, Studio"])
    }

    @Test func foldsTwoHundredPlacesKeepsSelectionAndFilters() {
        var picker = PlacePickerModel(places: makePlaces(count: 200), selectedPlaceID: "place-150")
        #expect(picker.showsSearch)
        #expect(picker.visiblePlaces.count == 9)
        #expect(picker.visiblePlaces.last?.id == "place-150")
        #expect(picker.fold.hiddenCount == 191)
        #expect(picker.fold.toggleTitle == "Show all 200")

        picker.isExpanded = true
        #expect(picker.visiblePlaces.count == 200)
        #expect(picker.fold.hiddenCount == 0)

        picker.isExpanded = false
        picker.query = "Model 1"
        #expect(picker.matchingModels.count > 1)
        #expect(picker.matchingModels.contains(where: { $0.id == "m-150" }))
        #expect(picker.matchingModels.contains(where: { $0.id == "m-100" }))

        picker.query = "box-195"
        #expect(picker.showsSearch)
        #expect(picker.matchingPlaces.map(\.id) == ["place-195"])
        #expect(picker.matchingModels.map(\.displayLabel) == ["Model 195, Computer 195"])

        picker.query = "Model 120"
        #expect(picker.matchingPlaces.map(\.id) == ["place-120"])
        #expect(picker.models(for: "place-120").map(\.id) == ["m-120"])
        #expect(picker.agents(for: "place-120").isEmpty)

        picker.query = "no-match-zzz"
        #expect(picker.isEmpty)
        #expect(picker.showsSearch)

        let unready = picker.places[5]
        #expect(!picker.canSelect(place: unready))
        #expect(picker.disabledReason(for: unready) == "Codex")
        #expect(picker.problem(for: unready.agents[0], on: unready) == Copy.Places.missingAgent(agent: "Codex", place: "Computer 5"))
    }
}

// MARK: - Networking seam and path checks

private actor FakePlacesClient: PlacesSender, PlacesHelper {
    struct Call: Equatable {
        let method: String
        let path: String
        let body: String?
    }

    var calls: [Call] = []
    var nextStatus: Int = 200
    var nextJSON: Data = Data("{}".utf8)
    var nextError: Error?

    func setJSON(_ json: String, status: Int = 200) {
        nextStatus = status
        nextJSON = Data(json.utf8)
        nextError = nil
    }

    func setRaw(_ data: Data, status: Int = 200) {
        nextStatus = status
        nextJSON = data
        nextError = nil
    }

    func setError(_ error: Error) {
        nextError = error
    }

    func send<Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        timeout: TimeInterval
    ) async throws -> Response {
        calls.append(Call(method: method, path: path, body: nil))
        if let nextError { throw nextError }
        return try JSONDecoder().decode(Response.self, from: nextJSON)
    }

    func send<Body: Encodable, Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        body: Body,
        timeout: TimeInterval
    ) async throws -> Response {
        let data = try JSONEncoder().encode(body)
        calls.append(Call(method: method, path: path, body: String(decoding: data, as: UTF8.self)))
        if let nextError { throw nextError }
        return try JSONDecoder().decode(Response.self, from: nextJSON)
    }

    func sendEmpty(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        timeout: TimeInterval
    ) async throws {
        calls.append(Call(method: method, path: path, body: nil))
        if let nextError { throw nextError }
        guard (200...299).contains(nextStatus) else {
            throw APIError.serverError(statusCode: nextStatus, message: "")
        }
        try PlacesResponseValidation.acceptEmptyBody(statusCode: nextStatus, data: nextJSON)
    }
}

struct PlacesCallsTests {
    @Test func buildsSafePathsAndRejectsTraversal() throws {
        #expect(try PlacesPath.place("studio") == "/api/places/studio")
        #expect(try PlacesPath.placePort("box", tunnelID: "t1") == "/api/places/box/ports/t1")
        #expect(try PlacesPath.sessionSuggestion(sessionID: "s1", suggestionID: "sg1") == "/api/sessions/s1/suggestions/sg1")

        #expect(throws: APIError.self) { try PlacesPath.place("../etc") }
        #expect(throws: APIError.self) { try PlacesPath.device("a/b") }
        #expect(throws: APIError.self) { try PlacesPath.guest("") }
        #expect(throws: APIError.self) { try PlacesPath.sessionMove("..") }
    }

    @Test func sendsExpectedRoutesAndGuardsDangerousCalls() async throws {
        let client = FakePlacesClient()

        await client.setJSON(#"{"places":[]}"#)
        _ = try await client.fetchPlaces()
        let first = await client.calls.last
        #expect(first == .init(method: "GET", path: "/api/places", body: nil))

        await client.setJSON(#"{"pairing_uri":"hypergravity://pair?invite=x","seconds":600,"kind":"mac","rights":"answer"}"#)
        let code = try await client.makePairingCode(kind: .mac, rights: .answer)
        #expect(code.rights == .answer)
        let pairCall = await client.calls.last
        #expect(pairCall?.method == "POST")
        #expect(pairCall?.path == "/api/pairing")
        #expect(pairCall?.body?.contains("\"kind\":\"mac\"") == true)
        #expect(pairCall?.body?.contains("\"rights\":\"answer\"") == true)

        await #expect(throws: APIError.self) {
            _ = try await client.makePairingCode(kind: .guest, rights: .look)
        }
        await #expect(throws: APIError.self) {
            _ = try await client.makePairingCode(kind: .mac, rights: .macOnly)
        }
        await #expect(throws: APIError.self) {
            _ = try await client.updateDeviceRights(id: "d1", DeviceRightsUpdate(rights: .guest))
        }
        await #expect(throws: APIError.self) {
            _ = try await client.installPlaceHelper(id: "box", confirmed: false)
        }
        await #expect(throws: APIError.self) {
            _ = try await client.moveSession(id: "s1", MoveSessionRequest(targetPlaceID: "box", confirm: false))
        }
        await #expect(throws: APIError.self) {
            _ = try await client.openPlacePort(placeID: "box", port: 80, helperPort: 8765)
        }
        await #expect(throws: APIError.self) {
            _ = try await client.openPlacePort(placeID: "box", port: 8765, helperPort: 8765)
        }

        await client.setJSON(#"{"id":"t1","port":5173,"local_url":"http://127.0.0.1:50001"}"#)
        let tunnel = try await client.openPlacePort(placeID: "box", port: 5173, helperPort: 8765)
        #expect(tunnel.localPort == 50001)
        let portCall = await client.calls.last
        #expect(portCall?.method == "POST")
        #expect(portCall?.path == "/api/places/box/ports")

        await client.setJSON(#"{"move_state":"moved","new_session_id":"s-fork","epoch":4}"#)
        let reclaimed = try await client.reclaimSession(id: "s1")
        #expect(reclaimed.newSessionID == "s-fork")
        let reclaimCall = await client.calls.last
        #expect(reclaimCall?.method == "POST")
        #expect(reclaimCall?.path == "/api/sessions/s1/move/reclaim")
        #expect(reclaimCall?.body?.contains("\"fork\":true") == true)

        await client.setJSON(#"{"id":"sg1","text":"Try this","status":"dismissed"}"#)
        let suggestion = try await client.decideSuggestion(sessionID: "s1", suggestionID: "sg1", action: .dismiss)
        #expect(suggestion.status == .dismissed)
        let sgCall = await client.calls.last
        #expect(sgCall?.method == "POST")
        #expect(sgCall?.path == "/api/sessions/s1/suggestions/sg1")
    }

    @Test func deleteCallsAcceptEmptyNullAndObjectRepliesAndRejectGarbage() async throws {
        let client = FakePlacesClient()

        await client.setRaw(Data(), status: 204)
        try await client.forgetPlace(id: "build-box")
        let forgetCall = await client.calls.last
        #expect(forgetCall == .init(method: "DELETE", path: "/api/places/build-box", body: nil))

        await client.setRaw(Data(), status: 200)
        try await client.closePlacePort(placeID: "build-box", tunnelID: "t1")
        let closeCall = await client.calls.last
        #expect(closeCall == .init(method: "DELETE", path: "/api/places/build-box/ports/t1", body: nil))

        await client.setRaw(Data("null".utf8), status: 200)
        try await client.revokeGuestLink(id: "g1")
        let revokeCall = await client.calls.last
        #expect(revokeCall == .init(method: "DELETE", path: "/api/guests/g1", body: nil))

        await client.setRaw(Data("{}".utf8), status: 200)
        try await client.revokeGuestLink(id: "g2")

        await client.setRaw(Data("broken".utf8), status: 200)
        await #expect(throws: APIError.self) {
            try await client.forgetPlace(id: "build-box")
        }

        await client.setRaw(Data("[]".utf8), status: 200)
        await #expect(throws: APIError.self) {
            try await client.closePlacePort(placeID: "build-box", tunnelID: "t1")
        }

        await client.setRaw(Data("{}".utf8), status: 404)
        await #expect(throws: APIError.self) {
            try await client.revokeGuestLink(id: "missing")
        }
    }

    @Test func olderHelperMissingRouteDegradesKindlyWhileResource404Throws() async throws {
        let client = FakePlacesClient()
        await client.setError(APIError.serverError(statusCode: 404, message: "Not Found"))

        let identity = try await client.fetchDeviceIdentityOrLegacy()
        #expect(identity.rights == .all)

        let places = try await client.fetchPlacesStatus()
        #expect(!places.isSupported)
        #expect(places.places.isEmpty)

        let guests = try await client.fetchGuestLinksStatus()
        #expect(!guests.isSupported)
        #expect(guests.links.isEmpty)

        await client.setError(APIError.serverError(statusCode: 404, message: "That session doesn’t exist."))
        await #expect(throws: APIError.self) {
            _ = try await client.fetchGuestLinksStatus()
        }
    }
}

// MARK: - Copy voice checks

struct PlacesCopyTests {
    @Test func draftCopyFollowsVoiceRules() {
        #expect(Copy.Places.waitingSuggestions(1) == "1 suggestion waiting for review")
        #expect(Copy.Places.waitingSuggestions(3) == "3 suggestions waiting for review")
        #expect(Copy.Places.showAll(200) == "Show all 200")

        let samples = [
            Copy.Places.title,
            Copy.Places.addPlace,
            Copy.Places.computersHeading,
            Copy.Places.pairedDevicesHeading,
            Copy.Places.thisDeviceHeading,
            Copy.Places.guestLinksHeading,
            Copy.Places.pairDevice,
            Copy.Places.emptyComputers,
            Copy.Places.thisMac,
            Copy.Places.local(on: .phone),
            Copy.Places.pairedMac,
            Copy.Places.ssh,
            Copy.Places.checkingComputer,
            Copy.Places.helperMissing,
            Copy.Places.offline,
            Copy.Places.sshTrustNote,
            Copy.Places.installConfirmTitle("build-box"),
            Copy.Places.installConfirmNote,
            Copy.Places.removeConfirmTitle("build-box"),
            Copy.Places.removeConfirmNote,
            Copy.Places.missingAgent(agent: "Codex", place: "build-box"),
            Copy.Places.rightsLookOnly,
            Copy.Places.rightsLookOnlyNote,
            Copy.Places.rightsAnswer,
            Copy.Places.rightsAnswerNote,
            Copy.Places.rightsAll,
            Copy.Places.rightsAllNote,
            Copy.Places.rightsUnknown,
            Copy.Places.rightsUnknownNote,
            Copy.Places.changeRightsOnMac,
            Copy.Places.moveToPlace,
            Copy.Places.move,
            Copy.Places.moveConfirmTitle("build-box"),
            Copy.Places.moveConfirmNote,
            Copy.Places.movingTo("build-box"),
            Copy.Places.moveBlockedSecrets([".env.prod"]),
            Copy.Places.moveMissingEnv(keys: ["OPENAI_API_KEY"], place: "build-box"),
            Copy.Places.moveDropped,
            Copy.Places.forkHere,
            Copy.Places.forkConfirmTitle,
            Copy.Places.forkConfirmNote,
            Copy.Places.portForwardError(port: 5173, place: "build-box"),
            Copy.Places.share,
            Copy.Places.ttlOneDay,
            Copy.Places.ttlSevenDays,
            Copy.Places.createLink,
            Copy.Places.revoke,
            Copy.Places.guestPrivacyNote,
            Copy.Places.expiresIn("6 days"),
            Copy.Places.waitingSuggestions(1),
            Copy.Places.guestSuggested("Sam"),
            Copy.Places.accept,
            Copy.Places.dismiss,
            Copy.Places.olderHelper,
            Copy.Places.placeSearch,
            Copy.Places.placeNoMatch,
            Copy.Places.remoteModelLabel(model: "Qwen3 32B", place: "Studio"),
            Copy.Places.showAll(200),
            Copy.Places.showFewer,
            Copy.Places.waitingForDevice,
            Copy.Places.pairingExpired,
        ]

        for text in samples {
            #expect(!text.isEmpty)
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("--"))
            #expect(!text.contains("!"))
            #expect(!text.contains("'"))
            #expect(!text.contains("\u{00B7}"))
            #expect(!text.contains("|"))
            #expect(!text.localizedCaseInsensitiveContains("please"))
            #expect(!text.localizedCaseInsensitiveContains("successfully"))
        }

        let phoneSamples = [
            Copy.Places.thisDeviceName(isPad: false),
            Copy.Places.thisDeviceName(isPad: true),
            Copy.Places.copyLink,
            Copy.Places.copied,
            Copy.Places.guestLabelPlaceholder,
            Copy.Places.revoking,
            Copy.Places.revokeAction,
            Copy.Places.revokeConfirmTitle,
            Copy.Places.revokeConfirmNote,
            Copy.Places.createdLinkTitle,
            Copy.Places.createdLinkNote,
            Copy.Places.creatingLink,
            Copy.Places.sharedSessionFallback,
            Copy.Places.moreActions,
            Copy.Places.sessionActionsLabel,
            Copy.Places.moveWorkingNote,
            Copy.Places.moveNoTargets,
            Copy.Places.moveNoProjectMatch,
            Copy.Places.moveNoRemote,
            Copy.Places.moveOptionsHeading,
            Copy.Places.moving,
            Copy.Places.forking,
            Copy.Places.switchPlaceInMove,
            Copy.Places.loadingPlaces,
            Copy.Places.loadingRights,
            Copy.Places.rightsLoadFailed,
            Copy.Places.placesManageOnMac,
            Copy.Places.cachedPlacesNote,
            Copy.Places.preflightHeading,
            Copy.Places.modelsHeading,
            Copy.Places.agentsHeading,
            Copy.Places.projectsHeading,
            Copy.Places.noModelsReported,
            Copy.Places.modelLoaded,
            Copy.Places.modelNotLoaded,
            Copy.Places.helperPrefix,
            Copy.Places.platformLabel,
            Copy.Places.hostLabel,
            Copy.Places.helperLabel,
            Copy.Places.pythonVersionLabel,
            Copy.Places.gitVersionLabel,
            Copy.Places.diskFreeLabel,
            Copy.Places.engineLabel,
            Copy.Places.enginePresent,
            Copy.Places.engineAbsent,
            Copy.Places.missingLabel,
            Copy.Places.acceptFailed,
            Copy.Places.dismissFailed,
            Copy.Places.revokeFailed,
            Copy.Places.moveFailed,
            Copy.Places.forkFailed,
            Copy.Places.accepting,
            Copy.Places.dismissing,
            Copy.Places.movedTo("Studio"),
            Copy.Places.readFullMessage,
            Copy.Places.suggestionTitle,
            Copy.Places.suggestionContinues,
            Copy.Places.done,
            Copy.Places.cancel,
            Copy.Places.tryAgain,
            Copy.Places.close,
        ]
        for text in phoneSamples {
            #expect(!text.isEmpty)
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("--"))
            #expect(!text.contains("!"))
            #expect(!text.contains("'"))
            #expect(!text.contains("\u{00B7}"))
            #expect(!text.contains("|"))
            #expect(!text.localizedCaseInsensitiveContains("please"))
            #expect(!text.localizedCaseInsensitiveContains("successfully"))
        }
    }
}

// MARK: - iPhone Places, missing routes, rights gating, and guest share decisions

struct PlacesPhoneStateTests {
    private let studio = PlaceInfo(
        id: "studio",
        name: "Studio",
        kind: .mac,
        state: .ready,
        route: "relay",
        os: "macOS",
        arch: "arm64",
        helperVersion: "2.0.0",
        models: [PlaceModel(id: "qwen-32b", name: "Qwen3 32B", loaded: true)],
        agents: [AgentInfo(id: "codex", name: "Codex", state: .ready)],
        preflight: PlacePreflight(
            os: "macOS",
            arch: "arm64",
            pythonVersion: "3.12.4",
            gitVersion: "2.45.0",
            freeDiskGB: 22.4,
            hasEngine: true
        ),
        projects: [
            PlaceProjectMatch(path: "/Users/sam/app", remote: "git@github.com:Sam/App.git", localPath: "/work/app"),
        ]
    )

    private let buildBox = PlaceInfo(
        id: "build-box",
        name: "build-box",
        kind: .ssh,
        state: .helperMissing,
        host: "build-box",
        os: "Linux",
        arch: "x86_64",
        helperVersion: "2.0.0",
        missing: ["Codex"],
        agents: [AgentInfo(id: "codex", name: "Codex", state: .missing)]
    )

    @Test func detectsMissingRoutesWithoutTreatingResource404AsUnsupported() {
        #expect(PlacesFeatureSupport.isUnsupportedRoute(APIError.serverError(statusCode: 404, message: "")))
        #expect(PlacesFeatureSupport.isUnsupportedRoute(APIError.serverError(statusCode: 404, message: "Not Found")))
        #expect(PlacesFeatureSupport.isUnsupportedRoute(APIError.serverError(statusCode: 405, message: "Method Not Allowed")))
        #expect(!PlacesFeatureSupport.isUnsupportedRoute(APIError.serverError(statusCode: 404, message: "That session doesn’t exist.")))
        #expect(!PlacesFeatureSupport.isUnsupportedRoute(APIError.forbidden("Not allowed.")))
        #expect(!PlacesFeatureSupport.isUnsupportedRoute(APIError.networkError("Offline")))
    }

    @Test func missingRoutesHideRemoteActionsAndKeepThisMac() {
        let links = [
            GuestLink(id: "g1", sessionID: "s1", sessionTitle: "Fix clash", expiresAt: "2027-01-01T00:00:00Z"),
        ]
        let suggestion = GuestSuggestion(id: "sg1", sessionID: "s1", label: "Sam", text: "Check retries")

        #expect(PlacesScreenState.effectiveRights(nil) == .unknown)
        #expect(!PlacesScreenState.showsEmptyComputers(support: .unknown, places: []))
        #expect(!PlacesScreenState.showsEmptyComputers(support: .unsupported, places: []))
        #expect(PlacesScreenState.showsEmptyComputers(support: .supported, places: []))
        #expect(!PlacesScreenState.showsEmptyComputers(support: .supported, places: [studio]))

        #expect(PlacesScreenState.showsOlderHelperNote(placesSupport: .unsupported, guestsSupport: .supported, deviceIdentityUnsupported: false))
        #expect(PlacesScreenState.showsOlderHelperNote(placesSupport: .supported, guestsSupport: .unsupported, deviceIdentityUnsupported: false))
        #expect(PlacesScreenState.showsOlderHelperNote(placesSupport: .supported, guestsSupport: .supported, deviceIdentityUnsupported: true))
        #expect(!PlacesScreenState.showsOlderHelperNote(placesSupport: .supported, guestsSupport: .supported, deviceIdentityUnsupported: false))

        let fallbackOnly = PlacesScreenState.orderedPlaces([], localModelName: "Qwen3 14B")
        #expect(fallbackOnly.count == 1)
        #expect(fallbackOnly[0].isLocal)
        #expect(PlacesScreenState.computerTrailing(for: fallbackOnly[0], localModelName: "Qwen3 14B") == "Here, Qwen3 14B")

        #expect(PlacesScreenState.visibleGuestLinks(links, support: .unknown).isEmpty)
        #expect(PlacesScreenState.visibleGuestLinks(links, support: .unsupported).isEmpty)
        #expect(!PlacesScreenState.showsGuestLinksSection(links: links, support: .unsupported))
        #expect(!PlacesScreenState.showsShareAction(guestsSupport: .unsupported, rights: .all))
        #expect(!PlacesScreenState.showsMoveAction(placesSupport: .unsupported, places: [studio], rights: .all))
        #expect(!PlacesScreenState.showsMoveAction(placesSupport: .supported, places: [], rights: .all))
        #expect(!WorkerPlaceSelection.shouldShowPlaces(support: .unsupported, places: [studio]))
        #expect(!WorkerPlaceSelection.shouldShowPlaces(support: .supported, places: fallbackOnly))
        #expect(GuestSuggestionState.pending(from: [suggestion], support: .unsupported).isEmpty)
        #expect(!GuestSuggestionState.canAccept(suggestion, rights: .all, isWritableHere: true, support: .unsupported))
        #expect(!GuestSuggestionState.canDismiss(suggestion, rights: .all, support: .unsupported))
        #expect(!GuestSuggestionState.showsRightsHint(suggestion, rights: .look, support: .unsupported))
    }

    @Test func gatesGuestLinksShareMoveForkAndSuggestionsByRights() {
        let active = GuestLink(id: "g1", sessionID: "s1", sessionTitle: "Fix clash", expiresAt: "2027-01-01T00:00:00Z")
        let revoked = GuestLink(id: "g2", sessionID: "s1", sessionTitle: "Old", expiresAt: "2027-01-01T00:00:00Z", revokedAt: "2026-12-25T00:00:00Z")
        #expect(PlacesScreenState.visibleGuestLinks([active, revoked], support: .supported).map(\.id) == ["g1"])
        #expect(PlacesScreenState.guestLinks(for: "s1", from: [active, revoked], support: .supported).map(\.id) == ["g1"])
        #expect(PlacesScreenState.guestLinks(for: "s2", from: [active, revoked], support: .supported).isEmpty)
        #expect(PlacesScreenState.showsGuestLinksSection(links: [revoked], support: .supported) == false)

        #expect(!PlacesScreenState.canRevokeGuestLink(active, rights: .unknown, support: .supported))
        #expect(!PlacesScreenState.canRevokeGuestLink(active, rights: .look, support: .supported))
        #expect(!PlacesScreenState.canRevokeGuestLink(active, rights: .answer, support: .supported))
        #expect(PlacesScreenState.canRevokeGuestLink(active, rights: .all, support: .supported))
        #expect(!PlacesScreenState.canRevokeGuestLink(revoked, rights: .all, support: .supported))
        #expect(!PlacesScreenState.canRevokeGuestLink(active, rights: .all, support: .unsupported))

        #expect(!PlacesScreenState.showsShareAction(guestsSupport: .supported, rights: .answer))
        #expect(PlacesScreenState.showsShareAction(guestsSupport: .supported, rights: .all))
        #expect(!PlacesScreenState.showsMoveAction(placesSupport: .supported, places: [studio], rights: .answer))
        #expect(PlacesScreenState.showsMoveAction(placesSupport: .supported, places: [studio], rights: .all))

        let awaiting = SessionMove(sessionID: "s1", heldBy: "local", targetID: "build-box", moveState: .awaitingFinalize)
        #expect(!PlacesScreenState.showsForkAction(move: awaiting, rights: .answer))
        #expect(PlacesScreenState.showsForkAction(move: awaiting, rights: .all))
        let idle = SessionMove(sessionID: "s1", heldBy: "local", moveState: .idle)
        #expect(!PlacesScreenState.showsForkAction(move: idle, rights: .all))

        let suggestion = GuestSuggestion(id: "sg1", sessionID: "s1", label: "Sam", text: "Check retries")
        #expect(!GuestSuggestionState.canAccept(suggestion, rights: .unknown, isWritableHere: true, support: .supported))
        #expect(!GuestSuggestionState.canDismiss(suggestion, rights: .unknown, support: .supported))
        #expect(GuestSuggestionState.showsRightsHint(suggestion, rights: .unknown, support: .supported))
        #expect(!GuestSuggestionState.canAccept(suggestion, rights: .look, isWritableHere: true, support: .supported))
        #expect(!GuestSuggestionState.canDismiss(suggestion, rights: .look, support: .supported))
        #expect(GuestSuggestionState.showsRightsHint(suggestion, rights: .look, support: .supported))
        #expect(!GuestSuggestionState.canAccept(suggestion, rights: .answer, isWritableHere: true, support: .supported))
        #expect(GuestSuggestionState.canDismiss(suggestion, rights: .answer, support: .supported))
        #expect(!GuestSuggestionState.showsRightsHint(suggestion, rights: .answer, support: .supported))
        #expect(GuestSuggestionState.canAccept(suggestion, rights: .all, isWritableHere: true, support: .supported))
        #expect(!GuestSuggestionState.canAccept(suggestion, rights: .all, isWritableHere: false, support: .supported))
        #expect(GuestSuggestionState.canDismiss(suggestion, rights: .all, support: .supported))
    }

    @Test func buildsSubtitlesFactsWorkerSelectionMoveTargetsAndOfflineFlag() {
        #expect(PlacesScreenState.computerSubtitle(for: studio) == "Qwen3 32B loaded, Codex ready")
        #expect(PlacesScreenState.computerSubtitle(for: buildBox) == "Hypergravity 2.0.0, Codex missing")

        #expect(PlacesScreenState.showsOfflinePlaces(hasIssue: true, isConnected: false, cachedPlaces: [studio]))
        #expect(!PlacesScreenState.showsOfflinePlaces(hasIssue: true, isConnected: false, cachedPlaces: []))
        #expect(!PlacesScreenState.showsOfflinePlaces(hasIssue: true, isConnected: true, cachedPlaces: [studio]))

        let facts = PlaceDetailFacts.rows(for: studio)
        #expect(facts.contains { $0.title == Copy.Places.platformLabel && $0.value == "macOS arm64" })
        #expect(facts.contains { $0.title == Copy.Places.helperLabel && $0.value == "2.0.0" })
        #expect(facts.contains { $0.title == Copy.Places.pythonVersionLabel && $0.value == "3.12.4" })
        #expect(facts.contains { $0.title == Copy.Places.gitVersionLabel && $0.value == "2.45.0" })
        #expect(facts.contains { $0.title == Copy.Places.diskFreeLabel && $0.value == "22.4 GB" })
        #expect(facts.contains { $0.title == Copy.Places.engineLabel && $0.value == Copy.Places.enginePresent })

        let sshFacts = PlaceDetailFacts.rows(for: buildBox)
        #expect(sshFacts.contains { $0.title == Copy.Places.hostLabel && $0.value == "build-box" })
        #expect(sshFacts.contains { $0.title == Copy.Places.missingLabel && $0.value == "Codex" })

        let ordered = PlacesScreenState.orderedPlaces([studio, buildBox])
        #expect(ordered.map(\.id) == [PlaceInfo.localID, "studio", "build-box"])
        #expect(PlacesScreenState.availableMoveTargets(from: ordered, currentPlaceID: nil).map(\.id) == ["studio", "build-box"])
        #expect(PlacesScreenState.availableMoveTargets(from: ordered, currentPlaceID: "studio").map(\.id) == [PlaceInfo.localID, "build-box"])
        #expect(PlacesScreenState.matchingProject(workspacePath: "/other", remote: "https://GITHUB.COM/Sam/App/", on: studio)?.localPath == "/work/app")

        #expect(PlacesScreenState.matchesSessionPlace(currentPlaceID: nil, requestedPlaceID: nil))
        #expect(PlacesScreenState.matchesSessionPlace(currentPlaceID: nil, requestedPlaceID: PlaceInfo.localID))
        #expect(!PlacesScreenState.matchesSessionPlace(currentPlaceID: nil, requestedPlaceID: "studio"))
        #expect(!PlacesScreenState.matchesSessionPlace(currentPlaceID: "studio", requestedPlaceID: "build-box"))

        #expect(WorkerPlaceSelection.shouldShowPlaces(support: .supported, places: ordered))
        #expect(WorkerPlaceSelection.resolvedSelectedPlaceID(requested: nil, worker: Worker(modelID: "q"), places: ordered) == PlaceInfo.localID)
        #expect(WorkerPlaceSelection.resolvedSelectedPlaceID(requested: nil, worker: Worker(agentID: "codex", modelID: "default", placeID: "studio"), places: ordered) == "studio")
        #expect(WorkerPlaceSelection.resolvedSelectedPlaceID(requested: "build-box", worker: nil, places: ordered) == "build-box")
        #expect(WorkerPlaceSelection.canPickPlace(studio, currentWorker: nil, isWorking: false))
        #expect(!WorkerPlaceSelection.canPickPlace(buildBox, currentWorker: nil, isWorking: false))
        #expect(!WorkerPlaceSelection.canPickPlace(studio, currentWorker: Worker(modelID: "q"), isWorking: true))
        #expect(WorkerPlaceSelection.canPickPlace(studio, currentWorker: Worker(agentID: "codex", modelID: "default", placeID: "studio"), isWorking: true))

        let remoteModelWorker = WorkerPlaceSelection.remoteModelWorker(model: studio.models[0], on: studio)
        #expect(remoteModelWorker == Worker(agentID: Worker.local, modelID: "qwen-32b", placeID: "studio"))
        let remoteAgentWorker = WorkerPlaceSelection.remoteAgentWorker(agent: studio.agents[0], modelID: "default", on: studio)
        #expect(remoteAgentWorker == Worker(agentID: "codex", modelID: "default", placeID: "studio"))
    }

    @Test func detectsOverflowingSuggestionsAndSeparatesMoveBannerStates() {
        #expect(!GuestSuggestionState.needsFullView("Check retries"))
        #expect(!GuestSuggestionState.needsFullView("1\n2\n3\n4"))
        #expect(GuestSuggestionState.needsFullView("1\n2\n3\n4\n5"))
        #expect(GuestSuggestionState.needsFullView(String(repeating: "a", count: GuestSuggestion.maxTextLength)))

        let awaiting = SessionMove(sessionID: "s1", heldBy: "local", targetID: "studio", targetName: "Studio", moveState: .awaitingFinalize)
        let awaitingBanner = MoveBannerState.from(move: awaiting, rights: .all, places: [studio])
        #expect(awaitingBanner.headline == Copy.Places.movingTo("Studio"))
        #expect(awaitingBanner.showsSpinner)
        #expect(!awaitingBanner.isDropped)
        #expect(awaitingBanner.showsFork)

        let dropped = SessionMove(
            sessionID: "s1",
            heldBy: "local",
            targetID: "studio",
            targetName: "Studio",
            moveState: .awaitingFinalize,
            detail: "Connection dropped waiting for target."
        )
        let droppedBanner = MoveBannerState.from(move: dropped, rights: .all, places: [studio])
        #expect(droppedBanner.headline == Copy.Places.moveDropped)
        #expect(!droppedBanner.showsSpinner)
        #expect(droppedBanner.isDropped)
        #expect(droppedBanner.showsFork)

        let committed = SessionMove(sessionID: "s1", heldBy: "studio", targetID: "studio", targetName: "Studio", moveState: .committed)
        let committedBanner = MoveBannerState.from(move: committed, rights: .all, places: [studio])
        #expect(committedBanner.headline == Copy.Places.movedTo("Studio"))
        #expect(!committedBanner.showsSpinner)
        #expect(!committedBanner.isDropped)

        let moved = SessionMove(sessionID: "s1", heldBy: "studio", moveState: .moved)
        let movedBanner = MoveBannerState.from(move: moved, rights: .answer, places: [studio])
        #expect(movedBanner.headline == Copy.Places.movedTo("Studio"))
        #expect(!movedBanner.showsFork)

        let idleBanner = MoveBannerState.from(move: SessionMove(moveState: .idle), rights: .all)
        #expect(idleBanner.headline == nil)
        #expect(!idleBanner.showsFork)
    }

    @Test func gatesWorkerPickerPlaceSwitchRemoteRunsAndMoveHelpers() {
        let localIdle = Worker(modelID: "q")
        #expect(WorkerPlaceSelection.canPickPlace(studio, currentWorker: localIdle, isWorking: false, allowsPlaceSwitch: true))
        #expect(!WorkerPlaceSelection.canPickPlace(studio, currentWorker: localIdle, isWorking: false, allowsPlaceSwitch: false))

        let codexRemote = Worker(agentID: "codex", modelID: "default", placeID: "studio")
        let claude = AgentInfo(id: "claude", name: "Claude", state: .ready)
        #expect(!WorkerPlaceSelection.canPickRemoteModel(on: studio, currentWorker: codexRemote, isWorking: true))
        #expect(!WorkerPlaceSelection.canPickRemoteAgent(claude, on: studio, currentWorker: codexRemote, isWorking: true))
        #expect(WorkerPlaceSelection.canPickRemoteAgent(studio.agents[0], on: studio, currentWorker: codexRemote, isWorking: true))

        let localRemote = Worker(agentID: Worker.local, modelID: "qwen-32b", placeID: "studio")
        #expect(WorkerPlaceSelection.canPickRemoteModel(on: studio, currentWorker: localRemote, isWorking: true))
        #expect(!WorkerPlaceSelection.canPickRemoteAgent(studio.agents[0], on: studio, currentWorker: localRemote, isWorking: true))

        let localSummary = SessionSummary(
            id: "s-local",
            title: "Local",
            workspacePath: "/app",
            modelID: "q",
            createdAt: "",
            updatedAt: ""
        )
        #expect(!PlacesScreenState.allowsSessionWorkerUpdate(explicitPlaceID: nil, knownSession: localSummary, requestedPlaceID: "studio"))
        #expect(PlacesScreenState.allowsSessionWorkerUpdate(explicitPlaceID: nil, knownSession: nil, requestedPlaceID: "studio"))
        #expect(!PlacesScreenState.allowsSessionWorkerUpdate(explicitPlaceID: "studio", knownSession: nil, requestedPlaceID: "build-box"))
        #expect(PlacesScreenState.allowsSessionWorkerUpdate(explicitPlaceID: "studio", knownSession: nil, requestedPlaceID: "studio"))

        #expect(!PlacesScreenState.showsMoveAction(placesSupport: .supported, places: [studio], rights: .all, isWritableHere: false))
        let ordered = PlacesScreenState.orderedPlaces([studio, buildBox])
        #expect(PlacesScreenState.availableMoveTargets(from: ordered, currentPlaceID: nil, heldBy: "studio").map(\.id) == [PlaceInfo.localID, "build-box"])

        let snapshot = ProjectReposSnapshot(
            path: "/Users/sam/app",
            repos: [ProjectRepo(id: "r1", path: "/Users/sam/app/", remote: "https://GITHUB.COM/Sam/App/")],
            hasMultiRepoSupport: true
        )
        let remote = PlacesScreenState.sessionRemote(from: snapshot, workspacePath: "/Users/sam/app")
        #expect(remote == "https://GITHUB.COM/Sam/App/")
        #expect(PlacesScreenState.moveTargetNote(workspacePath: "/other", remote: remote, on: studio) == "/work/app")
        #expect(PlacesScreenState.moveTargetNote(workspacePath: "/other", remote: "https://github.com/other/repo", on: studio) == Copy.Places.moveNoProjectMatch)
        #expect(PlacesScreenState.moveTargetNote(workspacePath: "/other", remote: nil, on: studio) == Copy.Places.moveNoRemote)

        let envReply = MoveSessionResponse(
            sessionID: "s1",
            moveID: "m1",
            moveState: .moved,
            heldBy: "studio",
            targetName: "Studio",
            epoch: 2,
            missingEnvKeys: ["OPENAI_API_KEY"]
        )
        #expect(PlacesScreenState.shouldKeepMoveSheetOpen(for: envReply))
        #expect(!PlacesScreenState.shouldKeepMoveSheetOpen(for: MoveSessionResponse(sessionID: "s1", moveState: .moved, heldBy: "studio")))

        let savedMove = PlacesScreenState.moveFromResponse(envReply, fallbackSessionID: "s1", fallbackTargetID: "studio")
        let bareDetail = SessionMove(sessionID: "s1", heldBy: "studio", targetID: "studio", targetName: "Studio", epoch: 2, moveID: "m1", moveState: .moved)
        #expect(PlacesScreenState.mergedMove(detailMove: bareDetail, lastMoveResponse: savedMove)?.missingEnvKeys == ["OPENAI_API_KEY"])
        #expect(PlacesScreenState.mergedMove(detailMove: nil, lastMoveResponse: savedMove) == nil)

        let customPlace = PlaceInfo(
            id: "studio",
            name: "Studio",
            kind: .mac,
            state: .ready,
            agents: [AgentInfo(id: "acp-custom", name: "Custom Helper", state: .ready)]
        )
        #expect(
            PlacesScreenState.remoteAgentName(
                worker: Worker(agentID: "acp-custom", modelID: "default", placeID: "studio"),
                agents: [],
                place: customPlace
            ) == "Custom Helper, Studio"
        )
        #expect(
            PlacesScreenState.remoteAgentName(
                worker: Worker(agentID: "acp-custom", modelID: "default", placeID: "studio"),
                agents: [],
                place: nil,
                placeName: "Studio"
            ) == "acp-custom, Studio"
        )
    }
}
