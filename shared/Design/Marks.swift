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

/// The three states a session can be in, by shape and not only by colour.
struct StatusMark: View {
    enum Kind: Sendable {
        /// A ring with a dot going round.
        case working
        /// A filled disc: it is your turn.
        case waiting
        /// An open ring.
        case done
        /// A broken ring: it stopped before it was over.
        case unfinished
    }

    let kind: Kind
    var size: CGFloat = 20

    @ScaledMetric(relativeTo: .callout) private var scale: CGFloat = 1

    var body: some View {
        let side = size * min(scale, 1.6)
        switch kind {
        case .working:
            OrbitRing(size: side, dotSize: side * 0.3)
                .accessibilityElement()
                .accessibilityLabel("Working")
        case .waiting:
            Circle().fill(HG.accent).frame(width: side, height: side)
                .accessibilityElement()
                .accessibilityLabel("Waiting for you")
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
