import SwiftUI

/// How the Mac's memory is shared out, in gigabytes.
struct MemoryShare: Equatable, Sendable {
    let total: Double
    let model: Double
    let apps: Double
    let free: Double

    init?(total: Double, model: Double, free: Double) {
        guard total > 0 else { return nil }
        let free = min(max(free, 0), total)
        let used = total - free
        self.total = total
        self.free = free
        self.model = min(max(model, 0), used)
        apps = used - self.model
    }

    /// The model's part is the size of the loaded models; the Mac does not report it itself.
    init?(status: ServerStatus?, models: [ModelInfo]) {
        guard let status, status.hasMemoryTelemetry else { return nil }
        let loaded = models.filter { $0.loaded || status.loadedModels.contains($0.id) }
        self.init(
            total: status.memoryTotalGB,
            model: loaded.reduce(0) { $0 + $1.sizeGB },
            free: status.memoryAvailableGB
        )
    }

    var spoken: String {
        "\(MemoryWords.gigabytes(model)) of \(MemoryWords.gigabytes(total)) in use by the model, "
            + "\(MemoryWords.gigabytes(apps)) by apps, \(MemoryWords.gigabytes(free)) free"
    }
}

/// Model, apps and free memory, clockwise from the top.
struct MemoryRing: View {
    let share: MemoryShare
    var lineWidth: CGFloat = 3
    /// Between two parts, in points.
    var gap: CGFloat = 2.2

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        GeometryReader { proxy in
            let diameter = min(proxy.size.width, proxy.size.height) - lineWidth
            let gapPart = diameter > 0 ? gap / (diameter * .pi) : 0
            let model = share.model / share.total
            let apps = share.apps / share.total
            ZStack {
                arc(from: 0, to: model, gap: gapPart, color: HG.accent)
                arc(from: model, to: model + apps, gap: gapPart, color: HG.dim)
                arc(from: model + apps, to: 1, gap: gapPart, color: HG.rule)
            }
            .padding(lineWidth / 2)
            .rotationEffect(.degrees(-90))
        }
        .aspectRatio(1, contentMode: .fit)
        .animation(reduceMotion ? nil : .easeInOut(duration: 0.6), value: share)
        .accessibilityElement()
        .accessibilityLabel("Memory")
        .accessibilityValue(share.spoken)
    }

    private func arc(from start: Double, to end: Double, gap: Double, color: Color) -> some View {
        Circle()
            .trim(from: start, to: max(start, end - gap))
            .stroke(color, style: StrokeStyle(lineWidth: lineWidth))
    }
}

/// The black hole inside the memory ring, as on the home screen and the Mac screen.
struct MemoryHole: View {
    /// `nil` while the Mac has not said how its memory is used.
    let share: MemoryShare?
    var state: BlackHoleState = .idle
    /// The ring's outer edge.
    var size: CGFloat
    var lineWidth: CGFloat = 3
    /// Between the ring and the picture.
    var gap: CGFloat = 2.5
    var touch: BlackHoleTouch = .none
    var isCovered = false
    var onTap: (() -> Void)?

    var body: some View {
        ZStack {
            BlackHoleView(
                state: state,
                size: size - 2 * (lineWidth + gap),
                framing: .ring,
                touch: touch,
                isCovered: isCovered,
                onTap: onTap
            )
            if let share {
                MemoryRing(share: share, lineWidth: lineWidth)
                    .allowsHitTesting(false)
            } else {
                Circle()
                    .strokeBorder(HG.rule, lineWidth: lineWidth)
                    .accessibilityHidden(true)
            }
        }
        .frame(width: size, height: size)
    }
}

/// The black hole while a model loads: the ring fills, and the dot marks how far it is.
struct LoadingHole: View {
    /// 0...1, or `nil` while the amount is unknown.
    let progress: Double?
    var size: CGFloat = 300
    var touch: BlackHoleTouch = .turnAndRipple
    var isCovered = false

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private let lineWidth: CGFloat = 5
    private let dotSize: CGFloat = 18

    var body: some View {
        ZStack {
            BlackHoleView(state: .loading, size: size - 28, framing: .ring, touch: touch, isCovered: isCovered)
                .opacity(0.7)
            if let progress {
                let done = min(max(progress, 0), 1)
                Circle()
                    .strokeBorder(HG.rule, lineWidth: lineWidth)
                    .padding(1.5)
                Circle()
                    .trim(from: 0, to: done)
                    .stroke(HG.accent, style: StrokeStyle(lineWidth: lineWidth))
                    .padding(1.5 + lineWidth / 2)
                    .rotationEffect(.degrees(-90))
                Circle()
                    .fill(HG.dot)
                    .frame(width: dotSize, height: dotSize)
                    .offset(y: -(size / 2 - 1.5 - lineWidth / 2))
                    .rotationEffect(.degrees(done * 360))
            } else {
                OrbitRing(size: size - 3, dotSize: dotSize, lineWidth: lineWidth, color: HG.rule, period: 6)
            }
        }
        .allowsHitTesting(true)
        .frame(width: size, height: size)
        .animation(reduceMotion ? nil : .easeOut(duration: 0.4), value: progress)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Loading")
        .accessibilityValue(progress.map { "\(Int(($0 * 100).rounded())) percent" } ?? "")
        .accessibilityAddTraits(.updatesFrequently)
    }
}

/// Stands in for the black hole while the Mac is out of reach.
struct QuietHole: View {
    var size: CGFloat = 84

    var body: some View {
        let lineWidth = size * 0.03
        let circumference = (size * 0.93) * .pi
        ZStack {
            Circle()
                .stroke(HG.dim, style: StrokeStyle(lineWidth: lineWidth, dash: [circumference / 20 * 0.41, circumference / 20 * 0.59]))
                .padding(size * 0.035)
            Circle()
                .fill(.black)
                .overlay { Circle().strokeBorder(HG.dim, lineWidth: 1.5) }
                .frame(width: size * 0.31, height: size * 0.31)
        }
        .frame(width: size, height: size)
        .accessibilityElement()
        .accessibilityLabel("No connection")
    }
}
