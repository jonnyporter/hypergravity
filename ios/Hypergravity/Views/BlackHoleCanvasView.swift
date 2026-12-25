import SwiftUI
import simd

// MARK: - Black Hole Visual Mode

enum BlackHoleMode: Equatable {
    case idle
    /// `nil` means work is under way but the amount done is unknown, so no arc is drawn.
    case loading(Double?)
    case thinking
    case streaming
    case waitingApproval
    case runningTool
    case hero

    var loadingProgress: Double? {
        guard case let .loading(value) = self, let value else { return nil }
        return min(max(value, 0), 1)
    }
}

// MARK: - Appearance

/// What a mode looks like. State is carried mainly by plasma temperature: a cool ember while
/// idle, deep amber while waiting on a person, blue-white while tokens stream.
private struct BlackHoleLook {
    /// Colour temperature at the inner edge of the disk, before any Doppler shift.
    var kelvin: Double
    var exposure: Double
    /// How strongly the disk breaks up into filaments, 0...1.
    var turbulence: Double
    /// Advection units per second. At 3, the innermost orbit takes about 15 seconds.
    var speed: Double
    /// Camera height above the disk plane, in radians.
    var elevation: Double
    var tint: SIMD3<Double>
    var tintAmount: Double
    var pulseRate: Double
    var pulseDepth: Double

    static let warm = SIMD3<Double>(1.0, 0.62, 0.30)

    mutating func approach(_ target: BlackHoleLook, by k: Double) {
        kelvin += (target.kelvin - kelvin) * k
        exposure += (target.exposure - exposure) * k
        turbulence += (target.turbulence - turbulence) * k
        speed += (target.speed - speed) * k
        elevation += (target.elevation - elevation) * k
        tint += (target.tint - tint) * k
        tintAmount += (target.tintAmount - tintAmount) * k
        pulseRate += (target.pulseRate - pulseRate) * k
        pulseDepth += (target.pulseDepth - pulseDepth) * k
    }
}

private extension BlackHoleMode {
    var look: BlackHoleLook {
        switch self {
        case .idle:
            return BlackHoleLook(
                kelvin: 5200, exposure: 0.85, turbulence: 0.35, speed: 1.9, elevation: 0.17,
                tint: BlackHoleLook.warm, tintAmount: 0.0, pulseRate: 0.8, pulseDepth: 0.02
            )
        case .hero:
            return BlackHoleLook(
                kelvin: 6600, exposure: 1.05, turbulence: 0.50, speed: 2.9, elevation: 0.15,
                tint: BlackHoleLook.warm, tintAmount: 0.0, pulseRate: 0.9, pulseDepth: 0.02
            )
        case .loading:
            return BlackHoleLook(
                kelvin: 6000, exposure: 1.0, turbulence: 0.55, speed: 5.0, elevation: 0.19,
                tint: SIMD3(0.62, 0.66, 1.0), tintAmount: 0.20, pulseRate: 1.6, pulseDepth: 0.05
            )
        case .thinking:
            return BlackHoleLook(
                kelvin: 8200, exposure: 1.10, turbulence: 0.70, speed: 6.5, elevation: 0.20,
                tint: SIMD3(0.66, 0.58, 1.0), tintAmount: 0.34, pulseRate: 2.0, pulseDepth: 0.07
            )
        case .streaming:
            return BlackHoleLook(
                kelvin: 11000, exposure: 1.18, turbulence: 0.60, speed: 8.5, elevation: 0.16,
                tint: SIMD3(0.55, 0.88, 1.0), tintAmount: 0.26, pulseRate: 2.6, pulseDepth: 0.05
            )
        case .runningTool:
            return BlackHoleLook(
                kelvin: 7400, exposure: 1.10, turbulence: 0.80, speed: 6.5, elevation: 0.18,
                tint: SIMD3(0.42, 0.95, 0.90), tintAmount: 0.30, pulseRate: 2.2, pulseDepth: 0.05
            )
        case .waitingApproval:
            return BlackHoleLook(
                kelvin: 3700, exposure: 1.20, turbulence: 0.40, speed: 2.4, elevation: 0.17,
                tint: SIMD3(1.0, 0.58, 0.16), tintAmount: 0.30, pulseRate: 2.7, pulseDepth: 0.20
            )
        }
    }
}

// MARK: - Render Quality

/// Cost is roughly pixels x steps x octaves, so small orbs integrate far fewer steps.
private struct BlackHoleQuality {
    let maxSteps: Double
    let stepScale: Double
    let octaves: Double
    /// Half of the view's shorter side, in Schwarzschild radii. Small orbs zoom in so the
    /// shadow stays legible.
    let extent: Double
    let frameInterval: Double

    init(size: CGFloat, fillsWidth: Bool, mode: BlackHoleMode = .idle, thermallyThrottled: Bool = false) {
        switch size {
        case ..<40:
            maxSteps = thermallyThrottled ? 28 : 40
            stepScale = thermallyThrottled ? 0.25 : 0.20
            octaves = thermallyThrottled ? 1 : 2
            extent = 5.4
            frameInterval = (mode == .idle) ? (1.0 / 20.0) : (1.0 / 30.0)
        case ..<72:
            maxSteps = thermallyThrottled ? 30 : 44
            stepScale = thermallyThrottled ? 0.24 : 0.18
            octaves = thermallyThrottled ? 1 : 2
            extent = 6.2
            frameInterval = (mode == .idle) ? (1.0 / 20.0) : (1.0 / 30.0)
        case ..<180:
            maxSteps = thermallyThrottled ? 44 : 72
            stepScale = thermallyThrottled ? 0.19 : 0.135
            octaves = thermallyThrottled ? 2 : 3
            extent = 7.8
            frameInterval = thermallyThrottled ? (1.0 / 30.0) : (1.0 / 60.0)
        default:
            maxSteps = thermallyThrottled ? 60 : 110
            stepScale = thermallyThrottled ? 0.16 : 0.10
            octaves = thermallyThrottled ? 2 : 4
            extent = fillsWidth ? 7.4 : 9.4
            frameInterval = thermallyThrottled ? (1.0 / 30.0) : (1.0 / 60.0)
        }
    }
}

// MARK: - Dynamics

/// Integrates everything that moves. This is deliberately not observable: `TimelineView`
/// already produces one body evaluation per frame, and publishing from here would add more.
@MainActor
private final class BlackHoleDynamics {
    struct Frame {
        var camera: SIMD4<Float>
        var plasma: SIMD4<Float>
        var tint: SIMD4<Float>
        var effects: SIMD4<Float>
    }

    /// Must match `kAdvectionCycle` in BlackHoleShader.metal.
    private static let advectionCycle = 60.0
    /// The shader reseeds its noise over 64 cycles, so phase can wrap here without a jump.
    private static let phasePeriod = advectionCycle * 64
    /// Fixed plasma phase used for still frames.
    private static let stillPhase = 412.0

    static let shockwaveDuration = 1.6

    private var look: BlackHoleLook?
    private var phase = Double.random(in: 0..<phasePeriod)
    private var clock = 0.0
    private var pulsePhase = 0.0
    private var orbit = SIMD2<Double>.zero
    private var orbitVelocity = SIMD2<Double>.zero
    private var progress: Double?
    private var lastDate: Date?

    func still(mode: BlackHoleMode, orbit: SIMD2<Double>, extent: Double, stars: Double) -> Frame {
        let target = mode.look
        look = target
        progress = mode.loadingProgress
        self.orbit = orbit
        orbitVelocity = .zero
        lastDate = nil
        return frame(
            look: target, phase: Self.stillPhase, time: 0, pulse: 0,
            shockAge: -1, extent: extent, stars: stars
        )
    }

    func advance(
        to date: Date,
        mode: BlackHoleMode,
        orbitTarget: SIMD2<Double>,
        isDragging: Bool,
        shockStart: Date?,
        extent: Double,
        stars: Double
    ) -> Frame {
        // Clamped so that returning from a pause resumes smoothly instead of leaping ahead.
        let dt = min(max(lastDate.map { date.timeIntervalSince($0) } ?? 0, 0), 0.1)
        lastDate = date

        var current = look ?? mode.look
        current.approach(mode.look, by: 1 - exp(-3.2 * dt))
        look = current

        phase = (phase + dt * current.speed).truncatingRemainder(dividingBy: Self.phasePeriod)
        clock = (clock + dt).truncatingRemainder(dividingBy: 3600)
        pulsePhase = (pulsePhase + dt * current.pulseRate).truncatingRemainder(dividingBy: 2 * .pi)

        if let target = mode.loadingProgress {
            let from = progress ?? 0
            // Follow increases smoothly, but never animate backwards for a new load.
            progress = target < from ? target : from + (target - from) * (1 - exp(-6 * dt))
        } else {
            progress = nil
        }

        stepOrbit(toward: orbitTarget, isDragging: isDragging, dt: dt)

        var shockAge = -1.0
        if let shockStart {
            let age = date.timeIntervalSince(shockStart)
            if age >= 0, age < Self.shockwaveDuration { shockAge = age }
        }

        return frame(
            look: current, phase: phase, time: clock, pulse: sin(pulsePhase),
            shockAge: shockAge, extent: extent, stars: stars
        )
    }

    /// Tight and critically damped under the finger, loose and slightly bouncy on release.
    private func stepOrbit(toward target: SIMD2<Double>, isDragging: Bool, dt: Double) {
        let frequency = isDragging ? 22.0 : 8.5
        let damping = isDragging ? 1.0 : 0.52
        var remaining = dt
        while remaining > 1e-5 {
            let h = min(remaining, 1.0 / 240.0)
            let acceleration = (target - orbit) * (frequency * frequency)
                - orbitVelocity * (2 * damping * frequency)
            orbitVelocity += acceleration * h
            orbit += orbitVelocity * h
            remaining -= h
        }
    }

    private func frame(
        look: BlackHoleLook, phase: Double, time: Double, pulse: Double,
        shockAge: Double, extent: Double, stars: Double
    ) -> Frame {
        // A very slow drift keeps the view from feeling pinned in place.
        let sway = time == 0 ? 0 : 0.012 * sin(time * 2 * .pi / 24)
        return Frame(
            camera: SIMD4(
                Float(look.elevation + orbit.y + sway),
                Float(orbit.x),
                Float(-0.16 + orbit.x * 0.10),
                Float(extent)
            ),
            plasma: SIMD4(
                Float(phase),
                Float(look.kelvin * (1 + 0.35 * look.pulseDepth * pulse)),
                Float(look.exposure * (1 + look.pulseDepth * pulse)),
                Float(look.turbulence)
            ),
            tint: SIMD4(
                Float(look.tint.x), Float(look.tint.y), Float(look.tint.z), Float(look.tintAmount)
            ),
            effects: SIMD4(Float(time), Float(shockAge), Float(progress ?? -1), Float(stars))
        )
    }
}

// MARK: - Ray-Traced Black Hole

/// A Schwarzschild black hole, ray traced on the GPU by `hypergravityBlackHole`.
struct BlackHoleView: View {
    let mode: BlackHoleMode
    var size: CGFloat = 180
    var interactive: Bool = false
    var showStarfield: Bool = false
    var shockwaveTrigger: Int = 0
    /// Stretches to the available width, with `size` as the height, for full-bleed headers.
    var fillsWidth: Bool = false
    /// Pauses GPU ray tracing while covered by a sheet or modal presentation.
    var isOccluded: Bool = false

    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.displayScale) private var displayScale

    @State private var dynamics = BlackHoleDynamics()
    @State private var isVisible = false
    @State private var shockStart: Date?
    @State private var tapCount = 0
    @State private var thermalState: ProcessInfo.ThermalState = ProcessInfo.processInfo.thermalState
    @GestureState private var dragOffset: CGSize?

    private var isThermallyThrottled: Bool {
        thermalState == .serious || thermalState == .critical
    }

    private var isPaused: Bool {
        scenePhase != .active || reduceMotion || !isVisible || isOccluded
    }

    /// Capped at 60 Hz during drag/shockwave, dropping to 30 Hz under Low Power Mode or thermal pressure.
    private func frameInterval(for quality: BlackHoleQuality) -> Double {
        if ProcessInfo.processInfo.isLowPowerModeEnabled || isThermallyThrottled {
            return max(quality.frameInterval, 1.0 / 30.0)
        }
        if dragOffset != nil || shockStart != nil {
            return 1.0 / 60.0
        }
        return quality.frameInterval
    }

    /// Azimuth and elevation offsets, saturating so the camera never flips over the pole.
    private var orbitTarget: SIMD2<Double> {
        guard let dragOffset else { return .zero }
        return SIMD2(
            -1.1 * tanh(Double(dragOffset.width) / 150),
            0.85 * tanh(Double(dragOffset.height) / 150)
        )
    }

    var body: some View {
        let quality = BlackHoleQuality(
            size: size,
            fillsWidth: fillsWidth,
            mode: mode,
            thermallyThrottled: isThermallyThrottled
        )
        TimelineView(.animation(minimumInterval: frameInterval(for: quality), paused: isPaused)) { timeline in
            Rectangle()
                .fill(.black)
                .colorEffect(shader(for: frame(at: timeline.date, quality: quality), quality: quality))
        }
        .frame(width: fillsWidth ? nil : size, height: size)
        .frame(maxWidth: fillsWidth ? .infinity : nil)
        .contentShape(Rectangle())
        .simultaneousGesture(orbitGesture, including: interactive ? .all : .subviews)
        .simultaneousGesture(shockwaveGesture, including: interactive ? .all : .subviews)
        .sensoryFeedback(.impact(flexibility: .soft, intensity: 0.65), trigger: tapCount)
        .onAppear {
            isVisible = true
            thermalState = ProcessInfo.processInfo.thermalState
        }
        .onDisappear { isVisible = false }
        .onReceive(NotificationCenter.default.publisher(for: ProcessInfo.thermalStateDidChangeNotification)) { _ in
            thermalState = ProcessInfo.processInfo.thermalState
        }
        .onChange(of: shockwaveTrigger) { _, _ in
            fireShockwave()
        }
        .task(id: shockStart) {
            guard shockStart != nil else { return }
            try? await Task.sleep(for: .seconds(BlackHoleDynamics.shockwaveDuration))
            guard !Task.isCancelled else { return }
            shockStart = nil
        }
        .accessibilityHidden(true)
    }

    private var orbitGesture: some Gesture {
        DragGesture(minimumDistance: 8)
            .updating($dragOffset) { value, state, _ in
                state = value.translation
            }
    }

    private var shockwaveGesture: some Gesture {
        TapGesture().onEnded {
            tapCount += 1
            fireShockwave()
        }
    }

    private func fireShockwave() {
        guard !reduceMotion else { return }
        shockStart = Date()
    }

    private func frame(at date: Date, quality: BlackHoleQuality) -> BlackHoleDynamics.Frame {
        let stars = showStarfield ? 0.9 : 0.0
        if reduceMotion {
            return dynamics.still(mode: mode, orbit: orbitTarget, extent: quality.extent, stars: stars)
        }
        return dynamics.advance(
            to: date,
            mode: mode,
            orbitTarget: orbitTarget,
            isDragging: dragOffset != nil,
            shockStart: shockStart,
            extent: quality.extent,
            stars: stars
        )
    }

    private func shader(for frame: BlackHoleDynamics.Frame, quality: BlackHoleQuality) -> Shader {
        ShaderLibrary.hypergravityBlackHole(
            .boundingRect,
            .vector(frame.camera),
            .vector(frame.plasma),
            .vector(frame.tint),
            .vector(frame.effects),
            .float4(quality.maxSteps, quality.stepScale, quality.octaves, displayScale)
        )
    }
}

private extension Shader.Argument {
    static func vector(_ v: SIMD4<Float>) -> Shader.Argument {
        .float4(v.x, v.y, v.z, v.w)
    }
}

// MARK: - Deep-Space Background

/// The app's canvas. The star field takes no time input, so it is rasterised once; only the
/// accent glow above it animates when the accent changes.
struct CosmicBackgroundView: View {
    var accentGlow: Color = HGTheme.accent

    @Environment(\.displayScale) private var displayScale

    var body: some View {
        Rectangle()
            .fill(HGTheme.obsidianDeep)
            .colorEffect(
                ShaderLibrary.hypergravityBackdrop(.boundingRect, .float(displayScale))
            )
            .overlay {
                RadialGradient(
                    colors: [accentGlow.opacity(0.10), .clear],
                    center: UnitPoint(x: 0.5, y: -0.05),
                    startRadius: 0,
                    endRadius: 420
                )
                .animation(.easeInOut(duration: 0.6), value: accentGlow)
            }
            .ignoresSafeArea()
            .allowsHitTesting(false)
            .accessibilityHidden(true)
    }
}

// MARK: - Glass Surfaces

/// Card surface for content. It uses flat translucent fills, not a live blur, because lists
/// can show dozens of these at once.
struct GlassCardModifier: ViewModifier {
    var cornerRadius: CGFloat = 16
    var elevated: Bool = false
    var highlightColor: Color? = nil
    var borderWidth: CGFloat = 1

    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
        content
            .background {
                shape
                    .fill(elevated ? HGTheme.glassFillElevated : HGTheme.glassFill)
                    .overlay {
                        shape.fill((highlightColor ?? .white).opacity(highlightColor == nil ? 0.012 : 0.055))
                    }
            }
            .clipShape(shape)
            .overlay {
                shape.strokeBorder(border, lineWidth: borderWidth)
            }
    }

    /// Lit from above, like a real edge.
    private var border: LinearGradient {
        let color = highlightColor ?? .white
        let isHighlighted = highlightColor != nil
        return LinearGradient(
            colors: [
                color.opacity(isHighlighted ? 0.55 : 0.16),
                color.opacity(isHighlighted ? 0.22 : 0.05)
            ],
            startPoint: .top,
            endPoint: .bottom
        )
    }
}

/// Surface for controls that float above scrolling content: Liquid Glass where the system
/// has it, a blurred material elsewhere.
struct FloatingGlassModifier<S: InsettableShape>: ViewModifier {
    let shape: S
    var tint: Color?
    var interactive = false

    func body(content: Content) -> some View {
        if #available(iOS 26.0, *) {
            content.glassEffect(.regular.tint(tint).interactive(interactive), in: shape)
        } else {
            content
                .background {
                    shape
                        .fill(.ultraThinMaterial)
                        .overlay { shape.fill(HGTheme.obsidianDeep.opacity(0.45)) }
                        .overlay { shape.fill((tint ?? .clear).opacity(0.55)) }
                }
                .clipShape(shape)
                .overlay { shape.strokeBorder(.white.opacity(0.12), lineWidth: 1) }
                .shadow(color: .black.opacity(0.35), radius: 14, y: 6)
        }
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

    func floatingGlass<S: InsettableShape>(
        in shape: S,
        tint: Color? = nil,
        interactive: Bool = false
    ) -> some View {
        modifier(FloatingGlassModifier(shape: shape, tint: tint, interactive: interactive))
    }
}
