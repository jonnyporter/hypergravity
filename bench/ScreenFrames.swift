// Concatenate after ScreenEncoder.swift and ScreenDecoder.swift for measure_screen.py.
// The same monotonic clock times a synthetic change and its decoded picture.
let width = 1280, height = 720
var encoder: ScreenEncoder?
var decoder = ScreenDecoder()
var at: UInt64 = 0
var n: Int64 = 0

// Sample inside and just beyond the moving selection. A stale frame has the old edge.
func changed(_ picture: CGImage, x: Int) -> Bool {
    guard let sample = picture.cropping(to: CGRect(x: x, y: 108, width: 32, height: 8)),
          let bitmap = CGContext(data: nil, width: 32, height: 8, bitsPerComponent: 8, bytesPerRow: 32,
                                 space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue),
          let bytes = bitmap.data?.assumingMemoryBound(to: UInt8.self) else { return false }
    bitmap.draw(sample, in: CGRect(x: 0, y: 0, width: 32, height: 8))
    return bytes[4] > 160 && bytes[28] < 100
}

func reply(_ text: String) {
    FileHandle.standardOutput.write(Data((text + "\n").utf8))
}

while let request = readLine() {
    if request == "hevc" || request == "h264" {
        encoder = try ScreenEncoder(width: width, height: height, quality: ScreenQuality.levels[1], preferHEVC: request == "hevc")
        decoder = ScreenDecoder()
        n = 0
        reply("ready")
    } else if request == "change", let encoder {
        var buffer: CVPixelBuffer?
        guard CVPixelBufferCreate(nil, width, height, kCVPixelFormatType_32BGRA, nil, &buffer) == kCVReturnSuccess,
              let buffer else { throw ScreenFailure.unavailable }
        at = DispatchTime.now().uptimeNanoseconds
        CVPixelBufferLockBaseAddress(buffer, [])
        let stride = CVPixelBufferGetBytesPerRow(buffer)
        let bytes = CVPixelBufferGetBaseAddress(buffer)!
        for y in 0..<height {
            let row = bytes.advanced(by: y * stride)
            memset(row, y % 24 < 3 ? 200 : 30, width * 4)
            if (80..<280).contains(y) { memset(row.advanced(by: Int(n % 40) * 100), 240, 720) }
        }
        CVPixelBufferUnlockBaseAddress(buffer, [])
        let packet = try encoder.encode(buffer, at: CMTime(value: n, timescale: 30))
        n += 1
        reply(packet.base64EncodedString())
    } else if let data = Data(base64Encoded: request) {
        let picture = try decoder.picture(data)
        let elapsed = DispatchTime.now().uptimeNanoseconds - at
        let edge = Int((n - 1) % 40) * 25 + 180
        guard picture.width == width, picture.height == height, changed(picture, x: edge - 16)
        else { throw ScreenFailure.invalid }
        reply(String(Double(elapsed) / 1_000_000))
    } else {
        throw ScreenFailure.invalid
    }
}
