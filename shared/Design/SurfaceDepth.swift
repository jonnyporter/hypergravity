import SwiftUI

/// A critically damped response, cut off at the last picture instead of running a spring.
struct Lift: Equatable {
    static let duration = 0.28
    let start: Date
    let from: Double
    let to: Double

    func value(at date: Date) -> Double {
        let t = min(1, max(0, date.timeIntervalSince(start) / Self.duration))
        let end = 2 * Double.pi
        let x = t * end
        let part = (1 - (1 + x) * exp(-x)) / (1 - (1 + end) * exp(-end))
        return from + (to - from) * part
    }

    /// Inset each edge by at most 0.8 percent and keep even a corner under two points.
    static func retreat(_ extent: CGFloat, depth: Double) -> CGFloat {
        min(1.25, 0.008 * extent) * depth
    }
}

/// Only the backing changes. A new press picks up where release left off.
private struct Settle<Content: View>: View {
    let level: Double
    var arrives = false
    @ViewBuilder let content: (Double) -> Content
    @State private var motion: Lift?
    @Environment(\.depthTime) private var time

    var body: some View {
        let event = time == nil ? motion : Lift(start: Date(timeIntervalSinceReferenceDate: 0), from: 0, to: level)
        DepthTimeline(working: event != nil) { date in
            content(date.flatMap { event?.value(at: $0) } ?? level)
        }
        .onChange(of: level, initial: arrives) { old, new in
            guard time == nil else { return }
            let date = Date()
            let previous = motion?.value(at: date) ?? (old == new ? 0 : old)
            motion = Lift(start: date, from: previous, to: new)
        }
        .task(id: motion) {
            guard let motion else { return }
            try? await Task.sleep(for: .seconds(max(0, Lift.duration + motion.start.timeIntervalSinceNow)))
            if !Task.isCancelled { self.motion = nil }
        }
        .onDisappear { motion = nil }
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}

/// SwiftUI sheets inherit their page. A separate hosting controller looks it up by window.
@MainActor @Observable final class ConfirmationPage {
    private static let windows = NSMapTable<AnyObject, ConfirmationPage>.weakToWeakObjects()
    private var sheets: Set<UUID> = []
    var behind: Bool { !sheets.isEmpty }

    func register(_ window: AnyObject) { Self.windows.setObject(self, forKey: window) }
    static func find(_ window: AnyObject?) -> ConfirmationPage? {
        window.flatMap { windows.object(forKey: $0) }
    }

    func show(_ sheet: UUID) { sheets.insert(sheet) }
    func close(_ sheet: UUID) { sheets.remove(sheet) }
}

extension EnvironmentValues {
    @Entry var confirmationPage: ConfirmationPage?
}

private struct Surface: View {
    let radius: CGFloat
    let z: Double
    @Environment(\.displayScale) private var scale

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: radius)
        let edge = LinearGradient(colors: [.white.opacity(0.09), .white.opacity(0.02)],
                                  startPoint: .topLeading, endPoint: .bottomTrailing)
        shape.fill(HG.raised)
            .overlay { shape.strokeBorder(edge, lineWidth: 1 / scale).opacity(min(1, 0.45 + 0.25 * z)) }
            .shadow(color: .black.opacity(0.40), radius: 2.4 * z, x: 1.05 * z, y: 0.88 * z)
    }
}

struct SheetBacking: View {
    var body: some View {
        Settle(level: 1, arrives: true) { depth in
            Surface(radius: 12, z: 1.65 + 1.35 * depth)
        }
    }
}

private struct RaisedCard: ViewModifier {
    let radius: CGFloat
    let held: Bool
    @State private var over = false
    @Environment(\.confirmationPage) private var page

    func body(content: Content) -> some View {
        content
            .background {
                Settle(level: page?.behind == true ? -1 : (held || over ? 1 : 0)) { level in
                    GeometryReader { proxy in
                        let depth = max(0, -level)
                        Surface(radius: radius, z: 1 + max(0, level))
                            .padding(.horizontal, Lift.retreat(proxy.size.width, depth: depth))
                            .padding(.vertical, Lift.retreat(proxy.size.height, depth: depth))
                    }
                }
            }
            #if os(macOS)
            .onHover { over = $0 }
            #endif
    }
}

extension View {
    func raisedCard(radius: CGFloat = Space.cardRadius, held: Bool = false) -> some View {
        modifier(RaisedCard(radius: radius, held: held))
    }
}
