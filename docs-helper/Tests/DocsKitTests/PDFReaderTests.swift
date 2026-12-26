import XCTest
import PDFKit
@testable import DocsKit

final class PDFReaderTests: XCTestCase {
    func testBoundsAndMetadata() throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: url) }
        let document = PDFDocument()
        document.insert(PDFPage(), at: 0)
        document.documentAttributes = [PDFDocumentAttribute.titleAttribute: "Invoices"]
        try XCTUnwrap(document.dataRepresentation()).write(to: url)
        func call(_ op: String, _ start: Int = 1, _ end: Int = 1) throws -> [String: Any] {
            let data = try JSONSerialization.data(withJSONObject: [
                "id": 1, "do": op, "path": url.path, "start": start, "end": end
            ])
            return try JSONDecoder().decode(Request.self, from: data).run {}
        }
        let info = try call("pdf_info")
        XCTAssertEqual(info["pages"] as? Int, 1)
        XCTAssertEqual(info["title"] as? String, "Invoices")
        XCTAssertThrowsError(try call("pdf_pages", 0))
        XCTAssertThrowsError(try call("pdf_pages", 1, Int.max))
        XCTAssertThrowsError(try call("pdf_pages", 2, 2))
        XCTAssertThrowsError(try call("unknown"))
        try Data().write(to: url)
        XCTAssertThrowsError(try call("pdf_info"))
        XCTAssertThrowsError(try contents(url.deletingLastPathComponent().path))
    }
}
