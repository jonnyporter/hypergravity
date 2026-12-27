import Combine
import SwiftUI

enum Depth {
    static let moving = BlackHolePace(perSecond: 30)
    static let longestEvent = 0.9
    static let macMilliseconds = 2.0
    static let phoneMilliseconds = 3.0

    /// Only work or a finger keeps a clock alive. A small copy never gets one.
    static func pace(_ now: BlackHolePace.Situation) -> BlackHolePace {
        var request = now
        request.isAsleep = true
        let pace = BlackHolePace.fitting(request)
        return pace == .resting ? moving : pace
    }

    static func schedule(_ pace: BlackHolePace) -> AnimationTimelineSchedule {
        .animation(minimumInterval: pace.minimumInterval, paused: pace == .still)
    }

    #if HG_TESTING
    private final class Resources {}
    static let library = ShaderLibrary.bundle(Bundle(for: Resources.self))
    #else
    static let library = ShaderLibrary.default
    #endif
}

extension EnvironmentValues {
    /// The picture tests step through time without a window or a running clock.
    @Entry var depthTime: Date?
    /// Measured disk speed, in advection units per second. Otherwise use the agent state.
    @Entry var diskSpeed: Double?
}

/// One pair of observers for the whole list, even when many rows are working.
@MainActor @Observable private final class Power {
    static let shared = Power()
    private(set) var isHot = false
    private(set) var savesPower = false
    private var changes: AnyCancellable?

    private init() {
        let center = NotificationCenter.default
        changes = center.publisher(for: ProcessInfo.thermalStateDidChangeNotification)
            .merge(with: center.publisher(for: .NSProcessInfoPowerStateDidChange))
            .receive(on: RunLoop.main)
            .sink { [weak self] _ in self?.read() }
        read()
    }

    private func read() {
        let info = ProcessInfo.processInfo
        isHot = info.thermalState == .serious || info.thermalState == .critical
        savesPower = info.isLowPowerModeEnabled
    }
}

@MainActor struct DepthBudget: DynamicProperty {
    @Environment(\.scenePhase) private var phase
    @Environment(\.isInFront) private var inFront
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.depthTime) var time

    func pace(working: Bool, touched: Bool = false, visible: Bool = true) -> BlackHolePace {
        let power = Power.shared
        return Depth.pace(.init(
            isSeen: visible && phase == .active, isInFront: inFront,
            isWorking: working, isTouched: touched, reducesMotion: reduceMotion,
            savesPower: power.savesPower, isHot: power.isHot
        ))
    }
}

/// Nil asks for a composed still. No timer or display link is installed in that case.
struct DepthTimeline<Content: View>: View {
    let working: Bool
    var touched = false
    @ViewBuilder var content: (Date?) -> Content
    var budget = DepthBudget()
    @State private var visible = false
    @State private var inBounds = true

    var body: some View {
        let pace = budget.pace(working: working, touched: touched, visible: visible && inBounds)
        Group {
            if let time = budget.time {
                content(working || touched ? time : nil)
            } else if pace == .still {
                content(nil)
            } else {
                TimelineView(Depth.schedule(pace)) { tick in
                    content(tick.date)
                }
            }
        }
        .onAppear { visible = true }
        .onDisappear { visible = false }
        .onGeometryChange(for: Bool.self) { proxy in
            guard let viewport = proxy.bounds(of: .scrollView) else { return true }
            return viewport.intersects(CGRect(origin: .zero, size: proxy.size))
        } action: { inBounds = $0 }
    }
}
