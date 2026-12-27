import Foundation
import XCTest
@testable import UpdateKit

/// Stop a separate test process without unwinding the stack or closing the journal.
final class TerminationTests: XCTestCase {
    private struct Job: Codable {
        let step: PendingUpdate
        let key: Data
        let point: String
    }

    private func child(_ url: URL) throws {
        let folder = try UpdateFolder(url)
        let job = try XCTUnwrap(try folder.read(Job.self, "test-job"))
        let policy = try AppPolicy(requirement: UpdateRequirement.text(
            team: "", bundleID: UpdateSource.identifier, mode: .adHoc))
        let source = UpdateSource(url: URL(string: "https://example.invalid/list")!, keys: ["active": job.key],
                                  running: job.step.previous, number: 1, codeHash: nil, policy: policy,
                                  location: url.appending(path: "My renamed copy.app"))
        let exchange = try Exchange(UpdateStorage(folder: folder.child("private")), source)
        try exchange.run(job.step, start: { job.point != "reverted" }) {
            if String(describing: $0) == job.point { kill(getpid(), SIGKILL) }
        }
        XCTFail("The test process survived the requested boundary.")
    }

    func testKilledDuringExchange() throws {
        if let input = ProcessInfo.processInfo.environment["UPDATER_TEST_JOB"] {
            return try child(URL(filePath: input))
        }
        for point in Exchange.Point.allCases {
            let t = try UpdateTrial()
            let step = try t.stage().change
            let job = Job(step: step, key: t.key.publicKey.rawRepresentation, point: String(describing: point))
            try UpdateFolder(t.root).store(job, "test-job")
            let process = Process()
            process.executableURL = URL(filePath: CommandLine.arguments[0])
            process.arguments = ["-XCTest", "UpdateKitTests.TerminationTests/testKilledDuringExchange",
                                 Bundle(for: Self.self).bundlePath]
            var env = ProcessInfo.processInfo.environment
            env["UPDATER_TEST_JOB"] = t.root.path
            process.environment = env
            try process.run()
            process.waitUntilExit()
            XCTAssertEqual(process.terminationReason, .uncaughtSignal)
            XCTAssertEqual(process.terminationStatus, SIGKILL)
            let swap = try Exchange(t.store, t.source())
            if let pending = try t.store.state().pending { try swap.recover(pending) }
            let expected = point == .committed ? step.next : step.previous
            _ = try t.policy.check(t.installed, expected: expected)
            try swap.clean()
            XCTAssertNil(try t.store.state().pending)
        }
    }
}
