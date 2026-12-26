import PDFKit
import Vision
import ImageIO

enum OCR {
    static func image(_ data: Data) throws -> String {
        guard let source = CGImageSourceCreateWithData(data as CFData, nil),
              let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
              let w = props[kCGImagePropertyPixelWidth] as? Int,
              let h = props[kCGImagePropertyPixelHeight] as? Int,
              w > 0, h > 0, w <= 16384, h <= 16384, w * h <= 40_000_000
        else { throw Failure.unreadable }
        let options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: 3072
        ]
        guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
        else { throw Failure.unreadable }
        return try recognize(image)
    }

    static func page(_ page: PDFPage) throws -> String {
        guard let ref = page.pageRef else { throw Failure.unreadable }
        let box = ref.getBoxRect(.cropBox)
        guard box.origin.x.isFinite, box.origin.y.isFinite,
              (1...100_000).contains(box.width), (1...100_000).contains(box.height)
        else { throw Failure.limit }
        let scale = min(3, 3072 / max(box.width, box.height))
        var w = Int(ceil(box.width * scale))
        var h = Int(ceil(box.height * scale))
        if ref.rotationAngle % 180 != 0 { swap(&w, &h) }
        guard let context = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8,
                                      bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                                      bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
        else { throw Failure.limit }
        let rect = CGRect(x: 0, y: 0, width: w, height: h)
        context.setFillColor(gray: 1, alpha: 1)
        context.fill(rect)
        context.concatenate(ref.getDrawingTransform(.cropBox, rect: rect, rotate: 0, preserveAspectRatio: true))
        context.drawPDFPage(ref)
        guard let image = context.makeImage() else { throw Failure.unreadable }
        return try recognize(image)
    }

    static func recognize(_ image: CGImage) throws -> String {
        // The accurate model can be unavailable on a restricted Mac.
        for level in [VNRequestTextRecognitionLevel.accurate, .fast] {
            let request = VNRecognizeTextRequest()
            request.recognitionLevel = level
            do {
                try VNImageRequestHandler(cgImage: image).perform([request])
            } catch { continue }
            let lines = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
            return String(lines.joined(separator: "\n").unicodeScalars.prefix(32768))
        }
        throw Failure.ocr
    }
}
