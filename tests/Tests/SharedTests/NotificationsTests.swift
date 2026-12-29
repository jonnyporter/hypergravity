import CryptoKit
import Foundation
import Testing
@testable import Shared

private struct PushVector: Decodable {
    let version: Int
    let macPrivHex: String
    let macPubHex: String
    let phonePrivHex: String
    let phonePubHex: String
    let secretHex: String
    let ephemeralPrivHex: String
    let ephemeralPubHex: String
    let plaintextUTF8: String
    let box: String

    enum CodingKeys: String, CodingKey {
        case version
        case macPrivHex = "mac_priv_hex"
        case macPubHex = "mac_pub_hex"
        case phonePrivHex = "phone_priv_hex"
        case phonePubHex = "phone_pub_hex"
        case secretHex = "secret_hex"
        case ephemeralPrivHex = "ephemeral_priv_hex"
        case ephemeralPubHex = "ephemeral_pub_hex"
        case plaintextUTF8 = "plaintext_utf8"
        case box
    }
}

private func loadVector() throws -> PushVector {
    let url = try #require(Bundle.module.url(forResource: "push_vector", withExtension: "json"))
    return try JSONDecoder().decode(PushVector.self, from: Data(contentsOf: url))
}

private func dataFromHex(_ hex: String) -> Data {
    var data = Data()
    data.reserveCapacity(hex.count / 2)
    var index = hex.startIndex
    while index < hex.endIndex {
        let next = hex.index(index, offsetBy: 2)
        data.append(UInt8(hex[index..<next], radix: 16)!)
        index = next
    }
    return data
}

private func hexString(_ data: Data) -> String {
    data.map { String(format: "%02x", $0) }.joined()
}

struct PushBoxTests {
    @Test func roundTripAndFreshEphemeralKeys() throws {
        let macPriv = Noise.PrivateKey()
        let phonePriv = Noise.PrivateKey()
        let secret = Data(0..<32)
        let phoneKeys = try #require(PhoneKeys(
            mac: macPriv.publicKey.rawRepresentation,
            secret: secret,
            own: phonePriv.rawRepresentation
        ))

        let emptyBox = try PushBox.seal(
            Data(),
            macPrivateKey: macPriv.rawRepresentation,
            phonePublicKey: phonePriv.publicKey.rawRepresentation,
            secret: secret
        )
        #expect(try PushBox.open(emptyBox, keys: phoneKeys) == Data())

        let payload = PushPayload(
            kind: .alert,
            eventID: "approval:abc123",
            sessionID: "s1",
            title: "Run tests",
            project: "harbor-api",
            body: "Waiting to run `pytest`",
            why: "approval",
            asksID: "abc123",
            atStake: false,
            fitsBanner: true,
            mayAlways: true,
            badge: 1,
            quiet: false,
            dismissIDs: ["approval:old"],
            live: LiveState(needsYou: 1, working: 2, ready: 0, updatedAt: 1_766_706_000, startedAt: 1_766_705_952)
        )
        let box1 = try PushBox.seal(
            payload,
            macPrivateKey: macPriv.rawRepresentation,
            phonePublicKey: phonePriv.publicKey.rawRepresentation,
            secret: secret
        )
        let box2 = try PushBox.seal(
            payload,
            macPrivateKey: macPriv.rawRepresentation,
            phonePublicKey: phonePriv.publicKey.rawRepresentation,
            secret: secret
        )
        #expect(box1 != box2)
        #expect(try PushBox.open(PushPayload.self, from: box1, keys: phoneKeys) == payload)
        #expect(try PushBox.open(PushPayload.self, from: box2, keys: phoneKeys) == payload)
    }

    @Test func tamperAndWrongKeysAreRejected() throws {
        let macPriv = Noise.PrivateKey()
        let phonePriv = Noise.PrivateKey()
        let secret = Data(repeating: 0x42, count: 32)
        let keys = try #require(PhoneKeys(
            mac: macPriv.publicKey.rawRepresentation,
            secret: secret,
            own: phonePriv.rawRepresentation
        ))
        let box = try PushBox.seal(
            Data("secret update".utf8),
            macPrivateKey: macPriv.rawRepresentation,
            phonePublicKey: phonePriv.publicKey.rawRepresentation,
            secret: secret
        )
        var raw = try #require(Base64URL.decodeNoPad(box))

        var badVersion = raw
        badVersion[0] = 0x02
        #expect(throws: PushBoxError.unsupportedVersion) {
            try PushBox.open(Base64URL.encodeNoPad(badVersion), keys: keys)
        }

        // Flip one byte in the ephemeral public key, ciphertext, and tag.
        for offset in [1, 1 + 32, raw.count - 1] {
            var flipped = raw
            flipped[offset] ^= 0x01
            #expect(throws: PushBoxError.decryptionFailed) {
                try PushBox.open(Base64URL.encodeNoPad(flipped), keys: keys)
            }
        }

        // Truncated envelope.
        raw.removeLast()
        #expect(throws: PushBoxError.decryptionFailed) {
            try PushBox.open(Base64URL.encodeNoPad(raw), keys: keys)
        }
        #expect(throws: PushBoxError.invalidLength) {
            try PushBox.open(Base64URL.encodeNoPad(Data(count: 48)), keys: keys)
        }

        // Invalid and non-canonical base64url.
        #expect(throws: PushBoxError.invalidEncoding) {
            try PushBox.open(box + "=", keys: keys)
        }
        #expect(throws: PushBoxError.invalidEncoding) {
            try PushBox.open("not valid!", keys: keys)
        }
        let nonCanonical = Base64URL.encodeNoPad(Data([0x01])) // "AQ"; "AR" has unused trailing bit set.
        #expect(nonCanonical == "AQ")
        #expect(throws: PushBoxError.invalidEncoding) {
            try PushBox.open("AR", keys: keys)
        }

        // Low-order all-zero ephemeral public key.
        let zeroEPK = Data([0x01]) + Data(count: 32) + Data(count: 16)
        #expect(throws: PushBoxError.decryptionFailed) {
            try PushBox.open(Base64URL.encodeNoPad(zeroEPK), keys: keys)
        }

        // Wrong secret, wrong Mac key, wrong phone key.
        let wrongSecret = try #require(PhoneKeys(mac: keys.mac, secret: Data(repeating: 0x99, count: 32), own: keys.own))
        let wrongMac = try #require(PhoneKeys(mac: Noise.PrivateKey().publicKey.rawRepresentation, secret: secret, own: keys.own))
        let wrongPhone = try #require(PhoneKeys(mac: keys.mac, secret: secret, own: Noise.PrivateKey().rawRepresentation))
        #expect(throws: PushBoxError.decryptionFailed) { try PushBox.open(box, keys: wrongSecret) }
        #expect(throws: PushBoxError.decryptionFailed) { try PushBox.open(box, keys: wrongMac) }
        #expect(throws: PushBoxError.decryptionFailed) { try PushBox.open(box, keys: wrongPhone) }

        #expect(throws: PushBoxError.invalidKey) {
            try PushBox.seal(Data(), macPrivateKey: Data(count: 31), phonePublicKey: keys.mac, secret: secret)
        }
    }

    @Test func matchesSharedPushVector() throws {
        let vector = try loadVector()
        let macPrivData = dataFromHex(vector.macPrivHex)
        let phonePrivData = dataFromHex(vector.phonePrivHex)
        let secret = dataFromHex(vector.secretHex)
        let epkPriv = try Noise.PrivateKey(rawRepresentation: dataFromHex(vector.ephemeralPrivHex))
        let macPriv = try Noise.PrivateKey(rawRepresentation: macPrivData)
        let phonePriv = try Noise.PrivateKey(rawRepresentation: phonePrivData)

        let macPubHex = hexString(macPriv.publicKey.rawRepresentation)
        let phonePubHex = hexString(phonePriv.publicKey.rawRepresentation)
        let epkPubHex = hexString(epkPriv.publicKey.rawRepresentation)

        #expect(vector.version == 1)
        #expect(macPubHex == vector.macPubHex)
        #expect(phonePubHex == vector.phonePubHex)
        #expect(epkPubHex == vector.ephemeralPubHex)

        let sealed = try PushBox.seal(
            Data(vector.plaintextUTF8.utf8),
            macPrivateKey: macPrivData,
            phonePublicKey: phonePriv.publicKey.rawRepresentation,
            secret: secret,
            ephemeralPrivateKey: epkPriv
        )
        #expect(sealed == vector.box)

        let keys = try #require(PhoneKeys(
            mac: dataFromHex(vector.macPubHex),
            secret: secret,
            own: phonePrivData
        ))
        let opened = try PushBox.open(vector.box, keys: keys)
        #expect(String(decoding: opened, as: UTF8.self) == vector.plaintextUTF8)

        let decoded = try JSONDecoder().decode(PushPayload.self, from: opened)
        #expect(decoded.v == 1)
        #expect(decoded.kind == .alert)
        #expect(decoded.eventID == "approval:7f3a1c")
        #expect(decoded.sessionID == "550e8400-e29b-41d4-a716-446655440000")
        #expect(decoded.title == "Fix router clash")
        #expect(decoded.project == "harbor-api")
        #expect(decoded.body == "Deletes 14 files in dist, and does more")
        #expect(decoded.why == "approval")
        #expect(decoded.asksID == "7f3a1c")
        #expect(decoded.atStake)
        #expect(!decoded.fitsBanner)
        #expect(!decoded.mayAlways)
        #expect(decoded.badge == 2)
        #expect(!decoded.quiet)
        #expect(decoded.dismissIDs == ["approval:6a1b2c"])
        #expect(decoded.live?.needsYou == 2)
        #expect(decoded.live?.working == 1)
        #expect(decoded.live?.ready == 0)
        #expect(decoded.live?.phase == .needsYou)
        #expect(decoded.live?.startedAt != nil)
    }
}

struct NotificationPolicyTests {
    @Test func safeCommandAllowsOneTapAndOptionalAlwaysHere() {
        let safe = PushPayload(
            kind: .alert,
            eventID: "approval:1",
            sessionID: "s1",
            title: "Run tests",
            project: "harbor-api",
            body: "Waiting to run `pytest`",
            why: "approval",
            asksID: "1",
            atStake: false,
            fitsBanner: true,
            mayAlways: false,
            badge: 1
        )
        let d1 = NotificationPolicy.decision(for: safe)
        #expect(d1.category == .commandSafe)
        #expect(!d1.requiresFaceID)
        #expect(d1.allowsBackgroundAllow)
        #expect(d1.actions.map(\.id) == [.allow, .deny])
        #expect(d1.actions.map(\.title) == [NotificationCopy.allow, NotificationCopy.deny])
        #expect(d1.hasSound)

        let resolvedAllow = NotificationPolicy.resolveTap(
            actionID: .allow,
            category: d1.category,
            sessionID: "s1",
            asksID: "1",
            why: "approval",
            atStake: false
        )
        #expect(resolvedAllow == .sendDecision(decision: "allow", asksID: "1", sessionID: "s1"))
        #expect(NotificationPolicy.resolveTap(
            actionID: .alwaysAllow,
            category: d1.category,
            sessionID: "s1",
            asksID: "1",
            why: "approval",
            atStake: false
        ) == .ignore)

        var always = safe
        always.mayAlways = true
        let d2 = NotificationPolicy.decision(for: always)
        #expect(d2.category == .commandSafeAlways)
        #expect(d2.actions.map(\.id) == [.allow, .deny, .alwaysAllow])
        #expect(d2.actions.last?.requiresForeground == true)
        #expect(d2.actions.map(\.title) == [NotificationCopy.allow, NotificationCopy.deny, NotificationCopy.alwaysHere])
        #expect(NotificationPolicy.resolveTap(
            actionID: .alwaysAllow,
            category: d2.category,
            sessionID: "s1",
            asksID: "1",
            why: "approval",
            atStake: false
        ) == .sendDecision(decision: "always_allow", asksID: "1", sessionID: "s1"))
    }

    @Test func atStakeRequiresFaceIDAndNeverAllowsBackgroundApproval() {
        let fittingAtStake = PushPayload(
            kind: .alert,
            eventID: "approval:2",
            sessionID: "s1",
            title: "Clean dist",
            body: "Deletes dist",
            why: "approval",
            asksID: "2",
            atStake: true,
            fitsBanner: true,
            mayAlways: true
        )
        let iosDecision = NotificationPolicy.decision(for: fittingAtStake, isMac: false)
        #expect(iosDecision.category == .commandAtStake)
        #expect(iosDecision.requiresFaceID)
        #expect(!iosDecision.allowsBackgroundAllow)
        #expect(iosDecision.actions.map(\.id) == [.review, .deny])
        #expect(iosDecision.actions[0].title == NotificationCopy.allow)
        #expect(iosDecision.actions[0].requiresForeground)
        #expect(iosDecision.actions[0].requiresAuthentication)
        #expect(iosDecision.actions[1].isDestructive)

        let macDecision = NotificationPolicy.decision(for: fittingAtStake, isMac: true)
        #expect(macDecision.actions[0].title == NotificationCopy.review)

        // Even if a handler passes `.allow` or `.alwaysAllow` with `atStake: true` on safe
        // categories, policy redirects to approval review with Face ID.
        #expect(NotificationPolicy.resolveTap(
            actionID: .allow,
            category: .commandAtStake,
            sessionID: "s1",
            asksID: "2",
            why: "approval",
            atStake: true
        ) == .openApproval(sessionID: "s1", asksID: "2", requiresFaceID: true))
        #expect(NotificationPolicy.resolveTap(
            actionID: .allow,
            category: .commandSafe,
            sessionID: "s1",
            asksID: "2",
            why: "approval",
            atStake: true
        ) == .openApproval(sessionID: "s1", asksID: "2", requiresFaceID: true))
        #expect(NotificationPolicy.resolveTap(
            actionID: .alwaysAllow,
            category: .commandSafeAlways,
            sessionID: "s1",
            asksID: "2",
            why: "approval",
            atStake: true
        ) == .openApproval(sessionID: "s1", asksID: "2", requiresFaceID: true))
        #expect(NotificationPolicy.resolveTap(
            actionID: .alwaysAllow,
            category: .commandAtStake,
            sessionID: "s1",
            asksID: "2",
            why: "approval",
            atStake: true
        ) == .openApproval(sessionID: "s1", asksID: "2", requiresFaceID: true))
        #expect(NotificationPolicy.resolveTap(
            actionID: .review,
            category: .commandAtStake,
            sessionID: "s1",
            asksID: "2",
            why: "approval",
            atStake: true
        ) == .openApproval(sessionID: "s1", asksID: "2", requiresFaceID: true))
        #expect(NotificationPolicy.resolveTap(
            actionID: .deny,
            category: .commandAtStake,
            sessionID: "s1",
            asksID: "2",
            why: "approval",
            atStake: true
        ) == .sendDecision(decision: "refuse", asksID: "2", sessionID: "s1"))
    }

    @Test func fitsBannerFalseAlwaysUsesReview() {
        let summarizedAtStake = PushPayload(
            kind: .alert,
            eventID: "approval:3",
            sessionID: "s1",
            title: "Fix router clash",
            body: "Deletes 14 files in dist, and does more",
            why: "approval",
            asksID: "3",
            atStake: true,
            fitsBanner: false,
            mayAlways: true
        )
        let d1 = NotificationPolicy.decision(for: summarizedAtStake)
        #expect(d1.category == .commandReview)
        #expect(d1.requiresFaceID)
        #expect(!d1.allowsBackgroundAllow)
        #expect(d1.actions.map(\.id) == [.review, .deny])
        #expect(d1.actions[0].title == NotificationCopy.review)

        let longSafe = PushPayload(
            kind: .alert,
            eventID: "approval:4",
            sessionID: "s1",
            title: "Long command",
            body: "Waiting to run a long command",
            why: "approval",
            asksID: "4",
            atStake: false,
            fitsBanner: false,
            mayAlways: true
        )
        let d2 = NotificationPolicy.decision(for: longSafe)
        #expect(d2.category == .commandReview)
        #expect(!d2.requiresFaceID)
        #expect(!d2.allowsBackgroundAllow)
        #expect(d2.actions[0].title == NotificationCopy.review)

        for action in [NotificationActionID.allow, .alwaysAllow] {
            #expect(NotificationPolicy.resolveTap(
                actionID: action,
                category: .commandReview,
                sessionID: "s1",
                asksID: "4",
                why: "approval",
                atStake: false
            ) == .openApproval(sessionID: "s1", asksID: "4", requiresFaceID: false))
            #expect(NotificationPolicy.resolveTap(
                actionID: action,
                category: .commandReview,
                sessionID: "s1",
                asksID: "3",
                why: "approval",
                atStake: true
            ) == .openApproval(sessionID: "s1", asksID: "3", requiresFaceID: true))
        }

        let missingBody = PushPayload(
            kind: .alert,
            eventID: "approval:5",
            sessionID: "s1",
            title: "Run tests",
            body: nil,
            why: "approval",
            asksID: "5",
            atStake: false,
            fitsBanner: true
        )
        let d3 = NotificationPolicy.decision(for: missingBody)
        #expect(d3.category == .commandReview)
        #expect(!d3.allowsBackgroundAllow)
        #expect(d3.actions.map(\.title) == [NotificationCopy.review, NotificationCopy.deny])

        let blankBody = PushPayload(
            kind: .alert,
            eventID: "approval:6",
            sessionID: "s1",
            title: "Run tests",
            body: "   ",
            why: "approval",
            asksID: "6",
            atStake: false,
            fitsBanner: true
        )
        let d4 = NotificationPolicy.decision(for: blankBody)
        #expect(d4.category == .commandReview)
        #expect(!d4.allowsBackgroundAllow)
        #expect(d4.actions.map(\.title) == [NotificationCopy.review, NotificationCopy.deny])
    }

    @Test func questionsSecretsChoicesAndTitleTruncation() {
        let question = PushPayload(kind: .alert, eventID: "question:q1", sessionID: "s1", title: "Dates", body: "Which format?", why: "question", asksID: "q1")
        #expect(NotificationPolicy.decision(for: question).category == .answer)
        #expect(NotificationPolicy.decision(for: question).actions.map(\.title) == [NotificationCopy.answer])

        let secret = PushPayload(kind: .alert, eventID: "secret:e1", sessionID: "s1", title: "Key", body: "Needs API_KEY", why: "secret", asksID: "e1")
        #expect(NotificationPolicy.decision(for: secret).category == .answer)

        let noAsks = PushPayload(kind: .alert, eventID: "approval:x", sessionID: "s1", title: "Missing", why: "approval", atStake: false, fitsBanner: true)
        #expect(NotificationPolicy.decision(for: noAsks).category == .plain)

        let blankIDs = PushPayload(
            kind: .alert,
            eventID: "approval:blank",
            sessionID: "   ",
            title: "   ",
            body: "Waiting to run `pytest`",
            why: "approval",
            asksID: "   ",
            atStake: false,
            fitsBanner: true
        )
        let blankDecision = NotificationPolicy.decision(for: blankIDs)
        #expect(blankDecision.category == .plain)
        #expect(!blankDecision.allowsBackgroundAllow)
        #expect(blankDecision.title == NotificationCopy.appName)
        #expect(blankDecision.sessionID == nil)
        #expect(blankDecision.asksID == nil)
        #expect(blankDecision.threadIdentifier == nil)

        let questionWithoutSession = PushPayload(kind: .alert, eventID: "question:q2", sessionID: nil, why: "question", asksID: "q2")
        #expect(NotificationPolicy.decision(for: questionWithoutSession).category == .plain)
        let questionBlankSession = PushPayload(kind: .alert, eventID: "question:q3", sessionID: "   ", why: "question", asksID: "q3")
        #expect(NotificationPolicy.decision(for: questionBlankSession).category == .plain)

        let prNeedsYou = PushPayload(kind: .alert, eventID: "work:s1:request_open:1", sessionID: "s1", title: "PR", body: "Changes requested", why: "request_open", state: "needs_you")
        #expect(NotificationPolicy.shouldAlert(for: prNeedsYou, choice: .needsYou))
        #expect(NotificationPolicy.decision(for: prNeedsYou).hasSound)
        let prReady = PushPayload(kind: .alert, eventID: "work:s1:request_open:2", sessionID: "s1", title: "PR", body: "Ready to merge", why: "request_open", state: "ready")
        #expect(!NotificationPolicy.shouldAlert(for: prReady, choice: .needsYou))
        #expect(NotificationPolicy.shouldAlert(for: prReady, choice: .alsoReady))
        #expect(!NotificationPolicy.decision(for: prReady).hasSound)
        let prWorking = PushPayload(kind: .alert, eventID: "work:s1:request_open:3", sessionID: "s1", title: "PR", body: "Checks running", why: "request_open", state: "working")
        #expect(!NotificationPolicy.shouldAlert(for: prWorking, choice: .alsoReady))
        let stoppedDone = PushPayload(kind: .alert, eventID: "work:s1:stopped:1", sessionID: "s1", title: "Stopped", body: "Stopped by you", why: "stopped", state: "done")
        #expect(!NotificationPolicy.shouldAlert(for: stoppedDone, choice: .needsYou))
        let answeredDone = PushPayload(kind: .alert, eventID: "work:s1:answered:1", sessionID: "s1", title: "Answered", body: "Answered", why: "answered", state: "done")
        #expect(!NotificationPolicy.shouldAlert(for: answeredDone, choice: .alsoReady))

        #expect(!NotificationPolicy.shouldAlert(state: "needs_you", choice: .off))
        #expect(NotificationPolicy.shouldAlert(state: "needs_you", choice: .needsYou))
        #expect(!NotificationPolicy.shouldAlert(state: "ready", choice: .needsYou))
        #expect(NotificationPolicy.shouldAlert(state: "ready", choice: .alsoReady))
        #expect(!NotificationPolicy.shouldAlert(state: "working", choice: .alsoReady))
        #expect(!NotificationPolicy.shouldAlert(state: "done", choice: .alsoReady))

        let readyPayload = PushPayload(kind: .alert, eventID: "work:s1:checked:1", sessionID: "s1", title: "Done", body: "34 checks passed", why: "checked")
        #expect(!NotificationPolicy.decision(for: readyPayload).hasSound)
        let quietApproval = PushPayload(kind: .alert, eventID: "approval:5", sessionID: "s1", title: "Ask", why: "approval", asksID: "5", quiet: true)
        #expect(!NotificationPolicy.decision(for: quietApproval).hasSound)

        let longTitle = "Refactor the authentication middleware for multi region deploys"
        let truncated = NotificationPolicy.truncateTitle(longTitle)
        #expect(truncated.count <= 48)
        #expect(truncated.hasSuffix("…"))
        #expect(!truncated.contains("multi "))
    }

    @Test func badgeCountsOnlyNeedsYouAndHandles200Overflow() throws {
        var sessions: [SessionSummary] = []
        for index in 0..<200 {
            let work = try Made.work("needs_you", "approval", "Deletes file \(index)", [
                "order": 200 - index,
                "event_id": "approval:\(index)",
                "asks": ["kind": "approval", "id": "a\(index)", "at_stake": true, "fits_banner": false],
            ])
            sessions.append(try Made.session("n\(index)", work: work))
        }
        for index in 0..<5 {
            sessions.append(try Made.session("w\(index)", work: try Made.work("working", "writing", "Writing file")))
            sessions.append(try Made.session("r\(index)", work: try Made.work("ready", "checked", "34 passed", ["seen": false])))
            sessions.append(try Made.session("d\(index)", work: try Made.work("done", "answered", "Answered")))
        }

        let now = Date(timeIntervalSince1970: 1_766_706_000)
        #expect(WorkNotifications.badgeCount(for: sessions) == 200)
        #expect(WorkNotifications.badgeLabel(for: sessions) == "200")
        #expect(WorkNotifications.badgeLabel(for: []) == nil)

        let live = WorkNotifications.liveState(from: sessions, now: now)
        #expect(live.needsYou == 200)
        #expect(live.working == 5)
        #expect(live.ready == 5)
        #expect(live.phase == .needsYou)
        #expect(live.sessionID == "n199")
        #expect(live.title == "n199")
        #expect(NotificationPolicy.liveHeadline(live, now: now) == "200 need you, 5 working")
        #expect(NotificationPolicy.liveCompactLabel(live, now: now) == "200 need you")
        #expect(NotificationPolicy.overflowSummary(needsYouCount: 4) == "4 more sessions need you")
        #expect(NotificationPolicy.overflowSummary(needsYouCount: 1) == "1 more session needs you")
        #expect(NotificationPolicy.overflowSummary(needsYouCount: 0) == nil)
    }

    @Test func staleLiveActivityAndClearReduction() {
        let base = Date(timeIntervalSince1970: 1_766_706_000)
        let live = LiveState(
            needsYou: 1,
            working: 2,
            ready: 0,
            updatedAt: base.timeIntervalSince1970,
            startedAt: base.timeIntervalSince1970 - 48,
            title: "Fix router clash",
            body: "Deletes 14 files in dist",
            sessionID: "550e8400"
        )
        #expect(live.deepLinkURL.absoluteString == "hypergravity://session/550e8400")
        #expect(live.countsOnly.deepLinkURL.absoluteString == "hypergravity://session")
        #expect(live.countsOnly.title == nil)
        #expect(live.countsOnly.body == nil)
        #expect(!live.isStale(now: base.addingTimeInterval(15 * 60 - 1)))
        #expect(NotificationPolicy.liveHeadline(live, now: base.addingTimeInterval(60)) == "1 needs you, 2 working")
        #expect(live.isStale(now: base.addingTimeInterval(15 * 60)))
        #expect(NotificationPolicy.liveHeadline(live, now: base.addingTimeInterval(15 * 60)) == NotificationCopy.liveStale)
        #expect(NotificationPolicy.liveCompactLabel(live, now: base.addingTimeInterval(15 * 60)) == NotificationCopy.liveStale)

        let clearWorking = PushPayload(kind: .clear, eventID: "", badge: 0, dismissIDs: ["approval:1"])
        let afterClear = NotificationPolicy.reduce(current: live, payload: clearWorking, now: base.addingTimeInterval(10))
        #expect(afterClear.needsYou == 0)
        #expect(afterClear.working == 2)
        #expect(afterClear.phase == .working)
        #expect(afterClear.title == nil)
        #expect(afterClear.body == nil)
        #expect(afterClear.sessionID == nil)

        // Clearing the matching top session clears its text even when other approvals remain.
        let sameSessionClear = PushPayload(kind: .clear, eventID: "", sessionID: "550e8400", badge: 1, dismissIDs: ["approval:1"])
        let afterSameClear = NotificationPolicy.reduce(current: live, payload: sameSessionClear, now: base.addingTimeInterval(12))
        #expect(afterSameClear.needsYou == 1)
        #expect(afterSameClear.title == nil)
        #expect(afterSameClear.body == nil)
        #expect(afterSameClear.sessionID == nil)

        // A lower-priority ready alert must not replace an active top session when live omits text.
        let readyAlert = PushPayload(
            kind: .alert,
            eventID: "work:s2:checked:1",
            sessionID: "s2",
            title: "Tests",
            body: "34 passed",
            why: "checked",
            live: LiveState(needsYou: 1, working: 2, ready: 1),
            state: "ready"
        )
        let afterReady = NotificationPolicy.reduce(current: live, payload: readyAlert, now: base.addingTimeInterval(14))
        #expect(afterReady.title == "Fix router clash")
        #expect(afterReady.body == "Deletes 14 files in dist")
        #expect(afterReady.sessionID == "550e8400")
        #expect(afterReady.ready == 1)

        // An alert without sessionID must not inherit current's sessionID.
        let summaryNoID = PushPayload(
            kind: .alert,
            eventID: "summary:1",
            sessionID: nil,
            title: NotificationCopy.appName,
            body: NotificationCopy.manyNeedYou(4),
            why: "approval",
            live: LiveState(needsYou: 5, working: 0),
            state: "needs_you"
        )
        let afterNoID = NotificationPolicy.reduce(current: live, payload: summaryNoID, now: base.addingTimeInterval(16))
        #expect(afterNoID.title == NotificationCopy.appName)
        #expect(afterNoID.body == "4 more sessions need you")
        #expect(afterNoID.sessionID == nil)

        // A summary reason keeps the active top session when live omits text.
        let summaryReason = PushPayload(
            kind: .alert,
            eventID: "summary:2",
            sessionID: nil,
            title: NotificationCopy.appName,
            body: NotificationCopy.manyNeedYou(4),
            why: "summary_needs_you",
            live: LiveState(needsYou: 5, working: 0),
            state: "needs_you"
        )
        let afterSummaryReason = NotificationPolicy.reduce(current: live, payload: summaryReason, now: base.addingTimeInterval(18))
        #expect(afterSummaryReason.title == "Fix router clash")
        #expect(afterSummaryReason.body == "Deletes 14 files in dist")
        #expect(afterSummaryReason.sessionID == "550e8400")

        // Un-timestamped LiveState has no staleDate, matching isStale(now:) == false.
        let untimestamped = LiveState(needsYou: 1, working: 0, ready: 0, updatedAt: 0)
        #expect(!untimestamped.isStale(now: base))
        #expect(untimestamped.staleDate == nil)
        #expect(live.staleDate == base.addingTimeInterval(15 * 60))

        let clearAll = PushPayload(
            kind: .clear,
            eventID: "",
            badge: 0,
            dismissIDs: ["approval:1"],
            live: LiveState(needsYou: 0, working: 0, ready: 1)
        )
        let idle = NotificationPolicy.reduce(current: afterClear, payload: clearAll, now: base.addingTimeInterval(20))
        #expect(!idle.shouldShow)
        #expect(idle.phase == .ready)
        #expect(idle.title == nil)
        #expect(idle.startedAt == nil)
    }

    @Test func olderHelperDecodingDefaultsAreSafe() throws {
        let oldAsked = try Made.decode(Work.Asked.self, ["kind": "approval", "id": "a1"])
        #expect(oldAsked.atStake)
        #expect(!oldAsked.fitsBanner)

        let corruptAsked = try Made.decode(Work.Asked.self, ["kind": "approval", "id": "a1", "at_stake": "no", "fits_banner": NSNull()])
        #expect(corruptAsked.atStake)
        #expect(!corruptAsked.fitsBanner)

        let oldWork = try Made.work("needs_you", "approval", "Waiting", ["asks": ["kind": "approval", "id": "a1"]])
        #expect(oldWork.eventID == nil)
        #expect(oldWork.asks?.atStake == true)
        #expect(oldWork.asks?.fitsBanner == false)

        let newWork = try Made.work("needs_you", "approval", "Waiting to run `pytest`", [
            "event_id": "approval:a1",
            "asks": ["kind": "approval", "id": "a1", "at_stake": false, "fits_banner": true],
        ])
        #expect(newWork.eventID == "approval:a1")
        #expect(newWork.asks?.atStake == false)
        #expect(newWork.asks?.fitsBanner == true)
        #expect(try JSONDecoder().decode(Work.self, from: JSONEncoder().encode(newWork)) == newWork)

        let oldStatus = try Made.status()
        #expect(!oldStatus.pushReady)
        #expect(oldStatus.pushDevices == 0)

        let newStatus = try Made.status(["push_ready": true, "push_devices": 2])
        #expect(newStatus.pushReady)
        #expect(newStatus.pushDevices == 2)

        let clampedStatus = try Made.status(["push_devices": -3])
        #expect(clampedStatus.pushDevices == 0)

        let oldPayload = try Made.decode(PushPayload.self, ["kind": "alert", "event_id": "approval:a1"])
        #expect(oldPayload.v == 1)
        #expect(oldPayload.atStake)
        #expect(!oldPayload.fitsBanner)
        #expect(!oldPayload.mayAlways)
        #expect(!oldPayload.quiet)
        #expect(oldPayload.dismissIDs.isEmpty)

        let epochLive = try Made.decode(LiveState.self, ["needs_you": 1, "working": 0, "ready": 0, "phase": "needs_you", "updated_at": 1_766_706_000, "started_at": 1_766_705_952])
        #expect(epochLive.updatedAt == 1_766_706_000)
        #expect(epochLive.startedAt == 1_766_705_952)

        let isoLive = try Made.decode(LiveState.self, ["needs_you": 1, "working": 0, "ready": 0, "started_at": "2026-12-25T21:13:12Z"])
        #expect(isoLive.phase == .needsYou)
        #expect(isoLive.startedAt != nil)
    }

    @Test func workNotificationsAdaptsSessionsAndReconcilesEventIDs() throws {
        let safeWork = try Made.work("needs_you", "approval", "Waiting to run `swift test`", [
            "event_id": "approval:a1",
            "asks": ["kind": "approval", "id": "a1", "at_stake": false, "fits_banner": true],
            "next": ["do": "allow", "title": "Allow"],
            "also": [["do": "refuse", "title": "Deny"], ["do": "always_allow", "title": "Always here"]],
        ])
        let safeSession = try Made.session("s1", work: safeWork)
        let unseenReady = try Made.session("s2", work: try Made.work("ready", "checked", "34 passed", ["seen": false, "order": 10]))
        let seenReady = try Made.session("s3", work: try Made.work("ready", "checked", "10 passed", ["seen": true, "order": 11]))
        let oldWaiting = try Made.session("s4", work: nil, with: ["has_pending_approval": true])

        let decision = try #require(WorkNotifications.decision(for: safeSession, choice: .needsYou, badge: 2))
        #expect(decision.category == .commandSafeAlways)
        #expect(decision.eventID == "approval:a1")
        #expect(decision.subtitle == "fieldnotes")
        let emptySafeWork = try Made.work("needs_you", "approval", "   ", [
            "event_id": "approval:empty",
            "asks": ["kind": "approval", "id": "empty", "at_stake": false, "fits_banner": true],
        ])
        let emptySafeSession = try Made.session("s5", work: emptySafeWork)
        let emptyDecision = try #require(WorkNotifications.decision(for: emptySafeSession, choice: .needsYou, badge: 3))
        #expect(emptyDecision.category == .commandReview)
        #expect(!emptyDecision.allowsBackgroundAllow)
        #expect(WorkNotifications.payload(for: safeSession, badge: 2)?.state == "needs_you")
        #expect(WorkNotifications.decision(for: unseenReady, choice: .needsYou, badge: 2) == nil)
        #expect(WorkNotifications.decision(for: unseenReady, choice: .alsoReady, badge: 2)?.hasSound == false)
        #expect(WorkNotifications.badgeCount(for: [safeSession, unseenReady, seenReady, oldWaiting]) == 2)
        #expect(WorkNotifications.activeEventIDs(in: [safeSession, unseenReady, seenReady, oldWaiting]) == [
            "approval:a1",
            "work:s2:checked:10",
        ])
    }

    @Test func copyStringsFollowContract() {
        #expect(NotificationCopy.liveNeedsYou(1) == "1 needs you")
        #expect(NotificationCopy.liveNeedsYou(200) == "200 need you")
        #expect(NotificationCopy.liveWorking(3) == "3 working")
        #expect(NotificationCopy.liveStale == "Can’t reach your computer")
        #expect(NotificationCopy.relayOff == "Turn on “Reach this computer from anywhere” on your computer for alerts while the app is closed.")
        #expect(NotificationCopy.title == "Notifications")
        #expect(NotificationCopy.openSettings == "Open Settings")
    }
}

struct ColorStoreMirrorTests {
    @Test func mirrorsToAndReadsFromSharedDefaults() {
        let (primary, cleanPrimary) = TestDefaults.make()
        let (shared, cleanShared) = TestDefaults.make()
        defer {
            cleanPrimary()
            cleanShared()
        }

        let appStore = ColorStore(defaults: primary, sharedDefaults: shared)
        appStore.settings.accent = .teal
        appStore.settings.background = .slate
        #expect(shared.data(forKey: ColorStore.key) != nil)

        // An extension with an empty standard container reads the mirrored settings.
        let (widgetDefaults, cleanWidget) = TestDefaults.make()
        defer { cleanWidget() }
        let widgetStore = ColorStore(defaults: widgetDefaults, sharedDefaults: shared)
        #expect(widgetStore.settings == appStore.settings)
        #expect(widgetStore.palette == appStore.palette)

        // Pre-existing primary settings mirror into an empty shared group on launch.
        let (freshShared, cleanFreshShared) = TestDefaults.make()
        defer { cleanFreshShared() }
        let relaunched = ColorStore(defaults: primary, sharedDefaults: freshShared)
        #expect(relaunched.settings.accent == .teal)
        #expect(freshShared.data(forKey: ColorStore.key) != nil)

        // Reset clears both stores.
        appStore.reset()
        #expect(primary.data(forKey: ColorStore.key) == nil)
        #expect(shared.data(forKey: ColorStore.key) == nil)

        // Corrupt primary data does not silently adopt stale shared settings or erase them.
        let encoded = try! JSONEncoder().encode(relaunched.settings)
        shared.set(encoded, forKey: ColorStore.key)
        primary.set(Data("broken".utf8), forKey: ColorStore.key)
        #expect(ColorStore(defaults: primary, sharedDefaults: shared).settings == .original)
        #expect(shared.data(forKey: ColorStore.key) == encoded)
        #expect(ColorStore(defaults: widgetDefaults, sharedDefaults: shared).settings == relaunched.settings)

        // Corrupt shared data read from an empty extension store stays untouched.
        let (corruptShared, cleanCorruptShared) = TestDefaults.make()
        defer { cleanCorruptShared() }
        corruptShared.set(Data("broken".utf8), forKey: ColorStore.key)
        #expect(ColorStore(defaults: widgetDefaults, sharedDefaults: corruptShared).settings == .original)
        #expect(corruptShared.data(forKey: ColorStore.key) == Data("broken".utf8))
    }
}
