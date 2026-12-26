import Foundation
import PDFKit

public enum Failure: String, Error {
    case invalid, unreadable, encrypted, limit, ocr
}

func contents(_ path: String) throws -> Data {
    guard !path.utf8.contains(0) else { throw Failure.invalid }
    let fd = open(path, O_RDONLY | O_NONBLOCK | O_NOFOLLOW | O_CLOEXEC)
    guard fd >= 0 else { throw Failure.unreadable }
    let file = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
    defer { try? file.close() }
    var info = stat()
    guard fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFREG,
          info.st_size > 0 else { throw Failure.unreadable }
    guard info.st_size <= 250 * 1024 * 1024 else { throw Failure.limit }
    guard let data = try file.read(upToCount: Int(info.st_size)),
          data.count == info.st_size else { throw Failure.unreadable }
    return data
}

public struct Request: Decodable {
    public let id: Int
    let `do`: String
    let path: String
    let start, end: Int?
    let ocr: Bool?
    public let progress: Bool?

    public func run(startOCR: (Int) -> Void = { _ in }, resetDeadline: () -> Void) throws -> [String: Any] {
        guard ["pdf_info", "pdf_pages", "ocr_image"].contains(self.do) else { throw Failure.invalid }
        let data = try contents(path)
        if self.do == "ocr_image" {
            startOCR(1)
            return ["text": try OCR.image(data)]
        }
        guard data.prefix(1024).range(of: Data("%PDF-".utf8)) != nil,
              let document = PDFDocument(data: data) else { throw Failure.unreadable }
        if document.isEncrypted || document.isLocked {
            guard self.do == "pdf_info" else { throw Failure.encrypted }
            return ["pages": 0, "encrypted": true]
        }
        let total = document.pageCount
        guard total > 0 else { throw Failure.unreadable }
        guard total <= 100_000 else { throw Failure.limit }
        if self.do == "pdf_info" {
            let title = document.documentAttributes?[PDFDocumentAttribute.titleAttribute] as? String
            return ["pages": total, "encrypted": false, "title": String((title ?? "").prefix(1024))]
        }
        let first = start ?? 1
        let last = end ?? first
        guard first > 0, first <= total, last >= first else { throw Failure.invalid }
        // Agent reads take three pages. Structural comparisons take up to fifty.
        guard last - first < 50 else { throw Failure.limit }
        var pages = [[String: Any]]()
        for number in first...min(last, total) {
            resetDeadline()
            try autoreleasepool {
                guard let page = document.page(at: number - 1) else { throw Failure.unreadable }
                var text = page.string ?? ""
                let scan = ocr == true || text.trimmingCharacters(in: .whitespacesAndNewlines).count < 20
                if scan {
                    startOCR(number)
                    let recognized = try OCR.page(page)
                    if !recognized.isEmpty { text = recognized }
                }
                // Stay under 16 MiB even with JSON control escapes.
                pages.append(["page": number, "text": String(text.unicodeScalars.prefix(32768)),
                              "used_ocr": scan])
            }
        }
        return ["pages": pages, "total": total]
    }
}
