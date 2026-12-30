import SwiftUI
import XCTest

@MainActor final class ProjectIconTests: XCTestCase {
    private var client: APIClient {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [IconFixture.self]
        return APIClient(config: ConnectionConfig(macName: "Orbit", lanURL: "http://127.0.0.1:19543", token: "fixture"),
                         urlSessionConfiguration: configuration)
    }

    func testRevisionKeepsImageButUpdatesSourceAndCanClearIt() async throws {
        let api = client
        let first = try await ProjectArtwork().updated(path: "/Orbit", client: api)
        XCTAssertEqual(first.revision, "one")
        XCTAssertEqual(first.source, "automatic")
        let image = try XCTUnwrap(first.image)
        let second = try await first.updated(path: "/Orbit", client: api)
        XCTAssertTrue(second.image === image)
        XCTAssertEqual(second.source, "custom")
        XCTAssertFalse(second.canRestore)
        let hidden = try await second.updated(path: "/Hidden", client: api)
        XCTAssertNil(hidden.image)
        XCTAssertEqual(hidden.source, "hidden")
        XCTAssertEqual(hidden.revision, "two")
        let old = try await ProjectArtwork().updated(path: "/Old", client: api)
        XCTAssertNotNil(old.image)
        XCTAssertNil(old.source)
    }

    func testChosenArtworkIsResizedAndValidated() throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".png")
        defer { try? FileManager.default.removeItem(at: url) }
        let data = try Data(contentsOf: XCTUnwrap(Bundle(for: Self.self).url(forResource: "AppIcon-Default",
                                                                           withExtension: "png")))
        try data.write(to: url)
        let upload = try XCTUnwrap(ImageEncodingHelper.projectUpload(from: url))
        XCTAssertLessThan(upload.count, data.count)
        XCTAssertLessThanOrEqual(upload.count, 262144)
        let thumbnail = try XCTUnwrap(ImageEncodingHelper.projectThumbnail(upload))
        XCTAssertLessThanOrEqual(thumbnail.width, 96)
        try Data("<svg/>".utf8).write(to: url)
        XCTAssertNil(try ImageEncodingHelper.projectUpload(from: url))
    }

    func testProjectHeaderPicture() throws {
        guard let path = ProcessInfo.processInfo.environment["HG_ICON_PICTURE"] else { return }
        let client = self.client
        let content = HStack(spacing: 10) {
            ProjectIcon(path: "/Projects/Orbit", name: "Orbit", client: client, editable: true)
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: "Orbit").type(.macRowStrong).foregroundStyle(HG.ink)
                Text(verbatim: "/Projects/Orbit").type(.macNote).foregroundStyle(HG.muted)
            }
            Spacer()
        }.padding(.horizontal, 16).frame(width: 300, height: 56).background(HG.background)
        try render(content, to: URL(fileURLWithPath: path))
        let picture = ProjectArtwork(image: DeviceIcon.original.image(dark: false), revision: "one",
                                     source: "automatic", canRestore: true)
        let editor = ProjectIconEditor(path: "/Orbit", name: "Orbit", client: client, artwork: picture)
        try render(editor.frame(width: 300), to: URL(fileURLWithPath: path)
            .deletingLastPathComponent().appendingPathComponent("editor.png"))
    }

    private func render(_ content: some View, to url: URL) throws {
        let host = NSHostingView(rootView: content.environment(\.colorScheme, .dark))
        host.appearance = NSAppearance(named: .darkAqua)
        host.frame = CGRect(origin: .zero, size: host.fittingSize)
        host.layoutSubtreeIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.1))
        host.layoutSubtreeIfNeeded()
        host.frame = CGRect(origin: .zero, size: host.fittingSize)
        host.layoutSubtreeIfNeeded()
        let image = try XCTUnwrap(host.bitmapImageRepForCachingDisplay(in: host.bounds))
        host.cacheDisplay(in: host.bounds, to: image)
        let data = try XCTUnwrap(image.representation(using: .png, properties: [:]))
        try data.write(to: url)
    }
}

private final class IconFixture: URLProtocol {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        let image = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGPgUMoGAADLAJbUldPAAAAAAElFTkSuQmCC"
        let url = request.url!
        let query = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems
        let path = query?.first { $0.name == "path" }?.value
        let known = query?.first { $0.name == "known" }?.value
        let json: String
        if url.path == "/health" {
            json = #"{"status":"ok","app":"Hypergravity","hostname":"Orbit","version":"0.1.0"}"#
        } else if path == "/Old" {
            json = #"{"image":"\#(image)"}"#
        } else if path == "/Hidden" {
            json = #"{"source":"hidden","revision":"two","image":""}"#
        } else if known == "one" {
            json = #"{"source":"custom","revision":"one","can_restore":false}"#
        } else {
            json = #"{"source":"automatic","revision":"one","image":"\#(image)","can_restore":true}"#
        }
        let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: "HTTP/1.1",
                                       headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(json.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}
