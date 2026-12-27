import SwiftUI

struct MarkOrbit {
    static let depthRatio = 5.0 / 26

    /// The hot core grows much more slowly than the orbit.
    static func diameter(at size: CGFloat) -> CGFloat {
        switch size {
        case ..<18: return 0.25 * size + 0.5
        case ..<24: return 5 + (size - 18) / 6
        case ..<40: return 6 + (size - 24) / 16
        default: return min(8, 7 + (size - 40) / 20)
        }
    }

    let x, y, scale, brightness, shift: Double
    var opacity: Double { min(0.055, 0.044 * brightness) }
    var isNear: Bool { y >= 0 }

    init(seconds: Double) {
        let angle = seconds.truncatingRemainder(dividingBy: 3) * (2 * .pi / 3)
        let depth = cos(angle)
        scale = 1 / (1 - Self.depthRatio * depth)
        x = sin(angle) * scale * sqrt(1 - Self.depthRatio * Self.depthRatio)
        y = depth * scale
        shift = 1 / (1 + 0.35 * sin(angle))
        brightness = scale * pow(shift, 1.5)
    }
}

/// A mark has no clock of its own. Live Activities and widgets use the same still as the app.
struct MarkBody: View {
    struct Spinner {
        let diameter, width: CGFloat
        let color: Color
    }

    enum Kind: Sendable {
        case working, waiting, ready, arrived, done, unfinished, failed
    }

    let kind: Kind
    let size: CGFloat
    let palette: Palette
    var time: Date?
    var spinner: Spinner?
    var stale = false
    @Environment(\.displayScale) private var scale
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        Canvas { context, _ in
            context.translateBy(x: size / 2, y: size / 2)
            let line = max(1.5, size / 7.8)
            let cap = StrokeStyle(lineWidth: line, lineCap: .round, lineJoin: .round)
            switch kind {
            case .working:
                working(in: &context)
            case .waiting:
                sphere(in: &context, radius: size * 0.46, color: palette.accent)
            case .ready:
                let ring = circle((size - line) / 2)
                context.stroke(ring, with: light(palette.accent), lineWidth: line)
                context.stroke(circle(size / 2 - line * 0.78), with: .color(.black.opacity(0.22)), lineWidth: 0.42 * line)
            case .done:
                // An old check also uses this mark. Only a known success gets a tick.
                let radius = size * 0.35
                context.stroke(circle(radius), with: light(palette.dim), lineWidth: max(1 / scale, size * 0.084))
                sphere(in: &context, radius: radius * 0.42, color: palette.dim)
            case .arrived:
                context.stroke(path([(-0.33, 0.03), (-0.115, 0.245), (0.33, -0.23)]), with: light(palette.muted), style: cap)
            case .failed:
                let back = path([(-0.27, -0.27), (0.27, 0.27)])
                let front = path([(-0.27, 0.27), (0.27, -0.27)])
                context.stroke(back, with: light(palette.bad), style: cap)
                var shadow = context
                shadow.clip(to: back.strokedPath(cap))
                shadow.stroke(front, with: .color(.black.opacity(0.4)), lineWidth: line * 1.8)
                context.stroke(front, with: light(palette.bad), style: cap)
            case .unfinished:
                let ring = circle((size - line) / 2)
                let tint = light(stale ? palette.bad : palette.muted)
                for start in [CGFloat(0.07), 0.57] {
                    context.stroke(ring.trimmedPath(from: start, to: start + 0.36), with: tint, style: cap)
                }
            }
        }
        .frame(width: size, height: size)
    }

    private func circle(_ r: CGFloat) -> Path {
        Path(ellipseIn: CGRect(x: -r, y: -r, width: r * 2, height: r * 2))
    }

    private func path(_ points: [(CGFloat, CGFloat)]) -> Path {
        Path { $0.addLines(points.map { CGPoint(x: $0.0 * size, y: $0.1 * size) }) }
    }

    private func light(_ color: RGB) -> GraphicsContext.Shading {
        .linearGradient(Gradient(colors: [color.color, color.mixed(with: RGB(0), 0.26).color]),
            startPoint: CGPoint(x: -0.38 * size, y: -0.32 * size), endPoint: CGPoint(x: 0.38 * size, y: 0.32 * size))
    }

    private func sphere(in context: inout GraphicsContext, radius r: CGFloat, color: RGB) {
        let foot = CGRect(x: -0.45 * r, y: 0.82 * r, width: 1.1 * r, height: 0.35 * r)
        context.fill(Path(ellipseIn: foot), with: .color(.black.opacity(0.45)))
        let colors = [0.99, 0.94, 0.83, 0.65, 0.58].map { color.mixed(with: RGB(0), 1 - $0).color }
        let ball = circle(r)
        context.fill(ball, with: .radialGradient(Gradient(colors: colors),
            center: CGPoint(x: -0.61 * r, y: -0.51 * r), startRadius: 0, endRadius: 1.8 * r))
        if r >= 5 {
            context.fill(ball, with: .radialGradient(Gradient(colors: [.white.opacity(0.22), .clear]),
                center: CGPoint(x: -0.35 * r, y: -0.29 * r), startRadius: 0, endRadius: 0.44 * r))
        }
    }

    private func photonRing(in context: inout GraphicsContext, radius r: CGFloat) {
        let width = max(1 / scale, min(1.25, size * (spinner == nil ? 0.085 : 0.055)))
        let light = Gradient(colors: [palette.ink.color, palette.muted.color, palette.dim.color.opacity(0.5)])
        context.fill(circle(r), with: .color(palette.background.color))
        context.stroke(circle(r - width / 2), with: .linearGradient(light,
            startPoint: CGPoint(x: -r, y: -0.28 * r), endPoint: CGPoint(x: r, y: 0.28 * r)), lineWidth: width)
    }

    private func ember(in context: inout GraphicsContext, radius r: CGFloat, point: MarkOrbit) {
        // The three samples of the gas curve in depth.md, from receding to approaching.
        func gas(_ right: UInt32, _ middle: UInt32, _ left: UInt32) -> RGB {
            let delta = point.shift - 1
            let amount = min(1, abs(delta) / (delta > 0 ? 0.54 : 0.26))
            return RGB(middle).mixed(with: RGB(delta > 0 ? left : right), amount)
        }
        let center = gas(0xf38120, 0xffac6f, 0xffdcc7)
        let core = gas(0xf9ad55, 0xffc587, 0xffe2c0)
        let edge = gas(0xd62c04, 0xe7422b, 0xfc6a48)
        let lit = gas(0xfdbf65, 0xffd599, 0xffefd0)
        let custom = palette.dot != RGB(0xff5a3c)
        let colors = (0...6).map { step in
            let distance = Double(step) / 6
            let heat = sqrt(1 - distance * distance)
            let plasma = edge.mixed(with: center, heat).mixed(with: core, heat * heat * heat)
            let color = custom ? palette.dot.mixed(with: lit, heat * 0.6) : plasma
            return color.mixed(with: RGB(0), max(0, 1 - point.scale)).color
        }
        let halo = (0...6).map { index in
            palette.dot.color.opacity(0.035 * point.brightness * pow(1 - Double(index) / 6, 5))
        }
        context.fill(circle(6 * r), with: .radialGradient(Gradient(colors: halo), center: .zero, startRadius: 0, endRadius: 6 * r))
        context.fill(circle(r), with: .radialGradient(Gradient(colors: colors), center: .zero, startRadius: 0, endRadius: r))
        let lamp = CGPoint(x: -0.64 * point.x * r, y: -0.44 * point.y * r)
        context.fill(circle(r), with: .radialGradient(Gradient(colors: [lit.color.opacity(0.77), .clear]),
                     center: lamp, startRadius: 0, endRadius: r * 0.85))
    }

    private func working(in context: inout GraphicsContext) {
        let line = max(1 / scale, spinner.map { $0.width * 0.55 } ?? (size * 0.064))
        let radius = (size - (spinner?.diameter ?? line)) * 0.49
        let tilt = size < 16 ? 0.44 : 0.34
        let seconds = time?.timeIntervalSinceReferenceDate ?? 1.125
        let point = MarkOrbit(seconds: seconds)
        let core = size * (spinner == nil ? 0.325 : 0.263)
        let ratio = MarkOrbit.depthRatio
        let edge = radius * sqrt(1 - ratio * ratio)
        let arch = min(size * 0.44, core + max(1.35 * line, 0.072 * size))
        let tint = scheme == .light ? palette.background.color : (spinner?.color ?? palette.ink.color)
        context.rotate(by: .radians(0.16))

        func orbit(front: Bool) {
            var plane = context
            var arc = Path()
            if front {
                // Project the near half of the same circle as the body.
                let height = tilt * radius / (1 - ratio * ratio)
                let projection = CGAffineTransform(translationX: 0, y: height * ratio)
                    .scaledBy(x: 1, y: height / radius)
                arc.addArc(center: .zero, radius: radius, startAngle: .radians(-asin(ratio)),
                           endAngle: .radians(.pi + asin(ratio)), clockwise: false, transform: projection)
            } else {
                // The far side of the disk is lensed up over the shadow.
                arc.move(to: CGPoint(x: -edge, y: 0))
                arc.addCurve(to: CGPoint(x: 0, y: -arch), control1: CGPoint(x: -edge * 0.67, y: 0),
                             control2: CGPoint(x: -arch * 0.92, y: -arch))
                arc.addCurve(to: CGPoint(x: edge, y: 0), control1: CGPoint(x: arch * 0.92, y: -arch),
                             control2: CGPoint(x: edge * 0.67, y: 0))
            }
            let disk = Gradient(colors: [tint.opacity(front ? 0.89 : 0.75), tint.opacity(front ? 0.49 : 0.26)])
            plane.stroke(arc, with: .linearGradient(disk, startPoint: CGPoint(x: -edge, y: 0),
                         endPoint: CGPoint(x: edge, y: 0)), style: StrokeStyle(lineWidth: line, lineCap: .round))
            guard time != nil else { return }
            if let spinner, front == MarkOrbit(seconds: seconds - 0.2).isNear {
                tail(in: &plane, seconds: seconds, radius: radius, tilt: tilt, width: spinner.diameter)
            }
            guard front == point.isNear else { return }
            plane.translateBy(x: radius * point.x, y: radius * tilt * point.y)
            if let spinner {
                ember(in: &plane, radius: spinner.diameter * 0.5 * point.scale, point: point)
            } else {
                // In a list only a reflection moves.
                plane.fill(circle(line * point.scale), with: .color(.white.opacity(point.opacity)))
            }
        }

        orbit(front: false)
        photonRing(in: &context, radius: core)
        orbit(front: true)
    }

    private func tail(in plane: inout GraphicsContext, seconds: Double, radius: CGFloat,
                      tilt: CGFloat, width: CGFloat) {
        let points = (0...12).map { index in
            let part = MarkOrbit(seconds: seconds - Double(index) / 30)
            return CGPoint(x: radius * part.x, y: radius * tilt * part.y)
        }
        let energy = min(1, MarkOrbit(seconds: seconds).brightness)
        var left: [CGPoint] = [], right: [CGPoint] = []
        var colors: [Color] = []
        for (index, p) in points.enumerated() {
            let age = Double(index) * .pi / 45
            let a = points[max(0, index - 1)], b = points[min(index + 1, 12)]
            let length = max(0.001, hypot(b.x - a.x, b.y - a.y))
            let span = width * 0.5 * exp(-age / 0.30)
            let half = max(1 / scale, span) / 2
            let dx = (a.y - b.y) * half / length, dy = (b.x - a.x) * half / length
            left.append(CGPoint(x: p.x - dx, y: p.y - dy))
            right.append(CGPoint(x: p.x + dx, y: p.y + dy))
            let heat = palette.dot.mixed(with: RGB(0xb34f12), age)
            colors.append(heat.color.opacity(energy * exp(-age / 0.26) * min(1, span * scale)))
        }
        let tail = Path { $0.addLines(left + right.reversed()) }
        plane.fill(tail, with: .linearGradient(Gradient(colors: colors), startPoint: points[0], endPoint: points[12]))
    }
}
