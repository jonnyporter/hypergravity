import SwiftUI

/// A ring with a dot that goes round it: something is working. Without motion the dot stands
/// still at the upper right.
struct OrbitRing: View {
    var size: CGFloat = 20
    var dotSize: CGFloat = 6
    var lineWidth: CGFloat = 1.5
    var color: Color = HG.muted
    /// Seconds for one turn: 3 for a mark, 14 for the large ring of the first screens.
    var period: Double = 3

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase

    private static let stillAngle = 45.0

    var body: some View {
        let dotColor = HG.dot
        ZStack {
            Circle().strokeBorder(color, lineWidth: lineWidth)
            TimelineView(.animation(minimumInterval: 1 / 30, paused: reduceMotion || scenePhase != .active)) { context in
                Circle()
                    .fill(dotColor)
                    .frame(width: dotSize, height: dotSize)
                    .offset(y: -(size - lineWidth) / 2)
                    .frame(width: size, height: size)
                    .rotationEffect(.degrees(angle(at: context.date)))
            }
        }
        .frame(width: size, height: size)
    }

    private func angle(at date: Date) -> Double {
        guard !reduceMotion else { return Self.stillAngle }
        let turn = date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: period) / period
        return turn * 360
    }
}

/// How something stands, by shape and not only by colour.
struct StatusMark: View {
    enum Kind: Sendable {
        /// An arc going round a ring.
        case working
        /// A filled disc: it is your turn.
        case waiting
        /// A ring in the same colour: finished, and there is something to do with it.
        case ready
        /// A tick: all of it has arrived, or a check has passed.
        case arrived
        /// A thin ring.
        case done
        /// A broken ring: it stopped before it was over.
        case unfinished
        /// A cross.
        case failed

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

    let kind: Kind
    var size: CGFloat = 20

    @ScaledMetric(relativeTo: .callout) private var scale: CGFloat = 1

    var body: some View {
        let side = size * min(scale, 1.6)
        let line = max(1.5, side / 7.8)
        switch kind {
        case .working:
            TurningArc(size: side, lineWidth: line)
                .accessibilityElement()
                .accessibilityLabel(kind.spoken)
        case .waiting:
            Circle().fill(HG.accent).frame(width: side, height: side)
                .accessibilityElement()
                .accessibilityLabel(kind.spoken)
        case .ready:
            Circle().strokeBorder(HG.accent, lineWidth: line).frame(width: side, height: side)
                .accessibilityElement()
                .accessibilityLabel(kind.spoken)
        case .arrived:
            Stroke(points: [(0.17, 0.53), (0.385, 0.745), (0.83, 0.27)])
                .stroke(HG.muted, style: StrokeStyle(lineWidth: line, lineCap: .round, lineJoin: .round))
                .frame(width: side, height: side)
                .accessibilityHidden(true)
        case .failed:
            ZStack {
                Stroke(points: [(0.23, 0.23), (0.77, 0.77)]).stroke(HG.bad, style: StrokeStyle(lineWidth: line, lineCap: .round))
                Stroke(points: [(0.77, 0.23), (0.23, 0.77)]).stroke(HG.bad, style: StrokeStyle(lineWidth: line, lineCap: .round))
            }
            .frame(width: side, height: side)
            .accessibilityElement()
            .accessibilityLabel(kind.spoken)
        case .done:
            Circle().strokeBorder(HG.dim, lineWidth: 1.5).frame(width: side, height: side)
                .accessibilityHidden(true)
        case .unfinished:
            ZStack {
                Circle().trim(from: 0.07, to: 0.43).stroke(HG.muted, lineWidth: 1.8)
                Circle().trim(from: 0.57, to: 0.93).stroke(HG.muted, lineWidth: 1.8)
            }
            .rotationEffect(.degrees(90))
            .padding(0.9)
            .frame(width: side, height: side)
            .accessibilityHidden(true)
        }
    }
}

/// A line through a few points, given as parts of the width and height.
private struct Stroke: Shape {
    let points: [(CGFloat, CGFloat)]

    func path(in rect: CGRect) -> Path {
        Path { path in
            path.addLines(points.map { CGPoint(x: rect.minX + $0.0 * rect.width, y: rect.minY + $0.1 * rect.height) })
        }
    }
}

/// A quarter of a ring that goes round once in 1.6 seconds. Without motion it stands still.
struct TurningArc: View {
    let size: CGFloat
    let lineWidth: CGFloat

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        ZStack {
            Circle().strokeBorder(HG.dim.opacity(0.4), lineWidth: lineWidth)
            TimelineView(.animation(minimumInterval: 1 / 30, paused: reduceMotion || scenePhase != .active)) { context in
                Circle()
                    .trim(from: 0, to: 0.25)
                    .stroke(HG.ink, style: StrokeStyle(lineWidth: lineWidth, lineCap: .round))
                    .padding(lineWidth / 2)
                    .rotationEffect(.degrees(angle(at: context.date)))
            }
        }
        .frame(width: size, height: size)
    }

    private func angle(at date: Date) -> Double {
        guard !reduceMotion else { return -90 }
        return date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 1.6) / 1.6 * 360 - 90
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
