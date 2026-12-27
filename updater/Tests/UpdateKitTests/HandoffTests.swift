import AppKit
import XCTest
@testable import UpdateKit

final class HandoffTests: XCTestCase {
    func testLaunchConfigurationAndSingleUseAdmission() throws {
        let t = try UpdateTrial()
        let me = try XCTUnwrap(ProcessStamp.read(getpid()))
        let entry = Admission(change: UUID(), launcher: me, token: UUID())
        try t.store.folder.store(entry, "admission")
        let config = UpdateLaunch.configuration(ticket: entry.token)
        XCTAssertTrue(config.createsNewApplicationInstance)
        XCTAssertFalse(config.allowsRunningApplicationSubstitution)
        XCTAssertFalse(config.addsToRecentItems)
        let token = config.environment[Admission.variable]
        XCTAssertThrowsError(try entry.consume(t.store.folder, id: entry.change, token: nil))
        XCTAssertThrowsError(try entry.consume(t.store.folder, id: UUID(), token: token))
        try entry.consume(t.store.folder, id: entry.change, token: token)
        XCTAssertThrowsError(try entry.consume(t.store.folder, id: entry.change, token: token))
    }

    func testClosedPipeRefusesWithoutKillingTheSender() throws {
        let pipe = Pipe()
        try pipe.fileHandleForReading.close()
        XCTAssertThrowsError(try UpdateSession.write(Data([1]), to: pipe.fileHandleForWriting))
    }

    func testWaitForShortWriter() throws {
        let t = try UpdateTrial()
        let lock = try t.store.folder.lock("writing")
        DispatchQueue.global().asyncAfter(deadline: .now() + 0.12) { try? lock.close() }
        try t.store.change { $0.highest = 4 }
        XCTAssertEqual(try t.store.state().highest, 4)
    }

    func testAnAppAloneCannotReportAHealthyHelper() throws {
        let t = try UpdateTrial()
        let change = try t.stage().change
        let stamp = try XCTUnwrap(ProcessStamp.read(getpid()))
        let report = UpdateHealth(transaction: change.id, app: stamp, helper: stamp, build: change.next.build)
        XCTAssertFalse(report.matches(change, child: stamp))
    }

    func testActiveTimeAndTimeoutNotice() throws {
        let t = try UpdateTrial()
        let me = try XCTUnwrap(ProcessStamp.read(getpid()))
        let now = SuspendingClock.now
        var ticks = [now, now.advanced(by: .seconds(59)), now.advanced(by: .seconds(60))]
        XCTAssertThrowsError(try ProcessStamp.wait([me], now: { ticks.removeFirst() }))
        XCTAssertTrue(ticks.isEmpty)
        XCTAssertEqual(try UpdateProgram.waitForExit([me], app: t.installed, storage: t.store, seconds: 0), "timeout")
        XCTAssertEqual(try t.store.state().notice, "timeout")
        _ = try t.policy.check(t.installed, expected: t.source().running)
    }

    func testAnIndependentProgramMustClose() throws {
        let t = try UpdateTrial()
        let executable = t.installed.appending(path: "Contents/Helpers/wait")
        try t.files.copyItem(at: URL(filePath: "/bin/sleep"), to: executable)
        let other = Process()
        other.executableURL = executable
        other.arguments = ["30"]
        try other.run()
        defer { if other.isRunning { other.terminate(); other.waitUntilExit() } }
        let pid = other.processIdentifier
        XCTAssertTrue(try ProcessStamp.processes().contains(pid))
        XCTAssertEqual(ProcessStamp.path(pid), executable.path)
        try ProcessStamp.ensureFree(t.installed, except: [pid])
        XCTAssertEqual(try UpdateProgram.waitForExit([], app: t.installed, storage: t.store), "bundleBusy")
        other.terminate()
        other.waitUntilExit()
        XCTAssertNil(try UpdateProgram.waitForExit([], app: t.installed, storage: t.store))
    }

    func testRestorationWithoutNotarizationStillRequiresTheRightSigner() throws {
        let t = try UpdateTrial()
        let expired = AppPolicy(requirement: t.policy.requirement + " and notarized")
        XCTAssertThrowsError(try expired.check(t.installed, expected: t.source().running))
        _ = try expired.restoration.check(t.installed, expected: t.source().running)
        let release = AppPolicy(requirement: try UpdateRequirement.text(team: "AAAAAAAAAA", bundleID: UpdateSource.identifier))
        XCTAssertTrue(release.restoration.requirement.contains("AAAAAAAAAA"))
        XCTAssertTrue(release.restoration.requirement.contains("anchor apple generic"))
        XCTAssertFalse(release.restoration.requirement.contains("notarized"))
        XCTAssertThrowsError(try release.restoration.check(t.installed, expected: t.source().running))
        let step = try t.stage().change
        try Exchange(t.store, t.source()).run(step, start: { true })
        XCTAssertFalse(step.slot.rawValue.hasSuffix(".app"))
        try Data([1]).write(to: Exchange(t.store, t.source("2")).shelf.url
            .appending(path: step.slot.rawValue + "/Contents/Resources/Notes.txt"))
        XCTAssertThrowsError(try t.store.prepare(nil, from: t.source("2")))
    }

    func testAHandLaunchCannotStartAHelperDuringTheSwap() throws {
        let t = try UpdateTrial()
        let exchange = try t.store.folder.lock("exchange")
        defer { try? exchange.close() }
        XCTAssertThrowsError(try UpdateSession(t.source(), storage: t.store)) {
            XCTAssertEqual($0 as? UpdateFault, .exchanging)
        }
        let instance = try t.store.folder.lock("instance")
        defer { try? instance.close() }
        XCTAssertThrowsError(try UpdateSession(t.source(), storage: t.store)) {
            XCTAssertEqual($0 as? UpdateFault, .exchanging)
        }
    }

    func testForeignProcessCannotBlockRecovery() throws {
        let t = try UpdateTrial()
        let step = try t.stage().change
        let swap = try Exchange(t.store, t.source())
        let other = Process()
        defer { if other.isRunning { other.terminate(); other.waitUntilExit() } }
        XCTAssertThrowsError(try swap.run(step) {
            let executable = t.installed.appending(path: "Contents/Helpers/wait")
            try t.files.copyItem(at: URL(filePath: "/bin/sleep"), to: executable)
            other.executableURL = executable
            other.arguments = ["30"]
            try other.run()
            XCTAssertThrowsError(try ProcessStamp.ensureFree(t.installed, except: []))
            XCTAssertNil(try UpdateProgram.waitForExit([], app: t.installed, storage: t.store, recovery: true))
            return false
        }) { XCTAssertEqual($0 as? UpdateFault, .startup) }
        XCTAssertTrue(other.isRunning)
        XCTAssertNil(try t.store.state().pending)
        _ = try t.policy.check(t.installed, expected: step.previous)
        _ = try UpdateSession(t.source(), storage: t.store)
    }

    func testRecoveryIsDistinctFromAnotherCopy() throws {
        let t = try UpdateTrial()
        let step = try t.stage().change
        let exchange = try Exchange(t.store, t.source())
        XCTAssertThrowsError(try exchange.run(step, start: { throw UpdateFault.startup }))
        var handedOff: UUID?
        XCTAssertThrowsError(try UpdateSession(t.source("2"), storage: t.store, recover: { handedOff = $0.id })) {
            XCTAssertEqual($0 as? UpdateFault, .recovering)
        }
        XCTAssertEqual(handedOff, step.id)
        try exchange.recover(step)
        let lock = try t.store.folder.lock("instance")
        defer { try? lock.close() }
        XCTAssertThrowsError(try UpdateSession(t.source(), storage: t.store)) {
            XCTAssertEqual($0 as? UpdateFault, .busy)
        }
    }
}
