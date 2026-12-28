import CoreGraphics

/// Every action and every page that has a picture. One family for both apps, drawn by hand on one
/// grid: 24 units with 20 in use, one line, one corner, round ends.
enum Icon: String, CaseIterable, Sendable {
    // The message box
    case send, stop, dictate, wave, attach, picture, capture, intoField
    // Everywhere
    case search, new, close, check, more, back, forward, up, down, toEnd
    case copy, share, undo, redo, refresh, outside, download
    case settings, tune, filter, edit, trash, pin, archive, moon, bell, info
    case speak, play, pause, zoomIn, zoomOut, expand, shrink, point, sling, quote
    case sidebar, panel, drawer, phone, mac, pc, cloud, eye, eyeOff, key, lock, link, clock, talk, ask, bookmark
    // Pages beside a conversation
    case changes, checks, folder, file, preview, terminal, plan, browser, branch, home
    // What a file holds
    case document, table, slides
    case clash, request, race, tasks
}

/// Where the lines of an icon go. The middle is 0, y goes down, a unit is a 24th of the size.
/// Whatever is straight falls on whole pixels, so an icon is as sharp at 1x as at 3x.
struct IconPen {
    /// Pixels in a unit.
    let unit: CGFloat
    /// The one line, in whole pixels.
    let line: CGFloat
    /// The middle, in pixels. With an odd line it is the middle of a pixel.
    let middle: CGFloat

    /// What is stroked with the line.
    private(set) var strokes = CGMutablePath()
    /// What is filled.
    private(set) var solids = CGMutablePath()
    /// The glass inside a frame.
    private(set) var panes = CGMutablePath()

    init(pixels: CGFloat, line: CGFloat) {
        unit = pixels / 24
        self.line = line
        let half = (pixels / 2).rounded(.down)
        middle = line.truncatingRemainder(dividingBy: 2) == 0 ? half : half - 0.5
    }

    // MARK: Lengths

    /// The nearest length in whole pixels. The middle of a line stands there.
    func on(_ units: CGFloat) -> CGFloat { (units * unit).rounded() / unit }

    /// The edge of something filled, so that it ends where a pixel ends.
    func edge(_ units: CGFloat) -> CGFloat {
        ((units * unit - line / 2).rounded() + line / 2) / unit
    }

    /// The same length as `on`, but at least so many lines away from 0 that a gap stays open.
    func clear(_ units: CGFloat, gap pixels: CGFloat = 1.5) -> CGFloat {
        max(on(units), (line + pixels).rounded(.up) / unit)
    }

    func at(_ x: CGFloat, _ y: CGFloat) -> CGPoint {
        CGPoint(x: middle + x * unit, y: middle + y * unit)
    }

    // MARK: Lines

    mutating func stroke(_ points: [(CGFloat, CGFloat)], corner: CGFloat = 0, closed: Bool = false, pane: Bool = false,
                         turned: CGFloat = 0) {
        let path = outline(points, corner: corner, closed: closed, turned: turned)
        strokes.addPath(path)
        if pane { panes.addPath(path) }
    }

    mutating func fill(_ points: [(CGFloat, CGFloat)], corner: CGFloat = 0) {
        solids.addPath(outline(points, corner: corner, closed: true, turned: 0))
    }

    mutating func frame(_ left: CGFloat, _ top: CGFloat, _ right: CGFloat, _ bottom: CGFloat, corner: CGFloat, pane: Bool = true) {
        let from = at(left, top), to = at(right, bottom)
        let path = CGPath(roundedRect: CGRect(x: from.x, y: from.y, width: to.x - from.x, height: to.y - from.y),
                          cornerWidth: corner * unit, cornerHeight: corner * unit, transform: nil)
        strokes.addPath(path)
        if pane { panes.addPath(path) }
    }

    mutating func block(_ left: CGFloat, _ top: CGFloat, _ right: CGFloat, _ bottom: CGFloat, corner: CGFloat) {
        let from = at(left, top), to = at(right, bottom)
        solids.addRoundedRect(in: CGRect(x: from.x, y: from.y, width: to.x - from.x, height: to.y - from.y),
                              cornerWidth: corner * unit, cornerHeight: corner * unit)
    }

    mutating func ring(_ x: CGFloat, _ y: CGFloat, _ radius: CGFloat, pane: Bool = true) {
        let middle = at(x, y), r = radius * unit
        let rect = CGRect(x: middle.x - r, y: middle.y - r, width: 2 * r, height: 2 * r)
        strokes.addEllipse(in: rect)
        if pane { panes.addEllipse(in: rect) }
    }

    /// A round point. Its width follows the line, so its edges fall on pixels as well.
    mutating func dot(_ x: CGFloat, _ y: CGFloat, width: CGFloat = 3.5) {
        let steps = max(1, ((width * unit - line) / 2).rounded())
        let r = line / 2 + steps, middle = at(x, y)
        solids.addEllipse(in: CGRect(x: middle.x - r, y: middle.y - r, width: 2 * r, height: 2 * r))
    }

    /// Part of a circle, in degrees: 0 is on the right, 90 below.
    mutating func arc(_ x: CGFloat, _ y: CGFloat, _ radius: CGFloat, from: CGFloat, to: CGFloat) {
        let path = CGMutablePath()
        path.addArc(center: at(x, y), radius: radius * unit, startAngle: from * .pi / 180, endAngle: to * .pi / 180, clockwise: from > to)
        strokes.addPath(path)
    }

    mutating func path(pane: Bool = false, _ draw: (inout IconPath) -> Void) {
        var path = IconPath(pen: self)
        draw(&path)
        strokes.addPath(path.made)
        if pane { panes.addPath(path.made) }
    }

    /// Filled, with a free outline.
    mutating func shape(_ draw: (inout IconPath) -> Void) {
        var path = IconPath(pen: self)
        draw(&path)
        solids.addPath(path.made)
    }

    private func outline(_ points: [(CGFloat, CGFloat)], corner: CGFloat, closed: Bool, turned: CGFloat) -> CGPath {
        let angle = turned * .pi / 180
        let places = points.map { point in
            turned == 0 ? at(point.0, point.1)
                : at(point.0 * cos(angle) - point.1 * sin(angle), point.0 * sin(angle) + point.1 * cos(angle))
        }
        let path = CGMutablePath()
        guard corner > 0, places.count > 2 else {
            path.addLines(between: places)
            if closed { path.closeSubpath() }
            return path
        }
        let r = corner * unit
        if closed {
            let last = places[places.count - 1], first = places[0]
            path.move(to: CGPoint(x: (last.x + first.x) / 2, y: (last.y + first.y) / 2))
            for (index, place) in places.enumerated() {
                path.addArc(tangent1End: place, tangent2End: places[(index + 1) % places.count], radius: r)
            }
            path.closeSubpath()
        } else {
            path.move(to: places[0])
            for index in 1..<(places.count - 1) {
                path.addArc(tangent1End: places[index], tangent2End: places[index + 1], radius: r)
            }
            path.addLine(to: places[places.count - 1])
        }
        return path
    }
}

/// A free line of straight parts and curves, in units.
struct IconPath {
    let pen: IconPen
    let made = CGMutablePath()

    func move(_ x: CGFloat, _ y: CGFloat) { made.move(to: pen.at(x, y)) }
    func line(_ x: CGFloat, _ y: CGFloat) { made.addLine(to: pen.at(x, y)) }
    func curve(_ x1: CGFloat, _ y1: CGFloat, _ x2: CGFloat, _ y2: CGFloat, _ x: CGFloat, _ y: CGFloat) {
        made.addCurve(to: pen.at(x, y), control1: pen.at(x1, y1), control2: pen.at(x2, y2))
    }
    /// In degrees: 0 is on the right, 90 below. A line leads to its start.
    func arc(_ x: CGFloat, _ y: CGFloat, _ radius: CGFloat, from: CGFloat, to: CGFloat) {
        made.addArc(center: pen.at(x, y), radius: radius * pen.unit, startAngle: from * .pi / 180,
                    endAngle: to * .pi / 180, clockwise: from > to)
    }
    /// Round a corner on the way to the next point.
    func corner(_ x: CGFloat, _ y: CGFloat, _ nextX: CGFloat, _ nextY: CGFloat, _ radius: CGFloat) {
        made.addArc(tangent1End: pen.at(x, y), tangent2End: pen.at(nextX, nextY), radius: radius * pen.unit)
    }
    func close() { made.closeSubpath() }
}

extension Icon {
    /// One corner for every frame.
    private static let corner: CGFloat = 3

    func draw(_ pen: inout IconPen) {
        let on = pen.on
        let corner = Self.corner
        switch self {
        // MARK: The message box
        case .send, .toEnd:
            let h = on(6.25), side: CGFloat = self == .send ? 1 : -1, a = on(7.5) * side
            pen.stroke([(0, a), (0, -a)])
            pen.stroke([(-h, h * side - a), (0, -a), (h, h * side - a)])
        case .stop:
            let a = pen.edge(6.75)
            pen.block(-a, -a, a, a, corner: 2.6)
        case .dictate:
            let half = pen.clear(3.25), wide = on(7), low = on(-0.5)
            pen.frame(-half, on(-9.25), half, on(2.25), corner: half)
            pen.path { p in
                p.move(-wide, on(-1.5))
                p.line(-wide, low)
                p.arc(0, low, wide, from: 180, to: 0)
                p.line(wide, on(-1.5))
            }
            pen.stroke([(0, low + wide), (0, on(9.25))])
        case .wave:
            // What one hears of a recording.
            for (x, y) in [(CGFloat(0), CGFloat(8.75)), (4.25, 5), (8.5, 2)] {
                for side in x == 0 ? [CGFloat(1)] : [-1, 1] { pen.stroke([(on(x) * side, -on(y)), (on(x) * side, on(y))]) }
            }
        case .attach:
            // Three bends of one wire, leaning to the right.
            let turn = CGFloat.pi / 4, gap = max(4, (pen.line + 2) / pen.unit)
            func lean(_ u: CGFloat, _ v: CGFloat) -> (CGFloat, CGFloat) {
                (u * cos(turn) - v * sin(turn) + 0.5, u * sin(turn) + v * cos(turn) + 0.35)
            }
            pen.path { p in
                let outer = 1.5 * gap, inner = 0.5 * gap
                let start = lean(outer, -4.2), low = lean(0, 3.2), high = lean(-inner, -5), last = lean(-inner, -2.6)
                p.move(start.0, start.1)
                p.arc(low.0, low.1, outer, from: 45, to: 225)
                p.arc(high.0, high.1, gap, from: 225, to: 405)
                p.arc(low.0, low.1, inner, from: 45, to: 225)
                p.line(last.0, last.1)
            }
        case .picture:
            let x = on(9), y = on(7.5)
            pen.frame(-x, -y, x, y, corner: corner)
            pen.dot(on(-4), on(-2.5), width: 3.2)
            pen.path { p in
                p.move(on(-4.5), y)
                p.line(3.2, -0.2)
                p.curve(3.9, -0.9, 4.9, -0.9, 5.6, -0.2)
                p.line(x, 3.2)
            }
        case .capture:
            let a = on(8.5), b = on(3.75)
            for (x, y) in [(CGFloat(-1), CGFloat(-1)), (1, -1), (1, 1), (-1, 1)] {
                pen.stroke([(x * b, y * a), (x * a, y * a), (x * a, y * b)], corner: corner)
            }
            pen.ring(0, 0, on(3))

        // MARK: Everywhere
        case .search, .zoomIn, .zoomOut:
            let c = on(-1.75), r = on(7), end: CGFloat = 8.9
            pen.ring(c, c, r)
            pen.stroke([(c + r * 0.7071, c + r * 0.7071), (end, end)])
            if self != .search {
                let arm = on(3)
                pen.stroke([(c - arm, c), (c + arm, c)])
                if self == .zoomIn { pen.stroke([(c, c - arm), (c, c + arm)]) }
            }
        case .new:
            let a = on(7.5)
            pen.stroke([(-a, 0), (a, 0)])
            pen.stroke([(0, -a), (0, a)])
        case .close:
            let a = on(6.25)
            pen.stroke([(-a, -a), (a, a)])
            pen.stroke([(a, -a), (-a, a)])
        case .check:
            pen.stroke([(-7.75, 0.75), (-2.75, 5.75), (7.75, -4.75)])
        case .more:
            for x in [-on(7), 0, on(7)] { pen.dot(x, 0, width: 3.8) }
        case .back, .forward:
            let b = on(3.25), side: CGFloat = self == .back ? 1 : -1, shift = -0.5 * side
            pen.stroke([(b * side + shift, -2 * b), (-b * side + shift, 0), (b * side + shift, 2 * b)])
        case .up, .down:
            let b = on(3.25), side: CGFloat = self == .down ? 1 : -1
            pen.stroke([(-2 * b, -b * side), (0, b * side), (2 * b, -b * side)])
        case .copy:
            let a = on(8.5), b = on(-2.75)
            pen.frame(b, b, a, a, corner: corner)
            pen.stroke([(on(-5.75), on(2.75)), (-a, on(2.75)), (-a, -a), (on(2.75), -a), (on(2.75), on(-5.75))], corner: corner)
        case .share:
            let x = on(6.75), top = on(-2.5), low = on(9), tip = on(-9.25), h = on(3.75)
            pen.stroke([(on(-3.75), top), (-x, top), (-x, low), (x, low), (x, top), (on(3.75), top)], corner: corner)
            pen.stroke([(0, on(3)), (0, tip)])
            pen.stroke([(-h, tip + h), (0, tip), (h, tip + h)])
        case .undo, .redo:
            let side: CGFloat = self == .undo ? 1 : -1
            let x = on(-8.5), y = on(-3.25), h = on(4.5), low = on(7), r = (low - y) / 2
            pen.stroke([((x + h) * side, y - h), (x * side, y), ((x + h) * side, y + h)])
            pen.path { p in
                p.move(x * side, y)
                if side > 0 {
                    p.arc(3.25, y + r, r, from: -90, to: 90)
                } else {
                    p.arc(-3.25, y + r, r, from: 270, to: 90)
                }
                p.line(on(-2) * side, low)
            }
        case .refresh:
            let r = on(8.25), x = on(8), y = on(-3.25), h = on(5.25)
            pen.path { p in
                p.arc(0, 0, r, from: 14, to: 318)
                p.line(x, y)
            }
            pen.stroke([(x, y - h), (x, y), (x - h, y)])
        case .outside:
            let left = on(-8), top = on(-5.5), low = on(8), right = on(5.5), tip = on(8.25), h = on(5.25)
            pen.stroke([(on(-1.75), top), (left, top), (left, low), (right, low), (right, on(1.75))], corner: corner)
            pen.stroke([(on(-1), on(1)), (tip, -tip)])
            pen.stroke([(tip - h, -tip), (tip, -tip), (tip, h - tip)])
        case .intoField:
            let a = on(6.25), h = on(8.25)
            pen.stroke([(a, -a), (-a, a)])
            pen.stroke([(-a, a - h), (-a, a), (h - a, a)])
        case .download:
            let tip = on(3.25), h = on(5), x = on(8.25), low = on(8.75)
            pen.stroke([(0, on(-9)), (0, tip)])
            pen.stroke([(-h, tip - h), (0, tip), (h, tip - h)])
            pen.stroke([(-x, on(4.25)), (-x, low), (x, low), (x, on(4.25))], corner: corner)
        case .settings:
            pen.path(pane: true) { p in
                let teeth = 6, high: CGFloat = 9.3, low: CGFloat = 6.7
                for tooth in 0..<teeth {
                    let middle = CGFloat(tooth) * 360 / CGFloat(teeth) - 90
                    func place(_ angle: CGFloat, _ r: CGFloat) -> (CGFloat, CGFloat) {
                        let a = (middle + angle) * .pi / 180
                        return (r * cos(a), r * sin(a))
                    }
                    let first = place(-19, low), second = place(-11, high), third = place(11, high), fourth = place(19, low)
                    if tooth == 0 { p.move(first.0, first.1) }
                    p.line(second.0, second.1)
                    p.line(third.0, third.1)
                    p.line(fourth.0, fourth.1)
                    p.arc(0, 0, low, from: middle + 19, to: middle + 41)
                }
                p.close()
            }
            pen.ring(0, 0, on(3), pane: false)
        case .tune:
            let x = on(8.75), y = on(4.75), knob = on(3.25), r = on(2.75)
            for side in [CGFloat(-1), 1] {
                pen.ring(knob * -side, y * side, r)
                pen.stroke([(-x, y * side), (knob * -side - r, y * side)])
                pen.stroke([(knob * -side + r, y * side), (x, y * side)])
            }
        case .filter:
            for (x, y) in [(CGFloat(8.75), CGFloat(-5.5)), (5.25, 0), (1.75, 5.5)] {
                pen.stroke([(-on(x), on(y)), (on(x), on(y))])
            }
        case .edit:
            // A pencil, its point down on the left.
            let half = max(3, (pen.line + 1.5) / 2 / pen.unit)
            pen.path(pane: true) { p in
                func lean(_ u: CGFloat, _ v: CGFloat) -> (CGFloat, CGFloat) { ((u - v) * 0.7071 + 0.2, (u + v) * 0.7071 - 0.2) }
                func to(_ u: CGFloat, _ v: CGFloat) { let q = lean(u, v); p.line(q.0, q.1) }
                let start = lean(-half, -8.4), tip = lean(0, 11.2)
                p.move(start.0, start.1)
                to(-half, 5.2)
                p.line(tip.0, tip.1)
                to(half, 5.2)
                to(half, -8.4)
                let a = lean(half, -9.9), b = lean(half - 1.5, -9.9), c = lean(1.5 - half, -9.9), d = lean(-half, -9.9)
                p.curve(a.0, a.1, a.0, a.1, b.0, b.1)
                p.line(c.0, c.1)
                p.curve(d.0, d.1, d.0, d.1, start.0, start.1)
                p.close()
            }
            pen.stroke([(-half + 0.15, -4.9), (half + 0.15, -4.9)], turned: 45)
        case .trash:
            let lid = on(-5.5), wide = on(8.25), top = on(-9), x = on(6), low = on(9), h = on(3)
            pen.stroke([(-wide, lid), (wide, lid)])
            pen.stroke([(-h, lid), (-h, top), (h, top), (h, lid)], corner: 1.6)
            pen.stroke([(-x, lid), (-x + 0.75, low), (x - 0.75, low), (x, lid)], corner: 2.6, pane: true)
        case .pin:
            let top = on(-9), neck = on(3), wide = on(6.25), foot = on(2.25)
            pen.stroke([(-on(4.5), top), (on(4.5), top)])
            pen.stroke([(-neck, top), (-neck, on(-3)), (-wide, foot), (wide, foot), (neck, on(-3)), (neck, top)], corner: 1.2, pane: true)
            pen.stroke([(0, foot), (0, on(9.25))])
        case .archive:
            let x = on(9), top = on(-8), lid = on(-3.25), inner = on(7.25), low = on(8)
            pen.frame(-x, top, x, lid, corner: 1.4)
            pen.stroke([(-inner, lid), (-inner, low), (inner, low), (inner, lid)], corner: corner, pane: true)
            pen.stroke([(-on(2.5), on(1.75)), (on(2.5), on(1.75))])
        case .moon:
            pen.path(pane: true) { p in
                // Two circles, the smaller one cut out at the upper right.
                p.move(-0.9, -8.7)
                p.arc(-0.2, 0.2, 8.9, from: -94.5, to: -355.5)
                p.arc(4.1, -4.1, 6.8, from: 47.3, to: 222.7)
                p.close()
            }
        case .bell:
            let low = on(5), wide = on(7.75)
            pen.path(pane: true) { p in
                p.move(-wide, low)
                p.curve(-6.2, 3.2, -5.9, 1.2, -5.9, -2)
                p.curve(-5.9, -6, -3.4, -8.75, 0, -8.75)
                p.curve(3.4, -8.75, 5.9, -6, 5.9, -2)
                p.curve(5.9, 1.2, 6.2, 3.2, wide, low)
                p.close()
            }
            pen.arc(0, 6.3, 2.7, from: 25, to: 155)
        case .speak:
            pen.stroke([(on(-9), on(-2.75)), (-5.4, on(-2.75)), (on(-0.75), on(-6.75)), (on(-0.75), on(6.75)), (-5.4, on(2.75)), (on(-9), on(2.75))],
                       corner: 1.1, closed: true, pane: true)
            pen.arc(-0.75, 0, on(5.25), from: -38, to: 38)
            pen.arc(-0.75, 0, on(9.5), from: -42, to: 42)
        case .play:
            pen.fill([(-6.25, -9.25), (9.5, 0), (-6.25, 9.25)], corner: 2)
        case .pause:
            let inner = pen.edge(2), outer = pen.edge(6.5), y = pen.edge(7.75)
            pen.block(-outer, -y, -inner, y, corner: 1.6)
            pen.block(inner, -y, outer, y, corner: 1.6)
        case .expand, .shrink:
            let far = on(8.25), near = on(1.75), h = on(5.25)
            for side in [CGFloat(-1), 1] {
                let tip = self == .expand ? far : near, tail = self == .expand ? near : far, back = self == .expand ? -h : h
                pen.stroke([(tip * side, -tip * side), (tail * side, -tail * side)])
                pen.stroke([((tip + back) * side, -tip * side), (tip * side, -tip * side), (tip * side, -(tip + back) * side)])
            }
        case .point:
            pen.stroke([(-8.25, -8.25), (8.75, -2), (1.4, 1.4), (-2, 8.75)], corner: 1.3, closed: true, pane: true)
        case .sling:
            // A slingshot as in space: round a world and off, faster than before.
            let out = on(8.75), top = on(-8.75), low = on(8.5), head = on(3)
            pen.path { p in
                p.move(-8, top)
                p.curve(-10, 0, -8, low, -1.5, low)
                p.curve(4, low, 3.5, -3.5, out, top)
            }
            pen.stroke([(head, top), (out, top), (out, -head)])
            pen.dot(-2.5, 0.75, width: 5.25)
        case .quote:
            // Two marks above, as in print.
            for x in [on(-8.5), on(1.25)] {
                pen.shape { p in
                    p.move(x + 7.25, -3.2)
                    p.curve(x + 7.25, 2.2, x + 5.2, 5.9, x + 1.5, 7.1)
                    p.curve(x + 0.5, 7.4, x - 0.1, 6.2, x + 0.7, 5.6)
                    p.curve(x + 2.3, 4.4, x + 3.2, 2.9, x + 3.4, 1.1)
                    p.curve(x + 1.4, 1.1, x, -0.5, x, -2.9)
                    p.curve(x, -5.3, x + 1.6, -6.9, x + 3.7, -6.9)
                    p.curve(x + 5.9, -6.9, x + 7.25, -5.4, x + 7.25, -3.2)
                    p.close()
                }
            }
        case .sidebar, .panel:
            let x = on(9), y = on(7), wall = on(3) * (self == .sidebar ? -1 : 1)
            pen.frame(-x, -y, x, y, corner: corner)
            pen.stroke([(wall, -y), (wall, y)])
        case .drawer:
            let x = on(9), y = on(7), wall = on(2.25)
            pen.frame(-x, -y, x, y, corner: corner)
            pen.stroke([(-x, wall), (x, wall)])
        case .phone:
            let x = on(5.5), y = on(9)
            pen.frame(-x, -y, x, y, corner: corner)
            pen.stroke([(-on(1.25), on(5.25)), (on(1.25), on(5.25))])
        case .cloud:
            pen.path(pane: true) { p in
                p.move(-5, 6)
                p.curve(-11, 6, -12, -2, -6, -3)
                p.curve(-4, -10, 6, -9, 6, -2)
                p.curve(11, -2, 12, 6, 6, 6)
                p.line(-5, 6)
            }
        case .mac:
            let x = on(7.25), foot = on(6.75), wide = on(9.5)
            pen.frame(-x, on(-7.25), x, on(3), corner: 2.4)
            pen.stroke([(-wide, foot), (wide, foot)])
        case .pc:
            let edge = on(9), stand = on(8), bottom = on(4)
            pen.frame(-edge, on(-7), edge, bottom, corner: 2.2)
            pen.stroke([(on(0), bottom), (on(0), stand)])
            pen.stroke([(on(-4), stand), (on(4), stand)])
        case .eye, .preview, .eyeOff:
            pen.path(pane: true) { p in
                p.move(-9.6, 0)
                p.curve(-7.4, -4.4, -4, -6.6, 0, -6.6)
                p.curve(4, -6.6, 7.4, -4.4, 9.6, 0)
                p.curve(7.4, 4.4, 4, 6.6, 0, 6.6)
                p.curve(-4, 6.6, -7.4, 4.4, -9.6, 0)
                p.close()
            }
            pen.ring(0, 0, on(2.75), pane: false)
            if self == .eyeOff { pen.stroke([(-8, 8), (8, -8)]) }
        case .key:
            let r = on(4.5), c = on(-4.25)
            pen.ring(c, -c, r)
            pen.stroke([(c + r * 0.7071, -c - r * 0.7071), (8.75, -8.75), (10.1, -7.4)], corner: 0)
            pen.stroke([(4.2, -4.2), (6.8, -1.6)])
        case .lock:
            let x = on(7.25), top = on(-1.25), low = on(9), bow = on(4.25), high = on(-4.75)
            pen.frame(-x, top, x, low, corner: corner)
            pen.path { p in
                p.move(-bow, top)
                p.line(-bow, high)
                p.arc(0, high, bow, from: 180, to: 360)
                p.line(bow, top)
            }
        case .link:
            // Two links of a chain that hold each other in the middle.
            for side in [CGFloat(-1), 1] {
                pen.path { p in
                    func lean(_ u: CGFloat, _ v: CGFloat) -> (CGFloat, CGFloat) {
                        ((u - v) * 0.7071 * side, (u + v) * 0.7071 * side)
                    }
                    let r: CGFloat = 4.5, turn: CGFloat = side > 0 ? 45 : 225
                    let near = lean(0, -2.3), far = lean(0, -5.9), start = lean(-r, -4.6)
                    p.move(start.0, start.1)
                    p.arc(far.0, far.1, r, from: turn + 180, to: turn + 360)
                    p.arc(near.0, near.1, r, from: turn, to: turn + 98)
                }
            }
        case .clock:
            pen.ring(0, 0, on(9))
            pen.stroke([(0, on(-5)), (0, 0), (on(3.75), on(2.25))])

        // MARK: Pages beside a conversation
        case .changes:
            // More above, less below.
            let x = on(7.25), y = on(9), arm = on(2.75), plus = on(-2.5), minus = on(4.5)
            pen.frame(-x, -y, x, y, corner: corner)
            pen.stroke([(-arm, plus), (arm, plus)])
            pen.stroke([(0, plus - arm), (0, plus + arm)])
            pen.stroke([(-arm, minus), (arm, minus)])
        case .checks:
            pen.ring(0, 0, on(9))
            pen.stroke([(-4.25, 0.4), (-1.25, 3.4), (4.5, -2.85)])
        case .folder:
            let x = on(9), top = on(-7), fold = on(-3.75), low = on(7.25)
            pen.stroke([(-x, top), (-2.6, top), (0.2, fold), (x, fold), (x, low), (-x, low)], corner: 2.4, closed: true, pane: true)
        case .file, .document:
            let x = on(6.75), y = on(9), fold = on(1.25), step = x - on(1.25)
            pen.stroke([(-x, -y), (fold, -y), (x, step - y), (x, y), (-x, y)], corner: 2.4, closed: true, pane: true)
            pen.stroke([(fold, -y), (fold, step - y), (x, step - y)])
            if self == .document {
                let half = on(2.75), first = on(1)
                pen.stroke([(-half, first), (half, first)])
                pen.stroke([(-half, first + pen.clear(4)), (on(0.5), first + pen.clear(4))])
            }
        case .table:
            // The first row and the first column carry the names.
            let x = on(9), y = on(7.5), row = on(-2.75), column = on(-2.75)
            pen.frame(-x, -y, x, y, corner: corner)
            pen.stroke([(-x, row), (x, row)])
            pen.stroke([(column, -y), (column, y)])
        case .slides:
            // A board on its stand.
            let x = on(9), top = on(-8.75), low = on(3.75), foot = on(9)
            pen.frame(-x, top, x, low, corner: corner)
            pen.stroke([(on(-2), low), (on(-4.75), foot)])
            pen.stroke([(on(2), low), (on(4.75), foot)])
            pen.stroke([(-4.5, on(-0.25)), (-1.25, -3.75), (1.25, -1.75), (4.5, on(-5))])
        case .terminal:
            let x = on(9), y = on(7.25), h = on(2.75), low = on(3)
            pen.frame(-x, -y, x, y, corner: corner)
            pen.stroke([(on(-4.75), on(-3) ), (on(-4.75) + h, on(-3) + h), (on(-4.75), on(-3) + 2 * h)])
            pen.stroke([(on(1), low), (on(4.75), low)])
        case .plan:
            for (index, y) in [on(-6.25), 0, on(6.25)].enumerated() {
                pen.dot(on(-7.5), y, width: 3.2)
                pen.stroke([(on(-2.25), y), (on(index == 2 ? 5 : 9), y)])
            }
        case .browser:
            let r = on(9)
            pen.ring(0, 0, r)
            pen.stroke([(-r, 0), (r, 0)])
            pen.path { p in
                let w: CGFloat = 5.4
                p.move(0, -r)
                p.curve(w, -r * 0.45, w, r * 0.45, 0, r)
                p.curve(-w, r * 0.45, -w, -r * 0.45, 0, -r)
                p.close()
            }
        case .branch:
            let x = on(5.75), r = on(2.75), y = on(6.25)
            pen.ring(-x, -y, r)
            pen.ring(-x, y, r)
            pen.ring(x, -y, r)
            pen.stroke([(-x, r - y), (-x, y - r)])
            pen.path { p in
                p.move(x, r - y)
                p.curve(x, 0.9, 2.2, 2, -x, 2)
            }
        case .info:
            pen.ring(0, 0, on(9))
            pen.dot(0, on(-4.25), width: 1.6)
            pen.stroke([(0, on(-0.5)), (0, on(4.75))])
        case .talk, .ask:
            let x = on(9), top = on(-8.75), low = on(5.75), tip = on(9.25)
            pen.path(pane: true) { p in
                let r = corner + 0.5
                p.move(0, top)
                p.corner(x, top, x, 0, r)
                p.corner(x, low, 0, low, r)
                p.line(-0.75, low)
                p.corner(-5, tip, -5, low, 0.8)
                p.line(-5, low)
                p.corner(-x, low, -x, 0, r)
                p.corner(-x, top, 0, top, r)
                p.close()
            }
            if self == .ask {
                let r = pen.clear(2.25, gap: 1), y = on(-3.25)
                pen.path { p in
                    p.arc(0, y, r, from: 180, to: 385)
                    p.curve(r * 0.72, y + r * 0.9, 0, y + r * 0.75, 0, y + r * 1.45)
                }
                pen.dot(0, on(2.75), width: 1)
            }
        case .bookmark:
            let x = on(6), top = on(-9), low = on(9), notch: CGFloat = 4.25
            pen.stroke([(-x, top), (x, top), (x, low), (0, notch), (-x, low)], corner: 1.6, closed: true, pane: true)
        case .clash:
            // Two that want the same place.
            let h = on(4), tip = pen.clear(1.75)
            for side in [CGFloat(-1), 1] {
                pen.stroke([(on(9.25) * side, 0), (tip * side, 0)])
                pen.stroke([((tip + h) * side, -h), (tip * side, 0), ((tip + h) * side, h)])
            }
        case .request:
            let x = on(6.25), y = on(6.25), r = on(2.75), h = on(3)
            pen.ring(-x, -y, r)
            pen.ring(-x, y, r)
            pen.ring(x, y, r)
            pen.stroke([(-x, r - y), (-x, y - r)])
            pen.stroke([(x, y - r), (x, -y), (on(0.5), -y)], corner: corner)
            pen.stroke([(on(0.5) + h, -y - h), (on(0.5), -y), (on(0.5) + h, h - y)])
        case .race:
            let x = on(-7), top = on(-8.25), low = on(3), end = on(8.25)
            pen.stroke([(x, on(9.25)), (x, top)])
            pen.stroke([(x, top), (end, top), (end - 3.75, (top + low) / 2), (end, low), (x, low)], corner: 0.8, pane: true)
        case .tasks:
            for y in [on(-5.25), on(5.25)] {
                pen.stroke([(-9.25, y + 0.25), (-7, y + 2.5), (-3, y - 2.25)])
                pen.stroke([(on(1), y), (on(9), y)])
            }
        case .home:
            let x = on(7.25), low = on(8.75), eave: CGFloat = -1.6
            pen.stroke([(-9.5, 0.2), (0, on(-8.75)), (9.5, 0.2)], corner: 1.2)
            pen.stroke([(-x, eave), (-x, low), (x, low), (x, eave)], corner: corner)
            pen.stroke([(-on(2.25), low), (-on(2.25), on(3.25)), (on(2.25), on(3.25)), (on(2.25), low)])
        }
    }
}
