import Testing
@testable import HandsKit

/// No bundles are created and no program is started.
struct OwnTests {
    private let hands = "/Build/Contents/Helpers/Hands/Contents/MacOS/hypergravity-hands"
    private let helper = "/Build/Contents/Resources/helper/bin/hypergravity-helper"
    private let starter = "/Build/Contents/MacOS/Hypergravity"

    private func allowed(
        _ path: String? = nil, sandbox: Int32? = 0, team: String? = nil,
        by caller: String? = nil, from app: String? = nil, signers: [Int32: String] = [:]
    ) -> Bool {
        Own.allows(path ?? hands, sandbox: sandbox, team: team,
                   helper: .init(pid: 25, path: caller ?? helper), starter: .init(pid: 24, path: app ?? starter)) {
            signers[$0] == $1
        }
    }

    @Test func permissionOfTheParentIsOnlyForTests() {
        #expect(Own.start(only: nil, withParent: false, again: false, responsible: false) == .restart)
        #expect(Own.start(only: nil, withParent: false, again: true, responsible: false) == .refuse)
        #expect(Own.start(only: nil, withParent: false, again: true, responsible: true) == .work)
        #expect(Own.start(only: nil, withParent: true, again: false, responsible: false) == .refuse)
        #expect(Own.start(only: "Other", withParent: true, again: false, responsible: false) == .refuse)
        #expect(Own.start(only: Rules.testApp, withParent: true, again: false, responsible: false) == .work)
    }

    @Test func aCommandInASandboxCannotBorrowTheHands() {
        for path in [hands, "/Build/debug/hypergravity-hands"] {
            #expect(allowed(path))
            #expect(!allowed(path, sandbox: 1))
            #expect(!allowed(path, sandbox: -1))
            #expect(!allowed(path, sandbox: nil))
        }
        #expect(!allowed(""))
    }

    @Test func bothCallersMustBeInTheSameBuild() {
        #expect(allowed())
        #expect(!allowed(by: "/bin/sh"))
        #expect(!allowed(by: "/Other" + helper))
        #expect(!allowed(by: helper + "2"))
        #expect(!allowed(from: "/bin/sh"))
        #expect(!allowed(from: "/Other" + starter))
        #expect(!allowed(from: starter + " Tool"))
        #expect(!allowed("/Build/Contents/MacOS/hypergravity-hands"))
    }

    @Test func aSignedCopyWorksOnlyForTwoMatchingSignatures() {
        let team = "A1", both: [Int32: String] = [25: team, 24: team]
        #expect(allowed(team: team, signers: both))
        #expect(!allowed(team: team, signers: [24: team, 25: "B2"]))
        #expect(!allowed(team: team, signers: [25: team, 24: "B2"]))
        #expect(!allowed(team: team))
        #expect(!allowed(team: "", signers: [24: "", 25: ""]))
        #expect(!allowed(team: team, by: "/Other" + helper, signers: both))
        #expect(!allowed(team: team, from: "/Other" + starter, signers: both))
        #expect(!allowed("/Build/debug/hypergravity-hands", team: team, signers: both))
    }
}
