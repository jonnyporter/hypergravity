import SwiftUI
import UIKit
import ImageIO
import UniformTypeIdentifiers

enum HGTheme {
    // Obsidian, Indigo, Cyan & Solar-Amber Cosmic Glass Palette
    static let obsidianDeep = Color(red: 0.020, green: 0.024, blue: 0.043)    // #05060B
    static let background = Color(red: 0.020, green: 0.024, blue: 0.043)      // #05060B
    static let surface = Color(red: 0.055, green: 0.068, blue: 0.106)         // #0E111B
    static let surfaceElevated = Color(red: 0.086, green: 0.108, blue: 0.162) // #161B29
    static let glassFill = Color(red: 0.058, green: 0.072, blue: 0.118).opacity(0.84)
    static let glassFillElevated = Color(red: 0.088, green: 0.110, blue: 0.172).opacity(0.88)
    static let codeBackground = Color(red: 0.031, green: 0.040, blue: 0.068)  // #080A11
    static let border = Color.white.opacity(0.10)
    static let borderStrong = Color.white.opacity(0.18)

    static let textPrimary = Color(red: 0.956, green: 0.968, blue: 0.992)
    static let textSecondary = Color(red: 0.624, green: 0.680, blue: 0.774)
    static let textTertiary = Color(red: 0.432, green: 0.486, blue: 0.580)

    static let accent = Color(red: 0.494, green: 0.522, blue: 0.973)          // #7E85F8 Indigo
    static let accentSoft = Color(red: 0.494, green: 0.522, blue: 0.973).opacity(0.17)
    static let cyan = Color(red: 0.133, green: 0.827, blue: 0.933)            // #22D3EE Cyan
    static let cyanSoft = Color(red: 0.133, green: 0.827, blue: 0.933).opacity(0.16)
    static let violet = Color(red: 0.690, green: 0.486, blue: 0.988)          // #B07CFC Violet
    static let success = Color(red: 0.204, green: 0.827, blue: 0.600)         // #34D399 Emerald
    static let warning = Color(red: 0.988, green: 0.753, blue: 0.165)         // #FCC02A Solar Amber
    static let amberGold = Color(red: 0.992, green: 0.725, blue: 0.184)       // #FDB92F Solar Gold
    static let amberGoldSoft = Color(red: 0.992, green: 0.725, blue: 0.184).opacity(0.16)
    static let danger = Color(red: 0.973, green: 0.443, blue: 0.443)          // #F87171 Rose
    static let info = Color(red: 0.220, green: 0.741, blue: 0.973)            // #38BDF8 Sky

    static var brandGradient: LinearGradient {
        LinearGradient(
            colors: [accent, cyan],
            startPoint: .leading,
            endPoint: .trailing
        )
    }

    static var wordmarkGradient: LinearGradient {
        LinearGradient(
            colors: [Color.white, Color(red: 0.76, green: 0.95, blue: 1.00), cyan],
            startPoint: .leading,
            endPoint: .trailing
        )
    }

    static var progressGradient: LinearGradient {
        LinearGradient(
            colors: [cyan, violet],
            startPoint: .leading,
            endPoint: .trailing
        )
    }

    static var specularBorderGradient: LinearGradient {
        LinearGradient(
            colors: [
                Color.white.opacity(0.24),
                cyan.opacity(0.12),
                Color.white.opacity(0.05)
            ],
            startPoint: .topLeading,
            endPoint: .bottomTrailing
        )
    }

    static var steerRimGradient: LinearGradient {
        LinearGradient(
            colors: [violet.opacity(0.82), cyan.opacity(0.86), accent.opacity(0.75)],
            startPoint: .topLeading,
            endPoint: .bottomTrailing
        )
    }

    static var userBubbleGradient: LinearGradient {
        LinearGradient(
            colors: [
                Color(red: 0.39, green: 0.42, blue: 0.92),
                Color(red: 0.26, green: 0.56, blue: 0.88)
            ],
            startPoint: .topLeading,
            endPoint: .bottomTrailing
        )
    }

    static func color(for mode: AgentMode) -> Color {
        switch mode {
        case .ask: return info
        case .plan: return violet
        case .agent: return accent
        case .auto: return warning
        }
    }
}

// MARK: - Timestamp Formatting

enum TimestampFormatter {
    private static let isoWithFractional: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f
    }()

    private static let isoStandard: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()

    private static let relativeFormatter: RelativeDateTimeFormatter = {
        let f = RelativeDateTimeFormatter()
        f.unitsStyle = .abbreviated
        return f
    }()

    private static let timeFormatter: DateFormatter = {
        let f = DateFormatter()
        f.timeStyle = .short
        f.dateStyle = .none
        return f
    }()

    static func parse(_ raw: String) -> Date? {
        if let date = isoWithFractional.date(from: raw) { return date }
        if let date = isoStandard.date(from: raw) { return date }
        return nil
    }

    static func relativeString(from raw: String) -> String {
        guard let date = parse(raw) else { return "" }
        let delta = Date().timeIntervalSince(date)
        if abs(delta) < 45 {
            return "just now"
        }
        return relativeFormatter.localizedString(for: date, relativeTo: Date())
    }

    static func shortTime(from raw: String) -> String {
        guard let date = parse(raw) else { return "" }
        return timeFormatter.string(from: date)
    }
}

// MARK: - Image Utilities

enum ImageEncodingHelper {
    static let maxPixelEdge: Int = 1280
    private static let softJPEGByteBudget: Int = 600_000

    private static let thumbnailCache: NSCache<NSString, UIImage> = {
        let cache = NSCache<NSString, UIImage>()
        cache.countLimit = 64
        return cache
    }()

    /// Off-main-actor ImageIO downsampling guaranteeing `<= maxPixelSize` actual pixels
    /// without UIKit display-scale multiplication (H17).
    static func encodeJPEGDataURLOffMain(
        from data: Data,
        maxPixelSize: Int = maxPixelEdge,
        quality: CGFloat = 0.78
    ) async -> String? {
        await Task.detached(priority: .userInitiated) {
            encodeJPEGDataURL(from: data, maxPixelSize: maxPixelSize, quality: quality)
        }.value
    }

    static func encodeJPEGDataURL(
        from data: Data,
        maxPixelSize: Int = maxPixelEdge,
        quality: CGFloat = 0.78
    ) -> String? {
        guard let cgImage = downsampleCGImage(from: data, maxPixelSize: maxPixelSize) else {
            return nil
        }

        guard let initialJPEG = encodeJPEGData(from: cgImage, quality: quality) else {
            return nil
        }

        let finalJPEG: Data
        if initialJPEG.count > softJPEGByteBudget,
           let smallerJPEG = encodeJPEGData(from: cgImage, quality: 0.55) {
            finalJPEG = smallerJPEG
        } else {
            finalJPEG = initialJPEG
        }

        return "data:image/jpeg;base64,\(finalJPEG.base64EncodedString())"
    }

    static func decodeThumbnail(from dataURL: String, maxPixelSize: Int = 288) -> UIImage? {
        let cacheKey = "\(maxPixelSize)::\(dataURL.hashValue)::\(dataURL.count)" as NSString
        if let cached = thumbnailCache.object(forKey: cacheKey) {
            return cached
        }
        guard let commaIdx = dataURL.firstIndex(of: ",") else { return nil }
        let base64Part = String(dataURL[dataURL.index(after: commaIdx)...])
        guard let data = Data(base64Encoded: base64Part, options: .ignoreUnknownCharacters) else {
            return nil
        }
        let image: UIImage?
        if let cgThumb = downsampleCGImage(from: data, maxPixelSize: maxPixelSize) {
            image = UIImage(cgImage: cgThumb)
        } else {
            image = UIImage(data: data)
        }
        if let image {
            thumbnailCache.setObject(image, forKey: cacheKey)
        }
        return image
    }

    private static func downsampleCGImage(from data: Data, maxPixelSize: Int) -> CGImage? {
        let sourceOptions: [CFString: Any] = [
            kCGImageSourceShouldCache: false
        ]
        guard let source = CGImageSourceCreateWithData(data as CFData, sourceOptions as CFDictionary) else {
            return nil
        }
        let thumbOptions: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceShouldCacheImmediately: true,
            kCGImageSourceThumbnailMaxPixelSize: max(1, maxPixelSize)
        ]
        return CGImageSourceCreateThumbnailAtIndex(source, 0, thumbOptions as CFDictionary)
    }

    private static func encodeJPEGData(from cgImage: CGImage, quality: CGFloat) -> Data? {
        let mutableData = NSMutableData()
        guard let destination = CGImageDestinationCreateWithData(
            mutableData,
            UTType.jpeg.identifier as CFString,
            1,
            nil
        ) else {
            return nil
        }
        let properties: [CFString: Any] = [
            kCGImageDestinationLossyCompressionQuality: quality
        ]
        CGImageDestinationAddImage(destination, cgImage, properties as CFDictionary)
        guard CGImageDestinationFinalize(destination) else {
            return nil
        }
        return mutableData as Data
    }
}

struct DataURLThumbnailView: View {
    let dataURL: String
    var size: CGFloat = 72

    var body: some View {
        Group {
            if let uiImage = ImageEncodingHelper.decodeThumbnail(from: dataURL, maxPixelSize: Int(size * 3)) {
                Image(uiImage: uiImage)
                    .resizable()
                    .scaledToFill()
            } else {
                ZStack {
                    HGTheme.surfaceElevated
                    Image(systemName: "photo")
                        .foregroundStyle(HGTheme.textTertiary)
                }
            }
        }
        .frame(width: size, height: size)
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .stroke(HGTheme.borderStrong, lineWidth: 1)
        )
    }
}

// MARK: - Mac Memory Horizon Telemetry Bar

struct MacMemoryBarView: View {
    let status: ServerStatus
    var compact: Bool = false

    private var barColor: Color {
        let ratio = status.memoryUsageRatio
        if ratio >= 0.88 { return HGTheme.danger }
        if ratio >= 0.72 { return HGTheme.amberGold }
        return HGTheme.cyan
    }

    private var barGradient: LinearGradient {
        let ratio = status.memoryUsageRatio
        if ratio >= 0.88 {
            return LinearGradient(colors: [HGTheme.amberGold, HGTheme.danger], startPoint: .leading, endPoint: .trailing)
        }
        if ratio >= 0.72 {
            return LinearGradient(colors: [HGTheme.accent, HGTheme.amberGold], startPoint: .leading, endPoint: .trailing)
        }
        return LinearGradient(colors: [HGTheme.violet, HGTheme.accent, HGTheme.cyan], startPoint: .leading, endPoint: .trailing)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: compact ? 6 : 8) {
            HStack(spacing: 6) {
                Image(systemName: "memorychip")
                    .font(.system(size: compact ? 10 : 11, weight: .semibold))
                    .foregroundStyle(barColor)
                    .shadow(color: barColor.opacity(0.55), radius: 4)

                Text(
                    String(
                        format: "%.1f / %.1f GB",
                        status.memoryUsedGB,
                        status.memoryTotalGB
                    )
                )
                .font(.system(size: compact ? 11 : 12, weight: .semibold, design: .monospaced))
                .foregroundStyle(HGTheme.textPrimary)

                Text(String(format: "· %.1f GB free", status.memoryAvailableGB))
                    .font(.system(size: compact ? 10.5 : 11.5, design: .monospaced))
                    .foregroundStyle(HGTheme.textSecondary)

                Spacer(minLength: 4)

                if status.swapUsedGB > 0.05 {
                    Text(String(format: "Swap %.1fG", status.swapUsedGB))
                        .font(.system(size: 10, weight: .medium, design: .monospaced))
                        .foregroundStyle(status.swapUsedGB > 4.0 ? HGTheme.amberGold : HGTheme.textTertiary)
                }
            }

            GeometryReader { geo in
                let barHeight: CGFloat = compact ? 6 : 8
                let fillWidth = max(barHeight, geo.size.width * min(max(status.memoryUsageRatio, 0), 1))
                ZStack(alignment: .leading) {
                    Capsule()
                        .fill(Color.white.opacity(0.06))
                        .overlay(
                            Capsule()
                                .stroke(Color.white.opacity(0.10), lineWidth: 0.75)
                        )

                    Capsule()
                        .fill(barGradient)
                        .frame(width: fillWidth)
                        .shadow(color: barColor.opacity(0.55), radius: compact ? 5 : 7, x: 0, y: 0)

                    // Luminous photon horizon spark at the bar tip
                    Circle()
                        .fill(Color.white.opacity(0.95))
                        .frame(width: barHeight * 0.72, height: barHeight * 0.72)
                        .shadow(color: barColor, radius: 4)
                        .offset(x: max(1, fillWidth - barHeight * 0.85))
                }
            }
            .frame(height: compact ? 6 : 8)
        }
    }
}

// MARK: - Markdown & Fenced Code Block View

struct MarkdownSegment: Identifiable {
    enum Kind {
        case prose(String)
        case code(language: String, code: String)
    }

    let id: Int
    let kind: Kind
}

enum MarkdownSegmentParser {
    static func parse(_ input: String) -> [MarkdownSegment] {
        guard !input.isEmpty else { return [] }
        let lines = input.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline)
        var segments: [MarkdownSegment] = []
        var buffer: [String] = []
        var inCode = false
        var codeLang = ""
        var nextID = 0

        func flushProse() {
            let text = buffer.joined(separator: "\n")
            if !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                segments.append(MarkdownSegment(id: nextID, kind: .prose(text)))
                nextID += 1
            }
            buffer.removeAll()
        }

        func flushCode() {
            let code = buffer.joined(separator: "\n")
            segments.append(MarkdownSegment(id: nextID, kind: .code(language: codeLang, code: code)))
            nextID += 1
            buffer.removeAll()
        }

        for rawLine in lines {
            let line = String(rawLine)
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix("```") {
                if inCode {
                    flushCode()
                    inCode = false
                    codeLang = ""
                } else {
                    flushProse()
                    inCode = true
                    codeLang = String(trimmed.dropFirst(3)).trimmingCharacters(in: .whitespaces)
                }
            } else {
                buffer.append(line)
            }
        }

        if inCode {
            flushCode()
        } else {
            flushProse()
        }

        return segments
    }
}

struct MarkdownContentView: View {
    let text: String

    var body: some View {
        let segments = MarkdownSegmentParser.parse(text)
        VStack(alignment: .leading, spacing: 10) {
            ForEach(segments) { segment in
                switch segment.kind {
                case let .prose(prose):
                    proseText(prose)
                        .font(.system(size: 15, weight: .regular))
                        .foregroundStyle(HGTheme.textPrimary)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                case let .code(language, code):
                    CodeBlockView(language: language, code: code)
                }
            }
        }
    }

    @ViewBuilder
    private func proseText(_ raw: String) -> some View {
        if let attributed = try? AttributedString(
            markdown: raw,
            options: AttributedString.MarkdownParsingOptions(
                interpretedSyntax: .inlineOnlyPreservingWhitespace
            )
        ) {
            Text(attributed)
        } else {
            Text(raw)
        }
    }
}

struct CodeBlockView: View {
    let language: String
    let code: String
    @State private var copied = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(language.isEmpty ? "code" : language.lowercased())
                    .font(.system(size: 11, weight: .semibold, design: .monospaced))
                    .foregroundStyle(HGTheme.cyan)
                Spacer()
                Button {
                    UIPasteboard.general.string = code
                    copied = true
                    DispatchQueue.main.asyncAfter(deadline: .now() + 1.4) {
                        copied = false
                    }
                } label: {
                    Label(copied ? "Copied" : "Copy", systemImage: copied ? "checkmark" : "doc.on.doc")
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(copied ? HGTheme.success : HGTheme.textSecondary)
                }
                .buttonStyle(.plain)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 7)
            .background(HGTheme.surfaceElevated)

            ScrollView(.horizontal, showsIndicators: false) {
                Text(code)
                    .font(.system(size: 12.5, design: .monospaced))
                    .foregroundStyle(HGTheme.textPrimary)
                    .textSelection(.enabled)
                    .padding(12)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .background(HGTheme.codeBackground)
        }
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .stroke(HGTheme.specularBorderGradient, lineWidth: 1)
        )
    }
}

// MARK: - Unified Diff Viewer

struct UnifiedDiffView: View {
    let diff: String
    var maxHeight: CGFloat = 280

    private struct DiffLine: Identifiable {
        let id: Int
        let text: String
        let kind: Kind

        enum Kind {
            case added
            case removed
            case hunk
            case fileHeader
            case noNewline
            case context
        }
    }

    private var parsedLines: [DiffLine] {
        diff.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline)
            .enumerated()
            .map { index, sub in
                let line = String(sub)
                let kind: DiffLine.Kind
                if line.hasPrefix("@@") {
                    kind = .hunk
                } else if line.hasPrefix("+++") || line.hasPrefix("---") || line.hasPrefix("diff --git") {
                    kind = .fileHeader
                } else if line.hasPrefix("\\") {
                    kind = .noNewline
                } else if line.hasPrefix("+") {
                    kind = .added
                } else if line.hasPrefix("-") {
                    kind = .removed
                } else {
                    kind = .context
                }
                return DiffLine(id: index, text: line, kind: kind)
            }
    }

    var body: some View {
        ScrollView([.horizontal, .vertical], showsIndicators: true) {
            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(parsedLines) { line in
                    Text(line.text.isEmpty ? " " : line.text)
                        .font(
                            line.kind == .noNewline
                                ? .system(size: 11.5, design: .monospaced).italic()
                                : .system(size: 11.5, design: .monospaced)
                        )
                        .foregroundStyle(foregroundColor(for: line.kind))
                        .padding(.horizontal, 10)
                        .padding(.vertical, 1.5)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(backgroundColor(for: line.kind))
                }
            }
            .padding(.vertical, 6)
        }
        .frame(maxHeight: maxHeight)
        .background(HGTheme.codeBackground)
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .stroke(HGTheme.border, lineWidth: 1)
        )
    }

    private func foregroundColor(for kind: DiffLine.Kind) -> Color {
        switch kind {
        case .added: return HGTheme.success
        case .removed: return HGTheme.danger
        case .hunk: return HGTheme.cyan
        case .fileHeader: return HGTheme.textSecondary
        case .noNewline: return HGTheme.textTertiary
        case .context: return HGTheme.textPrimary.opacity(0.85)
        }
    }

    private func backgroundColor(for kind: DiffLine.Kind) -> Color {
        switch kind {
        case .added: return HGTheme.success.opacity(0.11)
        case .removed: return HGTheme.danger.opacity(0.11)
        case .hunk: return HGTheme.cyan.opacity(0.08)
        case .fileHeader, .noNewline, .context: return .clear
        }
    }
}

// MARK: - Small Reusable Pill Badge

struct StatusPill: View {
    let text: String
    var systemImage: String? = nil
    var tint: Color = HGTheme.accent

    var body: some View {
        HStack(spacing: 4) {
            if let systemImage {
                Image(systemName: systemImage)
                    .font(.system(size: 10, weight: .semibold))
            }
            Text(text)
                .font(.system(size: 11, weight: .semibold))
                .lineLimit(1)
        }
        .foregroundStyle(tint)
        .padding(.horizontal, 8.5)
        .padding(.vertical, 3.5)
        .background(
            Capsule()
                .fill(tint.opacity(0.15))
                .overlay(
                    Capsule()
                        .fill(
                            LinearGradient(
                                colors: [Color.white.opacity(0.10), .clear],
                                startPoint: .top,
                                endPoint: .bottom
                            )
                        )
                )
        )
        .clipShape(Capsule())
        .overlay(
            Capsule().stroke(tint.opacity(0.36), lineWidth: 0.8)
        )
    }
}
