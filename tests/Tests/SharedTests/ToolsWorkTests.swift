import Foundation
import Testing
@testable import Shared

struct ToolsWorkTests {
    // MARK: - Decoding GET /api/tools and details

    @Test func decodesSnapshotFromContractExampleAndRoundTrips() throws {
        let snapshot = try Made.decode(ToolsSnapshot.self, [
            "is_looking": false,
            "web": [
                "enabled": false,
                "provider": "duckduckgo",
                "custom_url": NSNull(),
                "has_secret": false,
                "allowed_domains": [],
                "blocked_domains": [],
            ],
            "servers": [[
                "id": "srv_linear",
                "name": "Linear",
                "transport": "http",
                "enabled": true,
                "state": "ready",
                "line": "Ready, 6 tools, global",
                "last_error": NSNull(),
                "url": "https://mcp.linear.app/mcp",
                "command": NSNull(),
                "auth_kind": "oauth",
                "has_secret": true,
                "sign_in_on": ["mac"],
                "sign_in": NSNull(),
                "scope": "global",
                "projects": [],
                "timeout_seconds": 30,
                "tool_count": 6,
                "too_many_tools": false,
                "schema_changed_count": 0,
                "process": NSNull(),
                "agent_support": ["local": true, "claude": true, "codex": true, "antigravity": true],
            ]],
            "skills": [[
                "id": "sk_8f2a1b",
                "name": "swift-checks",
                "description": "Runs Swift package tests and formats failure output",
                "source": "project",
                "path": "/work/harbor/.claude/skills/swift-checks",
                "enabled": true,
                "is_hidden": false,
                "shadowed_by": NSNull(),
                "scope": "project",
                "projects": ["/work/harbor"],
                "script_count": 2,
                "cues": ["commands"],
                "has_unseen": false,
            ]],
            "skill_folders": [[
                "path": "/Users/me/.claude/skills",
                "name": "Claude Code",
                "kind": "agent",
                "skill_count": 2,
            ]],
        ])

        #expect(!snapshot.isLooking)
        #expect(!snapshot.needsPolling)
        #expect(snapshot.summaryLine == "Web off, 1 server, 1 skill")
        #expect(snapshot.web.provider == .duckDuckGo)
        #expect(snapshot.web.domainsSummary == "None yet")
        #expect(snapshot.servers.count == 1)
        #expect(snapshot.servers[0].state == .ready)
        #expect(snapshot.servers[0].mark == .ready)
        #expect(snapshot.servers[0].agentSupport?.coverageLine == "Used by 4 of 4 agents")
        #expect(snapshot.skills[0].cues == [.commands])
        #expect(snapshot.skills[0].rowNote == "2 scripts, mentions commands, project")
        #expect(snapshot.skillFolders[0].name == "Claude Code")
        #expect(try JSONDecoder().decode(ToolsSnapshot.self, from: JSONEncoder().encode(snapshot)) == snapshot)
    }

    @Test func decodesServerAndSkillDetailsKindly() throws {
        let server = try Made.decode(ToolServer.self, [
            "id": "srv_pg",
            "name": "Postgres",
            "transport": "stdio",
            "enabled": true,
            "state": "quantum_ready",
            "command": "npx",
            "args": ["-y", "pg-mcp"],
            "env_keys": ["PGHOST", ""],
            "scope": "project",
            "projects": ["/work/harbor"],
            "timeout_seconds": 0,
            "process": ["pid": 421, "rss": 8_388_608, "started_at": "2026-12-26T00:10:00Z"],
            "agent_support": ["local": true, "claude": true, "codex": false, "antigravity": true],
            "tools": [
                [
                    "name": "query",
                    "description": "Runs SQL",
                    "mode": "turbo",
                    "schema_hash": "abc123",
                    "schema_changed": true,
                    "annotations": ["read_only_hint": true],
                ],
                ["description": "Missing name is dropped"],
            ],
        ])
        #expect(server.state == .unknown)
        #expect(server.timeoutSeconds == 30)
        #expect(server.envKeys == ["PGHOST"])
        #expect(server.process?.pid == 421)
        #expect(server.toolCount == 1)
        #expect(server.tools.count == 1)
        // Unknown trust policy stays fail-safe at ask.
        #expect(server.tools[0].mode == .ask)
        #expect(server.tools[0].schemaChanged)
        #expect(server.tools[0].isReadOnlyClaimed)
        #expect(server.schemaChangedCount == 1)
        #expect(server.agentSupport?.coverageLine == "Used by 3 of 4 agents")

        let readyChanged = try Made.decode(ToolServer.self, [
            "id": "srv_changed",
            "name": "Changed",
            "state": "ready",
            "tools": [["name": "query", "schema_changed": true]],
        ])
        #expect(readyChanged.schemaChangedCount == 1)
        #expect(readyChanged.isNeedsAttention)
        #expect(ToolsList.sortServers([ToolServer(id: "srv_clean", name: "Alpha", state: .ready), readyChanged]).map(\.id) == ["srv_changed", "srv_clean"])

        let skill = try Made.decode(ToolSkill.self, [
            "id": "sk_1",
            "name": "release-notes",
            "source": "future_agent",
            "path": "/Users/me/.claude/skills/release-notes",
            "cues": ["network", "unknown_cue", 99, NSNull()],
            "scripts": ["build.sh", "check.sh"],
            "allowed_tools": ["read_file", ""],
            "body": "# Release notes",
            "file_count": 3,
            "size_bytes": 1200,
            "has_unseen": true,
        ])
        #expect(skill.source == .unknown)
        #expect(skill.cues == [.network])
        #expect(skill.scriptCount == 2)
        #expect(skill.allowedTools == ["read_file"])
        #expect(skill.body == "# Release notes")
        #expect(skill.hasUnseen)
    }

    @Test func malformedSnapshotAndMissingFieldsDecodeWithoutFailing() throws {
        let empty = try Made.decode(ToolsSnapshot.self, [:])
        #expect(empty == ToolsSnapshot())

        let noisy = try Made.decode(ToolsSnapshot.self, [
            "web": "broken",
            "servers": [["name": "No ID"], ["id": "s1", "enabled": false]],
            "skills": [42, ["id": "k1", "is_hidden": true]],
            "skill_folders": [NSNull(), ["path": "/Users/me/.codex/skills"]],
        ])
        #expect(noisy.web == ToolsWeb())
        #expect(noisy.servers.count == 1)
        #expect(noisy.servers[0].state == .off)
        #expect(noisy.skills.count == 1)
        #expect(noisy.skills[0].rowNote == "0 scripts, hidden")
        #expect(noisy.skillFolders.count == 1)
        #expect(noisy.skillFolders[0].name == "~/.codex/skills")
        let unnamedFolders = try [
            Made.decode(SkillFolder.self, ["path": "/Users/me/.claude/skills"]),
            Made.decode(SkillFolder.self, ["path": "/Users/me/.codex/skills"]),
        ]
        #expect(ToolsList.skillFoldersSummary(unnamedFolders) == "Looked in ~/.claude/skills and ~/.codex/skills.")
    }

    // MARK: - Work.outside_read (shared with s4)

    @Test func workDecodesOutsideReadKindlyAndBuildsNotice() throws {
        let clean = try Made.work("ready", "checked", "34 checks passed")
        #expect(clean.outsideRead.isEmpty)
        #expect(ToolsText.outsideReadNotice(for: clean) == nil)

        let tainted = try Made.work("needs_you", "approval", "Waiting", [
            "outside_read": ["https://docs.rs/tokio", "", "  ", 42, NSNull(), "github.com/org/repo#12"],
        ])
        #expect(tainted.outsideRead == ["https://docs.rs/tokio", "github.com/org/repo#12"])
        #expect(ToolsText.outsideReadNotice(for: tainted) == "Read outside text from docs.rs and 1 more. New commands and sends ask first, even in Auto.")
        #expect(try JSONDecoder().decode(Work.self, from: JSONEncoder().encode(tainted)) == tainted)

        let duplicateHost = try Made.work("needs_you", "approval", "Waiting", [
            "outside_read": ["https://docs.rs/tokio", "https://DOCS.RS/serde"],
        ])
        #expect(ToolsText.outsideReadNotice(for: duplicateHost) == "Read outside text from docs.rs. New commands and sends ask first, even in Auto.")
    }

    // MARK: - Filtering, sorting, and capping at 8

    @Test func sortsServersAttentionFirstThenInProgressThenReadyThenOff() {
        let ordered = ToolsList.sortServers([
            ToolServer(id: "off", name: "Postgres", transport: .stdio, enabled: false, state: .off),
            ToolServer(id: "ready", name: "Linear", state: .ready),
            ToolServer(id: "stop", name: "Alpha", enabled: false, state: .stopped),
            ToolServer(id: "conn", name: "Docs", state: .connecting),
            ToolServer(id: "auth", name: "GitHub", state: .signInNeeded),
            ToolServer(id: "fail", name: "Build", state: .failed),
            ToolServer(id: "many", name: "Tools", state: .tooManyTools),
            ToolServer(id: "drift", name: "Changed", state: .ready, schemaChangedCount: 1),
        ])
        #expect(ordered.map(\.id) == ["fail", "drift", "auth", "many", "conn", "ready", "stop", "off"])
        #expect(ToolsList.serversTrailing([ToolServer(id: "s1", state: .tooManyTools)]) == "1 needs attention")
        #expect(ToolsList.serversTrailing([ToolServer(id: "s1", state: .connecting)]) == "1 connecting")
        #expect(ToolsList.serversTrailing([ToolServer(id: "s1", state: .signingIn)]) == "1 waiting for sign-in")
        #expect(ToolsList.serversTrailing([ToolServer(id: "s1", state: .unknown)]) == "1 unknown")
        #expect(ToolsList.serversTrailing([ToolServer(id: "a", state: .ready), ToolServer(id: "b", state: .tooManyTools)]) == "1 active, 1 needs attention")
        #expect(ToolsList.serversTrailing([ToolServer(id: "s1", state: .ready, schemaChangedCount: 1)]) == "1 needs attention")
        #expect(ToolsList.serversTrailing([ToolServer(id: "a", state: .signInNeeded), ToolServer(id: "b", state: .signInNeeded)]) == "2 need sign-in")
    }

    @Test func filtersServersAndSkillsAndCapsAtEightUnlessSearching() {
        let servers = (1...200).map { index in
            ToolServer(
                id: "srv_\(index)",
                name: "Server \(String(format: "%03d", index))",
                state: index == 200 ? .failed : .ready,
                url: index == 7 ? "https://mcp.linear.app/mcp" : "https://example.com/\(index)"
            )
        }
        let skills = (1...10).map { index in
            ToolSkill(
                id: "sk_\(index)",
                name: "skill-\(String(format: "%02d", index))",
                description: index == 9 ? "Formats Swift code" : "Helper",
                source: index == 10 ? .project : .claude,
                isHidden: index == 10
            )
        }
        let snapshot = ToolsSnapshot(servers: servers, skills: skills)

        let capped = ToolsOverview.make(snapshot: snapshot, device: .phone)
        #expect(capped.showsSearch)
        #expect(capped.servers.items.count == 8)
        #expect(capped.servers.items[0].id == "srv_200")
        #expect(capped.servers.hiddenCount == 192)
        #expect(capped.servers.showsToggle)
        #expect(capped.servers.toggleTitle == "Show all 200")
        #expect(capped.skills.items.count == 8)
        #expect(capped.skills.toggleTitle == "Show all 10")
        // Hidden project skill sorts behind active Claude Code skills.
        #expect(capped.skills.items.allSatisfy { $0.isActive })

        let expanded = ToolsOverview.make(snapshot: snapshot, serversExpanded: true, skillsExpanded: true, device: .mac)
        #expect(expanded.servers.items.count == 200)
        #expect(expanded.servers.toggleTitle == "Show fewer")
        #expect(expanded.skills.items.count == 10)

        let searched = ToolsOverview.make(snapshot: snapshot, query: "linear", device: .phone)
        #expect(searched.servers.items.map(\.id) == ["srv_7"])
        #expect(!searched.servers.showsToggle)
        #expect(searched.skillsState == .noMatch)

        let skillSearch = ToolsOverview.make(snapshot: snapshot, query: "formats swift", device: .phone)
        #expect(skillSearch.skills.items.map(\.id) == ["sk_9"])
        #expect(skillSearch.serversState == .noMatch)
    }

    // MARK: - All nine states

    @Test func coversEmptyLookingUnreachableOneAndErrorStates() {
        let empty = ToolsOverview.make(snapshot: ToolsSnapshot(), device: .mac)
        #expect(empty.serversState == .empty)
        #expect(empty.skillsState == .empty)
        #expect(empty.serversEmptyLine == "No MCP servers added yet.")
        #expect(empty.primaryAction == .addServer(isFilled: true, isRemoteOnly: false))
        #expect(empty.showsAddFolder)
        #expect(empty.showsSearch)

        let looking = ToolsOverview.make(snapshot: ToolsSnapshot(isLooking: true), hasLoaded: false, device: .phone)
        #expect(looking.isLooking)
        #expect(looking.lookingLine == "Checking servers and skills")
        #expect(looking.serversState == .looking)
        #expect(looking.primaryAction == .addServer(isFilled: false, isRemoteOnly: true))
        #expect(!looking.showsAddFolder)
        #expect(!looking.showsSearch)

        let neverLoadedUnreachable = ToolsOverview.make(
            snapshot: ToolsSnapshot(),
            hasLoaded: false,
            isReachable: false,
            device: .phone
        )
        #expect(neverLoadedUnreachable.serversState == .unreachable)
        #expect(neverLoadedUnreachable.skillsState == .unreachable)
        #expect(!neverLoadedUnreachable.cachedRowsDimmed)
        #expect(neverLoadedUnreachable.primaryAction == .tryAgain)

        let cached = ToolsSnapshot(
            servers: [ToolServer(id: "s1", name: "Linear", state: .ready, toolCount: 6)],
            skills: [ToolSkill(id: "k1", name: "swift-checks")]
        )
        let unreachable = ToolsOverview.make(snapshot: cached, hasLoaded: true, isReachable: false, device: .phone)
        #expect(unreachable.cachedRowsDimmed)
        #expect(unreachable.isReadOnly)
        #expect(unreachable.primaryAction == .tryAgain)
        #expect(!unreachable.capabilities.canToggleWeb)
        #expect(!unreachable.capabilities.canEditRemoteHTTPSServer)

        let one = ToolsOverview.make(snapshot: cached, device: .phone)
        #expect(one.servers.items.count == 1)
        #expect(!one.servers.showsToggle)
        #expect(!one.skills.showsToggle)
        #expect(!one.showsSearch)
        #expect(one.serversTrailing == "1 active")
        #expect(one.skillsTrailing == "1 on")

        let failedSnapshot = ToolsSnapshot(servers: [
            ToolServer(id: "gh", name: "GitHub", state: .failed, lastError: "GitHub couldn’t start. Other servers still work."),
        ])
        let errored = ToolsOverview.make(
            snapshot: failedSnapshot,
            problem: "Couldn’t save web settings.",
            device: .mac
        )
        #expect(errored.topProblem == "Couldn’t save web settings.")
        #expect(errored.servers.items[0].rowProblem == "GitHub couldn’t start. Other servers still work.")
        #expect(errored.servers.items[0].offersRetry)
    }

    @Test func coversLongNamesLargeTextAndPhoneCapabilities() throws {
        let short = ToolsText.taintedApprovalLine(
            source: "https://docs.rs/tokio/latest",
            action: "Waiting to run `npm test`"
        )
        #expect(short == "After reading docs.rs: waiting to run `npm test`")

        let longHost = ToolsText.taintedApprovalLine(
            source: "https://very-long-subdomain.example-company-domain.co.uk/docs/api",
            action: "Waiting to run `npm test --workspace=core --coverage`"
        )
        #expect(longHost.count <= 60)
        #expect(longHost.contains("domain.co.uk"))
        #expect(longHost.contains("npm"))

        let deleteLine = ToolsText.taintedApprovalLine(
            source: "https://docs.rs/tokio/latest",
            action: "Deletes 14 files in dist"
        )
        #expect(deleteLine == "After reading docs.rs: deletes 14 files in dist")
        #expect(ToolsText.taintedApprovalLine(source: "https://docs.rs/tokio", action: "") == "After reading docs.rs")
        #expect(ToolsText.taintedApprovalLine(source: "https://docs.rs/tokio", action: "GitHub issue #12") == "After reading docs.rs: GitHub issue #12")

        let largeText = ToolsOverview.make(snapshot: ToolsSnapshot(), device: .phone, isAccessibilitySize: true)
        #expect(largeText.overviewTitleLineLimit == 1)
        #expect(largeText.detailTitleLineLimit == 3)
        #expect(largeText.stacksControls)
        #expect(largeText.addServerLineLimit == 3)

        let phone = ToolsCapabilities.forDevice(.phone)
        #expect(phone.canToggleWeb)
        #expect(phone.canEditRemoteHTTPSServer)
        #expect(phone.canSaveHeaderSecret)
        #expect(!phone.canAddStdioServer)
        #expect(!phone.canEditStdioServer)
        #expect(!phone.canSaveEnvSecret)
        #expect(!phone.canSignInOAuth)
        #expect(!phone.canManageSkillFolders)
        #expect(!phone.canRevealSkillInFinder)
        #expect(phone.macOnlyNote == "Finish on your Mac.")
        #expect(ToolsCapabilities.isAllowedServerURL("https://mcp.linear.app/mcp", on: .phone))
        #expect(!ToolsCapabilities.isAllowedServerURL("https://127.0.0.1:8443/mcp", on: .phone))
        #expect(!ToolsCapabilities.isAllowedServerURL("https://localhost/mcp", on: .phone))
        #expect(!ToolsCapabilities.isAllowedServerURL("https://[::1]/mcp", on: .phone))
        #expect(!ToolsCapabilities.isAllowedServerURL("https://192.168.1.10/mcp", on: .phone))
        #expect(!ToolsCapabilities.isAllowedServerURL("https://10.0.0.1/mcp", on: .phone))
        #expect(!ToolsCapabilities.isAllowedServerURL("https://172.16.0.1/mcp", on: .phone))
        #expect(!ToolsCapabilities.isAllowedServerURL("https://169.254.169.254/latest", on: .phone))
        #expect(!ToolsCapabilities.isAllowedServerURL("https://224.0.0.1/mcp", on: .phone))
        #expect(!ToolsCapabilities.isAllowedServerURL("https://0.0.0.0/mcp", on: .phone))
        #expect(!ToolsCapabilities.isAllowedServerURL("https://[::ffff:127.0.0.1]/mcp", on: .phone))
        #expect(!ToolsCapabilities.isAllowedServerURL("https://[fe80::1]/mcp", on: .phone))
        #expect(!ToolsCapabilities.isAllowedServerURL("https://[fc00::1]/mcp", on: .phone))
        #expect(!ToolsCapabilities.isAllowedServerURL("https://[ff02::1]/mcp", on: .phone))
        #expect(!ToolsCapabilities.isAllowedServerURL("https://printer.local/mcp", on: .phone))
        #expect(ToolsCapabilities.isAllowedServerURL("https://172.15.255.255/mcp", on: .phone))
        #expect(ToolsCapabilities.isAllowedServerURL("https://172.32.0.1/mcp", on: .phone))
        #expect(!ToolsCapabilities.isAllowedServerURL("http://127.0.0.1:8080/mcp", on: .phone))
        #expect(ToolsCapabilities.isAllowedServerURL("http://127.0.0.1:8080/mcp", on: .mac))
        #expect(ToolsCapabilities.isAllowedServerURL("http://[::1]:8080/mcp", on: .mac))
        #expect(!ToolsCapabilities.isAllowedServerURL("http://example.com/mcp", on: .mac))

        let unknownTransport = try Made.decode(ToolServer.self, ["id": "srv_new", "transport": "unix_socket"])
        let missingTransport = try Made.decode(ToolServer.self, ["id": "srv_missing"])
        for server in [unknownTransport, missingTransport] {
            #expect(server.transport == .unknown)
            #expect(server.isMacOnly)
            #expect(!phone.canEdit(server))
            #expect(!phone.canSaveSecret(for: server))
        }

        let oauth = ToolServer(id: "lin", authKind: .oauth, signInOn: ["mac"])
        #expect(!phone.canSignIn(oauth, on: .phone))
        #expect(ToolsCapabilities.forDevice(.mac).canSignIn(oauth, on: .mac))

        #expect(!ToolsWeb.originChanged(from: "https://search.example.com/a", to: "https://SEARCH.example.com:443/b"))
        #expect(ToolsWeb.originChanged(from: "https://search.example.com/a", to: "https://other.example.com/a"))
        #expect(ToolsWeb.originChanged(from: "https://search.example.com/a", to: "http://search.example.com/a"))
        #expect(!ToolsWeb.originChanged(from: nil, to: "https://search.example.com/a"))
    }
}
