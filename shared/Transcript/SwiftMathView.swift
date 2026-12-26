import Foundation
import SwiftUI

#if canImport(SwiftMath)
import SwiftMath
#endif

#if os(macOS)
import AppKit
#elseif os(iOS)
import UIKit
#endif

/// A formula is text from outside. SwiftMath reads it by calling itself, so what is too long or
/// too deep is never given to it: it could use up the stack and take the app with it.
enum MathSafety {
    static let maxBytes = 2_000
    /// Commands, braces and scripts together. Each can be one call inside another.
    static let maxParts = 300
    static let maxDepth = 24
    static let maxWidth: CGFloat = 6_000
    static let maxHeight: CGFloat = 2_000

    static func canDraw(_ latex: String) -> Bool {
        guard latex.utf8.count <= maxBytes else { return false }
        var parts = 0, depth = 0
        for scalar in latex.unicodeScalars {
            switch scalar {
            case "{": depth += 1; parts += 1
            case "}": depth -= 1
            case "\\", "^", "_": parts += 1
            default: break
            }
            if depth > maxDepth || parts > maxParts { return false }
        }
        // Environments and growing brackets go deeper without a brace.
        return latex.components(separatedBy: "\\left").count <= maxDepth
            && latex.components(separatedBy: "\\begin").count <= maxDepth
    }

    static func fits(_ size: CGSize) -> Bool {
        size.width.isFinite && size.height.isFinite && size.width > 0 && size.height > 0 && size.width <= maxWidth && size.height <= maxHeight
    }
}

#if HG_SWIFTMATH || canImport(SwiftMath)

/// A formula as a picture, or nothing when it cannot be drawn.
@MainActor
enum MathPicture {
    struct Made {
        let image: Image
        let size: CGSize
    }

    private final class Kept {
        let made: Made?
        init(_ made: Made?) { self.made = made }
    }

    /// An answer that is still being written is drawn again with each piece of it.
    private static let cache: NSCache<NSString, Kept> = {
        let cache = NSCache<NSString, Kept>()
        cache.countLimit = 200
        return cache
    }()

    static func of(_ latex: String, isDisplay: Bool, fontSize: CGFloat) -> Made? {
        let key = "\(isDisplay) \(fontSize) \(latex)" as NSString
        if let kept = cache.object(forKey: key) { return kept.made }
        let made = draw(latex, isDisplay: isDisplay, fontSize: fontSize)
        cache.setObject(Kept(made), forKey: key)
        return made
    }

    private static func draw(_ latex: String, isDisplay: Bool, fontSize: CGFloat) -> Made? {
        guard MathSafety.canDraw(latex) else { return nil }
        // Measured first: a picture of any size would be made before anyone could say no.
        let label = MTMathUILabel()
        label.fontSize = fontSize
        label.labelMode = isDisplay ? .display : .text
        label.latex = latex
        guard label.error == nil, MathSafety.fits(label.sizeThatFits(.zero)) else { return nil }
        var math = MathImage(latex: latex, fontSize: fontSize, textColor: MTColor(HG.ink), labelMode: isDisplay ? .display : .text)
        let (error, picture, _) = math.asImage()
        guard error == nil, let picture, MathSafety.fits(picture.size) else { return nil }
        #if os(macOS)
        return Made(image: Image(nsImage: picture), size: picture.size)
        #else
        return Made(image: Image(uiImage: picture), size: picture.size)
        #endif
    }
}

struct SwiftMathView: MathRenderer {
    let latex: String
    let isDisplay: Bool

    #if os(macOS)
    @ScaledMetric(relativeTo: .body) private var fontSize: CGFloat = 15
    #else
    @ScaledMetric(relativeTo: .body) private var fontSize: CGFloat = 18
    #endif

    var body: some View {
        if let made = MathPicture.of(latex, isDisplay: isDisplay, fontSize: fontSize) {
            if isDisplay {
                ScrollView(.horizontal) {
                    made.image.padding(.vertical, 8)
                }
                .scrollIndicators(.hidden)
                .frame(maxWidth: .infinity, alignment: .leading)
            } else {
                // In a line it gets smaller before it runs out of it.
                made.image.resizable().aspectRatio(contentMode: .fit)
                    .frame(maxWidth: made.size.width, maxHeight: made.size.height)
            }
        } else {
            PlainMathView(latex: latex, isDisplay: isDisplay, showsFallbackNotice: true)
        }
    }
}

extension MathRendererRegistry {
    /// Called once by each app as it starts.
    static func useSwiftMath() {
        make = { latex, isDisplay in AnyView(SwiftMathView(latex: latex, isDisplay: isDisplay)) }
    }
}
#endif
