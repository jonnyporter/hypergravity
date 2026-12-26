import CoreGraphics

/// Finds the largest part of a window that nothing was read in. A drawing, a map or a game says nothing about itself, and
/// without this a model would not know that there is something.
enum Blank {
    private static let cell: CGFloat = 12

    static func largest(in window: CGRect, besides things: [CGRect]) -> CGRect? {
        let columns = Int(window.width / cell), rows = Int(window.height / cell)
        guard columns > 6, rows > 6, columns * rows < 100_000 else { return nil }
        var isFull = [Bool](repeating: false, count: columns * rows)
        // The bar with the title is no place to draw.
        for index in 0..<min(columns * 3, isFull.count) { isFull[index] = true }
        for thing in things {
            let part = thing.intersection(window)
            guard !part.isNull, part.width > 0, part.height > 0 else { continue }
            let left = max(0, Int((part.minX - window.minX) / cell)), right = min(columns - 1, Int((part.maxX - window.minX - 1) / cell))
            let top = max(0, Int((part.minY - window.minY) / cell)), bottom = min(rows - 1, Int((part.maxY - window.minY - 1) / cell))
            guard left <= right, top <= bottom else { continue }
            for row in top...bottom { for column in left...right { isFull[row * columns + column] = true } }
        }

        // The largest rectangle of free cells: for each row, how far up every column is free.
        var heights = [Int](repeating: 0, count: columns + 1)
        var best = (size: 0, column: 0, row: 0, width: 0, height: 0)
        for row in 0..<rows {
            for column in 0..<columns { heights[column] = isFull[row * columns + column] ? 0 : heights[column] + 1 }
            var stack: [(start: Int, height: Int)] = []
            for column in 0...columns {
                var start = column
                while let last = stack.last, last.height >= heights[column] {
                    stack.removeLast()
                    let size = last.height * (column - last.start)
                    if size > best.size { best = (size, last.start, row - last.height + 1, column - last.start, last.height) }
                    start = last.start
                }
                stack.append((start, heights[column]))
            }
        }
        let frame = CGRect(
            x: window.minX + CGFloat(best.column) * cell, y: window.minY + CGFloat(best.row) * cell,
            width: CGFloat(best.width) * cell, height: CGFloat(best.height) * cell
        )
        guard frame.width >= 96, frame.height >= 72, frame.width * frame.height >= window.width * window.height * 0.12 else { return nil }
        return frame
    }

    /// Whether something is drawn in a picture. The straight edge between two flat colours, as beside a page, is no drawing.
    static func isDrawn(_ image: CGImage) -> Bool {
        let size = 64
        guard let pixels = pixels(image, size, size) else { return true }
        func differ(_ row: Int, _ column: Int, _ otherRow: Int, _ otherColumn: Int) -> Bool {
            (0..<3).contains { abs(Int(pixels[(row * size + column) * 4 + $0]) - Int(pixels[(otherRow * size + otherColumn) * 4 + $0])) > 20 }
        }
        // Where the colour changes from one point to the next, downwards and across.
        var count = 0
        let limit = size * 6 / 10
        for line in 5..<(size - 4) {
            let down = (4..<(size - 4)).filter { differ(line, $0, line - 1, $0) }.count
            let across = (4..<(size - 4)).filter { differ($0, line, $0, line - 1) }.count
            if down < limit { count += down }
            if across < limit { count += across }
        }
        return count > 12
    }

    /// Whether two pictures of the same window differ by more than a blinking cursor.
    static func isDifferent(_ one: CGImage, _ other: CGImage) -> Bool {
        guard one.width == other.width, one.height == other.height, let first = pixels(one, one.width, one.height),
              let second = pixels(other, one.width, one.height) else { return true }
        var count = 0
        for index in stride(from: 0, to: first.count, by: 4) {
            let change = (0..<3).map { abs(Int(first[index + $0]) - Int(second[index + $0])) }.max() ?? 0
            if change > 32 { count += 1 }
        }
        return count > 40
    }

    private static func pixels(_ image: CGImage, _ width: Int, _ height: Int) -> [UInt8]? {
        var pixels = [UInt8](repeating: 0, count: width * height * 4)
        guard let context = CGContext(
            data: &pixels, width: width, height: height, bitsPerComponent: 8, bytesPerRow: width * 4,
            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else { return nil }
        context.interpolationQuality = .none
        context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
        return pixels
    }
}
