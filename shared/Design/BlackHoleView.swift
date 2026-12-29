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
    /// Where the picture starts to fade when it has ended at `edge`; above 1 it does not.
    fileprivate func fadeStart(_ edge: Double) -> Double { self == .open ? edge - 0.3 : 2 }
    /// How bright the stars behind it are.
    fileprivate var stars: Double { self == .open ? 0.6 : 0.25 }
}

/// The sky around a free standing hole: far stars whose light it bends, and near ones that it has caught, see `HoleSwarm`.
/// It reaches over the page behind the hole and takes no room there.
enum HoleSky {
    /// How far it reaches, as a part of the hole's own size. Less upwards and downwards, where words stand.
    static let width = 3.2, height = 2.3
    /// It turns twice behind the hole until the clock of the gas starts over.
    static let turns = 2.0
    static let brightness = 0.9

    /// So many of all its stars are there. Around a small hole there is room for fewer.
    static func share(around hole: CGFloat) -> Double { 0.12 + 0.14 * min(max((hole - 130) / 210, 0), 1) }
    static func size(around hole: CGFloat) -> CGSize { CGSize(width: hole * width, height: hole * height) }
    static func isShape(of size: CGSize) -> Bool { size.height > 0 && abs(size.width / size.height - width / height) < 0.005 }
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
    static let exposure = 1.7
    /// How strongly the disk breaks up into filaments.
    static let turbulence = 1.35
    /// The light that spreads around the disk, as in every eye and every lens.
    static let glare = 0.03
    /// Camera height above the disk plane, in radians.
    static let elevation = 0.08
    static let roll = -0.16
}

// MARK: - Render Quality

/// Cost is roughly pixels x layers. A small one shows no difference between three and five.
private struct BlackHoleQuality {
    let layers: Double

    init(size: CGFloat, isHot: Bool) {
        layers = isHot || size < 180 ? 3 : 5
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
        var body = SIMD4<Float>.zero, orbit = SIMD4<Float>.zero
        /// So much of the small body's way stays lit, in radians.
        var lit = 0.0
    }

    /// The wave has left the view by then.
    static let shockwaveDuration = 0.9

    private var speed: Double?
    private var brightness = 1.0
    private var kelvin = Palette.warmest
    private(set) var phase = Double.random(in: 0..<BlackHoleWorld.phasePeriod)
    private var clock = 0.0
    /// What a finger or a refresh adds to the speed. It comes quickly and dies away slowly.
    private var push = 0.0
    /// The small body, and how far it is on its way round, 0..<1. It starts where a still
    /// picture shows it.
    private var companion: HoleCompanion?
    private var turn = HoleCompanion.stillTurn
    private var orbit = SIMD2<Double>.zero
    private var orbitVelocity = SIMD2<Double>.zero
    private var lastDate: Date?

    /// `seconds` turn the disk on by as much as it would have moved in them. A hole that has come
    /// to rest stays as it was in its last moment.
    func still(
        state: BlackHoleState, kelvin: Double, orbit: SIMD2<Double>, framing: BlackHoleFraming,
        companion: HoleCompanion? = nil, light: Double = 1, speed: Double? = nil, after seconds: Double = 0,
        from begin: Double? = nil, staysInPlace: Bool = false
    ) -> Frame {
        let speed = speed ?? state.speed
        self.speed = speed
        brightness = state.brightness * light
        self.kelvin = kelvin
        self.companion = companion
        if !staysInPlace {
            turn = (HoleCompanion.stillTurn + seconds / HoleCompanion.period).truncatingRemainder(dividingBy: 1)
            phase = ((begin ?? BlackHoleWorld.stillPhase) + seconds * speed).truncatingRemainder(dividingBy: BlackHoleWorld.phasePeriod)
        }
        self.orbit = orbit
        orbitVelocity = .zero
        lastDate = nil
        return frame(phase: phase, time: seconds, shockAge: -1, framing: framing)
    }

    func advance(
        to date: Date,
        state: BlackHoleState,
        speed wanted: Double,
        companion wantedCompanion: HoleCompanion?,
        light: Double,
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
            brightness = state.brightness * light
            kelvin = targetKelvin
        }
        lastDate = date
        let ease = 1 - exp(-3.2 * dt)
        var current = speed ?? wanted
        current += ((isStopping ? 0 : wanted) - current) * (isStopping ? 1 - exp(-1.1 * dt) : ease)
        speed = current
        brightness += (state.brightness * light - brightness) * ease
        let pace = isStopping && wanted > 0 ? min(current / wanted, 1) : 1
        turn = (turn + pace * dt / HoleCompanion.period).truncatingRemainder(dividingBy: 1)
        // Its orbit settles into the new plane where it has another one now.
        if let now = companion, let wanted = wantedCompanion {
            companion = now.moved(towards: wanted, by: 1 - exp(-2.4 * dt))
        } else {
            companion = wantedCompanion
        }
        kelvin += (targetKelvin - kelvin) * (1 - exp(-9 * dt))

        push += (targetPush - push) * (1 - exp(-(targetPush > push ? 9 : 1.5) * dt))

        phase = (phase + dt * (current + push)).truncatingRemainder(dividingBy: BlackHoleWorld.phasePeriod)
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
        let elevation = BlackHoleLook.elevation + orbit.y + sway
        var frame = Frame(
            camera: SIMD4(
                Float(elevation),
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
            effects: SIMD4(Float(BlackHoleLook.glare), Float(shockAge), Float(framing.stars), 0)
        )
        if let companion {
            let to = companion.directions(turn: companion.done ?? turn, elevation: elevation, azimuth: orbit.x)
            frame.lit = 2 * .pi * (companion.done ?? 0)
            frame.body = SIMD4(SIMD3<Float>(to.body), Float(companion.distance))
            frame.orbit = SIMD4(SIMD3<Float>(to.axis), Float(companion.radius))
        }
        return frame
    }
}

// MARK: - The view

/// A Schwarzschild black hole, ray traced on the GPU by `hypergravityBlackHole`.
struct BlackHoleView: View {
    var state: BlackHoleState = .idle
    var size: CGFloat = 180
    var framing: BlackHoleFraming = .open
    var touch: BlackHoleTouch = .none
    /// A small body circles it where something is being waited for.
    var companion: HoleCompanion?
    /// How bright the disk is, where something stands in front of it. The small body keeps its light.
    var light = 1.0
    /// Where a free standing disk has faded out, as a part of half the view. Less where words
    /// stand beside it. The small body goes round out there all the same.
    var edge = 1.0
    /// The sky around it, behind what stands next to it.
    var hasSky = false
    /// Stops the ray tracing while a sheet lies over it.
    var isCovered = false
    /// How much higher than usual the camera stands above the disk, in radians. Only for a picture of one moment.
    var above = 0.0
    /// How far the gas has turned where such a picture begins.
    var phase: Double?
    /// For a hole that also leads somewhere.
    var onTap: (() -> Void)?

    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.displayScale) private var displayScale
    @Environment(\.screenPull) private var pull
    @Environment(\.isInFront) private var isInFront
    @Environment(\.self) private var surroundings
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
            isTouched: isTouched || isLively, isAsleep: rest == .asleep, isCircled: companion != nil,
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

    /// The same opening frame for tests with only the runtime Metal compiler.
    static func openingFrame(size: CGFloat) -> [SIMD4<Float>] {
        var frame = BlackHoleDynamics().still(state: .opening, kelvin: HG.holeKelvin, orbit: .zero, framing: .open)
        frame.effects.w = Float(BlackHoleFraming.open.fadeStart(1))
        let layers = BlackHoleQuality(size: size, isHot: false).layers
        return [frame.camera, frame.plasma, frame.effects, SIMD4(Float(layers), 1, 0, 1)]
    }
    #endif

    var body: some View {
        let quality = BlackHoleQuality(size: size, isHot: isHot)
        let kelvin = HG.holeKelvin
        let tempo = pace
        Group {
            if let depthTime {
                let seconds = depthTime.timeIntervalSinceReferenceDate
                picture(dynamics.still(state: state, kelvin: kelvin, orbit: SIMD2(0, above), framing: framing, companion: companion, light: light, speed: diskSpeed, after: seconds, from: phase), quality)
            } else if !isSeen {
                #if HG_TESTING
                if let render = Self.bookPicture {
                    let frame = dynamics.still(state: state, kelvin: kelvin, orbit: .zero, framing: framing, companion: companion, light: light)
                    render(shader(for: frame, quality: quality), size)
                } else {
                    Color.clear
                }
                #else
                Color.clear
                #endif
            } else if size < BlackHolePace.smallest {
                // One picture, always the same.
                picture(dynamics.still(state: .idle, kelvin: kelvin, orbit: .zero, framing: framing, companion: companion, light: light), quality)
            } else if tempo == .still {
                picture(dynamics.still(state: state, kelvin: kelvin, orbit: .zero, framing: framing, companion: companion, light: light, staysInPlace: rest == .asleep), quality)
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
            savesPower = ProcessInfo.processInfo.isLowPowerModeEnabled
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
            guard isSeen, isInFront, !isTouched, !state.isWorking, companion?.rests != false,
                  size >= BlackHolePace.smallest else { return }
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
        // Where the page goes on without this view, the gas goes on from here.
        defer { if hasSky { HoleLeaving.phase = dynamics.phase } }
        return dynamics.advance(
            to: date,
            state: state,
            speed: diskSpeed ?? state.speed,
            companion: companion,
            light: light,
            kelvin: kelvin,
            orbitTarget: orbitTarget(drag),
            isDragging: drag != nil,
            push: pull?.push ?? 0,
            isStopping: rest != .awake,
            shockStart: shockStart ?? pull?.rippleStart,
            framing: framing
        )
    }

    @ViewBuilder
    private func picture(_ frame: BlackHoleDynamics.Frame, _ quality: BlackHoleQuality) -> some View {
        if hasSky, framing == .open {
            let around = HoleSky.size(around: size)
            Rectangle()
                .fill(.black)
                .colorEffect(inSky(frame, quality: quality))
                .frame(width: around.width, height: around.height)
                .allowsHitTesting(false)
        } else {
            Rectangle()
                .fill(.black)
                .colorEffect(shader(for: frame, quality: quality))
        }
    }

    private var library: ShaderLibrary {
        #if HG_TESTING
        Self.bookLibrary ?? Depth.library
        #else
        ShaderLibrary.default
        #endif
    }

    /// The hole and its sky in one picture, so that the same light goes through both.
    private func inSky(_ frame: BlackHoleDynamics.Frame, quality: BlackHoleQuality) -> Shader {
        var effects = frame.effects
        effects.z = Float(HoleSky.brightness * light)
        effects.w = Float(framing.fadeStart(edge))
        let clock = Double(frame.plasma.x), extent = framing.extent
        let pieces = HoleSwarm.pieces(
            clock: clock, camera: HoleSwarm.Camera(frame.camera), count: HoleSwarm.count(around: size),
            point: extent / (size / 2) * (size < 200 ? 0.8 : 1), kelvin: Double(frame.plasma.y)
        )
        return library.hypergravityHoleInSky(
            .boundingRect,
            .vector(frame.camera),
            .vector(frame.plasma),
            .vector(effects),
            .float4(quality.layers, edge, frame.lit, Double(displayScale)),
            .vector(frame.body),
            .vector(frame.orbit),
            .vector(ember),
            .float4(HoleSky.width, HoleSky.height, HoleSky.turns * 2 * .pi * clock / BlackHoleWorld.phasePeriod, HoleSky.share(around: size)),
            .data(DiskGas.table),
            .data(HoleSwarm.data(pieces, half: extent * SIMD2(HoleSky.width, HoleSky.height)))
        )
    }

    private func shader(for frame: BlackHoleDynamics.Frame, quality: BlackHoleQuality) -> Shader {
        var effects = frame.effects
        effects.w = Float(framing.fadeStart(edge))
        return library.hypergravityBlackHole(
            .boundingRect,
            .vector(frame.camera),
            .vector(frame.plasma),
            .vector(effects),
            .float4(quality.layers, edge, frame.lit, Double(displayScale)),
            .vector(frame.body),
            .vector(frame.orbit),
            .vector(ember),
            .data(DiskGas.table)
        )
    }

    /// The small body has the colour of the app's dot.
    private var ember: SIMD4<Float> {
        guard let companion else { return .zero }
        let dot = HG.dot.resolve(in: surroundings)
        let light = HoleCompanion.light(of: SIMD3(Double(dot.red), Double(dot.green), Double(dot.blue)))
        return SIMD4(SIMD3<Float>(light), Float(companion.line))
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
