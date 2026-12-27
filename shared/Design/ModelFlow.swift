import SwiftUI

/// A speed belongs only to the phase that measured it. A loaded model can retain both
/// readings long after the session stops.
extension ModelNow {
    var diskSpeed: Double? {
        guard state == .loaded else { return nil }
        let reading: Double?
        switch doing {
        case .reading: reading = readPerSecond
        case .writing: reading = writePerSecond
        case .preparing, nil: return nil
        }
        guard let rate = reading, rate.isFinite, rate > 0 else { return nil }
        // Approach the existing streaming speed gently, even on a fast prompt read.
        return 3 + 5.5 * (rate / (rate + 48))
    }

    var diskState: BlackHoleState? {
        if state == .loading { return .loading }
        switch doing {
        case .reading: return .thinking
        case .writing: return .streaming
        case .preparing: return .loading
        case nil: return nil
        }
    }
}

extension MemoryHole {
    func modelFlow(_ model: ModelNow?) -> some View {
        var hole = self
        hole.state = model?.diskState ?? state
        return hole
            .environment(\.diskSpeed, model?.diskSpeed)
            .overlay {
                if model?.state == .loading, let progress = Infall.fraction(model?.progress) {
                    Infall(progress: progress).padding(lineWidth + gap)
                }
            }
    }
}

struct ModelLoadingHole: View {
    let progress: Double?
    let size: CGFloat
    var touch: BlackHoleTouch = .turnAndRipple
    var isCovered = false

    var body: some View {
        let fraction = Infall.fraction(progress)
        LoadingHole(progress: fraction, size: size, touch: touch, isCovered: isCovered)
            .overlay {
                if let fraction {
                    let side = Infall.loadingSpan(size)
                    Infall(progress: fraction).frame(width: side, height: side)
                }
            }
    }
}

/// A thread of gas on the receding side. Only reported progress moves the tip.
struct Infall: View {
    let progress: Double
    @Environment(\.displayScale) private var scale

    static func fraction(_ value: Double?) -> Double? {
        guard let value, value.isFinite else { return nil }
        return ModelRowWords.clamped(value)
    }

    /// Small holes keep a seven point inset. The large orbit shows 10.5 radii
    /// on either side, so give the strand the same physical span as in a ring.
    static func loadingSpan(_ size: CGFloat) -> CGFloat {
        size < 110 ? max(0, size - 14) : size * 7.15 / 10.5
    }

    /// The shadow reaches 2.598 radii in a ring 14.3 radii across.
    static func point(_ part: Double) -> CGPoint {
        let remaining = pow(1 - part, 2.0 / 3)
        let angle = .pi / 2 - 1.18 * remaining
        let x = sin(angle), y = 0.34 * cos(angle)
        let radius = (0.182 + 0.245 * remaining) / hypot(x, y)
        return CGPoint(x: radius * x, y: radius * y)
    }

    var body: some View {
        Canvas { context, size in
            guard progress > 0, progress < 1 else { return }
            let side = min(size.width, size.height)
            context.translateBy(x: size.width / 2, y: size.height / 2)
            context.rotate(by: .radians(0.16))
            let start = max(-0.22, progress - 0.52)
            let points = (0...24).map { index in
                let p = Self.point(start + (progress - start) * Double(index) / 24)
                return CGPoint(x: side * p.x, y: side * p.y)
            }
            guard let first = points.first, let last = points.last, first != last else { return }
            let trail = Path { $0.addLines(points) }
            let glow = GraphicsContext.Shading.linearGradient(
                Gradient(colors: [.clear, .white.opacity(0.48), .white]), startPoint: first, endPoint: last)
            let width = max(1 / scale, side * 0.010)
            let fade = min(1, 20 * progress, 20 * (1 - progress))
            for (span, strength) in [(3.0, 0.012), (1.7, 0.015), (1.0, 0.030)] {
                context.opacity = strength * fade
                context.stroke(trail, with: glow, style: StrokeStyle(lineWidth: width * span, lineCap: .round))
            }
        }
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}
