import XCTest
@testable import Phone

@MainActor
final class PermissionTests: XCTestCase {
    func testRefusalAndReturningFromSettings() async throws {
        let system = SamplePermissions(phone: true)
        system.denied = [.notifications]
        let guide = PermissionGuide(system)
        await guide.refresh()
        let notifications = try XCTUnwrap(guide.remaining.first)
        guide.allow(notifications, advance: true)
        await guide.finishRequest()
        guide.skip(notifications)
        XCTAssertEqual(guide.remaining.first, [.microphone, .speech])
        XCTAssertEqual(AccessItem.notifications.action(in: guide.report), Copy.Permissions.settings)
        XCTAssertEqual(AccessItem.disk.action(in: guide.report), Copy.Permissions.settings)
        let wire = try JSONDecoder().decode(AccessReport.self, from: JSONEncoder().encode(guide.report))
        XCTAssertTrue(wire.settings.isEmpty)
        XCTAssertEqual(wire.states, guide.report.states)
        system.denied.removeAll()
        guide.allow([.notifications], advance: false)
        await guide.finishRequest()
        XCTAssertTrue(guide.report[.notifications])
        XCTAssertEqual(guide.remaining.first, [.microphone, .speech])
    }

    func testTwoRefusedVoicePermissionsOpenSettingsOnlyOnce() async {
        let system = SamplePermissions(phone: true)
        system.report[.notifications] = true
        system.report.settings = [.microphone, .speech]
        system.denied = [.microphone, .speech]
        let guide = PermissionGuide(system)
        await guide.refresh()
        guide.allow([.microphone, .speech], advance: true)
        await guide.finishRequest()
        XCTAssertEqual(system.asked, [.microphone])
        XCTAssertEqual(guide.report.missing, [.microphone, .speech])
        XCTAssertTrue(guide.remaining.isEmpty)
    }

    func testOrderAndSingleRequests() async {
        let system = SamplePermissions()
        system.report[.documents] = true
        system.denied = [.network]
        let guide = PermissionGuide(system)
        await guide.refresh()
        while let step = guide.remaining.first {
            guide.allow(step, advance: true)
            guide.allow(step, advance: true)
            await guide.finishRequest()
        }
        XCTAssertEqual(system.asked, [.desktop, .downloads, .drives, .accessibility, .screen,
                                      .network, .login, .awake, .notifications, .microphone, .speech])
        XCTAssertEqual(guide.report.missing, [.network])
    }

    func testSettingsWaitUntilGivenSkippedOrClosed() async throws {
        let source = SamplePermissions()
        source.report.states = ["accessibility": false, "screen": false, "login": false]
        source.denied = [.accessibility, .screen, .login]
        let guide = PermissionGuide(source)
        await guide.refresh()
        for item: AccessItem in [.accessibility, .screen, .login] {
            guide.allow([item], advance: true)
            for _ in 0..<100 where guide.waiting == nil { await Task.yield() }
            XCTAssertEqual(guide.waiting, item)
            XCTAssertEqual(guide.remaining.first, [item])
            if item == .accessibility {
                source.report[item] = true
                try await Task.sleep(for: .milliseconds(1200))
                XCTAssertFalse(guide.busy)
            } else if item == .screen { guide.skip() }
            else { guide.cancel() }
            XCTAssertNil(guide.waiting)
        }
        XCTAssertEqual(guide.remaining, [[.login]])
    }

    func testRemoteSummary() {
        let source = SamplePermissions()
        source.report[.desktop] = true
        XCTAssertEqual(source.report.remoteMissing, [.documents, .downloads, .drives, .accessibility, .screen, .network, .login, .awake])
        XCTAssertEqual(MacPermissionNote(report: source.report).summary, "Your computer still needs Documents, Downloads and 6 more.")
    }

    func testClosingCancelsQueuedQuestions() async {
        let system = SamplePermissions(phone: true)
        let guide = PermissionGuide(system)
        await guide.refresh()
        guide.skip()
        guide.allow([.microphone, .speech], advance: true)
        guide.cancel()
        await Task.yield()
        XCTAssertTrue(system.asked.isEmpty)
        XCTAssertFalse(guide.busy)
    }

    func testNoVoiceWithoutInputAndNoSecondPressOnTheOldPage() async {
        let system = SamplePermissions(phone: true)
        system.report.states = ["notifications": false]
        system.denied = [.notifications]
        let guide = PermissionGuide(system)
        await guide.refresh()
        guide.allow([.notifications], advance: true)
        await guide.finishRequest()
        guide.allow([.notifications], advance: true)
        await guide.finishRequest()
        XCTAssertEqual(system.asked, [.notifications])
        XCTAssertTrue(guide.remaining.isEmpty)
    }

    func testPhoneSkipAndOldReport() async {
        let system = SamplePermissions(phone: true)
        let guide = PermissionGuide(system)
        await guide.refresh()
        XCTAssertEqual(guide.remaining, [[.notifications], [.microphone, .speech]])
        guide.skip()
        guide.skip()
        XCTAssertTrue(system.asked.isEmpty)
        XCTAssertTrue(guide.remaining.isEmpty)
        XCTAssertTrue(AccessReport().listed.isEmpty)
        XCTAssertTrue(AccessReport(states: ["/private/example": false]).missing.isEmpty)
    }
}

private final class BeforePermissions: URLProtocol {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}

    override func startLoading() {
        let health = request.url?.path == "/health"
        if !health { XCTAssertEqual(request.url?.path, "/api/permissions") }
        let body = health ? #"{"status":"ok","app":"Hypergravity","hostname":"Mac","version":"1"}"# : "{}"
        let response = HTTPURLResponse(url: request.url!, statusCode: health ? 200 : 404, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
}

extension PermissionTests {
    func testOlderHelperDoesNotInventMissingPermissions() async throws {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [BeforePermissions.self]
        let client = APIClient(config: ConnectionConfig(macName: "Test", lanURL: "http://127.0.0.1:1", token: "test"),
                               urlSessionConfiguration: config)
        let report = try await client.macPermissions()
        XCTAssertTrue(report.listed.isEmpty)
    }
}
