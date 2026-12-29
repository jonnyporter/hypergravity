import SwiftUI

/// How the Mac's memory is shared out, in gigabytes.
struct MemoryShare: Equatable, Sendable {
    let total: Double
    /// What the model holds in memory now.
    let model: Double
    /// What it holds besides, moved to the disk by the Mac. No part of `total`.
    var modelOnDisk: Double = 0
    let apps: Double
    let free: Double
    /// Off when a model is loaded and nobody knows how large it is. It counts as apps then.
    var isModelKnown = true

    init?(total: Double, model: Double, modelOnDisk: Double = 0, free: Double, isModelKnown: Bool = true) {
        guard total > 0 else { return nil }
        let free = min(max(free, 0), total)
        let used = total - free
        self.total = total
        self.free = free
        self.model = min(max(model, 0), used)
        self.modelOnDisk = max(modelOnDisk, 0)
        self.isModelKnown = isModelKnown
        apps = used - self.model
    }

    init?(status: ServerStatus?, models: [ModelInfo]) {
        guard let status, status.hasMemoryTelemetry else { return nil }
        let loaded = models.filter { $0.loaded || status.loadedModels.contains($0.id) }
        let size = loaded.reduce(0) { $0 + $1.sizeGB }
        // The host's own figure is the better one. It leaves out models that are read straight
        // from their file, and is far below the file's size then.
        if let measured = status.modelMemoryGB, measured > 0, measured >= size * 0.5 {
            let moved = min(max(status.modelMovedOutGB ?? 0, 0), measured)
            self.init(total: status.memoryTotalGB, model: measured - moved, modelOnDisk: moved, free: status.memoryAvailableGB)
        } else if status.hardware?.memoryUnified == false {
            // On PCs with discrete GPUs, loaded models live in dedicated GPU VRAM rather than system RAM.
            // Do not subtract the model's disk/VRAM footprint from system RAM when host RAM measurement is absent or small.
            let hostModelRAM = max(0, status.modelMemoryGB ?? 0)
            self.init(total: status.memoryTotalGB, model: hostModelRAM, free: status.memoryAvailableGB, isModelKnown: true)
        } else {
            self.init(
                total: status.memoryTotalGB, model: size, free: status.memoryAvailableGB,
                isModelKnown: size > 0 || (loaded.isEmpty && status.loadedModels.isEmpty)
            )
        }
    }

    /// Enough of it that the first answer takes noticeably longer.
    var isModelMostlyOnDisk: Bool { modelOnDisk >= 1 && modelOnDisk >= (model + modelOnDisk) * 0.25 }

    /// For the legend: the parts of the ring, by name.
    var modelText: String { isModelKnown ? MemoryWords.gigabytes(model) : "?" }

    var spoken: String {
        let model = isModelKnown
            ? Copy.Screen.labelOfUsedByModel("\(MemoryWords.gigabytes(model))", "\(MemoryWords.gigabytes(total))")
            : Copy.Screen.labelModelShareOfUnknown("\(MemoryWords.gigabytes(total))")
        let disk = isModelMostlyOnDisk ? Copy.Screen.labelOfTheModelMovedToDisk("\(MemoryWords.gigabytes(modelOnDisk))") : ""
        return model + disk + Copy.Screen.labelUsedByAppsFree("\(MemoryWords.gigabytes(apps))", "\(MemoryWords.gigabytes(free))")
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
        .accessibilityLabel(Copy.Screen.labelMemory)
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

/// The black hole while a model loads. The small body goes round it once, and what it has done
/// of its way stays lit. While nobody knows how much there is to load, it just goes round.
struct LoadingHole: View {
    /// 0...1, or `nil` while the amount is unknown.
    let progress: Double?
    var size: CGFloat = 300
    var touch: BlackHoleTouch = .turnAndRipple
    var isCovered = false

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    /// Too small for an orbit that one could read. A ring around it says the same.
    private var isSmall: Bool { size < 110 }

    var body: some View {
        Group {
            if isSmall { small } else {
                BlackHoleView(
                    state: .loading, size: size, framing: .open, touch: touch,
                    companion: progress.map(HoleCompanion.loading) ?? HoleCompanion(rests: false), light: 0.8, isCovered: isCovered
                )
            }
        }
        .allowsHitTesting(true)
        .frame(width: size, height: size)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(Copy.Screen.labelLoading2)
        .accessibilityValue(progress.map { Copy.Screen.labelPercent("\(Int(($0 * 100).rounded()))") } ?? "")
        .accessibilityAddTraits(.updatesFrequently)
    }

    private var small: some View {
        ZStack {
            BlackHoleView(state: .loading, size: size - 14, framing: .ring, touch: touch, isCovered: isCovered)
                .opacity(0.7)
            if let progress {
                let done = min(max(progress, 0), 1)
                Circle()
                    .strokeBorder(HG.rule, lineWidth: 3)
                    .padding(1.5)
                Circle()
                    .trim(from: 0, to: done)
                    .stroke(HG.accent, style: StrokeStyle(lineWidth: 3))
                    .padding(3)
                    .rotationEffect(.degrees(-90))
                Circle()
                    .fill(HG.dot)
                    .frame(width: 9, height: 9)
                    .offset(y: -(size / 2 - 3))
                    .rotationEffect(.degrees(done * 360))
            } else {
                OrbitRing(size: size - 3, dotSize: 9, lineWidth: 3, color: HG.rule, period: 6)
            }
        }
        .animation(reduceMotion ? nil : .easeOut(duration: 0.4), value: progress)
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
        .accessibilityLabel(Copy.Screen.labelNoConnection)
    }
}
