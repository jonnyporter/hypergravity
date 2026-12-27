import SwiftUI
import XCTest

/// The line under finished work and the list it opens, drawn without a window.
@MainActor
final class AskedPictureTests: XCTestCase {
    private var check: AskedCheck {
        AskedCheck(
            agentName: "Claude Code, Haiku",
            points: [
                AskedPoint(id: "1", quote: "make it ask before signing out", answer: "missing", note: "Signing out happens at once."),
                AskedPoint(id: "2", quote: "don’t touch the header", answer: "partly", note: "The header has a new line.",
                           path: "site/index.html", line: 4),
                AskedPoint(id: "3", quote: "Add a Sign out button", answer: "done", path: "site/index.html", line: 12),
            ],
            extra: [AskedExtra(path: "package.json", text: "A new package was added.")],
            verdict: AskedVerdict(kind: "missing", total: 3, missing: 2, unsure: 0), open: ["1", "2"]
        )
    }

    private func section(_ answer: AskedAnswer, open: Bool, width: CGFloat) throws -> some View {
        AskedSection(shown: try XCTUnwrap(AskedShown(answer)), isOpen: .constant(open))
            .padding(16)
            .frame(width: width, alignment: .topLeading)
            .background(HG.background)
    }

    func testTheLineAndTheListAtPhoneAndDesktopWidths() throws {
        for width in [CGFloat(390), 420] {
            func height(_ open: Bool) throws -> Int {
                try XCTUnwrap(ImageRenderer(content: section(AskedAnswer(asked: check), open: open, width: width)).cgImage).height
            }
            XCTAssertGreaterThan(try height(true), try height(false) + 100)
        }
        guard let folder = ProcessInfo.processInfo.environment["HG_ASKED_PICTURE"] else { return }
        var allThere = check
        allThere.points = [check.points[2]]
        allThere.extra = []
        allThere.open = []
        allThere.verdict = AskedVerdict(kind: "all_there", total: 1, missing: 0, unsure: 0)
        let reader = AskedReader(name: "Claude Code, Haiku", free: false)
        let lines = [
            (AskedAnswer(with: reader), false), (AskedAnswer(asked: allThere), false),
            (AskedAnswer(asked: check), false), (AskedAnswer(asked: check), true),
        ]
        let desktop = try lines.map { try section($0.0, open: $0.1, width: 420) }
        let phone = try section(AskedAnswer(asked: check), open: true, width: 390)
        let sheet = HStack(alignment: .top, spacing: 24) {
            VStack(alignment: .leading, spacing: 24) {
                ForEach(Array(desktop.indices), id: \.self) { desktop[$0] }
            }
            phone
        }
        .padding(24)
        .background(HG.background)
        .environment(\.colorScheme, .dark)
        let renderer = ImageRenderer(content: sheet)
        renderer.scale = 2
        let image = try XCTUnwrap(renderer.cgImage)
        let data = try XCTUnwrap(NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:]))
        try data.write(to: URL(fileURLWithPath: folder).appendingPathComponent("asked.png"))
    }
}
