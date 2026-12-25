import SwiftUI
import UIKit
import ImageIO
import UniformTypeIdentifiers

enum HGTheme {
    // Obsidian surfaces
    static let obsidianDeep = Color(red: 0.020, green: 0.024, blue: 0.043)    // #05060B
    static let background = Color(red: 0.020, green: 0.024, blue: 0.043)      // #05060B
    static let surface = Color(red: 0.055, green: 0.068, blue: 0.106)         // #0E111B
    static let surfaceElevated = Color(red: 0.086, green: 0.108, blue: 0.162) // #161B29
    static let glassFill = Color(red: 0.060, green: 0.070, blue: 0.108).opacity(0.72)
    static let glassFillElevated = Color(red: 0.090, green: 0.106, blue: 0.158).opacity(0.86)
    static let codeBackground = Color(red: 0.031, green: 0.036, blue: 0.058)  // #08090F
    static let border = Color.white.opacity(0.09)
    static let borderStrong = Color.white.opacity(0.18)

    // Text. Tertiary is the dimmest that still reaches 4.5:1 on the obsidian canvas.
    static let textPrimary = Color(red: 0.956, green: 0.968, blue: 0.992)
    static let textSecondary = Color(red: 0.660, green: 0.706, blue: 0.790)
    static let textTertiary = Color(red: 0.490, green: 0.540, blue: 0.630)

    // Accents
    static let accent = Color(red: 0.494, green: 0.522, blue: 0.973)          // #7E85F8 Indigo
    static let accentSoft = accent.opacity(0.17)
    static let cyan = Color(red: 0.133, green: 0.827, blue: 0.933)            // #22D3EE Cyan
    static let cyanSoft = cyan.opacity(0.16)
    static let violet = Color(red: 0.690, green: 0.486, blue: 0.988)          // #B07CFC Violet
    static let success = Color(red: 0.204, green: 0.827, blue: 0.600)         // #34D399 Emerald
    static let warning = Color(red: 0.988, green: 0.753, blue: 0.165)         // #FCC02A Solar Amber
    static let amberGold = Color(red: 0.992, green: 0.725, blue: 0.184)       // #FDB92F Solar Gold
    static let amberGoldSoft = amberGold.opacity(0.16)
    static let danger = Color(red: 0.973, green: 0.443, blue: 0.443)          // #F87171 Rose
    static let info = Color(red: 0.220, green: 0.741, blue: 0.973)            // #38BDF8 Sky

    static let userBubble = Color(red: 0.235, green: 0.255, blue: 0.560)

    static var wordmarkGradient: LinearGradient {
        LinearGradient(
            colors: [.white, Color(red: 0.80, green: 0.92, blue: 1.0), cyan],
            startPoint: .leading,
            endPoint: .trailing
        )
    }

    static var specularBorderGradient: LinearGradient {
        LinearGradient(
            colors: [Color.white.opacity(0.18), Color.white.opacity(0.05)],
            startPoint: .top,
            endPoint: .bottom
        )
    }

    static var userBubbleGradient: LinearGradient {
        LinearGradient(
            colors: [userBubble, accent.opacity(0.86)],
            startPoint: .topLeading,
            endPoint: .bottomTrailing
        )
    }

    static var steerRimGradient: LinearGradient {
        LinearGradient(
            colors: [violet, cyan, accent.opacity(0.45)],
            startPoint: .topLeading,
            endPoint: .bottomTrailing
        )
    }

    static var progressGradient: LinearGradient {
        LinearGradient(colors: [cyan, violet], startPoint: .leading, endPoint: .trailing)
    }

    /// Around the composer while the agent can be steered. Starts and ends on the same colour
    /// so that it can rotate without a seam.
    static let steerRimColors: [Color] = [
        violet, cyan, accent.opacity(0.25), accent.opacity(0.25), violet
    ]

    static func color(for mode: AgentMode) -> Color {
        switch mode {
        case .ask: return info
        case .plan: return violet
        case .agent: return accent
        case .auto: return warning
        }
    }

    static func color(for policy: SandboxPolicy) -> Color {
        switch policy {
        case .workspace: return cyan
        case .readOnly: return success
        case .unrestricted: return warning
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

enum DurationFormatter {
    static func short(seconds: Double) -> String {
        let clamped = max(0, seconds)
        if clamped < 1 {
            return "<1s"
        }
        let rounded = Int(clamped.rounded())
        if rounded < 60 {
            return "\(rounded)s"
        }
        let minutes = rounded / 60
        let secs = rounded % 60
        return "\(minutes)m \(String(format: "%02d", secs))s"
    }

    static func elapsed(since start: Date, now: Date) -> String {
        let totalSeconds = max(0, Int(now.timeIntervalSince(start)))
        let minutes = totalSeconds / 60
        let seconds = totalSeconds % 60
        if minutes > 0 {
            return "\(minutes)m \(String(format: "%02d", seconds))s"
        }
        return "\(seconds)s"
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

    static func decodeThumbnailOffMain(from dataURL: String, maxPixelSize: Int) async -> UIImage? {
        await Task.detached(priority: .userInitiated) {
            decodeThumbnail(from: dataURL, maxPixelSize: maxPixelSize)
        }.value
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
