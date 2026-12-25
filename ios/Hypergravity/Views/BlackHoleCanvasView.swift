import SwiftUI
import UIKit

// MARK: - Black Hole Visual Mode

enum BlackHoleMode: Equatable {
    case idle
    case loading(Double)
    case thinking
    case streaming
    case waitingApproval
    case runningTool
    case hero
}

// MARK: - Deterministic Star & Particle Catalogs

private struct StarSeed {
    let angle: Double
    let radiusRatio: Double
    let size: Double
    let baseOpacity: Double
    let twinkleSpeed: Double
    let twinklePhase: Double
    let driftSpeed: Double
    let tintMix: Double
}

private struct OrbitalParticleSeed {
    let initialPhase: Double
    let orbitRadiusRatio: Double
    let speedMultiplier: Double
    let radius: Double
    let brightness: Double
    let verticalJitter: Double
    let hueBias: Double
}

private enum BlackHoleSeeds {
    static let stars: [StarSeed] = {
        var state: UInt64 = 0x9E3779B97F4A7C15
        func nextUnit() -> Double {
            state ^= state >> 12
            state ^= state << 25
            state ^= state >> 27
            let value = state &* 2685821657736338717
            return Double(value >> 11) / Double(1 << 53)
        }

        return (0..<48).map { _ in
            let r = 0.27 + pow(nextUnit(), 0.72) * 0.24
            return StarSeed(
                angle: nextUnit() * .pi * 2.0,
                radiusRatio: r,
                size: 0.75 + nextUnit() * 1.35,
                baseOpacity: 0.16 + nextUnit() * 0.56,
                twinkleSpeed: 0.7 + nextUnit() * 2.4,
                twinklePhase: nextUnit() * .pi * 2.0,
                driftSpeed: (0.014 + nextUnit() * 0.032) * (nextUnit() > 0.15 ? 1.0 : -0.6),
                tintMix: nextUnit()
            )
        }
    }()

    static let particles: [OrbitalParticleSeed] = {
        var state: UInt64 = 0xD1B54A32D192ED03
        func nextUnit() -> Double {
            state ^= state >> 12
            state ^= state << 25
            state ^= state >> 27
            let value = state &* 2685821657736338717
            return Double(value >> 11) / Double(1 << 53)
        }

        return (0..<48).map { i in
            let band = Double(i % 6) / 6.0
            let radius = 0.255 + band * 0.165 + nextUnit() * 0.032
            // Keplerian-like falloff: inner particles orbit faster
            let speed = 1.65 / pow(radius / 0.26, 1.35)
            return OrbitalParticleSeed(
                initialPhase: nextUnit() * .pi * 2.0,
                orbitRadiusRatio: radius,
                speedMultiplier: speed,
                radius: 0.8 + nextUnit() * 1.55,
                brightness: 0.45 + nextUnit() * 0.55,
                verticalJitter: (nextUnit() - 0.5) * 0.028,
                hueBias: nextUnit()
            )
        }
    }()

    static let backgroundStars: [StarSeed] = {
        var state: UInt64 = 0x6A09E667F3BCC909
        func nextUnit() -> Double {
            state ^= state >> 12
            state ^= state << 25
            state ^= state >> 27
            let value = state &* 2685821657736338717
            return Double(value >> 11) / Double(1 << 53)
        }

        return (0..<72).map { _ in
            StarSeed(
                angle: nextUnit(),          // normalized X (0...1)
                radiusRatio: nextUnit(),    // normalized Y (0...1)
                size: 0.65 + nextUnit() * 1.25,
                baseOpacity: 0.07 + nextUnit() * 0.22,
                twinkleSpeed: 0,
                twinklePhase: 0,
                driftSpeed: 0,
                tintMix: nextUnit()
            )
        }
    }()
}

// MARK: - Mode Visual Palette

private struct BlackHolePalette {
    let nebulaOuter: Color
    let nebulaInner: Color
    let diskCool: Color
    let diskMid: Color
    let diskHot: Color
    let photonTint: Color
    let particleAccent: Color
    let angularSpeed: Double
    let pulseSpeed: Double
    let pulseAmplitude: Double
    let diskTiltDegrees: Double
}

private extension BlackHoleMode {
    var palette: BlackHolePalette {
        switch self {
        case .idle:
            return BlackHolePalette(
                nebulaOuter: Color(red: 0.22, green: 0.24, blue: 0.72),
                nebulaInner: Color(red: 0.12, green: 0.64, blue: 0.88),
                diskCool: Color(red: 0.31, green: 0.34, blue: 0.90),
                diskMid: Color(red: 0.14, green: 0.83, blue: 0.94),
                diskHot: Color(red: 0.90, green: 0.98, blue: 1.00),
                photonTint: Color(red: 0.48, green: 0.92, blue: 1.00),
                particleAccent: Color(red: 0.32, green: 0.88, blue: 0.98),
                angularSpeed: 0.42,
                pulseSpeed: 1.0,
                pulseAmplitude: 0.04,
                diskTiltDegrees: -14.0
            )
        case .hero:
            return BlackHolePalette(
                nebulaOuter: Color(red: 0.28, green: 0.24, blue: 0.82),
                nebulaInner: Color(red: 0.14, green: 0.76, blue: 0.95),
                diskCool: Color(red: 0.38, green: 0.36, blue: 0.96),
                diskMid: Color(red: 0.15, green: 0.86, blue: 0.96),
                diskHot: Color(red: 0.96, green: 0.99, blue: 1.00),
                photonTint: Color(red: 0.56, green: 0.94, blue: 1.00),
                particleAccent: Color(red: 0.42, green: 0.90, blue: 1.00),
                angularSpeed: 0.55,
                pulseSpeed: 1.15,
                pulseAmplitude: 0.06,
                diskTiltDegrees: -15.0
            )
        case .loading:
            return BlackHolePalette(
                nebulaOuter: Color(red: 0.34, green: 0.26, blue: 0.88),
                nebulaInner: Color(red: 0.12, green: 0.80, blue: 0.95),
                diskCool: Color(red: 0.50, green: 0.38, blue: 0.98),
                diskMid: Color(red: 0.13, green: 0.85, blue: 0.96),
                diskHot: Color(red: 0.94, green: 0.99, blue: 1.00),
                photonTint: Color(red: 0.36, green: 0.92, blue: 1.00),
                particleAccent: Color(red: 0.66, green: 0.56, blue: 1.00),
                angularSpeed: 0.95,
                pulseSpeed: 2.0,
                pulseAmplitude: 0.08,
                diskTiltDegrees: -14.0
            )
        case .thinking:
            return BlackHolePalette(
                nebulaOuter: Color(red: 0.52, green: 0.26, blue: 0.94),
                nebulaInner: Color(red: 0.24, green: 0.66, blue: 0.98),
                diskCool: Color(red: 0.65, green: 0.36, blue: 0.98),
                diskMid: Color(red: 0.30, green: 0.80, blue: 0.98),
                diskHot: Color(red: 0.95, green: 0.94, blue: 1.00),
                photonTint: Color(red: 0.74, green: 0.62, blue: 1.00),
                particleAccent: Color(red: 0.78, green: 0.60, blue: 1.00),
                angularSpeed: 1.38,
                pulseSpeed: 2.6,
                pulseAmplitude: 0.10,
                diskTiltDegrees: -17.0
            )
        case .streaming:
            return BlackHolePalette(
                nebulaOuter: Color(red: 0.36, green: 0.30, blue: 0.94),
                nebulaInner: Color(red: 0.14, green: 0.88, blue: 0.98),
                diskCool: Color(red: 0.54, green: 0.44, blue: 1.00),
                diskMid: Color(red: 0.16, green: 0.90, blue: 0.99),
                diskHot: Color(red: 0.98, green: 1.00, blue: 1.00),
                photonTint: Color(red: 0.42, green: 0.96, blue: 1.00),
                particleAccent: Color(red: 0.24, green: 0.94, blue: 1.00),
                angularSpeed: 1.65,
                pulseSpeed: 3.1,
                pulseAmplitude: 0.11,
                diskTiltDegrees: -13.0
            )
        case .waitingApproval:
            return BlackHolePalette(
                nebulaOuter: Color(red: 0.74, green: 0.36, blue: 0.08),
                nebulaInner: Color(red: 0.98, green: 0.68, blue: 0.16),
                diskCool: Color(red: 0.88, green: 0.44, blue: 0.10),
                diskMid: Color(red: 0.99, green: 0.77, blue: 0.22),
                diskHot: Color(red: 1.00, green: 0.97, blue: 0.86),
                photonTint: Color(red: 1.00, green: 0.84, blue: 0.38),
                particleAccent: Color(red: 1.00, green: 0.82, blue: 0.34),
                angularSpeed: 0.72,
                pulseSpeed: 2.3,
                pulseAmplitude: 0.12,
                diskTiltDegrees: -12.0
            )
        case .runningTool:
            return BlackHolePalette(
                nebulaOuter: Color(red: 0.12, green: 0.44, blue: 0.78),
                nebulaInner: Color(red: 0.14, green: 0.86, blue: 0.80),
                diskCool: Color(red: 0.20, green: 0.58, blue: 0.96),
                diskMid: Color(red: 0.16, green: 0.88, blue: 0.84),
                diskHot: Color(red: 0.92, green: 1.00, blue: 0.98),
                photonTint: Color(red: 0.30, green: 0.95, blue: 0.88),
                particleAccent: Color(red: 0.24, green: 0.92, blue: 0.82),
                angularSpeed: 1.25,
                pulseSpeed: 2.4,
                pulseAmplitude: 0.09,
                diskTiltDegrees: -16.0
            )
        }
    }

    var loadingProgress: Double? {
        if case let .loading(value) = self {
            return min(max(value, 0.0), 1.0)
        }
        return nil
    }
}

// MARK: - Relativistic Gargantua Black Hole Component

struct BlackHoleView: View {
    let mode: BlackHoleMode
    var size: CGFloat = 180
    var interactive: Bool = false
    var showStarfield: Bool = false
    var shockwaveTrigger: Int = 0

    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    @State private var dragTilt: CGSize = .zero
    @State private var shockwaveOriginDate: TimeInterval? = nil

    private var isPaused: Bool {
        scenePhase != .active || reduceMotion
    }

    var body: some View {
        TimelineView(.animation(paused: isPaused)) { timeline in
            let now = timeline.date.timeIntervalSinceReferenceDate
            let animTime = reduceMotion ? 8.4 : now

            Canvas(opaque: false, colorMode: .linear, rendersAsynchronously: true) { context, canvasSize in
                drawBlackHole(
                    in: &context,
                    canvasSize: canvasSize,
                    time: animTime,
                    wallTime: now
                )
            }
            .frame(width: size, height: size)
        }
        .frame(width: size, height: size)
        .contentShape(Circle())
        .gesture(interactive ? tiltGesture : nil)
        .onTapGesture {
            guard interactive else { return }
            fireShockwave(haptic: true)
        }
        .onChange(of: shockwaveTrigger) { _, _ in
            fireShockwave(haptic: false)
        }
        .accessibilityHidden(true)
    }

    private var tiltGesture: some Gesture {
        DragGesture(minimumDistance: 6)
            .onChanged { value in
                let maxDelta: CGFloat = 46
                let clampedX = max(-maxDelta, min(maxDelta, value.translation.width))
                let clampedY = max(-maxDelta, min(maxDelta, value.translation.height))
                dragTilt = CGSize(width: clampedX, height: clampedY)
            }
            .onEnded { _ in
                withAnimation(.spring(response: 0.52, dampingFraction: 0.66)) {
                    dragTilt = .zero
                }
            }
    }

    private func fireShockwave(haptic: Bool) {
        shockwaveOriginDate = Date.timeIntervalSinceReferenceDate
        if haptic {
            let impact = UIImpactFeedbackGenerator(style: .soft)
            impact.impactOccurred(intensity: 0.65)
        }
    }

    // MARK: - GPU Canvas Rendering Pipeline

    private func drawBlackHole(
        in context: inout GraphicsContext,
        canvasSize: CGSize,
        time: TimeInterval,
        wallTime: TimeInterval
    ) {
        let palette = mode.palette
        let s = min(canvasSize.width, canvasSize.height)
        let center = CGPoint(x: canvasSize.width * 0.5, y: canvasSize.height * 0.5)
        let horizonRadius = s * 0.198
        let isTiny = s < 40

        // Gentle gravitational breathing
        let breath = 1.0 + sin(time * palette.pulseSpeed) * palette.pulseAmplitude

        // Interactive perspective shifts
        let tiltXNorm = Double(dragTilt.width / 46.0)
        let tiltYNorm = Double(dragTilt.height / 46.0)
        let diskAngleRadians = (palette.diskTiltDegrees + tiltXNorm * 14.0) * .pi / 180.0
        let perspectiveSquash = max(0.16, min(0.42, 0.255 + tiltYNorm * 0.11))

        // 1. Deep-Space Radial Gravitational Nebula Halo
        drawNebulaHalo(
            in: &context,
            center: center,
            size: s,
            palette: palette,
            breath: breath
        )

        // 2. Optional Twinkling Starfield with Subtle Orbital Drift
        if showStarfield && !isTiny {
            drawStarfield(
                in: &context,
                center: center,
                size: s,
                time: time,
                palette: palette
            )
        }

        // 3. Back Half of Relativistic Accretion Disk (behind event horizon)
        drawAccretionDiskHalf(
            in: &context,
            center: center,
            size: s,
            horizonRadius: horizonRadius,
            diskAngle: diskAngleRadians,
            squash: perspectiveSquash,
            time: time,
            palette: palette,
            isFront: false,
            isTiny: isTiny
        )

        // 4. Gravitationally Lensed Upper & Lower Einstein Arcs (Gargantua signature!)
        drawEinsteinLensingArcs(
            in: &context,
            center: center,
            horizonRadius: horizonRadius,
            diskAngle: diskAngleRadians,
            tiltYNorm: tiltYNorm,
            time: time,
            palette: palette,
            breath: breath,
            isTiny: isTiny
        )

        // 5. Orbiting Micro-Particles (Back Pass — occluded by event horizon)
        if s >= 34 {
            drawOrbitingParticles(
                in: &context,
                center: center,
                size: s,
                diskAngle: diskAngleRadians,
                squash: perspectiveSquash,
                time: time,
                palette: palette,
                frontPass: false,
                compactCount: s < 64
            )
        }

        // 6. Pitch-Black Event Horizon Core (#000000)
        drawEventHorizonCore(
            in: &context,
            center: center,
            horizonRadius: horizonRadius
        )

        // 7. Razor-Thin Luminous Photon Ring (double bloom + Doppler hot spot)
        drawPhotonRing(
            in: &context,
            center: center,
            horizonRadius: horizonRadius,
            time: time,
            palette: palette,
            breath: breath,
            isTiny: isTiny
        )

        // 8. Front Half of Relativistic Accretion Disk (crossing IN FRONT of singularity)
        drawAccretionDiskHalf(
            in: &context,
            center: center,
            size: s,
            horizonRadius: horizonRadius,
            diskAngle: diskAngleRadians,
            squash: perspectiveSquash,
            time: time,
            palette: palette,
            isFront: true,
            isTiny: isTiny
        )

        // 9. Orbiting Micro-Particles (Front Pass — crossing in front of black hole)
        if s >= 34 {
            drawOrbitingParticles(
                in: &context,
                center: center,
                size: s,
                diskAngle: diskAngleRadians,
                squash: perspectiveSquash,
                time: time,
                palette: palette,
                frontPass: true,
                compactCount: s < 64
            )
        }

        // 10. Loading Orbital Progress Ring
        if let progress = mode.loadingProgress {
            drawLoadingProgressRing(
                in: &context,
                center: center,
                horizonRadius: horizonRadius,
                progress: progress,
                time: time,
                palette: palette,
                isTiny: isTiny
            )
        }

        // 11. Expanding Gravitational Shockwave Ripple
        if let origin = shockwaveOriginDate {
            let elapsed = wallTime - origin
            if elapsed >= 0 && elapsed < 0.92 {
                drawShockwave(
                    in: &context,
                    center: center,
                    size: s,
                    horizonRadius: horizonRadius,
                    progress: elapsed / 0.92,
                    palette: palette
                )
            }
        }
    }

    // MARK: - Layer 1: Nebula Halo

    private func drawNebulaHalo(
        in context: inout GraphicsContext,
        center: CGPoint,
        size s: CGFloat,
        palette: BlackHolePalette,
        breath: Double
    ) {
        let outerRadius = s * 0.50 * breath
        let gradient = Gradient(stops: [
            .init(color: palette.nebulaInner.opacity(0.32), location: 0.16),
            .init(color: palette.nebulaOuter.opacity(0.20), location: 0.48),
            .init(color: palette.nebulaOuter.opacity(0.05), location: 0.78),
            .init(color: .clear, location: 1.0)
        ])

        let rect = CGRect(
            x: center.x - outerRadius,
            y: center.y - outerRadius,
            width: outerRadius * 2,
            height: outerRadius * 2
        )
        context.fill(
            Path(ellipseIn: rect),
            with: .radialGradient(gradient, center: center, startRadius: s * 0.12, endRadius: outerRadius)
        )
    }

    // MARK: - Layer 2: Twinkling Starfield

    private func drawStarfield(
        in context: inout GraphicsContext,
        center: CGPoint,
        size s: CGFloat,
        time: TimeInterval,
        palette: BlackHolePalette
    ) {
        let scale = max(0.65, min(1.2, s / 200.0))
        for star in BlackHoleSeeds.stars {
            let angle = star.angle + time * star.driftSpeed
            let r = s * star.radiusRatio
            let x = center.x + cos(angle) * r
            let y = center.y + sin(angle) * r
            let twinkle = 0.52 + 0.48 * sin(time * star.twinkleSpeed + star.twinklePhase)
            let alpha = star.baseOpacity * twinkle

            let starRadius = CGFloat(star.size) * scale
            let starRect = CGRect(
                x: x - starRadius,
                y: y - starRadius,
                width: starRadius * 2,
                height: starRadius * 2
            )
            let color: Color = star.tintMix > 0.72
                ? palette.photonTint.opacity(alpha)
                : Color.white.opacity(alpha)
            context.fill(Path(ellipseIn: starRect), with: .color(color))
        }
    }

    // MARK: - Layer 3 & 8: Tilted Relativistic Accretion Disk

    private func drawAccretionDiskHalf(
        in context: inout GraphicsContext,
        center: CGPoint,
        size s: CGFloat,
        horizonRadius: CGFloat,
        diskAngle: Double,
        squash: Double,
        time: TimeInterval,
        palette: BlackHolePalette,
        isFront: Bool,
        isTiny: Bool
    ) {
        context.drawLayer { layer in
            layer.translateBy(x: center.x, y: center.y)
            layer.rotate(by: .radians(diskAngle))

            // Clip to upper half (back of disk) or lower half (front of disk)
            let clipHeight = s * 0.6
            let clipRect = isFront
                ? CGRect(x: -s * 0.6, y: 0, width: s * 1.2, height: clipHeight)
                : CGRect(x: -s * 0.6, y: -clipHeight, width: s * 1.2, height: clipHeight)
            layer.clip(to: Path(clipRect))

            // Doppler brightening gradient: approaching left side is hotter & brighter
            let dopplerGradient = Gradient(stops: [
                .init(color: palette.diskHot.opacity(isFront ? 0.96 : 0.72), location: 0.08),
                .init(color: palette.diskMid.opacity(isFront ? 0.92 : 0.68), location: 0.36),
                .init(color: palette.diskCool.opacity(isFront ? 0.68 : 0.48), location: 0.74),
                .init(color: palette.nebulaOuter.opacity(isFront ? 0.36 : 0.24), location: 1.0)
            ])

            let outerRX = s * 0.465
            let innerRX = horizonRadius * 1.08

            // Outer soft plasma sheet
            let outerBandRect = CGRect(
                x: -outerRX,
                y: -outerRX * squash,
                width: outerRX * 2,
                height: outerRX * 2 * squash
            )
            layer.stroke(
                Path(ellipseIn: outerBandRect),
                with: .linearGradient(
                    dopplerGradient,
                    startPoint: CGPoint(x: -outerRX, y: 0),
                    endPoint: CGPoint(x: outerRX, y: 0)
                ),
                style: StrokeStyle(lineWidth: s * (isFront ? 0.095 : 0.075), lineCap: .round)
            )

            // Concentric swirling plasma filaments
            let ringCount = isTiny ? 3 : 6
            for idx in 0..<ringCount {
                let frac = Double(idx) / Double(max(1, ringCount - 1))
                let rx = innerRX + (outerRX * 0.94 - innerRX) * frac
                let ry = rx * squash
                let rect = CGRect(x: -rx, y: -ry, width: rx * 2, height: ry * 2)

                let swirlPhase = time * palette.angularSpeed * (1.8 - frac * 0.9) + Double(idx) * 1.3
                let dashLen = max(4.0, rx * (0.48 + 0.24 * sin(swirlPhase)))
                let gapLen = max(2.5, rx * (0.14 + 0.08 * cos(swirlPhase * 0.7)))

                let heat = 1.0 - frac
                let ringOpacity = (isFront ? 0.85 : 0.52) * (0.38 + 0.62 * heat)
                let ringWidth = max(1.0, s * (0.011 + 0.016 * heat))

                let ringGradient = Gradient(stops: [
                    .init(color: Color.white.opacity(ringOpacity * (0.55 + 0.45 * heat)), location: 0.05),
                    .init(color: palette.diskHot.opacity(ringOpacity), location: 0.26),
                    .init(color: palette.diskMid.opacity(ringOpacity * 0.86), location: 0.56),
                    .init(color: palette.diskCool.opacity(ringOpacity * 0.46), location: 0.95)
                ])

                let dashPhase = CGFloat(-time * palette.angularSpeed * Double(rx) * (1.55 - frac * 0.55))
                layer.stroke(
                    Path(ellipseIn: rect),
                    with: .linearGradient(
                        ringGradient,
                        startPoint: CGPoint(x: -rx, y: 0),
                        endPoint: CGPoint(x: rx, y: 0)
                    ),
                    style: StrokeStyle(
                        lineWidth: ringWidth,
                        lineCap: .round,
                        dash: isTiny ? [] : [dashLen, gapLen],
                        dashPhase: dashPhase
                    )
                )
            }

            // Incandescent foreground equator core streak (bright plasma crossing right in front of black hole)
            if isFront {
                let coreRX = horizonRadius * 1.56
                let coreRY = coreRX * squash * 0.92
                let coreRect = CGRect(x: -coreRX, y: -coreRY, width: coreRX * 2, height: coreRY * 2)
                let coreGradient = Gradient(stops: [
                    .init(color: Color.white.opacity(0.95), location: 0.06),
                    .init(color: palette.diskHot.opacity(0.92), location: 0.34),
                    .init(color: palette.diskMid.opacity(0.68), location: 0.68),
                    .init(color: palette.diskCool.opacity(0.18), location: 1.0)
                ])
                layer.stroke(
                    Path(ellipseIn: coreRect),
                    with: .linearGradient(
                        coreGradient,
                        startPoint: CGPoint(x: -coreRX, y: 0),
                        endPoint: CGPoint(x: coreRX, y: 0)
                    ),
                    style: StrokeStyle(lineWidth: max(1.2, s * 0.022), lineCap: .round)
                )
            }
        }
    }

    // MARK: - Layer 4: Gravitationally Lensed Einstein Arcs (Gargantua)

    private func drawEinsteinLensingArcs(
        in context: inout GraphicsContext,
        center: CGPoint,
        horizonRadius: CGFloat,
        diskAngle: Double,
        tiltYNorm: Double,
        time: TimeInterval,
        palette: BlackHolePalette,
        breath: Double,
        isTiny: Bool
    ) {
        context.drawLayer { layer in
            layer.translateBy(x: center.x, y: center.y)
            layer.rotate(by: .radians(diskAngle))

            let shimmer = 0.88 + 0.12 * sin(time * palette.pulseSpeed * 1.4)

            // Upper gravitational arch (far-side accretion disk bent OVER the black hole)
            let upperRX = horizonRadius * 1.44
            let upperRY = horizonRadius * (1.36 - tiltYNorm * 0.14) * breath
            var upperArc = Path()
            upperArc.addArc(
                center: CGPoint(x: 0, y: horizonRadius * 0.04),
                radius: upperRX,
                startAngle: .degrees(194),
                endAngle: .degrees(346),
                clockwise: false
            )
            let upperScaleY = upperRY / upperRX
            let upperTransformed = upperArc.applying(CGAffineTransform(scaleX: 1.0, y: upperScaleY))

            let arcGradient = Gradient(stops: [
                .init(color: palette.diskHot.opacity(0.92 * shimmer), location: 0.05),
                .init(color: palette.diskMid.opacity(0.84 * shimmer), location: 0.38),
                .init(color: palette.diskCool.opacity(0.54 * shimmer), location: 0.78),
                .init(color: palette.nebulaOuter.opacity(0.18), location: 1.0)
            ])

            // Broad luminous corona on upper Einstein arch
            layer.stroke(
                upperTransformed,
                with: .linearGradient(
                    arcGradient,
                    startPoint: CGPoint(x: -upperRX, y: -upperRY),
                    endPoint: CGPoint(x: upperRX, y: -upperRY)
                ),
                style: StrokeStyle(lineWidth: max(2.2, horizonRadius * 0.34), lineCap: .round)
            )

            // Crisp inner filament on upper Einstein arch
            var upperInner = Path()
            upperInner.addArc(
                center: CGPoint(x: 0, y: horizonRadius * 0.02),
                radius: horizonRadius * 1.24,
                startAngle: .degrees(198),
                endAngle: .degrees(342),
                clockwise: false
            )
            let upperInnerTransformed = upperInner.applying(CGAffineTransform(scaleX: 1.0, y: 1.04))
            layer.stroke(
                upperInnerTransformed,
                with: .linearGradient(
                    Gradient(stops: [
                        .init(color: Color.white.opacity(0.88 * shimmer), location: 0.10),
                        .init(color: palette.photonTint.opacity(0.82 * shimmer), location: 0.46),
                        .init(color: palette.diskCool.opacity(0.32), location: 0.94)
                    ]),
                    startPoint: CGPoint(x: -horizonRadius * 1.2, y: -horizonRadius),
                    endPoint: CGPoint(x: horizonRadius * 1.2, y: -horizonRadius)
                ),
                style: StrokeStyle(lineWidth: max(1.0, horizonRadius * 0.11), lineCap: .round)
            )

            // Lower gravitational arch (far-side accretion disk bent UNDER the black hole)
            if !isTiny {
                let lowerRX = horizonRadius * 1.32
                let lowerRY = horizonRadius * (1.24 + tiltYNorm * 0.12)
                var lowerArc = Path()
                lowerArc.addArc(
                    center: CGPoint(x: 0, y: -horizonRadius * 0.02),
                    radius: lowerRX,
                    startAngle: .degrees(18),
                    endAngle: .degrees(162),
                    clockwise: false
                )
                let lowerTransformed = lowerArc.applying(CGAffineTransform(scaleX: 1.0, y: lowerRY / lowerRX))

                let lowerGradient = Gradient(stops: [
                    .init(color: palette.diskHot.opacity(0.62 * shimmer), location: 0.08),
                    .init(color: palette.diskMid.opacity(0.56 * shimmer), location: 0.45),
                    .init(color: palette.diskCool.opacity(0.28 * shimmer), location: 0.90)
                ])

                layer.stroke(
                    lowerTransformed,
                    with: .linearGradient(
                        lowerGradient,
                        startPoint: CGPoint(x: -lowerRX, y: lowerRY),
                        endPoint: CGPoint(x: lowerRX, y: lowerRY)
                    ),
                    style: StrokeStyle(lineWidth: max(1.6, horizonRadius * 0.22), lineCap: .round)
                )
            }
        }
    }

    // MARK: - Layer 5 & 9: Orbiting Micro-Particles along Geodesics

    private func drawOrbitingParticles(
        in context: inout GraphicsContext,
        center: CGPoint,
        size s: CGFloat,
        diskAngle: Double,
        squash: Double,
        time: TimeInterval,
        palette: BlackHolePalette,
        frontPass: Bool,
        compactCount: Bool
    ) {
        let cosTilt = cos(diskAngle)
        let sinTilt = sin(diskAngle)
        let scale = max(0.55, min(1.18, s / 185.0))
        let strideStep = compactCount ? 3 : 1

        for idx in stride(from: 0, to: BlackHoleSeeds.particles.count, by: strideStep) {
            let p = BlackHoleSeeds.particles[idx]
            let theta = p.initialPhase + time * palette.angularSpeed * p.speedMultiplier
            let sinT = sin(theta)

            // Front pass draws particles crossing in front (sinT >= 0), back pass behind (sinT < 0)
            if frontPass && sinT < 0 { continue }
            if !frontPass && sinT >= 0 { continue }

            let cosT = cos(theta)
            let rx = s * p.orbitRadiusRatio
            let ry = rx * squash

            let localX = cosT * rx
            let localY = sinT * ry + s * p.verticalJitter

            let x = center.x + localX * cosTilt - localY * sinTilt
            let y = center.y + localX * sinTilt + localY * cosTilt

            // Doppler boost on approaching left side (cosT < 0)
            let dopplerBoost = 0.65 + 0.55 * max(0.0, -cosT)
            let depthOpacity = frontPass ? 0.95 : 0.55
            let alpha = min(1.0, p.brightness * dopplerBoost * depthOpacity)

            let r = CGFloat(p.radius) * scale
            let color: Color = p.hueBias > 0.62
                ? Color.white.opacity(alpha)
                : (p.hueBias > 0.28 ? palette.particleAccent.opacity(alpha) : palette.diskCool.opacity(alpha))

            // Subtle halo for bright foreground particles
            if frontPass && p.brightness > 0.72 && !compactCount {
                let glowR = r * 2.4
                let glowRect = CGRect(x: x - glowR, y: y - glowR, width: glowR * 2, height: glowR * 2)
                context.fill(Path(ellipseIn: glowRect), with: .color(palette.particleAccent.opacity(alpha * 0.24)))
            }

            let dotRect = CGRect(x: x - r, y: y - r, width: r * 2, height: r * 2)
            context.fill(Path(ellipseIn: dotRect), with: .color(color))
        }
    }

    // MARK: - Layer 6: Pitch-Black Event Horizon Core

    private func drawEventHorizonCore(
        in context: inout GraphicsContext,
        center: CGPoint,
        horizonRadius: CGFloat
    ) {
        let shadowRadius = horizonRadius * 1.14
        let shadowRect = CGRect(
            x: center.x - shadowRadius,
            y: center.y - shadowRadius,
            width: shadowRadius * 2,
            height: shadowRadius * 2
        )
        context.fill(
            Path(ellipseIn: shadowRect),
            with: .radialGradient(
                Gradient(stops: [
                    .init(color: Color.black, location: 0.78),
                    .init(color: Color.black.opacity(0.86), location: 0.90),
                    .init(color: .clear, location: 1.0)
                ]),
                center: center,
                startRadius: 0,
                endRadius: shadowRadius
            )
        )

        let coreRect = CGRect(
            x: center.x - horizonRadius,
            y: center.y - horizonRadius,
            width: horizonRadius * 2,
            height: horizonRadius * 2
        )
        context.fill(Path(ellipseIn: coreRect), with: .color(.black))
    }

    // MARK: - Layer 7: Razor-Thin Photon Ring

    private func drawPhotonRing(
        in context: inout GraphicsContext,
        center: CGPoint,
        horizonRadius: CGFloat,
        time: TimeInterval,
        palette: BlackHolePalette,
        breath: Double,
        isTiny: Bool
    ) {
        let ringRadius = horizonRadius * 1.015
        let ringRect = CGRect(
            x: center.x - ringRadius,
            y: center.y - ringRadius,
            width: ringRadius * 2,
            height: ringRadius * 2
        )
        let ringPath = Path(ellipseIn: ringRect)
        let hotAngle = Angle.radians(time * palette.angularSpeed * 0.55 - 2.3)

        // Outer photon bloom stroke
        let bloomGradient = Gradient(stops: [
            .init(color: palette.photonTint.opacity(0.88), location: 0.0),
            .init(color: palette.diskMid.opacity(0.62), location: 0.30),
            .init(color: palette.diskCool.opacity(0.32), location: 0.65),
            .init(color: palette.photonTint.opacity(0.88), location: 1.0)
        ])
        context.stroke(
            ringPath,
            with: .conicGradient(bloomGradient, center: center, angle: hotAngle),
            lineWidth: max(1.8, horizonRadius * (isTiny ? 0.24 : 0.14) * breath)
        )

        // Razor-sharp incandescent white photon hairline
        let hairlineGradient = Gradient(stops: [
            .init(color: Color.white.opacity(0.98), location: 0.0),
            .init(color: palette.diskHot.opacity(0.86), location: 0.22),
            .init(color: palette.photonTint.opacity(0.42), location: 0.58),
            .init(color: Color.white.opacity(0.98), location: 1.0)
        ])
        context.stroke(
            ringPath,
            with: .conicGradient(hairlineGradient, center: center, angle: hotAngle),
            lineWidth: max(0.85, horizonRadius * (isTiny ? 0.11 : 0.048))
        )
    }

    // MARK: - Layer 10: Orbital Loading Progress Ring

    private func drawLoadingProgressRing(
        in context: inout GraphicsContext,
        center: CGPoint,
        horizonRadius: CGFloat,
        progress: Double,
        time: TimeInterval,
        palette: BlackHolePalette,
        isTiny: Bool
    ) {
        let ringRadius = horizonRadius * 1.38
        let trackRect = CGRect(
            x: center.x - ringRadius,
            y: center.y - ringRadius,
            width: ringRadius * 2,
            height: ringRadius * 2
        )

        // Subtle orbital track
        context.stroke(
            Path(ellipseIn: trackRect),
            with: .color(Color.white.opacity(0.14)),
            lineWidth: max(1.4, horizonRadius * (isTiny ? 0.14 : 0.08))
        )

        let clamped = max(0.04, min(1.0, progress))
        let startAngle = Angle.degrees(-90)
        let endAngle = Angle.degrees(-90 + 360.0 * clamped)

        var arc = Path()
        arc.addArc(
            center: center,
            radius: ringRadius,
            startAngle: startAngle,
            endAngle: endAngle,
            clockwise: false
        )

        let strokeWidth = max(1.8, horizonRadius * (isTiny ? 0.18 : 0.10))
        let progressGradient = Gradient(colors: [HGTheme.cyan, HGTheme.violet, Color.white])

        // Soft outer bloom
        context.stroke(
            arc,
            with: .color(palette.photonTint.opacity(0.32)),
            style: StrokeStyle(lineWidth: strokeWidth * 2.4, lineCap: .round)
        )

        // Crisp glowing progress arc
        context.stroke(
            arc,
            with: .conicGradient(progressGradient, center: center, angle: startAngle),
            style: StrokeStyle(lineWidth: strokeWidth, lineCap: .round)
        )

        // Leading orbital spark
        let tipRad = endAngle.radians
        let tipX = center.x + cos(tipRad) * ringRadius
        let tipY = center.y + sin(tipRad) * ringRadius
        let sparkRadius = strokeWidth * (0.95 + 0.2 * sin(time * 7.0))
        let sparkRect = CGRect(
            x: tipX - sparkRadius,
            y: tipY - sparkRadius,
            width: sparkRadius * 2,
            height: sparkRadius * 2
        )
        context.fill(Path(ellipseIn: sparkRect), with: .color(.white))
    }

    // MARK: - Layer 11: Gravitational Shockwave Ripple

    private func drawShockwave(
        in context: inout GraphicsContext,
        center: CGPoint,
        size s: CGFloat,
        horizonRadius: CGFloat,
        progress: Double,
        palette: BlackHolePalette
    ) {
        let eased = 1.0 - pow(1.0 - progress, 3.0)
        let fade = pow(1.0 - progress, 1.65)
        let radius = horizonRadius * 1.08 + (s * 0.48 - horizonRadius) * eased
        let rect = CGRect(
            x: center.x - radius,
            y: center.y - radius,
            width: radius * 2,
            height: radius * 2
        )

        // Outer soft gravitational wave glow
        context.stroke(
            Path(ellipseIn: rect),
            with: .color(palette.photonTint.opacity(0.38 * fade)),
            lineWidth: max(2.0, s * 0.032 * (1.0 - eased * 0.6))
        )

        // Crisp leading wavefront
        context.stroke(
            Path(ellipseIn: rect),
            with: .color(Color.white.opacity(0.85 * fade)),
            lineWidth: max(1.0, s * 0.011 * (1.0 - eased * 0.5))
        )

        // Secondary trailing ripple
        if progress > 0.14 {
            let trailP = (progress - 0.14) / 0.86
            let trailEased = 1.0 - pow(1.0 - trailP, 2.6)
            let trailFade = pow(1.0 - trailP, 1.8)
            let trailRadius = horizonRadius * 1.05 + (s * 0.42 - horizonRadius) * trailEased
            let trailRect = CGRect(
                x: center.x - trailRadius,
                y: center.y - trailRadius,
                width: trailRadius * 2,
                height: trailRadius * 2
            )
            context.stroke(
                Path(ellipseIn: trailRect),
                with: .color(palette.diskCool.opacity(0.45 * trailFade)),
                lineWidth: max(1.0, s * 0.014 * (1.0 - trailEased * 0.5))
            )
        }
    }
}

// MARK: - Reusable Cosmic Deep-Space Background

struct CosmicBackgroundView: View {
    var accentGlow: Color = HGTheme.accent

    var body: some View {
        ZStack {
            HGTheme.obsidianDeep

            // Top-right indigo/violet gravitational nebula depth
            RadialGradient(
                colors: [
                    accentGlow.opacity(0.14),
                    HGTheme.violet.opacity(0.06),
                    .clear
                ],
                center: UnitPoint(x: 0.86, y: 0.08),
                startRadius: 12,
                endRadius: 360
            )

            // Lower-left electric cyan horizon depth
            RadialGradient(
                colors: [
                    HGTheme.cyan.opacity(0.10),
                    HGTheme.accent.opacity(0.04),
                    .clear
                ],
                center: UnitPoint(x: 0.12, y: 0.88),
                startRadius: 10,
                endRadius: 340
            )

            // Static subtle starfield dots (zero animation overhead, zero legibility interference)
            Canvas(opaque: false, rendersAsynchronously: true) { context, size in
                for star in BlackHoleSeeds.backgroundStars {
                    let x = star.angle * size.width
                    let y = star.radiusRatio * size.height
                    let r = CGFloat(star.size) * 0.65
                    let rect = CGRect(x: x - r, y: y - r, width: r * 2, height: r * 2)
                    let tint: Color = star.tintMix > 0.78
                        ? HGTheme.cyan.opacity(star.baseOpacity)
                        : (star.tintMix > 0.58 ? HGTheme.accent.opacity(star.baseOpacity) : Color.white.opacity(star.baseOpacity))
                    context.fill(Path(ellipseIn: rect), with: .color(tint))
                }
            }
            .allowsHitTesting(false)
        }
        .ignoresSafeArea()
    }
}

// MARK: - Obsidian Cosmic Glass Card Modifier

struct GlassCardModifier: ViewModifier {
    var cornerRadius: CGFloat = 16
    var elevated: Bool = false
    var highlightColor: Color? = nil
    var borderWidth: CGFloat = 1

    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
        content
            .background {
                ZStack {
                    shape.fill(elevated ? HGTheme.glassFillElevated : HGTheme.glassFill)
                    shape.fill(
                        LinearGradient(
                            colors: [
                                Color.white.opacity(elevated ? 0.065 : 0.042),
                                Color.clear,
                                Color.black.opacity(0.18)
                            ],
                            startPoint: .topLeading,
                            endPoint: .bottomTrailing
                        )
                    )
                    if let highlightColor {
                        shape.fill(
                            LinearGradient(
                                colors: [
                                    highlightColor.opacity(0.11),
                                    highlightColor.opacity(0.02),
                                    .clear
                                ],
                                startPoint: .topLeading,
                                endPoint: .bottomTrailing
                            )
                        )
                    }
                }
            }
            .clipShape(shape)
            .overlay {
                shape.stroke(borderGradient, lineWidth: borderWidth)
            }
            .shadow(
                color: (highlightColor ?? Color.black).opacity(highlightColor == nil ? 0.32 : 0.16),
                radius: highlightColor == nil ? 12 : 14,
                x: 0,
                y: 4
            )
    }

    private var borderGradient: LinearGradient {
        if let highlightColor {
            return LinearGradient(
                colors: [
                    highlightColor.opacity(0.72),
                    highlightColor.opacity(0.32),
                    highlightColor.opacity(0.16)
                ],
                startPoint: .topLeading,
                endPoint: .bottomTrailing
            )
        }
        return LinearGradient(
            colors: [
                Color.white.opacity(0.22),
                HGTheme.cyan.opacity(0.11),
                Color.white.opacity(0.05)
            ],
            startPoint: .topLeading,
            endPoint: .bottomTrailing
        )
    }
}

extension View {
    func cosmicGlassCard(
        cornerRadius: CGFloat = 16,
        elevated: Bool = false,
        highlightColor: Color? = nil,
        borderWidth: CGFloat = 1
    ) -> some View {
        modifier(
            GlassCardModifier(
                cornerRadius: cornerRadius,
                elevated: elevated,
                highlightColor: highlightColor,
                borderWidth: borderWidth
            )
        )
    }
}
