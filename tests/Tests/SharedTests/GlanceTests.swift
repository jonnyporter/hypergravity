import Foundation
import Security
import Testing
@testable import Shared

private final class GlanceFakeKeychainClient: PushKeychainClient, @unchecked Sendable {
    struct ItemKey: Hashable {
        let service: String?
        let account: String?
        let accessGroup: String?
    }

    struct Entry {
        var data: Data
        var attributes: [String: Any]
    }

    var entries: [ItemKey: Entry] = [:]
    var updateStatuses: [OSStatus] = []
    var updateCount = 0
    var addCount = 0
    var deleteCount = 0
    var lastQuery: [String: Any]?
    var lastAttributes: [String: Any]?
    var recordedQueries: [[String: Any]] = []
    var recordedAdds: [[String: Any]] = []

    private func key(for dict: [String: Any]) -> ItemKey {
        ItemKey(
            service: dict[kSecAttrService as String] as? String,
            account: dict[kSecAttrAccount as String] as? String,
            accessGroup: dict[kSecAttrAccessGroup as String] as? String
        )
    }

    func copyMatching(_ query: [String: Any]) -> (status: OSStatus, result: AnyObject?) {
        lastQuery = query
        recordedQueries.append(query)
        guard let entry = entries[key(for: query)] else {
            return (errSecItemNotFound, nil)
        }
        if query[kSecReturnAttributes as String] as? Bool == true {
            return (errSecSuccess, entry.attributes as NSDictionary)
        }
        return (errSecSuccess, entry.data as NSData)
    }

    func add(_ attributes: [String: Any]) -> (status: OSStatus, result: AnyObject?) {
        addCount += 1
        lastAttributes = attributes
        recordedAdds.append(attributes)
        let itemKey = key(for: attributes)
        guard entries[itemKey] == nil else {
            return (errSecDuplicateItem, nil)
        }
        let data = (attributes[kSecValueData as String] as? Data) ?? Data()
        entries[itemKey] = Entry(data: data, attributes: attributes)
        return (errSecSuccess, nil)
    }

    func update(_ query: [String: Any], attributes: [String: Any]) -> OSStatus {
        updateCount += 1
        lastQuery = query
        lastAttributes = attributes
        recordedQueries.append(query)
        if !updateStatuses.isEmpty {
            let forced = updateStatuses.removeFirst()
            if forced != errSecSuccess { return forced }
        }
        let itemKey = key(for: query)
        guard var entry = entries[itemKey] else {
            return errSecItemNotFound
        }
        if let data = attributes[kSecValueData as String] as? Data {
            entry.data = data
        }
        for (name, value) in attributes {
            entry.attributes[name] = value
        }
        entries[itemKey] = entry
        return errSecSuccess
    }

    func delete(_ query: [String: Any]) -> OSStatus {
        deleteCount += 1
        lastQuery = query
        recordedQueries.append(query)
        guard entries.removeValue(forKey: key(for: query)) != nil else {
            return errSecItemNotFound
        }
        return errSecSuccess
    }
}

private struct FakeWidgetCredentialsReader: WidgetConnectionReading {
    let credentials: WidgetConnectionCredentials?
    func load() -> WidgetConnectionCredentials? { credentials }
}

private final class FakeWidgetTransport: WidgetTransport, @unchecked Sendable {
    struct Call: Equatable, Sendable {
        let method: String
        let path: String
        let body: Data?
    }

    private let lock = NSLock()
    private(set) var calls: [Call] = []
    var handler: @Sendable (String, String, Data?, WidgetConnectionCredentials) throws -> WidgetHTTPResponse

    init(handler: @escaping @Sendable (String, String, Data?, WidgetConnectionCredentials) throws -> WidgetHTTPResponse) {
        self.handler = handler
    }

    func send(
        method: String,
        path: String,
        body: Data?,
        credentials: WidgetConnectionCredentials,
        timeout: TimeInterval
    ) async throws -> WidgetHTTPResponse {
        lock.lock()
        calls.append(Call(method: method, path: path, body: body))
        lock.unlock()
        return try handler(method, path, body, credentials)
    }

    func recordedCalls() -> [Call] {
        lock.lock()
        defer { lock.unlock() }
        return calls
    }
}

private func makePhoneKeys() throws -> PhoneKeys {
    let mac = Noise.PrivateKey()
    let phone = Noise.PrivateKey()
    let secret = Data(0..<32)
    return try #require(PhoneKeys(
        mac: mac.publicKey.rawRepresentation,
        secret: secret,
        own: phone.rawRepresentation
    ))
}

private func makeJSONData(_ object: Any) throws -> Data {
    try JSONSerialization.data(withJSONObject: object)
}

private func makeSampleSnapshot() -> GlanceSnapshot {
    GlanceSnapshot(
        updatedAt: 1_798_233_240,
        lastFailedAt: nil,
        counts: GlanceCounts(needsYou: 1, working: 2, ready: 1),
        phase: .needsYou,
        startedAt: 1_798_233_192,
        top: GlanceTopSession(
            sessionID: "550e8400-e29b-41d4-a716-446655440000",
            title: "Fix router clash",
            project: "harbor-api",
            line: "Waiting to run `npm test`",
            state: "needs_you",
            why: "approval",
            pinned: false,
            atStake: false,
            fitsBanner: true,
            startedAt: 1_798_233_192
        ),
        limits: [
            WidgetLimit(agentID: "claude", name: "Claude Code", left: 0.08, resetsAt: 1_798_240_800, seenAt: 1_798_233_180, pace: "saving"),
            WidgetLimit(agentID: "codex", name: "Codex", left: 0.71, resetsAt: 1_798_498_800, seenAt: 1_798_233_180, pace: "plenty"),
        ],
        widgets: [
            AgentWidget(slot: "nightly-check", form: .metric, title: "Drafts", value: "2", note: "waiting", by: "Codex", updatedAt: 1_798_233_240, expiresAt: 1_798_254_840),
            AgentWidget(slot: "route-migration", form: .progress, title: "Route migration", value: "12 of 18", progress: 0.67, note: "6 remaining in api/", by: "Codex", updatedAt: 1_798_233_240, expiresAt: 1_798_254_840),
            AgentWidget(slot: "checks-list", form: .list, title: "Checks", items: [.init(label: "API", value: "Pass"), .init(label: "UI", value: "Wait")], by: "hyg", updatedAt: 1_798_233_240),
            AgentWidget(slot: "night-shift", form: .status, title: "Night shift", note: "2 ready", status: .ready, by: "NightShift", updatedAt: 1_798_233_240),
        ],
        supportsPinLater: true
    )
}

struct GlanceSnapshotTests {
    @Test func decodesContractJSONWithFourWidgetFormsAndRoundTrips() throws {
        let data = try makeJSONData([
            "updated_at": 1_798_233_240,
            "counts": ["needs_you": 1, "working": 2, "ready": 1],
            "top": [
                "session_id": "550e8400-e29b-41d4-a716-446655440000",
                "title": "Fix router clash",
                "project": "harbor-api",
                "line": "Waiting to run `npm test`",
                "state": "needs_you",
                "why": "approval",
                "pinned": false,
                "at_stake": false,
                "fits_banner": true,
                "started_at": 1_798_233_192,
            ],
            "limits": [
                [
                    "agent_id": "claude",
                    "name": "Claude Code",
                    "left": 0.08,
                    "resets_at": 1_798_240_800,
                    "seen_at": 1_798_233_180,
                    "pace": "saving",
                ],
            ],
            "widgets": [
                ["slot": "m1", "form": "metric", "title": "Tests", "value": "34 passed", "note": "api/", "by": "Codex", "updated_at": 1_798_233_240],
                ["slot": "p1", "form": "progress", "title": "Route migration", "value": "12 of 18", "progress": 0.67, "note": "6 remaining in api/", "status": NSNull(), "items": [], "by": "Codex", "updated_at": 1_798_233_240, "expires_at": 1_798_254_840],
                ["slot": "l1", "form": "list", "title": "Open", "items": [
                    ["label": "One", "value": "1"],
                    ["label": "Two", "value": "2"],
                    ["label": "Three", "value": "3"],
                    ["label": "Four", "value": "4"],
                    ["label": "Five", "value": "5"],
                ], "by": "hyg", "updated_at": "2026-12-25T21:14:00Z"],
                ["slot": "s1", "form": "status", "title": "Nightly", "status": "ready", "note": "2 drafts waiting", "by": "NightShift", "updated_at": 1_798_233_240],
            ],
        ])

        let decoded = try JSONDecoder().decode(GlanceSnapshot.self, from: data)
        #expect(decoded.counts == GlanceCounts(needsYou: 1, working: 2, ready: 1))
        #expect(decoded.phase == .needsYou)
        #expect(decoded.startedAt == 1_798_233_192)
        #expect(decoded.supportsPinLater == false)
        #expect(decoded.top?.sessionID == "550e8400-e29b-41d4-a716-446655440000")
        #expect(decoded.top?.atStake == false)
        #expect(decoded.top?.fitsBanner == true)
        #expect(decoded.limits.count == 1)
        #expect(decoded.limits[0].agentID == "claude")
        #expect(decoded.limits[0].usageWords(now: .distantPast) == "92% used")
        #expect(decoded.limits[0].usageWords(now: .distantFuture) == "Limit reset")
        #expect(WidgetLimit(agentID: "a", left: 0.004).usageWords() == "99% used")
        #expect(WidgetLimit(agentID: "a", left: 0).usageWords() == "Used up")
        #expect(decoded.limits[0].paceBesideUsage(now: .distantFuture) == nil)
        #expect(decoded.limits[0].paceBesideUsage(now: .distantPast) == .saving)
        #expect(WidgetLimit(agentID: "a", left: 0, pace: "used_up").paceBesideUsage(now: .now) == nil)
        #expect(decoded.limits[0].knownPace == .saving)
        #expect(decoded.widgets.map(\.form) == [.metric, .progress, .list, .status])
        #expect(decoded.widgets[2].items.count == 4)
        #expect(decoded.widgets[3].status == .ready)
        #expect(decoded.widgets[3].previewLine == "Ready, 2 drafts waiting")

        let roundTripped = try JSONDecoder().decode(GlanceSnapshot.self, from: JSONEncoder().encode(decoded))
        #expect(roundTripped == decoded)
    }

    @Test func decodesMalformedEntriesKindlyAndCapsCollectionsAndLengths() throws {
        var limits: [[String: Any]] = [["bad": true], ["agent_id": "", "left": 0.5]]
        for idx in 0..<8 {
            limits.append(["agent_id": "a\(idx)", "left": idx == 0 ? 1.4 : (idx == 1 ? -0.3 : 0.5), "pace": idx == 0 ? "future_pace" : "plenty"])
        }
        var widgets: [[String: Any]] = [
            ["slot": "bad-form", "form": "chart", "title": "Unsupported", "updated_at": 1_798_233_240],
            ["slot": "", "form": "metric", "title": "Empty", "updated_at": 1_798_233_240],
        ]
        for idx in 0..<8 {
            widgets.append([
                "slot": "slot-\(idx)",
                "form": "progress",
                "title": String(repeating: "T", count: 55),
                "value": String(repeating: "V", count: 30),
                "progress": 2.5,
                "note": String(repeating: "N", count: 80),
                "status": "unknown_status",
                "by": String(repeating: "B", count: 45),
                "updated_at": 1_798_233_240,
            ])
        }
        let data = try makeJSONData([
            "updated_at": 1_798_233_240,
            "counts": ["needs_you": -4, "working": 1, "ready": "bad"],
            "top": ["session_id": "s1", "title": String(repeating: "A", count: 70), "line": String(repeating: "L", count: 80)],
            "limits": limits,
            "widgets": widgets,
        ])

        let snapshot = try JSONDecoder().decode(GlanceSnapshot.self, from: data)
        #expect(snapshot.counts == GlanceCounts(needsYou: 0, working: 1, ready: 0))
        #expect(snapshot.phase == .working)
        #expect(snapshot.top?.title.count == GlanceSnapshot.maxTitleLength)
        #expect(snapshot.top?.line.count == GlanceSnapshot.maxLineLength)
        #expect(snapshot.top?.atStake == true)
        #expect(snapshot.top?.fitsBanner == false)
        #expect(snapshot.limits.count == GlanceSnapshot.maxLimits)
        #expect(snapshot.limits[0].left == 1.0)
        #expect(snapshot.limits[0].knownPace == nil)
        #expect(snapshot.limits[0].pace == "future_pace")
        #expect(snapshot.limits[1].left == 0.0)
        #expect(snapshot.widgets.count == GlanceSnapshot.maxWidgets)
        #expect(snapshot.widgets[0].title.count == AgentWidget.maxTitleLength)
        #expect(snapshot.widgets[0].value?.count == AgentWidget.maxProgressValueLength)
        #expect(snapshot.widgets[0].progress == 1.0)
        #expect(snapshot.widgets[0].note?.count == AgentWidget.maxNoteLength)
        #expect(snapshot.widgets[0].by?.count == AgentWidget.maxByLength)
        #expect(snapshot.widgets[0].status == nil)
    }

    @Test func redactsLockedLockScreenAndStandByUnlessOptedIn() {
        var snapshot = makeSampleSnapshot()
        snapshot.lastFailedAt = 1_798_233_900

        let redacted = snapshot.redactedForLockedScreen()
        #expect(redacted.counts == snapshot.counts)
        #expect(redacted.phase == snapshot.phase)
        #expect(redacted.updatedAt == snapshot.updatedAt)
        #expect(redacted.lastFailedAt == snapshot.lastFailedAt)
        #expect(redacted.startedAt == snapshot.startedAt)
        #expect(redacted.limits == snapshot.limits)
        #expect(redacted.top == nil)
        #expect(redacted.supportsPinLater == false)
        #expect(redacted.deepLinkURL.absoluteString == "hypergravity://session")
        #expect(redacted.widgets.count == snapshot.widgets.count)
        for (original, hidden) in zip(snapshot.widgets, redacted.widgets) {
            #expect(hidden.slot == original.slot)
            #expect(hidden.form == original.form)
            #expect(hidden.updatedAt == original.updatedAt)
            #expect(hidden.expiresAt == original.expiresAt)
            #expect(hidden.title.isEmpty)
            #expect(hidden.value == nil)
            #expect(hidden.progress == nil)
            #expect(hidden.note == nil)
            #expect(hidden.status == nil)
            #expect(hidden.items.isEmpty)
            #expect(hidden.by == nil)
        }

        #expect(snapshot.redactedForLockedScreen(showTitlesLocked: true) == snapshot)
    }

    @Test func freshnessFailureHonestyAndWidgetValidation() {
        let base = Date(timeIntervalSince1970: 1_798_233_240)
        var snapshot = makeSampleSnapshot()
        let format: (Date) -> String = { _ in "2:14 PM" }

        #expect(!snapshot.isStale(now: base.addingTimeInterval(15 * 60 - 1)))
        #expect(snapshot.statusTimeLine(now: base.addingTimeInterval(60), formatTime: format) == "Updated 2:14 PM")
        #expect(snapshot.isStale(now: base.addingTimeInterval(15 * 60)))
        #expect(snapshot.statusTimeLine(now: base.addingTimeInterval(15 * 60), formatTime: format) == "As of 2:14 PM")

        snapshot.recordRefreshFailure(at: base.addingTimeInterval(18 * 60))
        #expect(snapshot.updatedAt == base.timeIntervalSince1970)
        #expect(snapshot.lastFailedAt == base.addingTimeInterval(18 * 60).timeIntervalSince1970)
        #expect(snapshot.statusTimeLine(now: base.addingTimeInterval(18 * 60), formatTime: format) == "Couldn’t refresh, as of 2:14 PM")

        var neverLoaded = GlanceSnapshot.empty
        neverLoaded.recordRefreshFailure(at: base)
        #expect(neverLoaded.updatedAt == 0)
        #expect(neverLoaded.statusTimeLine(now: base, formatTime: format) == GlanceCopy.refreshFailedNoTime)

        #expect(AgentWidget.isValidSlotID("route-migration_2"))
        #expect(AgentWidget.isValidSlotID("a"))
        #expect(!AgentWidget.isValidSlotID(""))
        #expect(!AgentWidget.isValidSlotID("Route-1"))
        #expect(!AgentWidget.isValidSlotID("-leading"))
        #expect(!AgentWidget.isValidSlotID(String(repeating: "a", count: 33)))
        #expect(AgentWidget.isReservedBy("Hypergravity"))
        #expect(AgentWidget.isReservedBy(" SYSTEM "))
        #expect(AgentWidget.isReservedBy("verified"))
        #expect(AgentWidget.isReservedBy("Mac"))
        #expect(!AgentWidget.isReservedBy("Codex"))

        let expiring = AgentWidget(slot: "s", form: .metric, title: "T", value: "1", updatedAt: 100, expiresAt: 200)
        #expect(!expiring.isExpired(now: Date(timeIntervalSince1970: 199)))
        #expect(expiring.isExpired(now: Date(timeIntervalSince1970: 200)))
    }

    @Test func pushPayloadDecodesTopAndLimitsKindlyAndAppliesSafely() throws {
        let baseData = try makeJSONData([
            "kind": "alert",
            "event_id": "approval:1",
            "session_id": "s1",
            "title": "Fix router clash",
            "project": "harbor-api",
            "body": "Waiting to run `npm test`",
            "why": "approval",
            "top": [
                "session_id": "s1",
                "title": "Fix router clash",
                "project": "harbor-api",
                "line": "Waiting to run `npm test`",
                "state": "needs_you",
                "why": "approval",
                "pinned": true,
                "at_stake": false,
                "fits_banner": true,
                "started_at": 1_798_233_192,
            ],
            "limits": [
                ["agent_id": "claude", "name": "Claude Code", "left": 0.08, "resets_at": 1_798_240_800, "seen_at": 1_798_233_180, "pace": "saving"],
                ["bad": "entry"],
            ],
        ])
        let payload = try JSONDecoder().decode(PushPayload.self, from: baseData)
        #expect(payload.atStake == true)
        #expect(payload.fitsBanner == false)
        #expect(payload.top?.sessionID == "s1")
        #expect(payload.top?.pinned == true)
        #expect(payload.top?.atStake == false)
        #expect(payload.top?.fitsBanner == true)
        #expect(payload.limits?.count == 1)
        #expect(payload.limits?[0].agentID == "claude")

        // Round-trip through PushBox preserves top and limits.
        let macPriv = Noise.PrivateKey()
        let phonePriv = Noise.PrivateKey()
        let secret = Data(repeating: 0x11, count: 32)
        let keys = try #require(PhoneKeys(mac: macPriv.publicKey.rawRepresentation, secret: secret, own: phonePriv.rawRepresentation))
        let box = try PushBox.seal(payload, macPrivateKey: macPriv.rawRepresentation, phonePublicKey: phonePriv.publicKey.rawRepresentation, secret: secret)
        #expect(try PushBox.open(PushPayload.self, from: box, keys: keys) == payload)

        // Malformed top and all-malformed limits decode to nil without failing the push.
        let corruptData = try makeJSONData([
            "kind": "alert",
            "event_id": "e2",
            "top": ["title": "missing session_id"],
            "limits": [["agent_id": "claude", "left": "bad"]],
        ])
        let corrupt = try JSONDecoder().decode(PushPayload.self, from: corruptData)
        #expect(corrupt.top == nil)
        #expect(corrupt.limits == nil)

        // Explicit empty limits array decodes as [].
        let emptyLimitsData = try makeJSONData(["kind": "alert", "event_id": "e3", "limits": []])
        #expect(try JSONDecoder().decode(PushPayload.self, from: emptyLimitsData).limits == [])

        // Applying summary, ready, or lower-priority working alerts never overwrites top, limits, or widgets.
        var current = makeSampleSnapshot()
        current.lastFailedAt = 1_798_233_900
        let now = Date(timeIntervalSince1970: 1_798_234_000)

        for lower in [
            PushPayload(kind: .alert, eventID: "sum:1", sessionID: "other", title: "Hypergravity", body: "4 more sessions need you", why: "summary_needs_you", live: LiveState(needsYou: 5, working: 2, ready: 1), state: "needs_you"),
            PushPayload(kind: .alert, eventID: "sum:2", sessionID: "other", title: "Hypergravity", body: "3 sessions ready", why: "summary_ready", live: LiveState(needsYou: 1, working: 2, ready: 3), state: "ready"),
            PushPayload(kind: .alert, eventID: "r1", sessionID: "other", title: "Done", body: "34 passed", why: "checked", live: LiveState(needsYou: 1, working: 2, ready: 2), state: "ready"),
            PushPayload(kind: .alert, eventID: "w1", sessionID: "other", title: "Build", body: "Compiling", why: "writing", live: LiveState(needsYou: 1, working: 3, ready: 1), state: "working"),
        ] {
            let next = current.applying(push: lower, now: now)
            #expect(next.top == current.top)
            #expect(next.limits == current.limits)
            #expect(next.widgets == current.widgets)
            #expect(next.lastFailedAt == nil)
            #expect(next.updatedAt == now.timeIntervalSince1970)
        }

        // Clearing the matching top session clears top while preserving limits and widgets.
        let clearTop = PushPayload(kind: .clear, eventID: "", sessionID: current.top?.sessionID, badge: 1, live: LiveState(needsYou: 1, working: 1, ready: 0))
        let afterClearTop = current.applying(push: clearTop, now: now)
        #expect(afterClearTop.top == nil)
        #expect(afterClearTop.limits == current.limits)
        #expect(afterClearTop.widgets == current.widgets)

        // Idle clear removes top and startedAt.
        let clearAll = PushPayload(kind: .clear, eventID: "", badge: 0, live: LiveState(needsYou: 0, working: 0, ready: 0))
        let idle = current.applying(push: clearAll, now: now)
        #expect(idle.top == nil)
        #expect(idle.startedAt == nil)
        #expect(idle.phase == .idle)

        // Working alert uses nextCounts.needsYou: 0 -> 2 keeps top; 1 -> 0 updates top to working session.
        let workingCurrent = GlanceSnapshot(
            updatedAt: 1_798_233_240,
            counts: GlanceCounts(needsYou: 0, working: 1, ready: 0),
            top: GlanceTopSession(sessionID: "sA", title: "Alpha", line: "Building", state: "working", why: "writing")
        )
        let workingToNeedsYou = PushPayload(
            kind: .alert,
            eventID: "w-up",
            sessionID: "sB",
            title: "Beta",
            body: "Compiling",
            why: "writing",
            live: LiveState(needsYou: 2, working: 2, ready: 0),
            state: "working"
        )
        #expect(workingCurrent.applying(push: workingToNeedsYou, now: now).top?.sessionID == "sA")

        let workingAfterResolved = PushPayload(
            kind: .alert,
            eventID: "w-down",
            sessionID: "sB",
            title: "Beta",
            body: "Compiling",
            why: "writing",
            live: LiveState(needsYou: 0, working: 2, ready: 0),
            state: "working"
        )
        let switchedToWorking = current.applying(push: workingAfterResolved, now: now)
        #expect(switchedToWorking.top?.sessionID == "sB")
        #expect(switchedToWorking.top?.state == "working")

        // Done alert never replaces an active top session.
        let doneAlert = PushPayload(
            kind: .alert,
            eventID: "d1",
            sessionID: "sB",
            title: "Stopped",
            body: "Stopped by you",
            why: "stopped",
            live: LiveState(needsYou: 1, working: 0, ready: 0),
            state: "done"
        )
        #expect(current.applying(push: doneAlert, now: now).top == current.top)

        // Clear push shaped like notifications.py _flush_clear (no session_id, live text without session_id) clears stale top.
        var twoWaiting = current
        twoWaiting.counts = GlanceCounts(needsYou: 2, working: 0, ready: 0)
        let clearFromMac = PushPayload(
            kind: .clear,
            eventID: "",
            badge: 1,
            dismissIDs: ["approval:1"],
            live: LiveState(needsYou: 1, working: 0, ready: 0, title: "Fix tests", body: "Waiting to run pytest")
        )
        #expect(twoWaiting.applying(push: clearFromMac, now: now).top == nil)

        // Clear push without session_id or live text drops top when needsYou decreases.
        let ambiguousDrop = PushPayload(
            kind: .clear,
            eventID: "",
            badge: 1,
            live: LiveState(needsYou: 1, working: 0, ready: 0)
        )
        #expect(twoWaiting.applying(push: ambiguousDrop, now: now).top == nil)

        // Clear push with same counts and matching live text keeps top; mismatched live text clears it.
        let matchingClear = PushPayload(
            kind: .clear,
            eventID: "",
            badge: 1,
            live: LiveState(needsYou: 1, working: 2, ready: 1, title: current.top?.title, body: current.top?.line)
        )
        #expect(current.applying(push: matchingClear, now: now).top == current.top)
        let mismatchedClear = PushPayload(
            kind: .clear,
            eventID: "",
            badge: 1,
            live: LiveState(needsYou: 1, working: 2, ready: 1, title: "Other task", body: "Waiting")
        )
        #expect(current.applying(push: mismatchedClear, now: now).top == nil)
    }

    @Test func copyStringsMatchDraftsAndCounts() {
        #expect(GlanceCopy.statusTitle == "Hypergravity")
        #expect(GlanceCopy.needsYou(1) == "1 needs you")
        #expect(GlanceCopy.needsYou(200) == "200 need you")
        #expect(GlanceCopy.countsSummary(needsYou: 1, working: 2, ready: 1) == "1 needs you, 2 working, 1 ready")
        #expect(GlanceCopy.countsSummary(needsYou: 0, working: 0, ready: 0) == GlanceCopy.noSessions)
        #expect(PlanReading.words(.used(92)) == "92% used")
        #expect(GlanceCopy.customCount(2) == "2 of 6 used")
        #expect(GlanceCopy.lockedCustom("2:14 PM") == "Agent widget, 2:14 PM")
        #expect(GlanceCopy.privacyToggle == "Show titles and file names on Lock Screen")
    }
}

struct WidgetConnectionAndClientTests {
    @Test func connectionStoreSavesLoadsUpdatesClearsAndRedactsLogs() throws {
        let keys = try makePhoneKeys()
        let room = "room_1234567890abcdef"
        let proof = Base64URL.encodeNoPad(Data(repeating: 0x22, count: 32))
        let creds = WidgetConnectionCredentials(
            macName: "Studio",
            lanURL: "http://192.168.1.24:8765/",
            tailscaleURL: "http://100.64.0.1:8765",
            wormholeURL: "wss://relay.example.com/",
            wormholeRoomID: room,
            wormholeKey: proof,
            token: keys.token,
            activeRoute: .lan,
            serverID: "srv-1"
        )
        #expect(creds.isConfigured)
        #expect(creds.lanURL == "http://192.168.1.24:8765")
        #expect(creds.wormholeURL == "https://relay.example.com")
        #expect(creds.availableRoutes == [.lan, .tailscale, .wormhole])
        #expect(!creds.description.contains(keys.token))
        #expect(!creds.description.contains(proof))
        #expect(!creds.debugDescription.contains(keys.token))
        #expect(!creds.debugDescription.contains(proof))

        // Invalid relay and origin URLs are rejected.
        let insecure = WidgetConnectionCredentials(
            macName: "Studio",
            lanURL: "http://user:pass@192.168.1.24:8765/extra",
            wormholeURL: "http://relay.example.com",
            wormholeRoomID: room,
            wormholeKey: proof,
            token: keys.token
        )
        #expect(insecure.lanURL.isEmpty)
        #expect(insecure.wormholeURL == nil)
        #expect(!insecure.isConfigured)

        let loopback = WidgetConnectionCredentials(loopbackPort: 8765, token: "mac-local-token")
        #expect(loopback.effectiveLoopbackURL == "http://127.0.0.1:8765")
        #if os(macOS)
        #expect(loopback.isThisMac)
        #expect(loopback.isConfigured)
        #else
        #expect(!loopback.isThisMac)
        #endif

        let client = GlanceFakeKeychainClient()
        let group = "TEAM123456.net.oovra.hypergravity.shared"
        let store = KeychainWidgetConnectionStore(
            service: "net.oovra.hypergravity.widget",
            account: "connection_credentials",
            requireAccessGroup: true,
            resolveAccessGroup: { group },
            client: client
        )

        try store.save(creds)
        #expect(client.updateCount == 1)
        #expect(client.addCount == 1)
        #expect(client.lastAttributes?[kSecAttrAccessGroup as String] as? String == group)
        #expect(client.lastAttributes?[kSecAttrAccessible as String] as? String == (WidgetConnectionStore.accessible as String))
        #expect(store.load() == creds)

        var updated = creds
        updated.activeRoute = .wormhole
        try store.save(updated)
        #expect(client.updateCount == 2)
        #expect(client.addCount == 1)
        #expect(store.load() == updated)

        // Duplicate add race falls back to update.
        let raceClient = GlanceFakeKeychainClient()
        let itemKey = GlanceFakeKeychainClient.ItemKey(
            service: "net.oovra.hypergravity.widget",
            account: "connection_credentials",
            accessGroup: group
        )
        raceClient.entries[itemKey] = .init(data: Data(), attributes: [:])
        raceClient.updateStatuses = [errSecItemNotFound]
        let raceStore = KeychainWidgetConnectionStore(
            service: "net.oovra.hypergravity.widget",
            account: "connection_credentials",
            accessGroup: group,
            requireAccessGroup: true,
            client: raceClient
        )
        try raceStore.save(creds)
        #expect(raceClient.updateCount == 2)
        #expect(raceStore.load() == creds)

        // Corrupt payload returns nil; missing group throws when required.
        raceClient.entries[itemKey] = .init(data: Data("corrupt".utf8), attributes: [:])
        #expect(raceStore.load() == nil)

        let missingGroupStore = KeychainWidgetConnectionStore(
            requireAccessGroup: true,
            resolveAccessGroup: { nil },
            client: GlanceFakeKeychainClient()
        )
        #expect(throws: WidgetConnectionStoreError.missingAccessGroup) {
            try missingGroupStore.save(creds)
        }
        #expect(missingGroupStore.load() == nil)

        try store.clear()
        #expect(store.load() == nil)

        #if os(macOS)
        #expect(client.recordedQueries.count == 6)
        #expect(client.recordedQueries.allSatisfy { $0[kSecUseDataProtectionKeychain as String] as? Bool == true })
        #expect(client.recordedAdds.count == 1)
        #expect(client.recordedAdds.allSatisfy { $0[kSecUseDataProtectionKeychain as String] as? Bool == true })
        let seedClient = GlanceFakeKeychainClient()
        let seedCache = PushAccessGroupCache()
        _ = WidgetConnectionStore.lookupDefaultAccessGroup(
            client: seedClient,
            cache: seedCache,
            suffix: "net.oovra.hypergravity.shared",
            bundleID: "net.oovra.hypergravity.mac"
        )
        #expect(seedClient.recordedQueries.first?[kSecUseDataProtectionKeychain as String] as? Bool == true)
        #expect(seedClient.recordedAdds.first?[kSecUseDataProtectionKeychain as String] as? Bool == true)
        #endif

        #expect(
            WidgetConnectionStore.resolveAccessGroup(
                from: "TEAM123456.net.oovra.hypergravity.widgets",
                suffix: "net.oovra.hypergravity.shared",
                bundleID: "net.oovra.hypergravity"
            ) == "TEAM123456.net.oovra.hypergravity.shared"
        )
        #expect(
            WidgetConnectionStore.resolveAccessGroup(
                from: "TEAM123456.net.oovra.hypergravity.mac",
                suffix: "net.oovra.hypergravity.shared",
                bundleID: "net.oovra.hypergravity.mac"
            ) == "TEAM123456.net.oovra.hypergravity.shared"
        )
        #expect(
            WidgetConnectionStore.resolveAccessGroup(
                from: "TEAM123456.other.bundle",
                suffix: "net.oovra.hypergravity.shared",
                bundleID: "net.oovra.hypergravity.mac"
            ) == nil
        )
    }

    @Test func widgetClientFetchesGlanceHandles404FallbackFailureAndMutations() async throws {
        let keys = try makePhoneKeys()
        let creds = WidgetConnectionCredentials(
            macName: "Studio",
            lanURL: "http://192.168.1.24:8765",
            token: keys.token
        )
        let (defaults, cleanup) = TestDefaults.make()
        defer { cleanup() }
        let snapshotStore = GlanceSnapshotStore(defaults: defaults)
        #expect(!snapshotStore.showTitlesLocked)
        snapshotStore.showTitlesLocked = true
        #expect(snapshotStore.showTitlesLocked)

        let t0 = Date(timeIntervalSince1970: 1_798_233_240)
        let t1 = Date(timeIntervalSince1970: 1_798_234_240)

        // Unpaired client fails without modifying snapshot store.
        let unpaired = WidgetClient(
            credentialsStore: FakeWidgetCredentialsReader(credentials: nil),
            snapshotStore: snapshotStore,
            transport: FakeWidgetTransport { _, _, _, _ in WidgetHTTPResponse(statusCode: 200, body: Data()) },
            now: { t0 }
        )
        await #expect(throws: WidgetClientError.notPaired) {
            try await unpaired.fetchGlance()
        }
        #expect(snapshotStore.load() == nil)

        // GET /api/glance defaults supportsPinLater to true when key is omitted.
        let glanceBody = try makeJSONData([
            "updated_at": 1_798_233_240,
            "counts": ["needs_you": 1, "working": 1, "ready": 0],
            "top": ["session_id": "s1", "title": "Fix clash", "line": "Waiting", "state": "needs_you", "pinned": false],
            "limits": [["agent_id": "claude", "name": "Claude Code", "left": 0.08]],
            "widgets": [],
        ])
        let okTransport = FakeWidgetTransport { method, path, _, _ in
            #expect(method == "GET")
            #expect(path == "/api/glance")
            return WidgetHTTPResponse(statusCode: 200, body: glanceBody)
        }
        let client = WidgetClient(
            credentialsStore: FakeWidgetCredentialsReader(credentials: creds),
            snapshotStore: snapshotStore,
            transport: okTransport,
            now: { t0 }
        )
        let fetched = try await client.fetchGlance()
        #expect(fetched.supportsPinLater)
        #expect(fetched.lastFailedAt == nil)
        #expect(snapshotStore.load() == fetched)

        // Refresh failure preserves updatedAt and records lastFailedAt.
        let failingClient = WidgetClient(
            credentialsStore: FakeWidgetCredentialsReader(credentials: creds),
            snapshotStore: snapshotStore,
            transport: FakeWidgetTransport { _, _, _, _ in throw WidgetClientError.networkError("offline") },
            now: { t1 }
        )
        await #expect(throws: WidgetClientError.networkError("offline")) {
            try await failingClient.fetchGlance()
        }
        let afterFailure = try #require(snapshotStore.load())
        #expect(afterFailure.updatedAt == 1_798_233_240)
        #expect(afterFailure.lastFailedAt == t1.timeIntervalSince1970)

        // Explicit supports_pin_later: false is respected.
        let noPinBody = try makeJSONData([
            "updated_at": 1_798_234_240,
            "counts": ["needs_you": 0, "working": 0, "ready": 0],
            "supports_pin_later": false,
        ])
        let noPinClient = WidgetClient(
            credentialsStore: FakeWidgetCredentialsReader(credentials: creds),
            snapshotStore: snapshotStore,
            transport: FakeWidgetTransport { _, _, _, _ in WidgetHTTPResponse(statusCode: 200, body: noPinBody) },
            now: { t1 }
        )
        let noPinSnapshot = try await noPinClient.fetchGlance()
        #expect(!noPinSnapshot.supportsPinLater)
        #expect(noPinSnapshot.lastFailedAt == nil)

        // 404 fallback builds from GET /api/sessions, skips archived and actively snoozed sessions.
        let sessionsBody = try makeJSONData([
            "archived_count": 3,
            "sessions": [
                ["id": "s-need", "title": "Need", "workspace_path": "/work/harbor-api", "updated_at": "2026-12-25T21:10:00Z", "is_active": false, "has_pending_approval": false, "has_pending_question": false, "pinned": true, "work": ["state": "needs_you", "why": "approval", "line": "Run tests", "order": 1, "asks": ["at_stake": false, "fits_banner": true]]],
                ["id": "s-expired-later", "title": "Woke", "workspace_path": "/work/harbor-api", "updated_at": "2026-12-25T21:00:00Z", "is_active": true, "later_until": "2020-01-01T00:00:00Z", "work": ["state": "working", "why": "writing", "line": "Edits", "order": 2]],
                ["id": "s-snoozed", "title": "Later", "workspace_path": "/work/harbor-api", "updated_at": "2026-12-25T21:00:00Z", "later_until": "2099-01-01T00:00:00Z", "work": ["state": "ready", "why": "checked", "line": "Ready", "order": 0]],
                ["id": "s-archived", "title": "Old", "workspace_path": "/work/harbor-api", "updated_at": "2026-12-25T21:00:00Z", "archived_at": "2026-12-25T10:00:00Z", "work": ["state": "needs_you", "why": "approval", "line": "Old", "order": 0]],
                ["id": "s-ready", "title": "Ready", "workspace_path": "/work/harbor-api", "updated_at": "2026-12-25T21:05:00Z", "work": ["state": "ready", "why": "checked", "line": "34 passed", "order": 3]],
            ],
        ])
        let legacyTransport = FakeWidgetTransport { _, path, _, _ in
            if path == "/api/glance" { return WidgetHTTPResponse(statusCode: 404, body: Data()) }
            return WidgetHTTPResponse(statusCode: 200, body: sessionsBody)
        }
        let legacyClient = WidgetClient(
            credentialsStore: FakeWidgetCredentialsReader(credentials: creds),
            snapshotStore: snapshotStore,
            transport: legacyTransport,
            now: { t1 }
        )
        let legacy = try await legacyClient.fetchGlance()
        #expect(legacy.counts == GlanceCounts(needsYou: 1, working: 1, ready: 1))
        #expect(legacy.top?.sessionID == "s-need")
        #expect(legacy.top?.project == "harbor-api")
        #expect(legacy.top?.pinned == true)
        #expect(legacy.top?.atStake == false)
        #expect(legacy.top?.fitsBanner == true)
        #expect(legacy.limits.isEmpty)
        #expect(legacy.widgets.isEmpty)
        #expect(legacy.supportsPinLater)

        // Pin and Later mutations validate session IDs and update cached pin state.
        let mutateTransport = FakeWidgetTransport { _, _, _, _ in
            WidgetHTTPResponse(statusCode: 200, body: Data("{}".utf8))
        }
        let mutateClient = WidgetClient(
            credentialsStore: FakeWidgetCredentialsReader(credentials: creds),
            snapshotStore: snapshotStore,
            transport: mutateTransport,
            now: { t1 }
        )
        try await mutateClient.pinSession(id: "s-need", pinned: false)
        #expect(snapshotStore.load()?.top?.pinned == false)
        try await mutateClient.snoozeSessionOneHour(id: "s-need", from: t1)
        try await mutateClient.unsnoozeSession(id: "s-need")

        let calls = mutateTransport.recordedCalls()
        #expect(calls.count == 3)
        #expect(calls[0].method == "PATCH" && calls[0].path == "/api/sessions/s-need")
        let pinJSON = try JSONSerialization.jsonObject(with: try #require(calls[0].body)) as? [String: Any]
        #expect(pinJSON?["pinned"] as? Bool == false)
        let laterJSON = try JSONSerialization.jsonObject(with: try #require(calls[1].body)) as? [String: Any]
        #expect(laterJSON?["later"] as? String == GlanceTimestamp.formatISO8601(t1.addingTimeInterval(3600)))
        let offJSON = try JSONSerialization.jsonObject(with: try #require(calls[2].body)) as? [String: Any]
        #expect(offJSON?["later"] as? String == "off")

        for badID in ["", ".", "..", "a/b", "a\\b", "a?b", "a#b", "a%2fb", "has space"] {
            await #expect(throws: WidgetClientError.invalidSessionID) {
                try await mutateClient.pinSession(id: badID, pinned: true)
            }
        }
        #expect(mutateTransport.recordedCalls().count == 3)

        // Mutation failure records lastFailedAt without changing updatedAt.
        let failingMutate = WidgetClient(
            credentialsStore: FakeWidgetCredentialsReader(credentials: creds),
            snapshotStore: snapshotStore,
            transport: FakeWidgetTransport { _, _, _, _ in WidgetHTTPResponse(statusCode: 503, body: Data()) },
            now: { t1.addingTimeInterval(60) }
        )
        await #expect(throws: WidgetClientError.serverError(statusCode: 503, message: "")) {
            try await failingMutate.snoozeSession(id: "s-need", later: "needs_you")
        }
        let afterMutateFail = try #require(snapshotStore.load())
        #expect(afterMutateFail.updatedAt == t1.timeIntervalSince1970)
        #expect(afterMutateFail.lastFailedAt == t1.addingTimeInterval(60).timeIntervalSince1970)
    }

    @Test func widgetClientHandlesIntroTimeoutsCancellation4xxMalformedAndLegacyOrder() async throws {
        // Intro frame carries real device identity fields matching APIClient.about, never "Widget".
        let defaultIntroData = try DefaultWidgetTransport.encodedIntro()
        let defaultIntro = try JSONDecoder().decode([String: String].self, from: defaultIntroData)
        #expect(defaultIntro == DefaultWidgetTransport.defaultAbout)
        #expect(defaultIntro["name"] != "Widget")
        #expect(Set(defaultIntro.keys) == ["name", "model", "app"])
        let customIntroData = try DefaultWidgetTransport.encodedIntro(about: ["name": "iPhone", "model": "iPhone16,2", "app": "2.0.0"])
        let customIntro = try JSONDecoder().decode([String: String].self, from: customIntroData)
        #expect(customIntro == ["name": "iPhone", "model": "iPhone16,2", "app": "2.0.0"])

        // Route failover caps non-final LAN and Tailscale attempts so the relay is reached promptly.
        #expect(DefaultWidgetTransport.routeTimeout(for: .lan, isLast: false, timeout: 8) == 1.8)
        #expect(DefaultWidgetTransport.routeTimeout(for: .lan, isLast: true, timeout: 8) == 8)
        #expect(DefaultWidgetTransport.routeTimeout(for: .tailscale, isLast: false, timeout: 8) == 2.0)
        #expect(DefaultWidgetTransport.routeTimeout(for: .tailscale, isLast: true, timeout: 8) == 8)
        #expect(DefaultWidgetTransport.routeTimeout(for: .wormhole, isLast: true, timeout: 3) == 6)

        let keys = try makePhoneKeys()
        let creds = WidgetConnectionCredentials(macName: "Studio", lanURL: "http://192.168.1.24:8765", token: keys.token)
        let (defaults, cleanup) = TestDefaults.make()
        defer { cleanup() }
        let store = GlanceSnapshotStore(defaults: defaults)
        let baseline = makeSampleSnapshot()
        store.save(baseline)

        // Cancellation leaves lastFailedAt unchanged on fetchGlance, pinSession, and snoozeSession.
        let cancelClient = WidgetClient(
            credentialsStore: FakeWidgetCredentialsReader(credentials: creds),
            snapshotStore: store,
            transport: FakeWidgetTransport { _, _, _, _ in throw CancellationError() },
            now: { Date(timeIntervalSince1970: 1_798_235_000) }
        )
        await #expect(throws: CancellationError.self) {
            try await cancelClient.fetchGlance()
        }
        await #expect(throws: CancellationError.self) {
            try await cancelClient.pinSession(id: "s1", pinned: true)
        }
        await #expect(throws: CancellationError.self) {
            try await cancelClient.snoozeSession(id: "s1", later: "off")
        }
        #expect(store.load()?.lastFailedAt == nil)

        // Reachable 400/404/409 mutation replies leave lastFailedAt unchanged; 401 records failure.
        for code in [400, 404, 409] {
            let client = WidgetClient(
                credentialsStore: FakeWidgetCredentialsReader(credentials: creds),
                snapshotStore: store,
                transport: FakeWidgetTransport { _, _, _, _ in WidgetHTTPResponse(statusCode: code, body: Data()) },
                now: { Date(timeIntervalSince1970: 1_798_235_100) }
            )
            await #expect(throws: WidgetClientError.serverError(statusCode: code, message: "")) {
                try await client.pinSession(id: "s1", pinned: true)
            }
            #expect(store.load()?.lastFailedAt == nil)
        }
        let unauthClient = WidgetClient(
            credentialsStore: FakeWidgetCredentialsReader(credentials: creds),
            snapshotStore: store,
            transport: FakeWidgetTransport { _, _, _, _ in WidgetHTTPResponse(statusCode: 401, body: Data()) },
            now: { Date(timeIntervalSince1970: 1_798_235_200) }
        )
        await #expect(throws: WidgetClientError.unauthorized) {
            try await unauthClient.pinSession(id: "s1", pinned: true)
        }
        #expect(store.load()?.lastFailedAt == 1_798_235_200)

        // fetchGlance stamps lastFailedAt at failure time, not request start time.
        store.save(baseline)
        final class StepClock: @unchecked Sendable {
            private let lock = NSLock()
            private var value: TimeInterval = 1_798_235_000
            func next() -> Date {
                lock.lock()
                defer { lock.unlock() }
                return Date(timeIntervalSince1970: value)
            }
            func advance(by seconds: TimeInterval) {
                lock.lock()
                value += seconds
                lock.unlock()
            }
        }
        let clock = StepClock()
        let lateFailClient = WidgetClient(
            credentialsStore: FakeWidgetCredentialsReader(credentials: creds),
            snapshotStore: store,
            transport: FakeWidgetTransport { _, _, _, _ in
                clock.advance(by: 8)
                throw WidgetClientError.networkError("Timed out.")
            },
            now: { clock.next() }
        )
        await #expect(throws: WidgetClientError.networkError("Timed out.")) {
            try await lateFailClient.fetchGlance()
        }
        #expect(store.load()?.lastFailedAt == 1_798_235_008)

        // Malformed HTTP 200 payloads on /api/glance and fallback /api/sessions keep cached snapshot intact.
        for badBody in [try makeJSONData([:]), try makeJSONData(["status": "ok"])] {
            store.save(baseline)
            let badGlance = WidgetClient(
                credentialsStore: FakeWidgetCredentialsReader(credentials: creds),
                snapshotStore: store,
                transport: FakeWidgetTransport { _, _, _, _ in WidgetHTTPResponse(statusCode: 200, body: badBody) },
                now: { Date(timeIntervalSince1970: 1_798_235_300) }
            )
            await #expect(throws: WidgetClientError.decodingError) {
                try await badGlance.fetchGlance()
            }
            let preserved = try #require(store.load())
            #expect(preserved.updatedAt == baseline.updatedAt)
            #expect(preserved.top == baseline.top)
            #expect(preserved.lastFailedAt == 1_798_235_300)
        }

        for badSessions in [try makeJSONData([:]), try makeJSONData(["sessions": "invalid"])] {
            store.save(baseline)
            let badLegacy = WidgetClient(
                credentialsStore: FakeWidgetCredentialsReader(credentials: creds),
                snapshotStore: store,
                transport: FakeWidgetTransport { _, path, _, _ in
                    if path == "/api/glance" { return WidgetHTTPResponse(statusCode: 404, body: Data()) }
                    return WidgetHTTPResponse(statusCode: 200, body: badSessions)
                },
                now: { Date(timeIntervalSince1970: 1_798_235_400) }
            )
            await #expect(throws: WidgetClientError.decodingError) {
                try await badLegacy.fetchGlance()
            }
            let preserved = try #require(store.load())
            #expect(preserved.updatedAt == baseline.updatedAt)
            #expect(preserved.top == baseline.top)
            #expect(preserved.lastFailedAt == 1_798_235_400)
        }

        // legacySnapshot prefers copy_of over workspace_path, ignores empty paths, and sorts omitted work.order last.
        let copySessions = try makeJSONData([
            "sessions": [
                ["id": "no-order", "title": "No order", "workspace_path": "", "updated_at": "2026-12-25T23:00:00Z", "work": ["state": "needs_you", "why": "approval", "line": "Missing order"]],
                ["id": "ordered", "title": "Ordered", "workspace_path": "/tmp/copies/hg-copy-1234", "copy_of": "/work/harbor-api", "updated_at": "2026-12-25T21:00:00Z", "work": ["state": "needs_you", "why": "approval", "line": "Has order", "order": 100]],
            ],
        ])
        let copySnap = try WidgetClient.legacySnapshot(from: copySessions, now: Date(timeIntervalSince1970: 1_798_235_400))
        #expect(copySnap.top?.sessionID == "ordered")
        #expect(copySnap.top?.project == "harbor-api")

        let emptyPathSessions = try makeJSONData([
            "sessions": [
                ["id": "blank-path", "title": "Blank", "workspace_path": "", "updated_at": "2026-12-25T21:00:00Z", "work": ["state": "needs_you", "why": "approval", "line": "Ask"]],
            ],
        ])
        let emptyPathSnap = try WidgetClient.legacySnapshot(from: emptyPathSessions, now: Date(timeIntervalSince1970: 1_798_235_400))
        #expect(emptyPathSnap.top?.project == nil)
    }
}
