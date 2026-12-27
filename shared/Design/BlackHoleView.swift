import simd
import SwiftUI

// MARK: - State

/// What the Mac is doing. The black hole always looks the same; only its speed and a little of
/// its brightness follow the state.
enum BlackHoleState: Equatable, Sendable {
    case idle
    /// The first screen.
    case opening
    case loading
    case thinking
    case streaming
    case running
    case waiting

    init(_ state: AgentState) {
        switch state {
        case .idle: self = .idle
        case .loadingModel: self = .loading
        case .thinking: self = .thinking
        case .streaming: self = .streaming
        case .runningTool: self = .running
        case .waitingApproval, .waitingAnswer: self = .waiting
        }
    }

    /// Advection units per second. At 3, the innermost orbit takes about 15 seconds.
    fileprivate var speed: Double {
        switch self {
        case .idle: return 1.9
        case .opening: return 2.9
        case .waiting: return 2.4
        case .loading: return 5.0
        case .thinking, .running: return 6.5
        case .streaming: return 8.5
        }
    }

    /// A model loads, or an agent does something.
    fileprivate var isWorking: Bool {
        switch self {
        case .idle, .opening, .waiting: return false
        case .loading, .thinking, .streaming, .running: return true
        }
    }

    fileprivate var brightness: Double {
        switch self {
        case .idle, .waiting: return 0.96
        case .opening, .loading: return 1.0
        case .thinking, .running: return 1.05
        case .streaming: return 1.1
        }
    }
}

/// How the hole sits in its view.
enum BlackHoleFraming: Sendable {
    /// Free standing, dissolving toward the edge of the view.
    case open
    /// Cut to a circle, with a ring around it.
    case ring

    /// Half of the view's shorter side, in Schwarzschild radii.
    fileprivate var extent: Double { self == .open ? 10.5 : 7.15 }
    /// Where the picture starts to fade; above 1 it does not.
    fileprivate var fadeStart: Double { self == .open ? 0.70 : 2 }
}

/// What a finger, or the pointer, does to it.
enum BlackHoleTouch: Equatable, Sendable {
    case none
    /// Dragging looks around it. A tap does only what `onTap` says.
    case turn
    /// Dragging looks around it, a tap sends a ripple through it.
    case turnAndRipple
}

/// What happens on the screen around a black hole: a finger that moves anywhere on it, and the
/// page being pulled down for news. The holes on that screen follow.
///
/// Only its beginning and its end can be observed. In between a hole asks once per picture, and
/// nothing else has to be drawn.
@MainActor
@Observable
final class ScreenPull {
    /// How far the finger has gone since it came down.
    @ObservationIgnored fileprivate(set) var drag: CGSize?
    /// How fast it goes, in points per second.
    @ObservationIgnored fileprivate(set) var pace = 0.0
    @ObservationIgnored fileprivate(set) var rippleStart: Date?
    @ObservationIgnored fileprivate var refreshes = 0
    /// A finger is down, or the news are on their way.
    private(set) var isBusy = false

    func move(to translation: CGSize?, pace: Double = 0) {
        drag = translation
        self.pace = translation == nil ? 0 : pace
        look()
    }

    private func look() {
        let isNow = drag != nil || refreshes > 0
        if isNow != isBusy { isBusy = isNow }
    }

    /// The disk turns faster until the news is there, and a ripple goes through it first.
    func whileRefreshing(_ work: @escaping @MainActor () async -> Void) async {
        refreshes += 1
        rippleStart = Date()
        look()
        let start = ContinuousClock.now
        // In a task of its own: SwiftUI cancels the one it pulls with as soon as the page
        // changes, and the answer would be lost.
        await Task { await work() }.value
        // An answer that comes at once would look as if nothing had happened.
        try? await Task.sleep(until: start + .milliseconds(450), clock: .continuous)
        refreshes -= 1
        look()
    }

    fileprivate var push: Double {
        min(pace / 900, 1) * 16 + (refreshes > 0 ? 11 : 0)
    }
}

extension EnvironmentValues {
    @Entry var screenPull: ScreenPull?
    /// Off in a window that is not the one in use. Where nobody can see a window at all, the
    /// scene's phase tells it.
    @Entry var isInFront = true
}

extension View {
    /// Pull down for news. The black hole on the screen takes part in it.
    func pullForNews(_ work: @escaping @MainActor () async -> Void) -> some View {
        modifier(PullForNews(work: work))
    }
}

private struct PullForNews: ViewModifier {
    let work: @MainActor () async -> Void
    @Environment(\.screenPull) private var pull

    func body(content: Content) -> some View {
        content.refreshable {
            if let pull { await pull.whileRefreshing(work) } else { await Task { await work() }.value }
        }
    }
}

/// The one look, the same for every black hole in the app.
private enum BlackHoleLook {
    static let exposure = 2.1
    /// How strongly the disk breaks up into filaments, 0...1.
    static let turbulence = 0.9
    /// Camera height above the disk plane, in radians.
    static let elevation = 0.08
    static let roll = -0.16
}

// MARK: - Render Quality

/// Cost is roughly pixels x steps x octaves, so small ones integrate far fewer steps.
private struct BlackHoleQuality {
    let maxSteps: Double
    let stepScale: Double
    let octaves: Double

    init(size: CGFloat, isHot: Bool) {
        switch size {
        case ..<72:
            maxSteps = isHot ? 30 : 44
            stepScale = isHot ? 0.24 : 0.18
            octaves = isHot ? 1 : 2
        case ..<180:
            maxSteps = isHot ? 44 : 72
            stepScale = isHot ? 0.19 : 0.135
            octaves = isHot ? 2 : 3
        default:
            maxSteps = isHot ? 60 : 110
            stepScale = isHot ? 0.16 : 0.10
            octaves = isHot ? 2 : 4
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
        var effects: SIMD4<Float>
    }

    /// Must match `kAdvectionCycle` in BlackHoleShader.metal.
    private static let advectionCycle = 60.0
    /// The shader reseeds its noise over 64 cycles, so phase can wrap here without a jump.
    private static let phasePeriod = advectionCycle * 64
    /// Fixed plasma phase used for still frames.
    private static let stillPhase = 412.0

    static let shockwaveDuration = 1.6

    private var speed: Double?
    private var brightness = 1.0
    private var kelvin = Palette.warmest
    private var phase = Double.random(in: 0..<phasePeriod)
    private var clock = 0.0
    /// What a finger or a refresh adds to the speed. It comes quickly and dies away slowly.
    private var push = 0.0
    private var orbit = SIMD2<Double>.zero
    private var orbitVelocity = SIMD2<Double>.zero
    private var lastDate: Date?

    /// `seconds` turn the disk on by as much as it would have moved in them.
    func still(
        state: BlackHoleState, kelvin: Double, orbit: SIMD2<Double>, framing: BlackHoleFraming,
        speed: Double? = nil, after seconds: Double = 0
    ) -> Frame {
        let speed = speed ?? state.speed
        self.speed = speed
        brightness = state.brightness
        self.kelvin = kelvin
        self.orbit = orbit
        orbitVelocity = .zero
        lastDate = nil
        let phase = (Self.stillPhase + seconds * speed).truncatingRemainder(dividingBy: Self.phasePeriod)
        return frame(phase: phase, time: seconds, shockAge: -1, framing: framing)
    }

    func advance(
        to date: Date,
        state: BlackHoleState,
        speed wanted: Double,
        kelvin targetKelvin: Double,
        orbitTarget: SIMD2<Double>,
        isDragging: Bool,
        push targetPush: Double,
        isStopping: Bool,
        shockStart: Date?,
        framing: BlackHoleFraming
    ) -> Frame {
        // Clamped so that returning from a pause resumes smoothly instead of leaping ahead.
        let dt = min(max(lastDate.map { date.timeIntervalSince($0) } ?? 0, 0), 0.2)

        if lastDate == nil, speed == nil {
            speed = wanted
            brightness = state.brightness
            kelvin = targetKelvin
        }
        lastDate = date
        let ease = 1 - exp(-3.2 * dt)
        var current = speed ?? wanted
        current += ((isStopping ? 0 : wanted) - current) * (isStopping ? 1 - exp(-1.1 * dt) : ease)
        speed = current
        brightness += (state.brightness - brightness) * ease
        kelvin += (targetKelvin - kelvin) * (1 - exp(-9 * dt))

        push += (targetPush - push) * (1 - exp(-(targetPush > push ? 9 : 1.5) * dt))

        phase = (phase + dt * (current + push)).truncatingRemainder(dividingBy: Self.phasePeriod)
        clock = (clock + dt).truncatingRemainder(dividingBy: 3600)
        stepOrbit(toward: orbitTarget, isDragging: isDragging, dt: dt)

        var shockAge = -1.0
        if let shockStart {
            let age = date.timeIntervalSince(shockStart)
            if age >= 0, age < Self.shockwaveDuration { shockAge = age }
        }
        return frame(phase: phase, time: clock, shockAge: shockAge, framing: framing)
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

    private func frame(phase: Double, time: Double, shockAge: Double, framing: BlackHoleFraming) -> Frame {
        // A very slow drift keeps the view from feeling pinned in place.
        let sway = time == 0 ? 0 : 0.012 * sin(time * 2 * .pi / 24)
        return Frame(
            camera: SIMD4(
                Float(BlackHoleLook.elevation + orbit.y + sway),
                Float(orbit.x),
                Float(BlackHoleLook.roll + orbit.x * 0.10),
                Float(framing.extent)
            ),
            plasma: SIMD4(
                Float(phase),
                Float(kelvin),
                Float(BlackHoleLook.exposure * brightness),
                Float(BlackHoleLook.turbulence)
            ),
            effects: SIMD4(Float(time), Float(shockAge), 0, Float(framing.fadeStart))
        )
    }
}

// MARK: - The view

/// A Schwarzschild black hole, ray traced on the GPU by `hypergravityBlackHole`.
struct BlackHoleView: View {
    var state: BlackHoleState = .idle
    var size: CGFloat = 180
    var framing: BlackHoleFraming = .open
    var touch: BlackHoleTouch = .none
    /// Stops the ray tracing while a sheet lies over it.
    var isCovered = false
    /// For a hole that also leads somewhere.
    var onTap: (() -> Void)?

    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.displayScale) private var displayScale
    @Environment(\.screenPull) private var pull
    @Environment(\.isInFront) private var isInFront
    /// Set where a picture is wanted without a window: the same time gives the same picture.
    @Environment(\.depthTime) private var depthTime
    /// How fast the disk turns, where something was measured. Otherwise the state says it.
    @Environment(\.diskSpeed) private var diskSpeed

    private enum Rest { case awake, stopping, asleep }

    /// After each of these it moves for a while before it comes to rest.
    private struct Stir: Equatable {
        let state: BlackHoleState
        let isTouched, isPointed, isSeen, isInFront: Bool
    }

    @State private var dynamics = BlackHoleDynamics()
    @State private var isVisible = false
    @State private var shockStart: Date?
    @State private var tapCount = 0
    @State private var drag: CGSize?
    @State private var thermalState = ProcessInfo.processInfo.thermalState
    @State private var savesPower = ProcessInfo.processInfo.isLowPowerModeEnabled
    /// A finger was here a moment ago.
    @State private var isLively = false
    @State private var isPointed = false
    @State private var rest = Rest.awake

    private var isHot: Bool {
        thermalState == .serious || thermalState == .critical
    }

    private var isSeen: Bool { scenePhase == .active && isVisible && !isCovered }

    private var isTouched: Bool { drag != nil || shockStart != nil || pull?.isBusy == true }

    private var pace: BlackHolePace {
        .fitting(.init(
            size: size, isSeen: isSeen, isInFront: isInFront, isWorking: state.isWorking,
            isTouched: isTouched || isLively, isAsleep: rest == .asleep,
            reducesMotion: reduceMotion, savesPower: savesPower, isHot: isHot
        ))
    }

    /// Azimuth and elevation offsets, saturating so the camera never flips over the pole.
    private func orbitTarget(_ drag: CGSize?) -> SIMD2<Double> {
        guard let drag else { return .zero }
        return SIMD2(-1.1 * tanh(Double(drag.width) / 150), 0.85 * tanh(Double(drag.height) / 150))
    }

    #if HG_TESTING
    // Offscreen hosts never become visible. Render the same resting frame in the test bundle.
    static var bookPicture: ((Shader, CGFloat) -> Image)?
    static var bookLibrary: ShaderLibrary?
    #endif

    var body: some View {
        let quality = BlackHoleQuality(size: size, isHot: isHot)
        let kelvin = HG.holeKelvin
        let tempo = pace
        Group {
            if let depthTime {
                let seconds = depthTime.timeIntervalSinceReferenceDate
                picture(dynamics.still(state: state, kelvin: kelvin, orbit: .zero, framing: framing, speed: diskSpeed, after: seconds), quality)
            } else if !isSeen {
                #if HG_TESTING
                if let render = Self.bookPicture {
                    let frame = dynamics.still(state: state, kelvin: kelvin, orbit: .zero, framing: framing)
                    render(shader(for: frame, quality: quality), size)
                } else {
                    Color.clear
                }
                #else
                Color.clear
                #endif
            } else if size < BlackHolePace.smallest {
                // One picture, always the same.
                picture(dynamics.still(state: .idle, kelvin: kelvin, orbit: .zero, framing: framing), quality)
            } else if tempo == .still {
                picture(dynamics.still(state: state, kelvin: kelvin, orbit: .zero, framing: framing), quality)
            } else {
                TimelineView(.animation(minimumInterval: tempo.minimumInterval)) { timeline in
                    picture(frame(at: timeline.date, kelvin: kelvin), quality)
                }
            }
        }
        .frame(width: size, height: size)
        .modifier(HoleEdge(isRound: framing == .ring))
        .overlay {
            if touch != .none {
                BlackHoleTouchArea(
                    // Where the whole screen is followed, that includes the hole itself.
                    onDrag: { if pull == nil { drag = $0 } },
                    onTap: touch == .turnAndRipple || onTap != nil ? { tapped() } : nil
                )
            }
        }
        .sensoryFeedback(.impact(flexibility: .soft, intensity: 0.65), trigger: tapCount)
        .onAppear {
            isVisible = true
            thermalState = ProcessInfo.processInfo.thermalState
        }
        .onDisappear {
            isVisible = false
            drag = nil
        }
        .onReceive(NotificationCenter.default.publisher(for: ProcessInfo.thermalStateDidChangeNotification).receive(on: RunLoop.main)) { _ in
            thermalState = ProcessInfo.processInfo.thermalState
        }
        .onReceive(NotificationCenter.default.publisher(for: .NSProcessInfoPowerStateDidChange).receive(on: RunLoop.main)) { _ in
            savesPower = ProcessInfo.processInfo.isLowPowerModeEnabled
        }
        #if os(macOS)
        .onHover { isPointed = $0 }
        #endif
        .task(id: isTouched) {
            if isTouched {
                isLively = true
            } else if isLively {
                try? await Task.sleep(for: .seconds(BlackHolePace.settlesIn))
                if !Task.isCancelled { isLively = false }
            }
        }
        .task(id: Stir(state: state, isTouched: isTouched, isPointed: isPointed, isSeen: isSeen, isInFront: isInFront)) {
            if rest != .awake { rest = .awake }
            guard isSeen, isInFront, !isTouched, !state.isWorking, size >= BlackHolePace.smallest else { return }
            do {
                try await Task.sleep(for: .seconds(BlackHolePace.restsAfter))
                rest = .stopping
                try await Task.sleep(for: .seconds(BlackHolePace.stopsIn))
                rest = .asleep
            } catch {}
        }
        .task(id: shockStart) {
            guard shockStart != nil else { return }
            try? await Task.sleep(for: .seconds(BlackHoleDynamics.shockwaveDuration))
            guard !Task.isCancelled else { return }
            shockStart = nil
        }
        .accessibilityHidden(true)
    }

    private func tapped() {
        onTap?()
        guard touch == .turnAndRipple else { return }
        tapCount += 1
        guard !reduceMotion else { return }
        shockStart = Date()
    }

    private func frame(at date: Date, kelvin: Double) -> BlackHoleDynamics.Frame {
        let drag = drag ?? pull?.drag
        return dynamics.advance(
            to: date,
            state: state,
            speed: diskSpeed ?? state.speed,
            kelvin: kelvin,
            orbitTarget: orbitTarget(drag),
            isDragging: drag != nil,
            push: pull?.push ?? 0,
            isStopping: rest != .awake,
            shockStart: shockStart ?? pull?.rippleStart,
            framing: framing
        )
    }

    private func picture(_ frame: BlackHoleDynamics.Frame, _ quality: BlackHoleQuality) -> some View {
        Rectangle()
            .fill(.black)
            .colorEffect(shader(for: frame, quality: quality))
    }

    private func shader(for frame: BlackHoleDynamics.Frame, quality: BlackHoleQuality) -> Shader {
        #if HG_TESTING
        let library = Self.bookLibrary ?? Depth.library
        #else
        let library = ShaderLibrary.default
        #endif
        return library.hypergravityBlackHole(
            .boundingRect,
            .vector(frame.camera),
            .vector(frame.plasma),
            .vector(frame.effects),
            .float4(quality.maxSteps, quality.stepScale, quality.octaves, displayScale)
        )
    }
}

/// A free standing hole ends by itself, and cutting it would cost something with every picture.
private struct HoleEdge: ViewModifier {
    let isRound: Bool

    func body(content: Content) -> some View {
        if isRound { content.clipShape(Circle()) } else { content }
    }
}

private extension Shader.Argument {
    static func vector(_ v: SIMD4<Float>) -> Shader.Argument {
        .float4(v.x, v.y, v.z, v.w)
    }
}

// MARK: - Touch

#if canImport(UIKit)
import UIKit

/// Follows a finger without taking the touch away from a list the hole stands in: both the
/// list and the hole move. SwiftUI's own drag gesture would hold the list still.
private struct BlackHoleTouchArea: UIViewRepresentable {
    let onDrag: (CGSize?) -> Void
    let onTap: (() -> Void)?

    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeUIView(context: Context) -> TouchView {
        let view = TouchView()
        view.backgroundColor = .clear
        let pan = UIPanGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.pan))
        pan.maximumNumberOfTouches = 1
        pan.cancelsTouchesInView = false
        pan.delegate = context.coordinator
        view.addGestureRecognizer(pan)
        let tap = UITapGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.tap))
        tap.delegate = context.coordinator
        view.addGestureRecognizer(tap)
        context.coordinator.tapRecognizer = tap
        return view
    }

    func updateUIView(_ view: TouchView, context: Context) {
        context.coordinator.onDrag = onDrag
        context.coordinator.onTap = onTap
        context.coordinator.tapRecognizer?.isEnabled = onTap != nil
    }

    final class TouchView: UIView {
        /// Round, like the hole.
        override func point(inside point: CGPoint, with event: UIEvent?) -> Bool {
            let radius = min(bounds.width, bounds.height) / 2
            return hypot(point.x - bounds.midX, point.y - bounds.midY) <= radius
        }
    }

    final class Coordinator: NSObject, UIGestureRecognizerDelegate {
        var onDrag: ((CGSize?) -> Void)?
        var onTap: (() -> Void)?
        weak var tapRecognizer: UITapGestureRecognizer?

        @objc func pan(_ recognizer: UIPanGestureRecognizer) {
            switch recognizer.state {
            case .began, .changed:
                // Measured in the window, since a list may move the view under the finger.
                let translation = recognizer.translation(in: nil)
                onDrag?(CGSize(width: translation.x, height: translation.y))
            default:
                onDrag?(nil)
            }
        }

        @objc func tap() { onTap?() }

        func gestureRecognizer(
            _ gestureRecognizer: UIGestureRecognizer,
            shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer
        ) -> Bool { true }
    }
}
#else
private struct BlackHoleTouchArea: View {
    let onDrag: (CGSize?) -> Void
    let onTap: (() -> Void)?

    var body: some View {
        Color.clear
            .contentShape(Circle())
            .simultaneousGesture(
                DragGesture(minimumDistance: 4)
                    .onChanged { onDrag($0.translation) }
                    .onEnded { _ in onDrag(nil) }
            )
            .simultaneousGesture(TapGesture().onEnded { onTap?() }, including: onTap == nil ? .subviews : .all)
    }
}
#endif
