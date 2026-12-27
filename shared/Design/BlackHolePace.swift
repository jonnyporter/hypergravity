import CoreGraphics

/// How many pictures a second a black hole draws. What it shows is the same at every pace.
///
/// The app stays open all day while models and agents need the Mac, so every picture that
/// nobody needs is left out.
struct BlackHolePace: Equatable, Sendable {
    /// 0 is a still picture without a clock.
    let perSecond: Double

    static let still = BlackHolePace(perSecond: 0)
    /// It is seen, and nothing happens.
    static let resting = BlackHolePace(perSecond: 12)
    static let touched = BlackHolePace(perSecond: 60)
    /// With a small body on its way round. It crosses the picture, and twelve would show as steps.
    static let circled = BlackHolePace(perSecond: 30)

    /// Below this many points it is a small copy in a list or beside a title, and never moves.
    static let smallest: CGFloat = 72
    /// So many seconds without news it goes on moving, and in so many it comes to a stand.
    static let restsAfter = 120.0, stopsIn = 5.0
    /// Without a finger it swings back and loses its speed, for so many seconds.
    static let settlesIn = 2.5

    var interval: Double { perSecond > 0 ? 1 / perSecond : 1 }

    /// During a gesture let the display set the rate, including on ProMotion.
    var minimumInterval: Double? { self == .touched ? nil : interval }

    /// Everything that counts for the pace.
    struct Situation {
        var size: CGFloat = 250
        /// In a window that nothing covers, on a display that is awake.
        var isSeen = true
        var isInFront = true
        /// A model loads, or an agent does something.
        var isWorking = false
        /// A finger or the pointer plays with it, or did a moment ago.
        var isTouched = false
        /// Nothing has happened for a while.
        var isAsleep = false
        /// A small body circles it.
        var isCircled = false
        var reducesMotion = false
        var savesPower = false
        var isHot = false
    }

    static func fitting(_ now: Situation) -> BlackHolePace {
        guard now.isSeen, now.isInFront, now.size >= smallest,
              !now.reducesMotion, !now.savesPower, !now.isHot else { return .still }
        if now.isTouched { return .touched }
        if now.isAsleep, !now.isWorking { return .still }
        return now.isCircled ? .circled : .resting
    }
}
