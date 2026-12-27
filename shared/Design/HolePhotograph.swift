import CoreGraphics
import simd
import SwiftUI

/// The hole as people have really seen one: out of focus, like the picture of M87* that eight telescopes took in April
/// 2017. We look at it almost from above there, 17 degrees beside its axis, and the gas that comes towards us at the
/// bottom is brighter. The shape is that of the picture, the light is that of our own hole.
///
/// The picture is made of points of light, each as wide as the telescopes could tell apart. It is worked out once.
enum HolePhotograph {
    /// How far above the disk the camera stands at the end. The hole of the first page is seen from its side.
    static let above = (90.0 - 17) * .pi / 180
    /// So long it takes to go out of focus, in seconds.
    static let settles = 2.8
    /// How far the light of one point spreads, in radii of the ring.
    static let beam = 0.4
    /// The side of the picture, in radii of the ring.
    static let side = 6.8

    /// x to the right, y down, width and strength, in radii of the ring.
    static let lights: [SIMD4<Double>] = {
        // Clockwise from the right, every 30 degrees.
        let around = [0.50, 0.72, 0.86, 1.0, 0.78, 0.86, 0.64, 0.43, 0.33, 0.29, 0.30, 0.36]
        var all = around.enumerated().map { index, strength in
            let angle = Double(index) * .pi / 6
            return SIMD4(cos(angle), sin(angle), beam, strength)
        }
        // The faint light further out.
        all += [SIMD4(-1.75, -1.5, 0.58, 0.13), SIMD4(1.8, 1.55, 0.6, 0.11), SIMD4(-0.5, 2.2, 0.55, 0.05), SIMD4(-2.1, -0.1, 0.5, 0.06)]
        let most = stride(from: 0.0, to: 2 * .pi, by: 0.02).map { sum(all, at: SIMD2(cos($0), sin($0))) }.max() ?? 1
        return all.map { SIMD4($0.x, $0.y, $0.z, $0.w / most) }
    }()

    /// 0 in the dark, 1 at the brightest place.
    static func light(at place: SIMD2<Double>) -> Double { sum(lights, at: place) }

    private static func sum(_ lights: [SIMD4<Double>], at place: SIMD2<Double>) -> Double {
        lights.reduce(0) { $0 + $1.w * exp(-simd_length_squared(place - SIMD2($1.x, $1.y)) / (2 * $1.z * $1.z)) }
    }

    /// The colour that our hole has out of focus where it looks this bright: cream where the gas is hot, and deeper where
    /// it is cooler. The same steps as in `BlackHoleShader`: glowing gas, a little of each colour in its neighbours, film.
    static func color(_ light: Double, kelvin: Double) -> SIMD3<Double> {
        let light = min(max(light, 0), 1), heat = 0.37 + 0.45 * light
        var gas = glowing(kelvin * heat) * pow(light, 2.2) * 2.4
        gas = simd_mix(gas, SIMD3(repeating: simd_dot(gas, SIMD3(0.35, 0.45, 0.20))), SIMD3(repeating: 0.05))
        let film = gas * (1 + gas / 25) / (gas + 0.62)
        return SIMD3(pow(min(film.x, 1), 1 / 2.2), pow(min(film.y, 1), 1 / 2.2), pow(min(film.z, 1), 1 / 2.2))
    }

    /// `glowing` of Light.h.
    static func glowing(_ kelvin: Double) -> SIMD3<Double> {
        let m = 1000 / min(max(kelvin, 1500), 40000)
        let cool = SIMD3(
            1,
            1.7143 + m * (-5.7617 + m * (7.8102 - 4.0310 * m)),
            m > 0.5 ? 0 : 3.7418 + m * (-28.6968 + m * (88.6715 + m * (-128.875 + 72.9024 * m)))
        )
        let hot = SIMD3(0.3361 + m * (-0.1097 + 28.3711 * m), 0.4700 + m * (1.1028 + 15.1459 * m), 1)
        return simd_clamp(m > 0.15375 ? cool : hot, .zero, .one)
    }

    /// So much light stays behind words that the quietest of them can still be read on its brightest place.
    static func rest(_ palette: Palette) -> Double {
        var (low, high) = (0.0, 1.0)
        for _ in 0..<16 {
            let part = (low + high) / 2
            if palette.dim.contrast(with: over(palette.background, color(part, kelvin: palette.kelvin))) >= 4.55 { low = part } else { high = part }
        }
        return low
    }

    /// What the eye sees where this light stands over a background.
    static func over(_ background: RGB, _ light: SIMD3<Double>) -> RGB {
        let left = 1 - min(light.max(), 1)
        return RGB(red: light.x + background.red * left, green: light.y + background.green * left, blue: light.z + background.blue * left)
    }

    /// The radius of its ring on a page of this size.
    static func ring(in page: CGSize) -> CGFloat { min(120, max(52, min(page.width, page.height) * 0.19)) }

    /// It has no fine parts, so it may be small.
    static let pixels = 384

    /// The picture on nothing: where it is dark, the page shows. `share` is how much light it has.
    static func picture(kelvin: Double, share: Double = 1, across pixels: Int = pixels) -> CGImage? {
        // Each point of light is a product of a row and a column.
        let places = (0..<pixels).map { ((Double($0) + 0.5) / Double(pixels) - 0.5) * side }
        let spread = lights.map { light in
            let falls = -1 / (2 * light.z * light.z)
            return (x: places.map { Float(light.w * exp(falls * ($0 - light.x) * ($0 - light.x))) }, y: places.map { Float(exp(falls * ($0 - light.y) * ($0 - light.y))) })
        }
        let steps = 1024
        let colors = (0...steps).map { color(share * Double($0) / Double(steps), kelvin: kelvin) * 255 }
        var bytes = [UInt8](repeating: 0, count: pixels * pixels * 4)
        var chance: UInt32 = 2_463_534_242
        for row in 0..<pixels {
            for column in 0..<pixels {
                var light: Float = 0
                for each in spread { light += each.x[column] * each.y[row] }
                let away = simd_length(SIMD2(places[column], places[row])) / (side / 2)
                let color = colors[Int((Double(light) * edge(away) * Double(steps)).rounded()).clamped(to: 0...steps)]
                // Dark slopes this wide show every step of 8 bits otherwise.
                chance ^= chance << 13; chance ^= chance >> 17; chance ^= chance << 5
                let noise = Double(chance >> 8) / 16_777_216
                let shown = SIMD3(floor(color.x + noise), floor(color.y + noise), floor(color.z + noise))
                let at = (row * pixels + column) * 4
                guard color.max() >= 0.5 else { continue }
                bytes[at] = UInt8(min(shown.x, 255)); bytes[at + 1] = UInt8(min(shown.y, 255)); bytes[at + 2] = UInt8(min(shown.z, 255))
                bytes[at + 3] = UInt8(min(shown.max(), 255))
            }
        }
        guard let data = CGDataProvider(data: Data(bytes) as CFData), let space = CGColorSpace(name: CGColorSpace.sRGB) else { return nil }
        return CGImage(
            width: pixels, height: pixels, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: pixels * 4, space: space,
            bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedLast.rawValue), provider: data, decode: nil,
            shouldInterpolate: true, intent: .defaultIntent
        )
    }

    /// Nothing is left of it where the picture ends.
    private static func edge(_ away: Double) -> Double {
        let part = min(max((away - 0.72) / 0.28, 0), 1)
        return 1 - part * part * (3 - 2 * part)
    }

    /// How much light it has while a conversation begins. All of it would be the brightest thing on the page.
    static let alone = 0.75

    /// Alone and behind words. They only change with the colours.
    struct Pictures: @unchecked Sendable {
        let alone, behind: CGImage

        init?(_ palette: Palette) {
            guard let alone = picture(kelvin: palette.kelvin, share: HolePhotograph.alone),
                  let behind = picture(kelvin: palette.kelvin, share: rest(palette)) else { return nil }
            (self.alone, self.behind) = (alone, behind)
        }
    }

    @MainActor private static var last: (palette: Palette, pictures: Pictures)?

    @MainActor static func kept(_ palette: Palette) -> Pictures? { last?.palette == palette ? last?.pictures : nil }

    /// Works them out beside everything else, so that nothing on the screen waits for them.
    @MainActor static func prepare(_ palette: Palette) async {
        guard kept(palette) == nil, let made = await Task.detached(priority: .userInitiated, operation: { Pictures(palette) }).value else { return }
        last = (palette, made)
    }

    /// For a picture of one moment, which cannot wait.
    @MainActor static func atOnce(_ palette: Palette) -> Pictures? {
        if kept(palette) == nil, let made = Pictures(palette) { last = (palette, made) }
        return kept(palette)
    }
}

private extension Int {
    func clamped(to range: ClosedRange<Int>) -> Int { Swift.min(Swift.max(self, range.lowerBound), range.upperBound) }
}

/// When the first words are sent, the hole of a start page goes behind the conversation that opens then. Each of the two
/// pages draws a part of that way.
@MainActor enum HoleLeaving {
    /// Where a page shows its hole, in the window. Nil while there is none.
    static var from: CGRect?
    /// How far the gas of that hole has turned.
    static var phase: Double?

    struct Way {
        let since: Date
        let from: CGRect?
        let phase: Double?
        /// Where it comes to rest, how large, and how wide the page is.
        var middle, ring, width: CGFloat?

        @MainActor static func begin() -> Way { Way(since: Date(), from: HoleLeaving.from, phase: HoleLeaving.phase) }
    }

    fileprivate static var last: Way?

    /// The conversation takes over what began this short a time ago.
    fileprivate static var recent: Way? { last.flatMap { Date().timeIntervalSince($0.since) < 20 ? $0 : nil } }
}

extension View {
    /// The hole that stands here goes from this place when a conversation begins.
    func leavesFromHere() -> some View {
        onGeometryChange(for: CGRect.self) { $0.frame(in: .global) } action: { HoleLeaving.from = $0 }
            .onDisappear { HoleLeaving.from = nil }
            .task(id: HG.shown) { await HolePhotograph.prepare(HG.shown) }
    }
}

/// Behind a conversation the hole is far away: out of focus, and at rest. While the conversation begins, the hole of the
/// first page goes there: we rise above it, it loses its sharpness and stands still. From then on it is one kept picture,
/// and nothing is drawn for it any more.
struct HoleBehind: View {
    /// This is the page that the first words leave.
    private let leaves: Bool
    /// There is something to read in front of it, so it steps back.
    private let isRead: Bool

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.colorSchemeContrast) private var contrast
    @Environment(\.windowFit) private var fit
    /// Set where a picture is wanted without a window.
    @Environment(\.depthTime) private var depthTime
    @State private var way: HoleLeaving.Way?
    @State private var isAtRest: Bool
    /// A longer message makes the page shorter. The hole stays where it is then.
    @State private var tallest = CGSize.zero
    /// The pictures were worked out while this page was on the screen.
    @State private var arrivals = 0

    /// `begins`: the first words of a conversation that was open and empty.
    init(leaves: Bool = false, begins: Bool = false, isRead: Bool) {
        (self.leaves, self.isRead) = (leaves, isRead)
        let recent = leaves ? nil : HoleLeaving.recent
        let way = recent ?? (leaves || begins ? HoleLeaving.Way.begin() : nil)
        _way = State(initialValue: way)
        _isAtRest = State(initialValue: way.map { Date().timeIntervalSince($0.since) >= HolePhotograph.settles } ?? true)
    }

    /// The picture is bright as long as only a few first words stand in front of it.
    static func isRead(_ items: [TranscriptItem], said: ChatMessage?) -> Bool {
        guard items.count < 2 else { return true }
        guard let item = items.first else { return said.map(coversMuch) ?? true }
        guard case let .message(message) = item, message.role == .user else { return true }
        return coversMuch(message)
    }

    static func coversMuch(_ message: ChatMessage) -> Bool {
        message.content.count > 140 || message.content.filter(\.isNewline).count > 3 || !message.imageDataURLs.isEmpty || !message.attachments.isEmpty
    }

    var body: some View {
        // Whoever asks for more contrast gets nothing behind the words.
        if contrast != .increased {
            GeometryReader { page in
                let place = page.frame(in: .global)
                let height = place.width == tallest.width ? max(place.height, tallest.height) : place.height
                // The window of the iPhone stays as it is when the keyboard comes.
                let isPhone = fit.size.height > 0
                // The page that is left says where, and a conversation of the same width holds on to it.
                let taken = leaves || abs((way?.width ?? place.width) - place.width) > 1 ? nil : way
                let palette = HG.shown
                let ring = taken?.ring ?? HolePhotograph.ring(in: CGSize(width: place.width, height: isPhone ? fit.size.height : height))
                let middle = taken?.middle ?? (isPhone ? fit.size.height * 0.55 : place.minY + height * (leaves ? 0.44 : 0.5))
                let kept = depthTime == nil ? HolePhotograph.kept(palette) : HolePhotograph.atOnce(palette)
                ZStack {
                    still(kept?.behind, ring: ring).opacity(isRead ? 1 : 0)
                    hole(kept?.alone, ring: ring, from: way?.from.map { CGRect(
                        x: $0.midX - place.midX, y: $0.midY - middle, width: $0.width, height: $0.height
                    ) }).opacity(isRead ? 0 : 1)
                }
                .animation(reduceMotion || depthTime != nil ? nil : .easeInOut(duration: 1.2), value: isRead)
                // A page that shows the hole has them ready. For the first conversation that is opened they come a moment later.
                .animation(reduceMotion ? nil : .easeOut(duration: 0.3), value: arrivals)
                .task(id: palette) {
                    guard HolePhotograph.kept(palette) == nil else { return }
                    await HolePhotograph.prepare(palette)
                    arrivals += 1
                }
                .position(x: place.width / 2, y: middle - place.minY)
                .onChange(of: place.size, initial: true) { old, now in
                    tallest = CGSize(width: now.width, height: height)
                    if leaves, let way {
                        HoleLeaving.last = HoleLeaving.Way(since: way.since, from: way.from, phase: way.phase, middle: middle, ring: ring, width: now.width)
                    } else if old.width != now.width, isAtRest {
                        way = nil
                    }
                }
            }
            .clipped()
            .allowsHitTesting(false)
            .accessibilityHidden(true)
            .task {
                guard !isAtRest, !reduceMotion, let way else { return isAtRest = true }
                try? await Task.sleep(for: .seconds(max(0, HolePhotograph.settles - Date().timeIntervalSince(way.since))))
                isAtRest = true
            }
        }
    }

    @ViewBuilder
    private func hole(_ picture: CGImage?, ring: CGFloat, from: CGRect?) -> some View {
        if let depthTime {
            passing(leaves ? depthTime.timeIntervalSinceReferenceDate : .infinity, to: picture, ring: ring, from: from)
        } else if !isAtRest, !reduceMotion, let way {
            TimelineView(.animation(minimumInterval: 1.0 / 30)) { time in
                passing(time.date.timeIntervalSince(way.since), to: picture, ring: ring, from: from)
            }
        } else {
            still(picture, ring: ring)
        }
    }

    @ViewBuilder
    private func still(_ picture: CGImage?, ring: CGFloat) -> some View {
        if let picture {
            Image(decorative: picture, scale: 1)
                .resizable()
                .interpolation(.high)
                .frame(width: ring * HolePhotograph.side, height: ring * HolePhotograph.side)
        }
    }

    /// `from`: where it stood, measured from where it comes to rest. Without it the hole comes out of the dark.
    private func passing(_ seconds: Double, to picture: CGImage?, ring: CGFloat, from: CGRect?) -> some View {
        let passed = min(max(seconds / HolePhotograph.settles, 0), 1), eased = Self.smooth(0, 1, passed)
        let size = from.map(\.width) ?? 230
        // The ring of light lies 2.6 radii of the hole from its middle, and the view shows 10.5.
        let own = size / 2 * 2.6 / 10.5, grown = 1 + (ring / own - 1) * eased
        // The disk reaches much further than the ring. From above it would cover the page, so its outer part goes dark.
        let reach = size * 2 + (own * 2.1 - size * 2) * Self.smooth(0, 0.62, passed)
        // At first all of it is there, also the stars far out.
        let whole = 0.96 - 0.46 * Self.smooth(0, 0.3, passed)
        return ZStack {
            still(picture, ring: ring).opacity(Self.smooth(0.3, 0.85, passed))
            if passed < 1 {
                BlackHoleView(
                    state: .opening, size: size, framing: .open, light: 1 - 0.25 * eased, hasSky: true, above: HolePhotograph.above * eased,
                    phase: way?.phase
                )
                // Its time runs slower and slower until it stands.
                .environment(\.depthTime, Date(timeIntervalSinceReferenceDate: HolePhotograph.settles * (passed - passed * passed / 2)))
                .mask {
                    RadialGradient(
                        stops: [.init(color: .black, location: whole), .init(color: .clear, location: 1)], center: .center, startRadius: 0, endRadius: reach
                    )
                    .frame(width: size * 3.4, height: size * 3.4)
                }
                .blur(radius: HolePhotograph.beam * own * 1.15 * eased)
                .scaleEffect(grown)
                .offset(x: (from?.minX ?? 0) * (1 - eased), y: (from?.minY ?? 0) * (1 - eased))
                .opacity((1 - Self.smooth(0.55, 1, passed)) * (from == nil ? Self.smooth(0, 0.18, passed) : 1))
            }
        }
    }

    private static func smooth(_ from: Double, _ to: Double, _ value: Double) -> Double {
        let part = min(max((value - from) / (to - from), 0), 1)
        return part * part * (3 - 2 * part)
    }
}
