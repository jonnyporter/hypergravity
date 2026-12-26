import Foundation
import Testing
@testable import Shared

private struct WidgetTestCredentialsReader: WidgetConnectionReading {
    let credentials: WidgetConnectionCredentials?
    func load() -> WidgetConnectionCredentials? { credentials }
}

private struct WidgetFailingTransport: WidgetTransport {
    let error: WidgetClientError
    func send(
        method: String,
        path: String,
        body: Data?,
        credentials: WidgetConnectionCredentials,
        timeout: TimeInterval
    ) async throws -> WidgetHTTPResponse {
        throw error
    }
}

private func makeInitialSnapshot(updatedAt: TimeInterval = 1_798_233_240) -> GlanceSnapshot {
    GlanceSnapshot(
        updatedAt: updatedAt,
        lastFailedAt: 1_798_233_900,
        counts: GlanceCounts(needsYou: 2, working: 1, ready: 1),
        phase: .needsYou,
        startedAt: 1_798_233_192,
        top: GlanceTopSession(
            sessionID: "s-top",
            title: "Fix router clash",
            project: "harbor-api",
            line: "Waiting to run `npm test`",
            state: "needs_you",
            why: "approval",
            pinned: true,
            atStake: false,
            fitsBanner: true,
            startedAt: 1_798_233_192
        ),
        limits: [
            WidgetLimit(
                agentID: "claude",
                name: "Claude Code",
                left: 0.08,
                resetsAt: 1_798_240_800,
                seenAt: 1_798_233_180,
                pace: "saving"
            ),
        ],
        widgets: [
            AgentWidget(
                slot: "route-migration",
                form: .progress,
                title: "Route migration",
                value: "12 of 18",
                progress: 0.67,
                note: "6 remaining in api/",
                by: "Codex",
                updatedAt: updatedAt,
                expiresAt: updatedAt + 21_600
            ),
        ],
        supportsPinLater: true
    )
}

private func extractTargetBlock(named target: String, from yml: String) -> String? {
    let lines = yml.components(separatedBy: .newlines)
    let header = "  \(target):"
    guard let startIndex = lines.firstIndex(of: header) else { return nil }
    var blockLines: [String] = []
    for line in lines[(startIndex + 1)...] {
        if !line.isEmpty && !line.hasPrefix("    ") {
            break
        }
        if line.hasPrefix("  ") && !line.hasPrefix("    ") {
            break
        }
        blockLines.append(line)
    }
    return blockLines.joined(separator: "\n")
}

struct GlanceWidgetTests {
    @Test func nseSkipsFailedDecryptAndWritesInitialSnapshot() throws {
        let (defaults, cleanup) = TestDefaults.make()
        defer { cleanup() }
        let store = GlanceSnapshotStore(defaults: defaults)
        let now = Date(timeIntervalSince1970: 1_798_234_000)

        #expect(NotificationDecrypter.updateGlanceSnapshot(for: NotificationDecrypter.fallback, store: store, now: now) == nil)
        #expect(store.load() == nil)

        let macPriv = Noise.PrivateKey()
        let phonePriv = Noise.PrivateKey()
        let secret = Data(repeating: 0x33, count: 32)
        let keys = try #require(PhoneKeys(
            mac: macPriv.publicKey.rawRepresentation,
            secret: secret,
            own: phonePriv.rawRepresentation
        ))

        let badDecrypt = NotificationDecrypter.decrypt(userInfo: ["box": "invalid"], keys: keys)
        #expect(NotificationDecrypter.updateGlanceSnapshot(for: badDecrypt, store: store, now: now) == nil)
        #expect(store.load() == nil)

        let payload = PushPayload(
            kind: .alert,
            eventID: "approval:1",
            sessionID: "s1",
            title: "Run tests",
            project: "harbor-api",
            body: "Waiting to run `swift test`",
            why: "approval",
            asksID: "1",
            atStake: false,
            fitsBanner: true,
            badge: 1,
            live: LiveState(needsYou: 1, working: 1, ready: 0, startedAt: 1_798_233_900),
            state: "needs_you"
        )
        let box = try PushBox.seal(
            payload,
            macPrivateKey: macPriv.rawRepresentation,
            phonePublicKey: phonePriv.publicKey.rawRepresentation,
            secret: secret
        )
        let decrypted = NotificationDecrypter.decrypt(userInfo: ["box": box], keys: keys)
        let saved = try #require(NotificationDecrypter.updateGlanceSnapshot(for: decrypted, store: store, now: now))

        #expect(saved.counts == GlanceCounts(needsYou: 1, working: 1, ready: 0))
        #expect(saved.top?.sessionID == "s1")
        #expect(saved.top?.title == "Run tests")
        #expect(saved.top?.project == "harbor-api")
        #expect(saved.supportsPinLater == false)
        #expect(saved.limits.isEmpty)
        #expect(saved.widgets.isEmpty)
        #expect(store.load() == saved)
    }

    @Test func nseNeverOverwritesTopOnSummaryOrLowerPriorityAlerts() throws {
        let (defaults, cleanup) = TestDefaults.make()
        defer { cleanup() }
        let store = GlanceSnapshotStore(defaults: defaults)
        let initial = makeInitialSnapshot()
        store.save(initial)
        let now = Date(timeIntervalSince1970: 1_798_234_200)

        let preservedCases: [PushPayload] = [
            PushPayload(
                kind: .alert,
                eventID: "sum:1",
                sessionID: "other-1",
                title: "Hypergravity",
                body: "3 more sessions need you",
                why: "summary_needs_you",
                live: LiveState(needsYou: 4, working: 1, ready: 1),
                state: "needs_you"
            ),
            PushPayload(
                kind: .alert,
                eventID: "sum:2",
                sessionID: "other-2",
                title: "Hypergravity",
                body: "2 sessions ready",
                why: " summary_ready ",
                live: LiveState(needsYou: 2, working: 1, ready: 2),
                state: "ready"
            ),
            PushPayload(
                kind: .alert,
                eventID: "sum:3",
                sessionID: "other-3",
                title: "Summary",
                body: "Background summary",
                why: "summary_custom",
                live: LiveState(needsYou: 2, working: 2, ready: 1),
                state: "needs_you"
            ),
            PushPayload(
                kind: .alert,
                eventID: "ready:1",
                sessionID: "other-4",
                title: "Checks",
                body: "34 passed",
                why: "checked",
                live: LiveState(needsYou: 2, working: 1, ready: 2),
                state: "ready"
            ),
            PushPayload(
                kind: .alert,
                eventID: "ready:legacy",
                sessionID: "other-5",
                title: "Answered",
                body: "Done reading",
                why: "answered",
                live: LiveState(needsYou: 2, working: 1, ready: 2),
                state: nil
            ),
            PushPayload(
                kind: .alert,
                eventID: "done:1",
                sessionID: "other-6",
                title: "Stopped",
                body: "Stopped by you",
                why: "stopped",
                live: LiveState(needsYou: 2, working: 0, ready: 1),
                state: "done"
            ),
            PushPayload(
                kind: .alert,
                eventID: "work:1",
                sessionID: "other-7",
                title: "Importer",
                body: "Writing file",
                why: "writing",
                live: LiveState(needsYou: 2, working: 2, ready: 1),
                state: "working"
            ),
            PushPayload(
                kind: .alert,
                eventID: "work:legacy",
                sessionID: "other-8",
                title: "Importer",
                body: "Writing file",
                why: "writing",
                live: LiveState(needsYou: 2, working: 2, ready: 1),
                state: nil
            ),
        ]

        for payload in preservedCases {
            store.save(initial)
            let result = NotificationDecrypter.makeResult(from: payload)
            let saved = try #require(NotificationDecrypter.updateGlanceSnapshot(for: result, store: store, now: now))
            #expect(saved.top == initial.top, "Expected top preserved for \(payload.eventID)")
            #expect(saved.limits == initial.limits)
            #expect(saved.widgets == initial.widgets)
            #expect(saved.supportsPinLater == true)
            #expect(saved.lastFailedAt == nil)
            #expect(saved.updatedAt == now.timeIntervalSince1970)
        }

        // Explicit payload.top updates top even on a summary alert, and payload.limits replaces limits.
        let explicitTop = GlanceTopSession(
            sessionID: "s-explicit",
            title: "Delete dist",
            project: "harbor-api",
            line: "Deletes 14 files",
            state: "needs_you",
            why: "approval",
            pinned: false,
            atStake: true,
            fitsBanner: false
        )
        let newLimits = [WidgetLimit(agentID: "codex", name: "Codex", left: 0.71, pace: "plenty")]
        let withExplicitTop = PushPayload(
            kind: .alert,
            eventID: "sum:explicit",
            why: "summary_needs_you",
            live: LiveState(needsYou: 3, working: 1, ready: 0),
            state: "needs_you",
            top: explicitTop,
            limits: newLimits
        )
        store.save(initial)
        let afterExplicit = try #require(
            NotificationDecrypter.updateGlanceSnapshot(
                for: NotificationDecrypter.makeResult(from: withExplicitTop),
                store: store,
                now: now
            )
        )
        #expect(afterExplicit.top == explicitTop)
        #expect(afterExplicit.limits == newLimits)
        #expect(afterExplicit.widgets == initial.widgets)
        #expect(afterExplicit.supportsPinLater == true)

        // When counts drop to zero, top is cleared.
        let emptyCounts = PushPayload(
            kind: .alert,
            eventID: "sum:zero",
            why: "summary_needs_you",
            live: LiveState(needsYou: 0, working: 0, ready: 0),
            state: "done"
        )
        store.save(initial)
        let cleared = try #require(
            NotificationDecrypter.updateGlanceSnapshot(
                for: NotificationDecrypter.makeResult(from: emptyCounts),
                store: store,
                now: now
            )
        )
        #expect(cleared.top == nil)

        // Working alert updates top once needsYou drops to zero.
        let promotedWorking = PushPayload(
            kind: .alert,
            eventID: "work:promote",
            sessionID: "s-work",
            title: "Build",
            body: "Compiling",
            why: "writing",
            live: LiveState(needsYou: 0, working: 2, ready: 0),
            state: "working"
        )
        store.save(initial)
        let afterPromote = try #require(
            NotificationDecrypter.updateGlanceSnapshot(
                for: NotificationDecrypter.makeResult(from: promotedWorking),
                store: store,
                now: now
            )
        )
        #expect(afterPromote.top?.sessionID == "s-work")
        #expect(afterPromote.top?.state == "working")

        // Working top session stays protected against a ready alert.
        let workingBase = GlanceSnapshot(
            updatedAt: initial.updatedAt,
            counts: GlanceCounts(needsYou: 0, working: 1, ready: 0),
            top: GlanceTopSession(sessionID: "s-work", title: "Build", line: "Compiling", state: "working", why: "writing")
        )
        let lowerReady = PushPayload(
            kind: .alert,
            eventID: "ready:under-work",
            sessionID: "s-ready",
            title: "Done",
            body: "Checks passed",
            why: "checked",
            live: LiveState(needsYou: 0, working: 1, ready: 1),
            state: "ready"
        )
        let keptWorking = NotificationDecrypter.mergeGlanceSnapshot(current: workingBase, payload: lowerReady, now: now)
        #expect(keptWorking.top == workingBase.top)

        // Summary alerts and legacy working alerts leave an empty top as nil.
        for emptySummary in [
            PushPayload(
                kind: .alert,
                eventID: "sum:empty-custom",
                sessionID: "other-summary",
                title: "Summary",
                body: "Background summary",
                why: "summary_custom",
                live: LiveState(needsYou: 2, working: 0, ready: 0),
                state: "needs_you"
            ),
            PushPayload(
                kind: .alert,
                eventID: "sum:empty-trimmed",
                sessionID: "other-summary-2",
                title: "Hypergravity",
                body: "2 sessions need you",
                why: " summary_needs_you ",
                live: LiveState(needsYou: 2, working: 0, ready: 0),
                state: "needs_you"
            ),
            PushPayload(
                kind: .alert,
                eventID: "work:empty-legacy",
                sessionID: "other-work",
                title: "Build",
                body: "Compiling",
                why: "writing",
                live: LiveState(needsYou: 1, working: 1, ready: 0),
                state: nil
            ),
        ] {
            #expect(NotificationDecrypter.shouldPreserveTop(for: emptySummary, current: .empty, nextCounts: GlanceCounts(needsYou: 2, working: 1, ready: 0)))
            let mergedNil = NotificationDecrypter.mergeGlanceSnapshot(current: nil, payload: emptySummary, now: now)
            #expect(mergedNil.top == nil, "Expected nil top from empty cache for \(emptySummary.eventID)")
            let emptyTopBase = GlanceSnapshot(updatedAt: initial.updatedAt, counts: GlanceCounts(needsYou: 1, working: 0, ready: 0), top: nil)
            let mergedEmptyTop = NotificationDecrypter.mergeGlanceSnapshot(current: emptyTopBase, payload: emptySummary, now: now)
            #expect(mergedEmptyTop.top == nil, "Expected nil top from empty top for \(emptySummary.eventID)")
        }

        // Ready alert with needsYou == 0 clears an exhausted needs_you top and clears startedAt when idle.
        let needsOnlyBase = GlanceSnapshot(
            updatedAt: initial.updatedAt,
            counts: GlanceCounts(needsYou: 1, working: 0, ready: 0),
            phase: .needsYou,
            startedAt: 1_798_233_192,
            top: GlanceTopSession(sessionID: "s1", title: "Delete dist", line: "Deletes 14 files", state: "needs_you", why: "approval")
        )
        let idleReady = PushPayload(
            kind: .alert,
            eventID: "ready:idle",
            sessionID: "s2",
            title: "Checks",
            body: "34 passed",
            why: "checked",
            live: LiveState(needsYou: 0, working: 0, ready: 1),
            state: "ready"
        )
        #expect(!NotificationDecrypter.shouldPreserveTop(for: idleReady, current: needsOnlyBase, nextCounts: GlanceCounts(needsYou: 0, working: 0, ready: 1)))
        let afterIdleReady = NotificationDecrypter.mergeGlanceSnapshot(current: needsOnlyBase, payload: idleReady, now: now)
        #expect(afterIdleReady.phase == .ready)
        #expect(afterIdleReady.counts == GlanceCounts(needsYou: 0, working: 0, ready: 1))
        #expect(afterIdleReady.top == nil)
        #expect(afterIdleReady.startedAt == nil)

        // Ready alert with working > 0 still clears the exhausted needs_you top while keeping startedAt.
        let workingReady = PushPayload(
            kind: .alert,
            eventID: "ready:working-remains",
            sessionID: "s2",
            title: "Checks",
            body: "34 passed",
            why: "checked",
            live: LiveState(needsYou: 0, working: 1, ready: 1),
            state: "ready"
        )
        let afterWorkingReady = NotificationDecrypter.mergeGlanceSnapshot(current: needsOnlyBase, payload: workingReady, now: now)
        #expect(afterWorkingReady.top == nil)
        #expect(afterWorkingReady.startedAt == needsOnlyBase.startedAt)

        // Summary alert with exhausted needs_you top never replaces top with summary text or keeps the resolved session.
        let summaryExhausted = PushPayload(
            kind: .alert,
            eventID: "sum:exhausted",
            sessionID: "other-sum",
            title: "Summary",
            body: "Working summary",
            why: "summary_custom",
            live: LiveState(needsYou: 0, working: 1, ready: 0),
            state: "needs_you"
        )
        let afterSummaryExhausted = NotificationDecrypter.mergeGlanceSnapshot(current: needsOnlyBase, payload: summaryExhausted, now: now)
        #expect(afterSummaryExhausted.top == nil)
        #expect(afterSummaryExhausted.startedAt == needsOnlyBase.startedAt)
    }

    @Test func nseDecryptClearsRefreshFailureAfterWidgetClientError() async throws {
        let (defaults, cleanup) = TestDefaults.make()
        defer { cleanup() }
        let store = GlanceSnapshotStore(defaults: defaults)
        var snapshot = makeInitialSnapshot()
        snapshot.lastFailedAt = nil
        store.save(snapshot)

        let macPriv = Noise.PrivateKey()
        let phonePriv = Noise.PrivateKey()
        let keys = try #require(PhoneKeys(
            mac: macPriv.publicKey.rawRepresentation,
            secret: Data(repeating: 0x44, count: 32),
            own: phonePriv.rawRepresentation
        ))
        let creds = WidgetConnectionCredentials(
            macName: "Studio",
            lanURL: "http://192.168.1.20:8765",
            token: keys.token
        )
        let failedAt = Date(timeIntervalSince1970: 1_798_234_500)
        let client = WidgetClient(
            credentialsStore: WidgetTestCredentialsReader(credentials: creds),
            snapshotStore: store,
            transport: WidgetFailingTransport(error: .networkError("offline")),
            now: { failedAt }
        )

        await #expect(throws: WidgetClientError.networkError("offline")) {
            try await client.fetchGlance()
        }
        #expect(store.load()?.lastFailedAt == failedAt.timeIntervalSince1970)

        let push = PushPayload(
            kind: .alert,
            eventID: "approval:fresh",
            sessionID: "s-fresh",
            title: "Fresh",
            body: "Run tests",
            why: "approval",
            live: LiveState(needsYou: 1, working: 0, ready: 0),
            state: "needs_you"
        )
        let afterPush = try #require(
            NotificationDecrypter.updateGlanceSnapshot(
                for: NotificationDecrypter.makeResult(from: push),
                store: store,
                now: failedAt.addingTimeInterval(60)
            )
        )
        #expect(afterPush.lastFailedAt == nil)
        #expect(afterPush.updatedAt == failedAt.addingTimeInterval(60).timeIntervalSince1970)
        #expect(afterPush.top?.sessionID == "s-fresh")
    }

    @Test func projectYMLWiresWidgetAndNotifyTargets() throws {
        let projectYMLURL = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("ios/project.yml")
        let yml = try String(contentsOf: projectYMLURL, encoding: .utf8)

        let widgetsBlock = try #require(extractTargetBlock(named: "HypergravityWidgets", from: yml))
        let requiredWidgetEntries = [
            "keychain-access-groups:",
            "$(AppIdentifierPrefix)net.oovra.hypergravity.shared",
            "NSLocalNetworkUsageDescription:",
            "../shared/Networking/Noise.swift",
            "../shared/Networking/PhoneKeys.swift",
            "../shared/Networking/PushKeyStore.swift",
            "../shared/Networking/WidgetConnectionStore.swift",
            "../shared/Networking/WidgetClient.swift",
            "../shared/Glance/GlanceSnapshot.swift",
            "../shared/Glance/AgentWidget.swift",
            "../shared/Design/GlanceCopy.swift",
            "../shared/Notifications/PushModels.swift",
        ]
        for entry in requiredWidgetEntries {
            #expect(widgetsBlock.contains(entry), "Missing \(entry) in HypergravityWidgets")
        }

        let notifyBlock = try #require(extractTargetBlock(named: "HypergravityNotify", from: yml))
        let requiredNotifyEntries = [
            "../shared/Glance/GlanceSnapshot.swift",
            "../shared/Glance/AgentWidget.swift",
            "../shared/Design/GlanceCopy.swift",
        ]
        for entry in requiredNotifyEntries {
            #expect(notifyBlock.contains(entry), "Missing \(entry) in HypergravityNotify")
        }
    }
}
