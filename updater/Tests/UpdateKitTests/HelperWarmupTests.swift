import Foundation
import XCTest
@testable import UpdateKit

final class HelperWarmupTests: XCTestCase {
    func testOnlyImportsWithPrivateSettings() throws {
        let root = try UpdateTrial.temporary()
        let task = HelperWarmup.process(in: root, home: root.appending(path: "scratch"))
        XCTAssertEqual(task.executableURL?.path, root.appending(path: "Contents/Resources/helper/bin/hypergravity-helper").path)
        XCTAssertEqual(task.arguments, ["-I", "-B", "-c", "import hypergravity_server.cli"])
        XCTAssertEqual(task.environment, ["HOME": root.appending(path: "scratch").path,
                                          "TMPDIR": root.appending(path: "scratch").path, "PATH": "/usr/bin:/bin"])
    }

    func testOnlyTheVerifiedStagedCopyIsWarmed() throws {
        for corrupt in [true, false] {
            let trial = try UpdateTrial()
            if corrupt {
                try Data([0]).write(to: trial.other.appending(path: "Contents/Resources/Notes.txt"))
            }
            let archive = try trial.archive()
            let file = try trial.store.folder.file("partial", O_CREAT | O_EXCL | O_WRONLY)
            try file.write(contentsOf: archive)
            try file.close()
            let source = trial.source()
            let offer = try trial.store.receive(trial.list(data: archive), source: source)
            let exchange = try Exchange(trial.store, source)
            var warmed: [Process] = []
            if corrupt {
                XCTAssertThrowsError(try exchange.prepare(offer.release) { warmed.append($0) })
                XCTAssertTrue(warmed.isEmpty)
            } else {
                let update = try exchange.prepare(offer.release) { warmed.append($0) }
                let staged = exchange.shelf.url.appending(path: update.change.slot.rawValue)
                XCTAssertEqual(warmed.count, 1)
                XCTAssertEqual(warmed.first?.executableURL?.path,
                               staged.appending(path: "Contents/Resources/helper/bin/hypergravity-helper").path)
                XCTAssertNil(try trial.store.folder.identity("unpack"))
            }
        }
    }

    func testWarmupEndsBeforeExchangeEvenIfItHangs() {
        let task = Process()
        task.executableURL = URL(filePath: "/bin/sleep")
        task.arguments = ["30"]
        HelperWarmup.run(task, timeout: 0.05)
        XCTAssertFalse(task.isRunning)
        XCTAssertEqual(task.terminationReason, .uncaughtSignal)
    }
}
