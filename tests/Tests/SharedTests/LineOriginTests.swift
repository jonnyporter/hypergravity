import Foundation
import Testing
@testable import Shared

struct LineOriginTests {
    @Test func decodesContractWhyLinePayload() throws {
        let originJSON: [String: Any] = [
            "kind": "step",
            "confidence": "exact",
            "is_held_back": false,
            "commit": "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678",
            "author": "Sam",
            "pull_request": 214,
            "date": "2026-12-03T18:10:00Z",
            "session": "9f8e7d6c",
            "step": "tc-14",
            "message": "Cap each IP to 10 requests per minute",
            "worker": "codex",
            "checks": [
                "state": "passed",
                "name": "pytest",
                "passed": 34,
                "failed": 0,
                "seconds": 12.1,
                "at": "2026-12-25T18:09:40Z",
            ],
        ]
        var payload = originJSON
        payload["file"] = "src/router.ts"
        payload["line"] = 42
        payload["message_id"] = "m-14"
        payload["note"] = "Asked Dec 3, Codex wrote it, 34 checks passed"
        payload["is_looking"] = false
        payload["origins"] = [originJSON, ["bad": true]]

        let why = try Made.decode(WhyLine.self, payload)
        #expect(why.file == "src/router.ts")
        #expect(why.line == 42)
        #expect(why.knownKind == .step)
        #expect(why.knownConfidence == .exact)
        #expect(!why.isHeldBack)
        #expect(why.shortCommit == "a1b2c3d")
        #expect(why.author == "Sam")
        #expect(why.pullRequest == 214)
        #expect(why.session == "9f8e7d6c")
        #expect(why.step == "tc-14")
        #expect(why.messageID == "m-14")
        #expect(why.message == "Cap each IP to 10 requests per minute")
        #expect(why.worker == "codex")
        #expect(why.checks?.state == "passed")
        #expect(why.checks?.passed == 34)
        #expect(why.canOpenMessage)
        #expect(why.origins.count == 1)
        #expect(why.primary?.shortCommit == "a1b2c3d")
        #expect(try JSONDecoder().decode(WhyLine.self, from: JSONEncoder().encode(why)) == why)
    }

    @Test func heldBackOriginNeverExposesMessageOrStep() throws {
        let why = try Made.decode(WhyLine.self, [
            "file": "src/auth.ts",
            "line": 12,
            "kind": "step",
            "is_held_back": true,
            "session": "s1",
            "step": "tc-1",
            "message_id": "m-1",
            "message": "SECRET_VALUE_SHOULD_NOT_APPEAR",
            "note": "Written in a session",
            "origins": [
                [
                    "kind": "step",
                    "is_held_back": true,
                    "session": "s1",
                    "step": "tc-1",
                    "message": "SECRET_VALUE_SHOULD_NOT_APPEAR",
                ]
            ],
        ])
        #expect(why.isHeldBack)
        #expect(why.message == nil)
        #expect(why.step == nil)
        #expect(why.messageID == nil)
        #expect(!why.canOpenMessage)
        #expect(why.primary?.message == nil)
        #expect(why.primary?.step == nil)
        #expect(why.primary?.canOpenMessage == false)
    }

    @Test func handlesCheckingMissingAndUnknownOriginKindsKindly() throws {
        let checking = try Made.decode(WhyLine.self, [
            "file": "src/app.ts",
            "line": 3,
            "is_looking": true,
            "origins": [],
        ])
        #expect(checking.isLooking)
        #expect(!checking.isEmpty)
        #expect(checking.displayNote == Copy.WhyLine.checking)

        let missing = try Made.decode(WhyLine.self, [
            "file": "src/app.ts",
            "line": 3,
            "origins": [],
        ])
        #expect(missing.isEmpty)
        #expect(missing.displayNote == Copy.WhyLine.missing)

        let unknown = try Made.decode(LineOrigin.self, [
            "kind": "future_kind",
            "confidence": "fuzzy",
            "checks": ["passed": 3],
        ])
        #expect(unknown.kind == "future_kind")
        #expect(unknown.knownKind == nil)
        #expect(unknown.knownConfidence == nil)
        #expect(unknown.checks?.state == nil)
        #expect(unknown.checks?.passed == 3)

        let blocked = try Made.decode(LineOrigin.self, [
            "kind": "step",
            "checks": ["state": "blocked", "name": "pytest", "failed": 1],
        ])
        #expect(blocked.checks?.state == "blocked")
        #expect(blocked.checks?.name == "pytest")
        #expect(blocked.checks?.failed == 1)

        let badChecks = try Made.decode(LineOrigin.self, [
            "kind": "step",
            "checks": "bad",
        ])
        #expect(badChecks.checks == nil)
    }

    @Test func heldBackFailsClosedForCorruptValuesAndPrimaryMismatch() throws {
        for raw: Any in [1, 0, "true", "false"] {
            let origin = try Made.decode(LineOrigin.self, [
                "kind": "step",
                "is_held_back": raw,
                "session": "s1",
                "step": "tc-1",
                "message": "SECRET_VALUE_SHOULD_NOT_APPEAR",
            ])
            #expect(origin.isHeldBack)
            #expect(origin.step == nil)
            #expect(origin.message == nil)
            #expect(!origin.canOpenMessage)

            let why = try Made.decode(WhyLine.self, [
                "file": "src/auth.ts",
                "line": 7,
                "kind": "step",
                "is_held_back": raw,
                "session": "s1",
                "step": "tc-1",
                "message_id": "m-1",
                "message": "SECRET_VALUE_SHOULD_NOT_APPEAR",
            ])
            #expect(why.isHeldBack)
            #expect(why.step == nil)
            #expect(why.messageID == nil)
            #expect(why.message == nil)
            #expect(!why.canOpenMessage)
        }

        let explicitNull = try Made.decode(LineOrigin.self, [
            "kind": "step",
            "is_held_back": NSNull(),
            "session": "s1",
            "step": "tc-1",
            "message": "Clean prompt",
        ])
        #expect(!explicitNull.isHeldBack)
        #expect(explicitNull.message == "Clean prompt")
        #expect(explicitNull.canOpenMessage)

        let primaryHeld = try Made.decode(WhyLine.self, [
            "file": "src/auth.ts",
            "line": 9,
            "kind": "step",
            "is_held_back": false,
            "session": "s1",
            "step": "tc-1",
            "message_id": "m-1",
            "message": "SECRET_VALUE_SHOULD_NOT_APPEAR",
            "origins": [
                [
                    "kind": "step",
                    "is_held_back": true,
                    "session": "s1",
                    "step": "tc-1",
                    "message": "SECRET_VALUE_SHOULD_NOT_APPEAR",
                ]
            ],
        ])
        #expect(primaryHeld.isHeldBack)
        #expect(primaryHeld.step == nil)
        #expect(primaryHeld.messageID == nil)
        #expect(primaryHeld.message == nil)
        #expect(!primaryHeld.canOpenMessage)

        let directHeld = WhyLine(
            file: "src/auth.ts",
            line: 9,
            kind: "step",
            isHeldBack: false,
            session: "s1",
            step: "tc-1",
            messageID: "m-1",
            message: "SECRET_VALUE_SHOULD_NOT_APPEAR",
            origins: [LineOrigin(kind: "step", isHeldBack: true, session: "s1")]
        )
        #expect(directHeld.isHeldBack)
        #expect(directHeld.step == nil)
        #expect(directHeld.messageID == nil)
        #expect(directHeld.message == nil)
        #expect(!directHeld.canOpenMessage)
    }

    @Test func originCanOpenMessageRequiresNonEmptyStep() throws {
        let missingStep = try Made.decode(LineOrigin.self, [
            "kind": "step",
            "is_held_back": false,
            "session": "s1",
        ])
        let emptyStep = try Made.decode(LineOrigin.self, [
            "kind": "step",
            "is_held_back": false,
            "session": "s1",
            "step": "",
        ])
        let withStep = try Made.decode(LineOrigin.self, [
            "kind": "step",
            "is_held_back": false,
            "session": "s1",
            "step": "tc-4",
        ])
        #expect(!missingStep.canOpenMessage)
        #expect(!emptyStep.canOpenMessage)
        #expect(withStep.canOpenMessage)
    }

    @Test func outsideGitOriginIsNotEmptyAndFormatsPresentFields() throws {
        let outside = try Made.decode(WhyLine.self, [
            "file": "src/router.ts",
            "line": 12,
            "kind": "git",
            "commit": "abcdef123456",
            "author": "Sam",
            "date": "2026-12-03T18:10:00Z",
            "origins": [],
        ])
        #expect(!outside.isEmpty)
        #expect(outside.knownKind == .git)
        #expect(!outside.canOpenMessage)
        #expect(Copy.WhyLine.outside(author: "Sam", date: "Dec 3") == "Committed by Sam on Dec 3, outside Hypergravity")
        #expect(Copy.WhyLine.outside(author: "Sam", date: nil) == "Committed by Sam, outside Hypergravity")
        #expect(Copy.WhyLine.outside(author: nil, date: "Dec 3") == "Committed on Dec 3, outside Hypergravity")
        #expect(Copy.WhyLine.outside(author: nil, date: nil) == "Committed outside Hypergravity")
        #expect(!Copy.WhyLine.timedOut.contains("\u{2014}"))
        #expect(!Copy.WhyLine.timedOut.contains("!"))
        #expect(!Copy.WhyLine.timedOut.contains("\u{00B7}"))
    }
}
