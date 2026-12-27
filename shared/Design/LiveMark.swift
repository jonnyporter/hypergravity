import SwiftUI

/// WidgetKit archives one bitmap, including for a working session on the Lock Screen.
struct LiveMark: View {
    let phase: LiveState.Phase
    var isStale = false
    var failed = false
    var size: CGFloat = 14
    let palette: Palette
    @Environment(\.displayScale) private var scale

    var kind: MarkBody.Kind {
        if isStale { return .unfinished }
        if failed { return .failed }
        switch phase {
        case .working: return .working
        case .needsYou: return .waiting
        case .ready: return .ready
        case .idle: return .done
        }
    }

    private var mark: MarkBody {
        MarkBody(kind: kind, size: size, palette: palette, stale: isStale)
    }

    var body: some View {
        Group {
            if let image = bitmap(at: scale) {
                Image(decorative: image, scale: scale)
            } else {
                mark
            }
        }
        .frame(width: size, height: size)
        .contentTransition(.identity)
        .transaction { $0.disablesAnimations = true; $0.animation = nil }
        .accessibilityHidden(true)
    }

    func bitmap(at scale: CGFloat) -> CGImage? {
        let renderer = ImageRenderer(content: mark.environment(\.displayScale, scale).environment(\.colorScheme, .dark))
        // Resolve the Canvas once in the same sRGB space as the app palette.
        let side = Int(ceil(size * scale))
        guard let space = CGColorSpace(name: CGColorSpace.sRGB),
              let context = CGContext(data: nil, width: side, height: side, bitsPerComponent: 8,
                    bytesPerRow: 0, space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
        renderer.scale = scale
        renderer.render(rasterizationScale: scale) { _, draw in
            context.scaleBy(x: scale, y: scale)
            draw(context)
        }
        return context.makeImage()
    }
}
