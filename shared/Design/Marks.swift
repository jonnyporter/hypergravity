import SwiftUI

/// Only the standalone spinner draws a body here. The large rings surround a real hole.
struct OrbitRing: View {
    var size: CGFloat = 20
    var dotSize: CGFloat = 6
    var lineWidth: CGFloat = 1.5
    var color: Color = HG.muted
    /// The rings around a hole supply their own period.
    var period: Double?

    var body: some View {
        if let period {
            ZStack {
                Circle().strokeBorder(color, lineWidth: lineWidth)
                Turning(part: .dot(dotSize), size: size, lineWidth: lineWidth, color: HG.dot, period: period, stillAngle: 45)
            }
            .frame(width: size, height: size)
        } else {
            DepthTimeline(working: true) { time in
                MarkBody(kind: .working, size: size, palette: ColorStore.shared.palette, time: time,
                         spinner: .init(diameter: min(dotSize, MarkOrbit.diameter(at: size)),
                                        width: lineWidth, color: color))
            }
            .accessibilityHidden(true)
        }
    }
}

extension MarkBody.Kind {
    /// For VoiceOver. The words beside a mark say the rest.
    var spoken: String {
        switch self {
        case .working: return Copy.Mark.working
        case .waiting: return Copy.Mark.needsYou
        case .ready: return Copy.Mark.ready
        case .arrived, .done: return Copy.Mark.done
        case .unfinished: return Copy.Mark.stopped
        case .failed: return Copy.Mark.failed
        }
    }
}

/// The shape still says how the work stands in a monochrome list.
struct StatusMark: View {
    typealias Kind = MarkBody.Kind
    let kind: Kind
    var size: CGFloat = 20

    @ScaledMetric(relativeTo: .callout) private var scale: CGFloat = 1

    var body: some View {
        let side = size * min(scale, 1.6)
        Group {
            if kind == .working {
                DepthTimeline(working: true) { time in
                    MarkBody(kind: kind, size: side, palette: ColorStore.shared.palette, time: time)
                }
            } else {
                MarkBody(kind: kind, size: side, palette: ColorStore.shared.palette)
            }
        }
        .accessibilityElement()
        .accessibilityLabel(kind.spoken)
    }
}

/// A quarter of a ring that goes round once in 1.6 seconds. Without motion it stands still.
struct TurningArc: View {
    let size: CGFloat
    let lineWidth: CGFloat

    var body: some View {
        ZStack {
            Circle().strokeBorder(HG.dim.opacity(0.4), lineWidth: lineWidth)
            Turning(part: .arc, size: size, lineWidth: lineWidth, color: HG.ink, period: 1.6)
        }
        .frame(width: size, height: size)
    }
}

/// Chosen or not, in a list where one can be chosen.
struct ChoiceMark: View {
    let isOn: Bool
    var size: CGFloat = 18

    @ScaledMetric(relativeTo: .callout) private var scale: CGFloat = 1

    var body: some View {
        let side = size * min(scale, 1.6)
        ZStack {
            if isOn {
                Circle().fill(HG.accent)
            } else {
                Circle().strokeBorder(HG.dim, lineWidth: 1.5)
            }
        }
        .frame(width: side, height: side)
        .accessibilityHidden(true)
    }
}
