import Foundation
import Testing
import UserNotifications
@testable import Shared

private final class TestDeliveredCenter: DeliveredNotificationCenter {
    var delivered: [DeliveredNotificationRecord]
    var fetchCount = 0
    var removedBatches: [[String]] = []

    init(delivered: [DeliveredNotificationRecord]) {
        self.delivered = delivered
    }

    func fetchDeliveredRecords(completion: @escaping ([DeliveredNotificationRecord]) -> Void) {
        fetchCount += 1
        completion(delivered)
    }

    func removeDeliveredNotifications(withIdentifiers identifiers: [String]) {
        removedBatches.append(identifiers)
        let removed = Set(identifiers)
        delivered.removeAll { removed.contains($0.requestIdentifier) }
    }
}

private actor ActionRecorder {
    var sent: [(decision: String, sessionID: String, asksID: String)] = []
    var dismissed: [[String]] = []
    var failures = 0

    func recordSend(_ decision: String, _ sessionID: String, _ asksID: String) {
        sent.append((decision, sessionID, asksID))
    }

    func recordDismiss(_ ids: [String]) {
        dismissed.append(ids)
    }

    func recordFailure() {
        failures += 1
    }
}

private actor AsyncGate {
    private var enteredContinuation: CheckedContinuation<Void, Never>?
    private var releaseContinuation: CheckedContinuation<Void, Never>?
    private var hasEntered = false
    private var isReleased = false

    func waitUntilEntered() async {
        if hasEntered { return }
        await withCheckedContinuation { enteredContinuation = $0 }
    }

    func enterAndWaitForRelease() async {
        hasEntered = true
        enteredContinuation?.resume()
        enteredContinuation = nil
        if isReleased { return }
        await withCheckedContinuation { releaseContinuation = $0 }
    }

    func release() {
        isReleased = true
        releaseContinuation?.resume()
        releaseContinuation = nil
    }
}

struct DeepLinkRouterTests {
    @Test func routesPairAndSessionHosts() throws {
        let pairURL = try #require(URL(string: "hypergravity://pair?mac=abc&invite=def&lan=http://192.168.1.2:8765"))
        #expect(DeepLinkRouter.route(for: pairURL) == .pair(pairURL))

        let legacyPairURL = try #require(URL(string: "museremote://PAIR?mac=abc&invite=def"))
        #expect(DeepLinkRouter.route(for: legacyPairURL) == .pair(legacyPairURL))

        let sessionURL = try #require(URL(string: "hypergravity://session/550e8400-e29b-41d4-a716-446655440000"))
        #expect(DeepLinkRouter.route(for: sessionURL) == .session(id: "550e8400-e29b-41d4-a716-446655440000"))

        let upperTrailing = try #require(URL(string: "HYPERGRAVITY://SESSION/abc-123/"))
        #expect(DeepLinkRouter.route(for: upperTrailing) == .session(id: "abc-123"))

        let countsOnly = try #require(URL(string: "hypergravity://session"))
        #expect(DeepLinkRouter.route(for: countsOnly) == .session(id: nil))

        let emptySlash = try #require(URL(string: "hypergravity://session/"))
        #expect(DeepLinkRouter.route(for: emptySlash) == .session(id: nil))
    }

    @Test func rejectsUnsafeSessionPathsAndUnknownTargets() throws {
        for raw in [
            "hypergravity://session/..",
            "hypergravity://session/.",
            "hypergravity://session/a/b",
            "hypergravity://session/a%2Fb",
            "hypergravity://session/a%20b",
            "hypergravity://session/a%5Cb",
        ] {
            let url = try #require(URL(string: raw))
            #expect(DeepLinkRouter.route(for: url) == .session(id: nil))
        }

        for raw in [
            "https://example.com/session/123",
            "hypergravity://settings",
            "hypergravity:///session/123",
        ] {
            let url = try #require(URL(string: raw))
            #expect(DeepLinkRouter.route(for: url) == .ignore)
        }
    }
}

struct FaceCheckGateTests {
    @MainActor
    @Test func nonCachedPolicyRepromptsOnEveryApproval() async throws {
        var prompts: [String] = []
        let gate = FaceCheckGate(
            reason: NotificationCopy.faceReason,
            noPasscodeMessage: NotificationCopy.noPasscode,
            cachesResult: false,
            canEvaluate: { true },
            evaluate: { reason in
                prompts.append(reason)
                return true
            }
        )

        let firstPass = try await gate.ask()
        let secondPass = try await gate.ask()
        #expect(firstPass)
        #expect(secondPass)
        #expect(!gate.isKnown)
        #expect(prompts == [NotificationCopy.faceReason, NotificationCopy.faceReason])
    }

    @MainActor
    @Test func cachedPolicyReusesPassUntilForgetAndNeverCachesFailure() async throws {
        var results = [false, true, true]
        var calls = 0
        let gate = FaceCheckGate(
            reason: Copy.Env.faceReason,
            noPasscodeMessage: Copy.Env.noPasscode,
            cachesResult: true,
            canEvaluate: { true },
            evaluate: { _ in
                calls += 1
                return results.removeFirst()
            }
        )

        let denied = try await gate.ask()
        #expect(!denied)
        #expect(!gate.isKnown)
        #expect(calls == 1)

        let passed = try await gate.ask()
        #expect(passed)
        #expect(gate.isKnown)
        #expect(calls == 2)

        let cached = try await gate.ask()
        #expect(cached)
        #expect(calls == 2)

        gate.forget()
        #expect(!gate.isKnown)
        let afterForget = try await gate.ask()
        #expect(afterForget)
        #expect(calls == 3)
    }

    @MainActor
    @Test func missingPasscodeThrowsConfiguredMessageWithoutEvaluating() async {
        var evaluated = false
        let gate = FaceCheckGate(
            reason: NotificationCopy.faceReason,
            noPasscodeMessage: NotificationCopy.noPasscode,
            cachesResult: false,
            canEvaluate: { false },
            evaluate: { _ in
                evaluated = true
                return true
            }
        )

        await #expect(throws: FaceCheckGate.NoPasscodeError(message: NotificationCopy.noPasscode)) {
            _ = try await gate.ask()
        }
        #expect(!evaluated)
    }
}

struct NotificationActionDispatchTests {
    @Test func dispatchesSafeActionsAndGuardsAtStakeOrIncompleteMetadata() {
        let safeInfo: [AnyHashable: Any] = [
            NotificationDecrypter.eventIDKey: "approval:1",
            NotificationDecrypter.sessionIDKey: "s1",
            NotificationDecrypter.asksIDKey: "1",
            NotificationDecrypter.whyKey: "approval",
            NotificationDecrypter.atStakeKey: false,
            NotificationDecrypter.fitsBannerKey: true,
        ]
        #expect(
            NotificationActionDispatcher.resolve(
                actionIdentifier: NotificationActionID.allow.rawValue,
                categoryIdentifier: NotificationCategory.commandSafeAlways.rawValue,
                userInfo: safeInfo
            ) == .sendDecision(decision: "allow", asksID: "1", sessionID: "s1")
        )
        #expect(
            NotificationActionDispatcher.resolve(
                actionIdentifier: NotificationActionID.alwaysAllow.rawValue,
                categoryIdentifier: NotificationCategory.commandSafeAlways.rawValue,
                userInfo: safeInfo
            ) == .sendDecision(decision: "always_allow", asksID: "1", sessionID: "s1")
        )
        #expect(
            NotificationActionDispatcher.resolve(
                actionIdentifier: NotificationActionID.deny.rawValue,
                categoryIdentifier: NotificationCategory.commandSafeAlways.rawValue,
                userInfo: safeInfo
            ) == .sendDecision(decision: "refuse", asksID: "1", sessionID: "s1")
        )

        // At-stake approvals always open the full command screen with Face ID.
        var stakeInfo = safeInfo
        stakeInfo[NotificationDecrypter.atStakeKey] = true
        for rawAction in [
            NotificationActionID.allow.rawValue,
            NotificationActionID.alwaysAllow.rawValue,
            NotificationActionID.review.rawValue,
            UNNotificationDefaultActionIdentifier,
        ] {
            let outcome = NotificationActionDispatcher.resolve(
                actionIdentifier: rawAction,
                categoryIdentifier: NotificationCategory.commandAtStake.rawValue,
                userInfo: stakeInfo
            )
            #expect(outcome == .openApproval(sessionID: "s1", asksID: "1", requiresFaceID: true))
            #expect(
                NotificationActionDispatcher.navigationTarget(for: outcome, asksID: "1")
                    == .approvalByID(sessionID: "s1", asksID: "1", requiresFaceID: true)
            )
        }

        // Missing at_stake or fits_banner fails closed.
        let missingFlags: [AnyHashable: Any] = [
            NotificationDecrypter.sessionIDKey: "s1",
            NotificationDecrypter.asksIDKey: "1",
            NotificationDecrypter.whyKey: "approval",
        ]
        #expect(
            NotificationActionDispatcher.resolve(
                actionIdentifier: NotificationActionID.allow.rawValue,
                categoryIdentifier: NotificationCategory.commandSafe.rawValue,
                userInfo: missingFlags
            ) == .openApproval(sessionID: "s1", asksID: "1", requiresFaceID: true)
        )

        var notFittingSafe = safeInfo
        notFittingSafe[NotificationDecrypter.fitsBannerKey] = false
        #expect(
            NotificationActionDispatcher.resolve(
                actionIdentifier: NotificationActionID.allow.rawValue,
                categoryIdentifier: NotificationCategory.commandSafeAlways.rawValue,
                userInfo: notFittingSafe
            ) == .openApproval(sessionID: "s1", asksID: "1", requiresFaceID: false)
        )
        #expect(
            NotificationActionDispatcher.resolve(
                actionIdentifier: NotificationActionID.alwaysAllow.rawValue,
                categoryIdentifier: NotificationCategory.commandSafeAlways.rawValue,
                userInfo: notFittingSafe
            ) == .openApproval(sessionID: "s1", asksID: "1", requiresFaceID: false)
        )

        // At-stake category keeps Face ID even if userInfo reports at_stake == false and fits_banner == false.
        var mismatchedAtStake = safeInfo
        mismatchedAtStake[NotificationDecrypter.atStakeKey] = false
        mismatchedAtStake[NotificationDecrypter.fitsBannerKey] = false
        for rawAction in [NotificationActionID.allow.rawValue, NotificationActionID.alwaysAllow.rawValue] {
            #expect(
                NotificationActionDispatcher.resolve(
                    actionIdentifier: rawAction,
                    categoryIdentifier: NotificationCategory.commandAtStake.rawValue,
                    userInfo: mismatchedAtStake
                ) == .openApproval(sessionID: "s1", asksID: "1", requiresFaceID: true)
            )
        }

        // Non-approval categories stay ignored even when fits_banner == false.
        for category in [NotificationCategory.plain, .answer] {
            for rawAction in [NotificationActionID.allow.rawValue, NotificationActionID.alwaysAllow.rawValue] {
                #expect(
                    NotificationActionDispatcher.resolve(
                        actionIdentifier: rawAction,
                        categoryIdentifier: category.rawValue,
                        userInfo: mismatchedAtStake
                    ) == .ignore
                )
            }
        }

        // Dismiss and unknown actions do nothing.
        #expect(
            NotificationActionDispatcher.resolve(
                actionIdentifier: UNNotificationDismissActionIdentifier,
                categoryIdentifier: NotificationCategory.commandSafe.rawValue,
                userInfo: safeInfo
            ) == .ignore
        )
        #expect(
            NotificationActionDispatcher.resolve(
                actionIdentifier: "unknown_action",
                categoryIdentifier: NotificationCategory.commandSafe.rawValue,
                userInfo: safeInfo
            ) == .ignore
        )

        // Question, secret, and plain informational banners route to the right screens.
        let questionOutcome = NotificationActionDispatcher.resolve(
            actionIdentifier: NotificationActionID.answer.rawValue,
            categoryIdentifier: NotificationCategory.answer.rawValue,
            userInfo: [
                NotificationDecrypter.sessionIDKey: "s1",
                NotificationDecrypter.asksIDKey: "q9",
                NotificationDecrypter.whyKey: "question",
            ]
        )
        #expect(
            NotificationActionDispatcher.navigationTarget(for: questionOutcome, asksID: "q9")
                == .chatQuestion(sessionID: "s1", questionID: "q9")
        )

        let secretOutcome = NotificationActionDispatcher.resolve(
            actionIdentifier: UNNotificationDefaultActionIdentifier,
            categoryIdentifier: NotificationCategory.answer.rawValue,
            userInfo: [
                NotificationDecrypter.sessionIDKey: "s1",
                NotificationDecrypter.whyKey: "secret",
            ]
        )
        #expect(
            NotificationActionDispatcher.navigationTarget(for: secretOutcome, asksID: nil)
                == .chatEnv(sessionID: "s1")
        )

        let plainOutcome = NotificationActionDispatcher.resolve(
            actionIdentifier: UNNotificationDefaultActionIdentifier,
            categoryIdentifier: NotificationCategory.plain.rawValue,
            userInfo: [
                NotificationDecrypter.sessionIDKey: "s1",
                NotificationDecrypter.whyKey: "checks_failed",
            ]
        )
        #expect(
            NotificationActionDispatcher.navigationTarget(for: plainOutcome, asksID: nil)
                == .chat(sessionID: "s1")
        )
    }

    @Test func coordinatorDeduplicatesInFlightTapsAndHandles409AndFailure() async {
        let coordinator = NotificationActionCoordinator()
        let recorder = ActionRecorder()
        let gate = AsyncGate()

        let first = Task {
            await coordinator.runDecision(
                decision: "allow",
                asksID: "a1",
                sessionID: "s1",
                eventID: "approval:a1",
                send: { decision, sessionID, asksID in
                    await recorder.recordSend(decision, sessionID, asksID)
                    await gate.enterAndWaitForRelease()
                },
                onDismiss: { ids in await recorder.recordDismiss(ids) },
                onFailure: { await recorder.recordFailure() }
            )
        }
        await gate.waitUntilEntered()

        let duplicate = await coordinator.runDecision(
            decision: "allow",
            asksID: "a1",
            sessionID: "s1",
            eventID: "approval:a1",
            send: { decision, sessionID, asksID in
                await recorder.recordSend(decision, sessionID, asksID)
            },
            onDismiss: { ids in await recorder.recordDismiss(ids) },
            onFailure: { await recorder.recordFailure() }
        )
        #expect(duplicate == .skippedDuplicate)

        await gate.release()
        let firstResult = await first.value
        let sentCount = await recorder.sent.count
        let dismissedAfterFirst = await recorder.dismissed
        let failuresAfterFirst = await recorder.failures
        #expect(firstResult == .sent)
        #expect(sentCount == 1)
        #expect(dismissedAfterFirst == [["approval:a1"]])
        #expect(failuresAfterFirst == 0)

        let conflict = await coordinator.runDecision(
            decision: "refuse",
            asksID: "a2",
            sessionID: "s1",
            eventID: "approval:a2",
            send: { _, _, _ in
                throw APIError.serverError(statusCode: 409, message: "Already answered")
            },
            onDismiss: { ids in await recorder.recordDismiss(ids) },
            onFailure: { await recorder.recordFailure() }
        )
        let dismissedAfterConflict = await recorder.dismissed
        let failuresAfterConflict = await recorder.failures
        #expect(conflict == .conflict)
        #expect(dismissedAfterConflict.last == ["approval:a2"])
        #expect(failuresAfterConflict == 0)

        let cancelled = await coordinator.runDecision(
            decision: "always_allow", asksID: "a3", sessionID: "s1", eventID: "approval:a3",
            send: { _, _, _ in throw CancellationError() },
            onDismiss: { ids in await recorder.recordDismiss(ids) },
            onFailure: { await recorder.recordFailure() }
        )
        #expect(cancelled == .cancelled)
        #expect(await recorder.dismissed == dismissedAfterConflict)
        #expect(await recorder.failures == 0)

        let failed = await coordinator.runDecision(
            decision: "allow",
            asksID: "a3",
            sessionID: "s1",
            eventID: "approval:a3",
            send: { _, _, _ in
                throw APIError.networkError("offline")
            },
            onDismiss: { ids in await recorder.recordDismiss(ids) },
            onFailure: { await recorder.recordFailure() }
        )
        let dismissedAfterFailure = await recorder.dismissed
        let failuresAfterFailure = await recorder.failures
        #expect(failed == .failed)
        #expect(dismissedAfterFailure.count == 2)
        #expect(failuresAfterFailure == 1)
    }
}

struct NotificationReconciliationTests {
    @Test func reconcilesDeliveredNotificationsUsingEventIDAndKeepsLocalNotices() throws {
        let activeApproval = try Made.session("s1", work: try Made.work("needs_you", "approval", "Waiting", [
            "event_id": "approval:live",
            "asks": ["kind": "approval", "id": "live", "at_stake": true, "fits_banner": false],
        ]))
        let unseenReady = try Made.session("s2", work: try Made.work("ready", "checked", "34 passed", [
            "event_id": "work:s2:checked:1",
            "seen": false,
        ]))
        let seenReady = try Made.session("s3", work: try Made.work("ready", "checked", "12 passed", [
            "event_id": "work:s3:checked:2",
            "seen": true,
        ]))

        let delivered = [
            DeliveredNotificationRecord(requestIdentifier: "SYS-1", userInfo: ["event_id": "approval:live"]),
            DeliveredNotificationRecord(requestIdentifier: "SYS-2", userInfo: ["event_id": "approval:resolved"]),
            DeliveredNotificationRecord(requestIdentifier: "SYS-3", userInfo: ["event_id": "work:s2:checked:1"]),
            DeliveredNotificationRecord(requestIdentifier: "SYS-4", userInfo: ["event_id": "work:s3:checked:2"]),
            DeliveredNotificationRecord(requestIdentifier: "SYS-4", userInfo: ["event_id": "work:s3:checked:2"]),
            DeliveredNotificationRecord(requestIdentifier: "LOCAL-ERR", userInfo: [:]),
            DeliveredNotificationRecord(requestIdentifier: "BLANK", userInfo: ["event_id": "   "]),
        ]
        let center = TestDeliveredCenter(delivered: delivered)

        var finished = false
        NotificationReconciler.reconcile(sessions: [activeApproval, unseenReady, seenReady], in: center) {
            finished = true
        }
        #expect(finished)
        #expect(center.fetchCount == 1)
        #expect(center.removedBatches == [["SYS-2", "SYS-4"]])
        #expect(center.delivered.map(\.requestIdentifier) == ["SYS-1", "SYS-3", "LOCAL-ERR", "BLANK"])
    }

    @Test func detectsNotificationRelevantSessionChangesOnly() throws {
        let base = try Made.session("s1", work: try Made.work("needs_you", "approval", "Waiting", [
            "event_id": "approval:1",
        ]), with: ["has_pending_approval": true, "message_count": 2])

        var messageOnly = base
        messageOnly.messageCount = 3
        messageOnly.updatedAt = "2026-12-25T13:00:00Z"
        #expect(!NotificationReconciler.shouldSync(old: base, new: messageOnly))

        var approvalCleared = base
        approvalCleared.hasPendingApproval = false
        #expect(NotificationReconciler.shouldSync(old: base, new: approvalCleared))

        var questionChanged = base
        questionChanged.hasPendingQuestion = true
        #expect(NotificationReconciler.shouldSync(old: base, new: questionChanged))

        var workChanged = base
        workChanged.work = try Made.work("done", "answered", "Done")
        #expect(NotificationReconciler.shouldSync(old: base, new: workChanged))

        var activeChanged = base
        activeChanged.isActive = true
        activeChanged.activeState = .thinking
        #expect(NotificationReconciler.shouldSync(old: base, new: activeChanged))

        var titleChanged = base
        titleChanged.title = "Renamed"
        #expect(NotificationReconciler.shouldSync(old: base, new: titleChanged))
    }
}

struct PhonePresenceSequencerTests {
    @Test func throttlesHeartbeatsAndIgnoresStaleCompletions() {
        var sequencer = PhonePresenceSequencer()
        let start = Date(timeIntervalSince1970: 1_766_706_000)

        let activeSeq = sequencer.begin(active: true, sessionID: "s1", now: start)
        #expect(activeSeq == 1)
        let markedActive = sequencer.markSent(generation: activeSeq!, active: true, sessionID: "s1", at: start)
        #expect(markedActive)
        let throttled = sequencer.begin(active: true, sessionID: "s1", now: start.addingTimeInterval(10))
        #expect(throttled == nil)
        let heartbeatSeq = sequencer.begin(active: true, sessionID: "s1", now: start.addingTimeInterval(20))
        #expect(heartbeatSeq == 2)
        let switchedSeq = sequencer.begin(active: true, sessionID: "s2", now: start.addingTimeInterval(10))
        #expect(switchedSeq == 3)

        // Backgrounding supersedes an in-flight active request so late completion cannot overwrite it.
        let backgroundSeq = sequencer.begin(active: false, sessionID: nil, force: true, now: start.addingTimeInterval(11))
        #expect(backgroundSeq == 4)
        let staleSent = sequencer.markSent(generation: 3, active: true, sessionID: "s2", at: start.addingTimeInterval(12))
        let staleUnsupported = sequencer.markUnsupported(generation: 3)
        #expect(!staleSent)
        #expect(!staleUnsupported)
        #expect(!sequencer.isUnsupported)
        #expect(sequencer.lastSentActive == true)
        #expect(sequencer.lastSentSessionID == "s1")

        let markedBackground = sequencer.markSent(generation: 4, active: false, sessionID: nil, at: start.addingTimeInterval(12))
        #expect(markedBackground)
        #expect(sequencer.lastSentActive == false)
        #expect(sequencer.lastSentSessionID == nil)

        // Reset invalidates prior in-flight calls and clears unsupported status.
        let beforeReset = sequencer.begin(active: true, sessionID: "s3", force: true, now: start.addingTimeInterval(13))
        #expect(beforeReset == 5)
        let markedUnsupported = sequencer.markUnsupported(generation: 5)
        #expect(markedUnsupported)
        #expect(sequencer.isUnsupported)
        let blockedWhileUnsupported = sequencer.begin(active: true, sessionID: "s3", force: true, now: start.addingTimeInterval(14))
        #expect(blockedWhileUnsupported == nil)

        sequencer.reset()
        #expect(!sequencer.isUnsupported)
        let postResetStale = sequencer.markSent(generation: 5, active: true, sessionID: "s3", at: start.addingTimeInterval(15))
        #expect(!postResetStale)
        let afterReset = sequencer.begin(active: true, sessionID: "s3", force: true, now: start.addingTimeInterval(15))
        #expect(afterReset == 7)
    }
}

struct PushWireAndStatusTests {
    @Test func encodesTokenChangesAndDecodesPartialResponsesSafely() throws {
        let request = PushRegistrationRequest(
            apnsToken: .set("aa11"),
            liveActivityToken: .clear,
            liveActivityStartToken: .unchanged,
            environment: .sandbox,
            level: .needsYou
        )
        let data = try JSONEncoder().encode(request)
        let rawJSON = try JSONSerialization.jsonObject(with: data)
        let json = try #require(rawJSON as? [String: Any])
        #expect(json["apns_token"] as? String == "aa11")
        #expect(json.keys.contains("live_activity_token"))
        #expect(json["live_activity_token"] is NSNull)
        #expect(!json.keys.contains("live_activity_start_token"))
        #expect(json["environment"] as? String == "sandbox")
        #expect(json["level"] as? String == "needs_you")

        let partial = try Made.decode(PushRegistrationResponse.self, [:])
        #expect(!partial.pushReady)
        #expect(!partial.relayEnabled)
        #expect(!partial.relayConnected)
        #expect(!partial.apnsConfigured)
        #expect(partial.level == .needsYou)

        let clear = try Made.decode(PushClearResponse.self, ["cleared": true])
        #expect(clear.cleared)

        let presence = try Made.decode(PhonePresenceResponse.self, ["ok": true])
        #expect(presence.ok)
        #expect(presence.ttlSeconds == 60)
    }

    @Test func resolvesClosedAppStatusAndPersistsPreferenceStore() throws {
        #expect(
            PushClosedAppStatus.resolve(choice: .off, isUnsupported: false, response: nil, serverStatus: nil, lastError: nil)
                == .off
        )
        #expect(
            PushClosedAppStatus.resolve(choice: .needsYou, isUnsupported: true, response: nil, serverStatus: nil, lastError: nil)
                == .oldMac
        )
        #expect(
            PushClosedAppStatus.resolve(
                choice: .needsYou,
                isUnsupported: false,
                response: PushRegistrationResponse(pushReady: false, relayEnabled: false, relayConnected: false, apnsConfigured: true),
                serverStatus: nil,
                lastError: nil
            ) == .relayOff
        )
        #expect(
            PushClosedAppStatus.resolve(
                choice: .needsYou,
                isUnsupported: false,
                response: PushRegistrationResponse(pushReady: false, relayEnabled: true, relayConnected: true, apnsConfigured: false),
                serverStatus: nil,
                lastError: nil
            ) == .relayNoKey
        )
        #expect(
            PushClosedAppStatus.resolve(
                choice: .needsYou,
                isUnsupported: false,
                hasAPNSToken: true,
                response: PushRegistrationResponse(pushReady: true, relayEnabled: true, relayConnected: true, apnsConfigured: true),
                serverStatus: nil,
                lastError: nil
            ) == .ready
        )
        #expect(
            PushClosedAppStatus.resolve(
                choice: .needsYou,
                isUnsupported: false,
                hasAPNSToken: true,
                response: PushRegistrationResponse(pushReady: true, relayEnabled: true, relayConnected: true, apnsConfigured: true),
                serverStatus: nil,
                lastError: "Failed"
            ) == .failed("Failed")
        )
        #expect(
            PushClosedAppStatus.resolve(
                choice: .needsYou,
                isUnsupported: false,
                hasAPNSToken: false,
                response: PushRegistrationResponse(pushReady: true, relayEnabled: true, relayConnected: true, apnsConfigured: true),
                serverStatus: nil,
                lastError: nil
            ) == .checking
        )
        let relayReadyStatus = try Made.status(["wormhole_url": "https://relay.example", "push_ready": true])
        #expect(
            PushClosedAppStatus.resolve(
                choice: .needsYou,
                isUnsupported: false,
                hasAPNSToken: true,
                response: nil,
                serverStatus: relayReadyStatus,
                lastError: nil
            ) == .checking
        )
        #expect(
            PushClosedAppStatus.resolve(
                choice: .needsYou,
                isUnsupported: false,
                hasAPNSToken: false,
                response: nil,
                serverStatus: relayReadyStatus,
                lastError: nil
            ) == .checking
        )
        #expect(
            PushClosedAppStatus.resolve(choice: .needsYou, isUnsupported: false, response: nil, serverStatus: nil, lastError: "Failed")
                == .failed("Failed")
        )
        #expect(
            PushClosedAppStatus.resolve(choice: .needsYou, isUnsupported: false, response: nil, serverStatus: nil, lastError: nil)
                == .checking
        )
        let relayStatus = try Made.status(["wormhole_url": "https://relay.example"])
        #expect(
            PushClosedAppStatus.resolve(
                choice: .needsYou,
                isUnsupported: false,
                response: nil,
                serverStatus: relayStatus,
                lastError: nil
            ) == .checking
        )

        let (defaults, cleanUp) = TestDefaults.make()
        defer { cleanUp() }

        let store = NotificationPreferenceStore(defaults: defaults)
        #expect(store.choice == .needsYou)
        #expect(!store.hasAskedOnFirstMessage)
        store.choice = .alsoReady
        store.hasAskedOnFirstMessage = true
        #expect(NotificationPreferenceStore(defaults: defaults).choice == .alsoReady)
        #expect(NotificationPreferenceStore(defaults: defaults).hasAskedOnFirstMessage)
    }
}
