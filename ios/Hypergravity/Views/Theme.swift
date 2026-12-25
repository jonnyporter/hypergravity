import SwiftUI
import UIKit
import ImageIO
import UniformTypeIdentifiers

enum HGTheme {
    // Obsidian, Indigo & Cyan Palette
    static let background = Color(red: 0.031, green: 0.039, blue: 0.059)       // #080A0F
    static let surface = Color(red: 0.063, green: 0.078, blue: 0.114)          // #10141D
    static let surfaceElevated = Color(red: 0.094, green: 0.118, blue: 0.169)  // #181E2B
    static let codeBackground = Color(red: 0.043, green: 0.055, blue: 0.082)   // #0B0E15
    static let border = Color.white.opacity(0.09)
    static let borderStrong = Color.white.opacity(0.17)

    static let textPrimary = Color(red: 0.949, green: 0.961, blue: 0.988)
    static let textSecondary = Color(red: 0.608, green: 0.663, blue: 0.753)
    static let textTertiary = Color(red: 0.420, green: 0.471, blue: 0.557)

    static let accent = Color(red: 0.494, green: 0.522, blue: 0.973)           // #7E85F8 Indigo
    static let accentSoft = Color(red: 0.494, green: 0.522, blue: 0.973).opacity(0.16)
    static let cyan = Color(red: 0.133, green: 0.827, blue: 0.933)             // #22D3EE Cyan
    static let cyanSoft = Color(red: 0.133, green: 0.827, blue: 0.933).opacity(0.15)
    static let violet = Color(red: 0.690, green: 0.486, blue: 0.988)           // #B07CFC Violet
    static let success = Color(red: 0.204, green: 0.827, blue: 0.600)          // #34D399 Emerald
    static let warning = Color(red: 0.984, green: 0.749, blue: 0.141)          // #FBBF24 Amber
    static let danger = Color(red: 0.973, green: 0.443, blue: 0.443)           // #F87171 Rose
    static let info = Color(red: 0.220, green: 0.741, blue: 0.973)             // #38BDF8 Sky

    static var brandGradient: LinearGradient {
        LinearGradient(
            colors: [accent, cyan],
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

// MARK: - Mac Memory Telemetry Bar

struct MacMemoryBarView: View {
    let status: ServerStatus
    var compact: Bool = false

    private var barColor: Color {
        let ratio = status.memoryUsageRatio
        if ratio >= 0.88 { return HGTheme.danger }
        if ratio >= 0.72 { return HGTheme.warning }
        return HGTheme.cyan
    }

    var body: some View {
        VStack(alignment: .leading, spacing: compact ? 5 : 7) {
            HStack(spacing: 6) {
                Image(systemName: "memorychip")
                    .font(.system(size: compact ? 10 : 11, weight: .semibold))
                    .foregroundStyle(barColor)

                Text(
                    String(
                        format: "%.1f / %.1f GB used",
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
                        .foregroundStyle(status.swapUsedGB > 4.0 ? HGTheme.warning : HGTheme.textTertiary)
                }
            }

            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    Capsule()
                        .fill(HGTheme.surfaceElevated)
                    Capsule()
                        .fill(
                            LinearGradient(
                                colors: [HGTheme.accent, barColor],
                                startPoint: .leading,
                                endPoint: .trailing
                            )
                        )
                        .frame(width: max(6, geo.size.width * status.memoryUsageRatio))
                }
            }
            .frame(height: compact ? 5 : 7)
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
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .stroke(HGTheme.border, lineWidth: 1)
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
        .padding(.horizontal, 8)
        .padding(.vertical, 3.5)
        .background(tint.opacity(0.14))
        .clipShape(Capsule())
        .overlay(
            Capsule().stroke(tint.opacity(0.28), lineWidth: 0.75)
        )
    }
}
