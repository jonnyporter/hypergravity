import Foundation
import UpdateKit
import XCTest

final class FirstInstallTests: XCTestCase {
    @MainActor func testDecliningDoesNotAskAgainUntilRequested() async throws {
        let name = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: name))
        defer { defaults.removePersistentDomain(forName: name) }
        let root = FileManager.default.temporaryDirectory
        let plan = try XCTUnwrap(Applications(source: root.appending(path: "Disk/Hypergravity.app"),
                                              system: root.appending(path: name),
                                              personal: root.appending(path: "Home/Applications")))
        var count = 0
        let declined = await FirstInstall.confirm(plan, defaults: defaults) { proposal in
            count += 1
            XCTAssertFalse(proposal.acceptsReturn)
            XCTAssertTrue(proposal.facts.contains(PathWords.short(plan.destination.path)))
            throw CancellationError()
        }
        XCTAssertFalse(declined)
        let again = await FirstInstall.confirm(plan, defaults: defaults) { _ in count += 1; return true }
        XCTAssertFalse(again)
        XCTAssertEqual(count, 1)
        defaults.set(false, forKey: FirstInstall.asked)
        let accepted = await FirstInstall.confirm(plan, defaults: defaults) { _ in true }
        XCTAssertTrue(accepted)
        defaults.set(false, forKey: FirstInstall.asked)
        let open = await FirstInstall.confirm(plan, defaults: defaults, installed: true) { proposal in
            XCTAssertEqual(proposal.action, Copy.Install.open)
            XCTAssertEqual(proposal.title, Copy.Install.present)
            return true
        }
        XCTAssertTrue(open)
    }
}
