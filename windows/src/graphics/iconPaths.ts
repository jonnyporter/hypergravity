/**
 * Exact 1:1 TypeScript port of shared/Design/Icons.swift.
 * Every action and every page that has a picture: 78 hand-drawn icons on a
 * 24-unit grid (20 in use), pixel-snapped lines, rounded corners & caps, and glass panes.
 */

export const ICON_NAMES = [
  // The message box
  "send",
  "stop",
  "dictate",
  "wave",
  "attach",
  "picture",
  "capture",
  "intoField",
  // Everywhere
  "search",
  "new",
  "close",
  "check",
  "more",
  "back",
  "forward",
  "up",
  "down",
  "toEnd",
  "copy",
  "share",
  "undo",
  "redo",
  "refresh",
  "outside",
  "download",
  "settings",
  "tune",
  "filter",
  "edit",
  "trash",
  "pin",
  "archive",
  "moon",
  "bell",
  "info",
  "speak",
  "play",
  "pause",
  "zoomIn",
  "zoomOut",
  "expand",
  "shrink",
  "point",
  "sling",
  "quote",
  "sidebar",
  "panel",
  "drawer",
  "phone",
  "mac",
  "pc",
  "cloud",
  "eye",
  "eyeOff",
  "key",
  "lock",
  "link",
  "clock",
  "talk",
  "ask",
  "bookmark",
  // Pages beside a conversation
  "changes",
  "checks",
  "folder",
  "file",
  "preview",
  "terminal",
  "plan",
  "browser",
  "branch",
  "home",
  // What a file holds
  "document",
  "table",
  "slides",
  "clash",
  "request",
  "race",
  "tasks",
] as const;

export type IconName = (typeof ICON_NAMES)[number];

export function isIconName(value: string): value is IconName {
  return (ICON_NAMES as readonly string[]).includes(value);
}

/** Matches Swift's `.rounded()` (.toNearestOrAwayFromZero) symmetrically for negative numbers. */
export function roundAway(x: number): number {
  return x < 0 ? -Math.round(-x) : Math.round(x);
}

export interface Point2D {
  x: number;
  y: number;
}

export type PathCommand =
  | { op: "moveTo"; x: number; y: number }
  | { op: "lineTo"; x: number; y: number }
  | {
      op: "bezierCurveTo";
      cp1x: number;
      cp1y: number;
      cp2x: number;
      cp2y: number;
      x: number;
      y: number;
    }
  | {
      op: "arc";
      cx: number;
      cy: number;
      r: number;
      startAngle: number;
      endAngle: number;
      anticlockwise: boolean;
      standalone: boolean;
    }
  | { op: "arcTo"; x1: number; y1: number; x2: number; y2: number; r: number }
  | { op: "ellipse"; cx: number; cy: number; rx: number; ry: number }
  | { op: "closePath" };

/**
 * Recorded 2D path that replays natively onto CanvasPath / Path2D in browsers
 * and also flattens analytically into polylines for headless Node verification.
 */
export class VectorPath {
  readonly commands: PathCommand[] = [];

  get isEmpty(): boolean {
    return this.commands.length === 0;
  }

  moveTo(x: number, y: number): void {
    this.commands.push({ op: "moveTo", x, y });
  }

  lineTo(x: number, y: number): void {
    this.commands.push({ op: "lineTo", x, y });
  }

  bezierCurveTo(
    cp1x: number,
    cp1y: number,
    cp2x: number,
    cp2y: number,
    x: number,
    y: number
  ): void {
    this.commands.push({ op: "bezierCurveTo", cp1x, cp1y, cp2x, cp2y, x, y });
  }

  arc(
    cx: number,
    cy: number,
    r: number,
    startAngle: number,
    endAngle: number,
    anticlockwise: boolean,
    standalone = false
  ): void {
    this.commands.push({
      op: "arc",
      cx,
      cy,
      r,
      startAngle,
      endAngle,
      anticlockwise,
      standalone,
    });
  }

  arcTo(x1: number, y1: number, x2: number, y2: number, r: number): void {
    this.commands.push({ op: "arcTo", x1, y1, x2, y2, r });
  }

  addEllipse(cx: number, cy: number, rx: number, ry: number): void {
    this.commands.push({ op: "ellipse", cx, cy, rx, ry });
  }

  addRoundedRect(x: number, y: number, w: number, h: number, radius: number): void {
    const r = Math.max(0, Math.min(radius, Math.abs(w) / 2, Math.abs(h) / 2));
    if (r <= 0) {
      this.moveTo(x, y);
      this.lineTo(x + w, y);
      this.lineTo(x + w, y + h);
      this.lineTo(x, y + h);
      this.closePath();
      return;
    }
    this.moveTo(x + r, y);
    this.arcTo(x + w, y, x + w, y + h, r);
    this.arcTo(x + w, y + h, x, y + h, r);
    this.arcTo(x, y + h, x, y, r);
    this.arcTo(x, y, x + w, y, r);
    this.closePath();
  }

  closePath(): void {
    this.commands.push({ op: "closePath" });
  }

  append(other: VectorPath): void {
    for (let i = 0; i < other.commands.length; i++) {
      this.commands.push(other.commands[i]);
    }
  }

  replay(target: CanvasPath): void {
    for (let i = 0; i < this.commands.length; i++) {
      const cmd = this.commands[i];
      switch (cmd.op) {
        case "moveTo":
          target.moveTo(cmd.x, cmd.y);
          break;
        case "lineTo":
          target.lineTo(cmd.x, cmd.y);
          break;
        case "bezierCurveTo":
          target.bezierCurveTo(cmd.cp1x, cmd.cp1y, cmd.cp2x, cmd.cp2y, cmd.x, cmd.y);
          break;
        case "arc":
          if (cmd.standalone) {
            target.moveTo(
              cmd.cx + cmd.r * Math.cos(cmd.startAngle),
              cmd.cy + cmd.r * Math.sin(cmd.startAngle)
            );
          }
          target.arc(cmd.cx, cmd.cy, cmd.r, cmd.startAngle, cmd.endAngle, cmd.anticlockwise);
          break;
        case "arcTo":
          target.arcTo(cmd.x1, cmd.y1, cmd.x2, cmd.y2, cmd.r);
          break;
        case "ellipse":
          target.moveTo(cmd.cx + cmd.rx, cmd.cy);
          target.ellipse(cmd.cx, cmd.cy, cmd.rx, cmd.ry, 0, 0, Math.PI * 2);
          target.closePath();
          break;
        case "closePath":
          target.closePath();
          break;
      }
    }
  }

  toPath2D(): Path2D {
    const p = new Path2D();
    this.replay(p);
    return p;
  }

  /**
   * Flattens all commands into subpaths (each with points + closed flag)
   * at supersampled precision for headless Node mask rasterization.
   */
  flatten(scale = 4): Array<{ points: Point2D[]; closed: boolean }> {
    const subpaths: Array<{ points: Point2D[]; closed: boolean }> = [];
    let current: { points: Point2D[]; closed: boolean } | null = null;
    let curX = 0;
    let curY = 0;
    let startX = 0;
    let startY = 0;

    const ensureSubpath = (x: number, y: number) => {
      if (!current) {
        current = { points: [{ x, y }], closed: false };
        subpaths.push(current);
        startX = x;
        startY = y;
      }
      curX = x;
      curY = y;
    };

    const pushPoint = (x: number, y: number) => {
      if (!current) {
        ensureSubpath(x, y);
        return;
      }
      const last = current.points[current.points.length - 1];
      if (!last || Math.hypot(x - last.x, y - last.y) > 1e-5) {
        current.points.push({ x, y });
      }
      curX = x;
      curY = y;
    };

    for (let i = 0; i < this.commands.length; i++) {
      const cmd = this.commands[i];
      switch (cmd.op) {
        case "moveTo": {
          current = { points: [{ x: cmd.x, y: cmd.y }], closed: false };
          subpaths.push(current);
          curX = cmd.x;
          curY = cmd.y;
          startX = cmd.x;
          startY = cmd.y;
          break;
        }
        case "lineTo": {
          if (!current) {
            ensureSubpath(cmd.x, cmd.y);
          } else {
            pushPoint(cmd.x, cmd.y);
          }
          break;
        }
        case "bezierCurveTo": {
          if (!current) ensureSubpath(curX, curY);
          const x0 = curX;
          const y0 = curY;
          const chord =
            Math.hypot(cmd.cp1x - x0, cmd.cp1y - y0) +
            Math.hypot(cmd.cp2x - cmd.cp1x, cmd.cp2y - cmd.cp1y) +
            Math.hypot(cmd.x - cmd.cp2x, cmd.y - cmd.cp2y);
          const steps = Math.max(8, Math.ceil(chord * scale * 0.75));
          for (let s = 1; s <= steps; s++) {
            const t = s / steps;
            const mt = 1 - t;
            const bx =
              mt * mt * mt * x0 +
              3 * mt * mt * t * cmd.cp1x +
              3 * mt * t * t * cmd.cp2x +
              t * t * t * cmd.x;
            const by =
              mt * mt * mt * y0 +
              3 * mt * mt * t * cmd.cp1y +
              3 * mt * t * t * cmd.cp2y +
              t * t * t * cmd.y;
            pushPoint(bx, by);
          }
          break;
        }
        case "arc": {
          const sx = cmd.cx + cmd.r * Math.cos(cmd.startAngle);
          const sy = cmd.cy + cmd.r * Math.sin(cmd.startAngle);
          if (cmd.standalone || !current) {
            current = { points: [{ x: sx, y: sy }], closed: false };
            subpaths.push(current);
            curX = sx;
            curY = sy;
            startX = sx;
            startY = sy;
          } else {
            pushPoint(sx, sy);
          }
          let sweep = cmd.endAngle - cmd.startAngle;
          if (!cmd.anticlockwise) {
            if (sweep < 0) {
              sweep = ((sweep % (Math.PI * 2)) + Math.PI * 2) % (Math.PI * 2);
            }
          } else {
            if (sweep > 0) {
              sweep = -(((Math.PI * 2 - (sweep % (Math.PI * 2))) % (Math.PI * 2)));
            }
          }
          const steps = Math.max(8, Math.ceil(Math.abs(sweep) * Math.max(1, cmd.r) * scale));
          for (let s = 1; s <= steps; s++) {
            const a = cmd.startAngle + (sweep * s) / steps;
            pushPoint(cmd.cx + cmd.r * Math.cos(a), cmd.cy + cmd.r * Math.sin(a));
          }
          break;
        }
        case "arcTo": {
          if (!current) ensureSubpath(cmd.x1, cmd.y1);
          const x0 = curX;
          const y0 = curY;
          const dx1 = x0 - cmd.x1;
          const dy1 = y0 - cmd.y1;
          const dx2 = cmd.x2 - cmd.x1;
          const dy2 = cmd.y2 - cmd.y1;
          const len1 = Math.hypot(dx1, dy1);
          const len2 = Math.hypot(dx2, dy2);
          if (len1 < 1e-6 || len2 < 1e-6 || cmd.r <= 0) {
            pushPoint(cmd.x1, cmd.y1);
            break;
          }
          const u1x = dx1 / len1;
          const u1y = dy1 / len1;
          const u2x = dx2 / len2;
          const u2y = dy2 / len2;
          const cross = u1x * u2y - u1y * u2x;
          const dot = Math.max(-1, Math.min(1, u1x * u2x + u1y * u2y));
          const alpha = Math.acos(dot);
          if (Math.abs(cross) < 1e-6 || alpha < 1e-5) {
            pushPoint(cmd.x1, cmd.y1);
            break;
          }
          const tanHalf = Math.tan(alpha / 2);
          const sinHalf = Math.sin(alpha / 2);
          const tDist = cmd.r / tanHalf;
          const t1x = cmd.x1 + u1x * tDist;
          const t1y = cmd.y1 + u1y * tDist;
          const t2x = cmd.x1 + u2x * tDist;
          const t2y = cmd.y1 + u2y * tDist;
          const bx = u1x + u2x;
          const by = u1y + u2y;
          const bLen = Math.hypot(bx, by);
          if (bLen < 1e-6) {
            pushPoint(cmd.x1, cmd.y1);
            break;
          }
          const cDist = cmd.r / sinHalf;
          const cx = cmd.x1 + (bx / bLen) * cDist;
          const cy = cmd.y1 + (by / bLen) * cDist;
          const a1 = Math.atan2(t1y - cy, t1x - cx);
          const a2 = Math.atan2(t2y - cy, t2x - cx);
          const sweep = Math.atan2(Math.sin(a2 - a1), Math.cos(a2 - a1));
          pushPoint(t1x, t1y);
          const steps = Math.max(6, Math.ceil(Math.abs(sweep) * cmd.r * scale));
          for (let s = 1; s <= steps; s++) {
            const a = a1 + (sweep * s) / steps;
            pushPoint(cx + cmd.r * Math.cos(a), cy + cmd.r * Math.sin(a));
          }
          break;
        }
        case "ellipse": {
          const steps = Math.max(24, Math.ceil(Math.PI * 2 * Math.max(cmd.rx, cmd.ry) * scale));
          const pts: Point2D[] = [];
          for (let s = 0; s < steps; s++) {
            const a = (Math.PI * 2 * s) / steps;
            pts.push({
              x: cmd.cx + cmd.rx * Math.cos(a),
              y: cmd.cy + cmd.ry * Math.sin(a),
            });
          }
          subpaths.push({ points: pts, closed: true });
          current = null;
          curX = cmd.cx + cmd.rx;
          curY = cmd.cy;
          break;
        }
        case "closePath": {
          if (current) {
            current.closed = true;
            curX = startX;
            curY = startY;
            current = null;
          }
          break;
        }
      }
    }

    return subpaths;
  }
}

export interface StrokeOptions {
  corner?: number;
  closed?: boolean;
  pane?: boolean;
  turned?: number;
}

/**
 * A free line of straight parts and curves, in 24-grid units.
 * Exact 1:1 port of `IconPath` in `shared/Design/Icons.swift`.
 */
export class IconPath {
  readonly made = new VectorPath();
  private readonly pen: IconPen;
  private started = false;

  constructor(pen: IconPen) {
    this.pen = pen;
  }

  move(x: number, y: number): void {
    const p = this.pen.at(x, y);
    this.made.moveTo(p.x, p.y);
    this.started = true;
  }

  line(x: number, y: number): void {
    const p = this.pen.at(x, y);
    if (!this.started) {
      this.made.moveTo(p.x, p.y);
      this.started = true;
    } else {
      this.made.lineTo(p.x, p.y);
    }
  }

  curve(x1: number, y1: number, x2: number, y2: number, x: number, y: number): void {
    const c1 = this.pen.at(x1, y1);
    const c2 = this.pen.at(x2, y2);
    const to = this.pen.at(x, y);
    this.made.bezierCurveTo(c1.x, c1.y, c2.x, c2.y, to.x, to.y);
    this.started = true;
  }

  /**
   * In degrees: 0 is on the right, 90 below. A line leads to its start if started.
   * Note: CoreGraphics `CGPath.addArc(..., clockwise: from > to)` sweeps in the
   * decreasing-angle direction when `from > to`, which corresponds to `anticlockwise = from > to`
   * in y-down HTML5 Canvas coordinates.
   */
  arc(x: number, y: number, radius: number, from: number, to: number): void {
    const c = this.pen.at(x, y);
    const standalone = !this.started;
    this.made.arc(
      c.x,
      c.y,
      radius * this.pen.unit,
      (from * Math.PI) / 180,
      (to * Math.PI) / 180,
      from > to,
      standalone
    );
    this.started = true;
  }

  /** Round a corner on the way to the next point. */
  corner(x: number, y: number, nextX: number, nextY: number, radius: number): void {
    const t1 = this.pen.at(x, y);
    const t2 = this.pen.at(nextX, nextY);
    this.made.arcTo(t1.x, t1.y, t2.x, t2.y, radius * this.pen.unit);
    this.started = true;
  }

  close(): void {
    this.made.closePath();
  }
}

/**
 * Where the lines of an icon go. The middle is 0, y goes down, a unit is a 24th of the size.
 * Whatever is straight falls on whole pixels, so an icon is as sharp at 1x as at 3x.
 * Exact 1:1 port of `IconPen` in `shared/Design/Icons.swift`.
 */
export class IconPen {
  readonly unit: number;
  readonly line: number;
  readonly middle: number;

  readonly strokes = new VectorPath();
  readonly solids = new VectorPath();
  readonly panes = new VectorPath();

  constructor(pixels: number, line: number) {
    this.unit = pixels / 24;
    this.line = line;
    const half = Math.floor(pixels / 2);
    this.middle = line % 2 === 0 ? half : half - 0.5;
  }

  /** The nearest length in whole pixels. The middle of a line stands there. */
  on = (units: number): number => {
    return roundAway(units * this.unit) / this.unit;
  };

  /** The edge of something filled, so that it ends where a pixel ends. */
  edge(units: number): number {
    return (roundAway(units * this.unit - this.line / 2) + this.line / 2) / this.unit;
  }

  /** The same length as `on`, but at least so many lines away from 0 that a gap stays open. */
  clear(units: number, gapPixels = 1.5): number {
    return Math.max(this.on(units), Math.ceil(this.line + gapPixels) / this.unit);
  }

  at(x: number, y: number): Point2D {
    return {
      x: this.middle + x * this.unit,
      y: this.middle + y * this.unit,
    };
  }

  stroke(points: Array< readonly [number, number] >, options: StrokeOptions = {}): void {
    const { corner = 0, closed = false, pane = false, turned = 0 } = options;
    const path = this.outline(points, corner, closed, turned);
    this.strokes.append(path);
    if (pane) this.panes.append(path);
  }

  fill(points: Array< readonly [number, number] >, corner = 0): void {
    this.solids.append(this.outline(points, corner, true, 0));
  }

  frame(
    left: number,
    top: number,
    right: number,
    bottom: number,
    corner: number,
    pane = true
  ): void {
    const from = this.at(left, top);
    const to = this.at(right, bottom);
    const path = new VectorPath();
    path.addRoundedRect(from.x, from.y, to.x - from.x, to.y - from.y, corner * this.unit);
    this.strokes.append(path);
    if (pane) this.panes.append(path);
  }

  block(left: number, top: number, right: number, bottom: number, corner: number): void {
    const from = this.at(left, top);
    const to = this.at(right, bottom);
    this.solids.addRoundedRect(from.x, from.y, to.x - from.x, to.y - from.y, corner * this.unit);
  }

  ring(x: number, y: number, radius: number, pane = true): void {
    const mid = this.at(x, y);
    const r = radius * this.unit;
    this.strokes.addEllipse(mid.x, mid.y, r, r);
    if (pane) this.panes.addEllipse(mid.x, mid.y, r, r);
  }

  /** A round point. Its width follows the line, so its edges fall on pixels as well. */
  dot(x: number, y: number, width = 3.5): void {
    const steps = Math.max(1, roundAway((width * this.unit - this.line) / 2));
    const r = this.line / 2 + steps;
    const mid = this.at(x, y);
    this.solids.addEllipse(mid.x, mid.y, r, r);
  }

  /** Part of a circle, in degrees: 0 is on the right, 90 below. */
  arc(x: number, y: number, radius: number, from: number, to: number): void {
    const c = this.at(x, y);
    this.strokes.arc(
      c.x,
      c.y,
      radius * this.unit,
      (from * Math.PI) / 180,
      (to * Math.PI) / 180,
      from > to,
      true
    );
  }

  path(paneOrDraw: boolean | ((p: IconPath) => void), maybeDraw?: (p: IconPath) => void): void {
    const pane = typeof paneOrDraw === "boolean" ? paneOrDraw : false;
    const draw = typeof paneOrDraw === "function" ? paneOrDraw : maybeDraw!;
    const p = new IconPath(this);
    draw(p);
    this.strokes.append(p.made);
    if (pane) this.panes.append(p.made);
  }

  /** Filled, with a free outline. */
  shape(draw: (p: IconPath) => void): void {
    const p = new IconPath(this);
    draw(p);
    this.solids.append(p.made);
  }

  private outline(
    points: Array< readonly [number, number] >,
    corner: number,
    closed: boolean,
    turned: number
  ): VectorPath {
    const angle = (turned * Math.PI) / 180;
    const cosA = Math.cos(angle);
    const sinA = Math.sin(angle);
    const places = points.map((pt) =>
      turned === 0
        ? this.at(pt[0], pt[1])
        : this.at(pt[0] * cosA - pt[1] * sinA, pt[0] * sinA + pt[1] * cosA)
    );
    const path = new VectorPath();
    if (places.length === 0) return path;

    if (corner <= 0 || places.length <= 2) {
      path.moveTo(places[0].x, places[0].y);
      for (let i = 1; i < places.length; i++) {
        path.lineTo(places[i].x, places[i].y);
      }
      if (closed) path.closePath();
      return path;
    }

    const r = corner * this.unit;
    if (closed) {
      const last = places[places.length - 1];
      const first = places[0];
      path.moveTo((last.x + first.x) / 2, (last.y + first.y) / 2);
      for (let i = 0; i < places.length; i++) {
        const cur = places[i];
        const next = places[(i + 1) % places.length];
        path.arcTo(cur.x, cur.y, next.x, next.y, r);
      }
      path.closePath();
    } else {
      path.moveTo(places[0].x, places[0].y);
      for (let i = 1; i < places.length - 1; i++) {
        path.arcTo(places[i].x, places[i].y, places[i + 1].x, places[i + 1].y, r);
      }
      path.lineTo(places[places.length - 1].x, places[places.length - 1].y);
    }
    return path;
  }
}

const FRAME_CORNER = 3;

/**
 * Draws the exact hand-crafted 24-unit icon geometry onto `IconPen`.
 * 1:1 port of `Icon.draw(_ pen: inout IconPen)` in `shared/Design/Icons.swift`.
 */
export function drawIcon(icon: IconName, pen: IconPen): void {
  const on = pen.on;
  const corner = FRAME_CORNER;

  switch (icon) {
    // MARK: The message box
    case "send":
    case "toEnd": {
      const h = on(6.25);
      const side = icon === "send" ? 1 : -1;
      const a = on(7.5) * side;
      pen.stroke([
        [0, a],
        [0, -a],
      ]);
      pen.stroke([
        [-h, h * side - a],
        [0, -a],
        [h, h * side - a],
      ]);
      break;
    }
    case "stop": {
      const a = pen.edge(6.75);
      pen.block(-a, -a, a, a, 2.6);
      break;
    }
    case "dictate": {
      const half = pen.clear(3.25);
      const wide = on(7);
      const low = on(-0.5);
      pen.frame(-half, on(-9.25), half, on(2.25), half);
      pen.path((p) => {
        p.move(-wide, on(-1.5));
        p.line(-wide, low);
        p.arc(0, low, wide, 180, 0);
        p.line(wide, on(-1.5));
      });
      pen.stroke([
        [0, low + wide],
        [0, on(9.25)],
      ]);
      break;
    }
    case "wave": {
      for (const [x, y] of [
        [0, 8.75],
        [4.25, 5],
        [8.5, 2],
      ] as const) {
        const sides = x === 0 ? [1] : [-1, 1];
        for (const side of sides) {
          pen.stroke([
            [on(x) * side, -on(y)],
            [on(x) * side, on(y)],
          ]);
        }
      }
      break;
    }
    case "attach": {
      const turn = Math.PI / 4;
      const cosT = Math.cos(turn);
      const sinT = Math.sin(turn);
      const gap = Math.max(4, (pen.line + 2) / pen.unit);
      const lean = (u: number, v: number): [number, number] => [
        u * cosT - v * sinT + 0.5,
        u * sinT + v * cosT + 0.35,
      ];
      pen.path((p) => {
        const outer = 1.5 * gap;
        const inner = 0.5 * gap;
        const start = lean(outer, -4.2);
        const low = lean(0, 3.2);
        const high = lean(-inner, -5);
        const last = lean(-inner, -2.6);
        p.move(start[0], start[1]);
        p.arc(low[0], low[1], outer, 45, 225);
        p.arc(high[0], high[1], gap, 225, 405);
        p.arc(low[0], low[1], inner, 45, 225);
        p.line(last[0], last[1]);
      });
      break;
    }
    case "picture": {
      const x = on(9);
      const y = on(7.5);
      pen.frame(-x, -y, x, y, corner);
      pen.dot(on(-4), on(-2.5), 3.2);
      pen.path((p) => {
        p.move(on(-4.5), y);
        p.line(3.2, -0.2);
        p.curve(3.9, -0.9, 4.9, -0.9, 5.6, -0.2);
        p.line(x, 3.2);
      });
      break;
    }
    case "capture": {
      const a = on(8.5);
      const b = on(3.75);
      for (const [x, y] of [
        [-1, -1],
        [1, -1],
        [1, 1],
        [-1, 1],
      ] as const) {
        pen.stroke(
          [
            [x * b, y * a],
            [x * a, y * a],
            [x * a, y * b],
          ],
          { corner }
        );
      }
      pen.ring(0, 0, on(3));
      break;
    }

    // MARK: Everywhere
    case "search":
    case "zoomIn":
    case "zoomOut": {
      const c = on(-1.75);
      const r = on(7);
      const end = 8.9;
      pen.ring(c, c, r);
      pen.stroke([
        [c + r * 0.7071, c + r * 0.7071],
        [end, end],
      ]);
      if (icon !== "search") {
        const arm = on(3);
        pen.stroke([
          [c - arm, c],
          [c + arm, c],
        ]);
        if (icon === "zoomIn") {
          pen.stroke([
            [c, c - arm],
            [c, c + arm],
          ]);
        }
      }
      break;
    }
    case "new": {
      const a = on(7.5);
      pen.stroke([
        [-a, 0],
        [a, 0],
      ]);
      pen.stroke([
        [0, -a],
        [0, a],
      ]);
      break;
    }
    case "close": {
      const a = on(6.25);
      pen.stroke([
        [-a, -a],
        [a, a],
      ]);
      pen.stroke([
        [a, -a],
        [-a, a],
      ]);
      break;
    }
    case "check": {
      pen.stroke([
        [-7.75, 0.75],
        [-2.75, 5.75],
        [7.75, -4.75],
      ]);
      break;
    }
    case "more": {
      for (const x of [-on(7), 0, on(7)]) {
        pen.dot(x, 0, 3.8);
      }
      break;
    }
    case "back":
    case "forward": {
      const b = on(3.25);
      const side = icon === "back" ? 1 : -1;
      const shift = -0.5 * side;
      pen.stroke([
        [b * side + shift, -2 * b],
        [-b * side + shift, 0],
        [b * side + shift, 2 * b],
      ]);
      break;
    }
    case "up":
    case "down": {
      const b = on(3.25);
      const side = icon === "down" ? 1 : -1;
      pen.stroke([
        [-2 * b, -b * side],
        [0, b * side],
        [2 * b, -b * side],
      ]);
      break;
    }
    case "copy": {
      const a = on(8.5);
      const b = on(-2.75);
      pen.frame(b, b, a, a, corner);
      pen.stroke(
        [
          [on(-5.75), on(2.75)],
          [-a, on(2.75)],
          [-a, -a],
          [on(2.75), -a],
          [on(2.75), on(-5.75)],
        ],
        { corner }
      );
      break;
    }
    case "share": {
      const x = on(6.75);
      const top = on(-2.5);
      const low = on(9);
      const tip = on(-9.25);
      const h = on(3.75);
      pen.stroke(
        [
          [on(-3.75), top],
          [-x, top],
          [-x, low],
          [x, low],
          [x, top],
          [on(3.75), top],
        ],
        { corner }
      );
      pen.stroke([
        [0, on(3)],
        [0, tip],
      ]);
      pen.stroke([
        [-h, tip + h],
        [0, tip],
        [h, tip + h],
      ]);
      break;
    }
    case "undo":
    case "redo": {
      const side = icon === "undo" ? 1 : -1;
      const x = on(-8.5);
      const y = on(-3.25);
      const h = on(4.5);
      const low = on(7);
      const r = (low - y) / 2;
      pen.stroke([
        [(x + h) * side, y - h],
        [x * side, y],
        [(x + h) * side, y + h],
      ]);
      pen.path((p) => {
        p.move(x * side, y);
        if (side > 0) {
          p.arc(3.25, y + r, r, -90, 90);
        } else {
          p.arc(-3.25, y + r, r, 270, 90);
        }
        p.line(on(-2) * side, low);
      });
      break;
    }
    case "refresh": {
      const r = on(8.25);
      const x = on(8);
      const y = on(-3.25);
      const h = on(5.25);
      pen.path((p) => {
        p.arc(0, 0, r, 14, 318);
        p.line(x, y);
      });
      pen.stroke([
        [x, y - h],
        [x, y],
        [x - h, y],
      ]);
      break;
    }
    case "outside": {
      const left = on(-8);
      const top = on(-5.5);
      const low = on(8);
      const right = on(5.5);
      const tip = on(8.25);
      const h = on(5.25);
      pen.stroke(
        [
          [on(-1.75), top],
          [left, top],
          [left, low],
          [right, low],
          [right, on(1.75)],
        ],
        { corner }
      );
      pen.stroke([
        [on(-1), on(1)],
        [tip, -tip],
      ]);
      pen.stroke([
        [tip - h, -tip],
        [tip, -tip],
        [tip, h - tip],
      ]);
      break;
    }
    case "intoField": {
      const a = on(6.25);
      const h = on(8.25);
      pen.stroke([
        [a, -a],
        [-a, a],
      ]);
      pen.stroke([
        [-a, a - h],
        [-a, a],
        [h - a, a],
      ]);
      break;
    }
    case "download": {
      const tip = on(3.25);
      const h = on(5);
      const x = on(8.25);
      const low = on(8.75);
      pen.stroke([
        [0, on(-9)],
        [0, tip],
      ]);
      pen.stroke([
        [-h, tip - h],
        [0, tip],
        [h, tip - h],
      ]);
      pen.stroke(
        [
          [-x, on(4.25)],
          [-x, low],
          [x, low],
          [x, on(4.25)],
        ],
        { corner }
      );
      break;
    }
    case "settings": {
      pen.path(true, (p) => {
        const teeth = 6;
        const high = 9.3;
        const low = 6.7;
        for (let tooth = 0; tooth < teeth; tooth++) {
          const middle = (tooth * 360) / teeth - 90;
          const place = (angle: number, r: number): [number, number] => {
            const a = ((middle + angle) * Math.PI) / 180;
            return [r * Math.cos(a), r * Math.sin(a)];
          };
          const first = place(-19, low);
          const second = place(-11, high);
          const third = place(11, high);
          const fourth = place(19, low);
          if (tooth === 0) p.move(first[0], first[1]);
          p.line(second[0], second[1]);
          p.line(third[0], third[1]);
          p.line(fourth[0], fourth[1]);
          p.arc(0, 0, low, middle + 19, middle + 41);
        }
        p.close();
      });
      pen.ring(0, 0, on(3), false);
      break;
    }
    case "tune": {
      const x = on(8.75);
      const y = on(4.75);
      const knob = on(3.25);
      const r = on(2.75);
      for (const side of [-1, 1]) {
        pen.ring(knob * -side, y * side, r);
        pen.stroke([
          [-x, y * side],
          [knob * -side - r, y * side],
        ]);
        pen.stroke([
          [knob * -side + r, y * side],
          [x, y * side],
        ]);
      }
      break;
    }
    case "filter": {
      for (const [x, y] of [
        [8.75, -5.5],
        [5.25, 0],
        [1.75, 5.5],
      ] as const) {
        pen.stroke([
          [-on(x), on(y)],
          [on(x), on(y)],
        ]);
      }
      break;
    }
    case "edit": {
      const half = Math.max(3, (pen.line + 1.5) / 2 / pen.unit);
      pen.path(true, (p) => {
        const lean = (u: number, v: number): [number, number] => [
          (u - v) * 0.7071 + 0.2,
          (u + v) * 0.7071 - 0.2,
        ];
        const to = (u: number, v: number) => {
          const q = lean(u, v);
          p.line(q[0], q[1]);
        };
        const start = lean(-half, -8.4);
        const tip = lean(0, 11.2);
        p.move(start[0], start[1]);
        to(-half, 5.2);
        p.line(tip[0], tip[1]);
        to(half, 5.2);
        to(half, -8.4);
        const a = lean(half, -9.9);
        const b = lean(half - 1.5, -9.9);
        const c = lean(1.5 - half, -9.9);
        const d = lean(-half, -9.9);
        p.curve(a[0], a[1], a[0], a[1], b[0], b[1]);
        p.line(c[0], c[1]);
        p.curve(d[0], d[1], d[0], d[1], start[0], start[1]);
        p.close();
      });
      pen.stroke(
        [
          [-half + 0.15, -4.9],
          [half + 0.15, -4.9],
        ],
        { turned: 45 }
      );
      break;
    }
    case "trash": {
      const lid = on(-5.5);
      const wide = on(8.25);
      const top = on(-9);
      const x = on(6);
      const low = on(9);
      const h = on(3);
      pen.stroke([
        [-wide, lid],
        [wide, lid],
      ]);
      pen.stroke(
        [
          [-h, lid],
          [-h, top],
          [h, top],
          [h, lid],
        ],
        { corner: 1.6 }
      );
      pen.stroke(
        [
          [-x, lid],
          [-x + 0.75, low],
          [x - 0.75, low],
          [x, lid],
        ],
        { corner: 2.6, pane: true }
      );
      break;
    }
    case "pin": {
      const top = on(-9);
      const neck = on(3);
      const wide = on(6.25);
      const foot = on(2.25);
      pen.stroke([
        [-on(4.5), top],
        [on(4.5), top],
      ]);
      pen.stroke(
        [
          [-neck, top],
          [-neck, on(-3)],
          [-wide, foot],
          [wide, foot],
          [neck, on(-3)],
          [neck, top],
        ],
        { corner: 1.2, pane: true }
      );
      pen.stroke([
        [0, foot],
        [0, on(9.25)],
      ]);
      break;
    }
    case "archive": {
      const x = on(9);
      const top = on(-8);
      const lid = on(-3.25);
      const inner = on(7.25);
      const low = on(8);
      pen.frame(-x, top, x, lid, 1.4);
      pen.stroke(
        [
          [-inner, lid],
          [-inner, low],
          [inner, low],
          [inner, lid],
        ],
        { corner, pane: true }
      );
      pen.stroke([
        [-on(2.5), on(1.75)],
        [on(2.5), on(1.75)],
      ]);
      break;
    }
    case "moon": {
      pen.path(true, (p) => {
        p.move(-0.9, -8.7);
        p.arc(-0.2, 0.2, 8.9, -94.5, -355.5);
        p.arc(4.1, -4.1, 6.8, 47.3, 222.7);
        p.close();
      });
      break;
    }
    case "bell": {
      const low = on(5);
      const wide = on(7.75);
      pen.path(true, (p) => {
        p.move(-wide, low);
        p.curve(-6.2, 3.2, -5.9, 1.2, -5.9, -2);
        p.curve(-5.9, -6, -3.4, -8.75, 0, -8.75);
        p.curve(3.4, -8.75, 5.9, -6, 5.9, -2);
        p.curve(5.9, 1.2, 6.2, 3.2, wide, low);
        p.close();
      });
      pen.arc(0, 6.3, 2.7, 25, 155);
      break;
    }
    case "speak": {
      pen.stroke(
        [
          [on(-9), on(-2.75)],
          [-5.4, on(-2.75)],
          [on(-0.75), on(-6.75)],
          [on(-0.75), on(6.75)],
          [-5.4, on(2.75)],
          [on(-9), on(2.75)],
        ],
        { corner: 1.1, closed: true, pane: true }
      );
      pen.arc(-0.75, 0, on(5.25), -38, 38);
      pen.arc(-0.75, 0, on(9.5), -42, 42);
      break;
    }
    case "play": {
      pen.fill(
        [
          [-6.25, -9.25],
          [9.5, 0],
          [-6.25, 9.25],
        ],
        2
      );
      break;
    }
    case "pause": {
      const inner = pen.edge(2);
      const outer = pen.edge(6.5);
      const y = pen.edge(7.75);
      pen.block(-outer, -y, -inner, y, 1.6);
      pen.block(inner, -y, outer, y, 1.6);
      break;
    }
    case "expand":
    case "shrink": {
      const far = on(8.25);
      const near = on(1.75);
      const h = on(5.25);
      for (const side of [-1, 1]) {
        const tip = icon === "expand" ? far : near;
        const tail = icon === "expand" ? near : far;
        const back = icon === "expand" ? -h : h;
        pen.stroke([
          [tip * side, -tip * side],
          [tail * side, -tail * side],
        ]);
        pen.stroke([
          [(tip + back) * side, -tip * side],
          [tip * side, -tip * side],
          [tip * side, -(tip + back) * side],
        ]);
      }
      break;
    }
    case "point": {
      pen.stroke(
        [
          [-8.25, -8.25],
          [8.75, -2],
          [1.4, 1.4],
          [-2, 8.75],
        ],
        { corner: 1.3, closed: true, pane: true }
      );
      break;
    }
    case "sling": {
      const out = on(8.75);
      const top = on(-8.75);
      const low = on(8.5);
      const head = on(3);
      pen.path((p) => {
        p.move(-8, top);
        p.curve(-10, 0, -8, low, -1.5, low);
        p.curve(4, low, 3.5, -3.5, out, top);
      });
      pen.stroke([
        [head, top],
        [out, top],
        [out, -head],
      ]);
      pen.dot(-2.5, 0.75, 5.25);
      break;
    }
    case "quote": {
      for (const x of [on(-8.5), on(1.25)]) {
        pen.shape((p) => {
          p.move(x + 7.25, -3.2);
          p.curve(x + 7.25, 2.2, x + 5.2, 5.9, x + 1.5, 7.1);
          p.curve(x + 0.5, 7.4, x - 0.1, 6.2, x + 0.7, 5.6);
          p.curve(x + 2.3, 4.4, x + 3.2, 2.9, x + 3.4, 1.1);
          p.curve(x + 1.4, 1.1, x, -0.5, x, -2.9);
          p.curve(x, -5.3, x + 1.6, -6.9, x + 3.7, -6.9);
          p.curve(x + 5.9, -6.9, x + 7.25, -5.4, x + 7.25, -3.2);
          p.close();
        });
      }
      break;
    }
    case "sidebar":
    case "panel": {
      const x = on(9);
      const y = on(7);
      const wall = on(3) * (icon === "sidebar" ? -1 : 1);
      pen.frame(-x, -y, x, y, corner);
      pen.stroke([
        [wall, -y],
        [wall, y],
      ]);
      break;
    }
    case "drawer": {
      const x = on(9);
      const y = on(7);
      const wall = on(2.25);
      pen.frame(-x, -y, x, y, corner);
      pen.stroke([
        [-x, wall],
        [x, wall],
      ]);
      break;
    }
    case "phone": {
      const x = on(5.5);
      const y = on(9);
      pen.frame(-x, -y, x, y, corner);
      pen.stroke([
        [-on(1.25), on(5.25)],
        [on(1.25), on(5.25)],
      ]);
      break;
    }
    case "cloud": {
      pen.path(true, (p) => {
        p.move(-5, 6);
        p.curve(-11, 6, -12, -2, -6, -3);
        p.curve(-4, -10, 6, -9, 6, -2);
        p.curve(11, -2, 12, 6, 6, 6);
        p.line(-5, 6);
      });
      break;
    }
    case "mac": {
      const x = on(7.25);
      const foot = on(6.75);
      const wide = on(9.5);
      pen.frame(-x, on(-7.25), x, on(3), 2.4);
      pen.stroke([
        [-wide, foot],
        [wide, foot],
      ]);
      break;
    }
    case "pc": {
      const edge = on(9);
      const stand = on(8);
      const bottom = on(4);
      pen.frame(-edge, on(-7), edge, bottom, 2.2);
      pen.stroke([
        [on(0), bottom],
        [on(0), stand],
      ]);
      pen.stroke([
        [on(-4), stand],
        [on(4), stand],
      ]);
      break;
    }
    case "eye":
    case "preview":
    case "eyeOff": {
      pen.path(true, (p) => {
        p.move(-9.6, 0);
        p.curve(-7.4, -4.4, -4, -6.6, 0, -6.6);
        p.curve(4, -6.6, 7.4, -4.4, 9.6, 0);
        p.curve(7.4, 4.4, 4, 6.6, 0, 6.6);
        p.curve(-4, 6.6, -7.4, 4.4, -9.6, 0);
        p.close();
      });
      pen.ring(0, 0, on(2.75), false);
      if (icon === "eyeOff") {
        pen.stroke([
          [-8, 8],
          [8, -8],
        ]);
      }
      break;
    }
    case "key": {
      const r = on(4.5);
      const c = on(-4.25);
      pen.ring(c, -c, r);
      pen.stroke(
        [
          [c + r * 0.7071, -c - r * 0.7071],
          [8.75, -8.75],
          [10.1, -7.4],
        ],
        { corner: 0 }
      );
      pen.stroke([
        [4.2, -4.2],
        [6.8, -1.6],
      ]);
      break;
    }
    case "lock": {
      const x = on(7.25);
      const top = on(-1.25);
      const low = on(9);
      const bow = on(4.25);
      const high = on(-4.75);
      pen.frame(-x, top, x, low, corner);
      pen.path((p) => {
        p.move(-bow, top);
        p.line(-bow, high);
        p.arc(0, high, bow, 180, 360);
        p.line(bow, top);
      });
      break;
    }
    case "link": {
      for (const side of [-1, 1]) {
        pen.path((p) => {
          const lean = (u: number, v: number): [number, number] => [
            (u - v) * 0.7071 * side,
            (u + v) * 0.7071 * side,
          ];
          const r = 4.5;
          const turn = side > 0 ? 45 : 225;
          const near = lean(0, -2.3);
          const far = lean(0, -5.9);
          const start = lean(-r, -4.6);
          p.move(start[0], start[1]);
          p.arc(far[0], far[1], r, turn + 180, turn + 360);
          p.arc(near[0], near[1], r, turn, turn + 98);
        });
      }
      break;
    }
    case "clock": {
      pen.ring(0, 0, on(9));
      pen.stroke([
        [0, on(-5)],
        [0, 0],
        [on(3.75), on(2.25)],
      ]);
      break;
    }

    // MARK: Pages beside a conversation
    case "changes": {
      const x = on(7.25);
      const y = on(9);
      const arm = on(2.75);
      const plus = on(-2.5);
      const minus = on(4.5);
      pen.frame(-x, -y, x, y, corner);
      pen.stroke([
        [-arm, plus],
        [arm, plus],
      ]);
      pen.stroke([
        [0, plus - arm],
        [0, plus + arm],
      ]);
      pen.stroke([
        [-arm, minus],
        [arm, minus],
      ]);
      break;
    }
    case "checks": {
      pen.ring(0, 0, on(9));
      pen.stroke([
        [-4.25, 0.4],
        [-1.25, 3.4],
        [4.5, -2.85],
      ]);
      break;
    }
    case "folder": {
      const x = on(9);
      const top = on(-7);
      const fold = on(-3.75);
      const low = on(7.25);
      pen.stroke(
        [
          [-x, top],
          [-2.6, top],
          [0.2, fold],
          [x, fold],
          [x, low],
          [-x, low],
        ],
        { corner: 2.4, closed: true, pane: true }
      );
      break;
    }
    case "file":
    case "document": {
      const x = on(6.75);
      const y = on(9);
      const fold = on(1.25);
      const step = x - on(1.25);
      pen.stroke(
        [
          [-x, -y],
          [fold, -y],
          [x, step - y],
          [x, y],
          [-x, y],
        ],
        { corner: 2.4, closed: true, pane: true }
      );
      pen.stroke([
        [fold, -y],
        [fold, step - y],
        [x, step - y],
      ]);
      if (icon === "document") {
        const half = on(2.75);
        const first = on(1);
        const gap = pen.clear(4);
        pen.stroke([
          [-half, first],
          [half, first],
        ]);
        pen.stroke([
          [-half, first + gap],
          [on(0.5), first + gap],
        ]);
      }
      break;
    }
    case "table": {
      const x = on(9);
      const y = on(7.5);
      const row = on(-2.75);
      const column = on(-2.75);
      pen.frame(-x, -y, x, y, corner);
      pen.stroke([
        [-x, row],
        [x, row],
      ]);
      pen.stroke([
        [column, -y],
        [column, y],
      ]);
      break;
    }
    case "slides": {
      const x = on(9);
      const top = on(-8.75);
      const low = on(3.75);
      const foot = on(9);
      pen.frame(-x, top, x, low, corner);
      pen.stroke([
        [on(-2), low],
        [on(-4.75), foot],
      ]);
      pen.stroke([
        [on(2), low],
        [on(4.75), foot],
      ]);
      pen.stroke([
        [-4.5, on(-0.25)],
        [-1.25, -3.75],
        [1.25, -1.75],
        [4.5, on(-5)],
      ]);
      break;
    }
    case "terminal": {
      const x = on(9);
      const y = on(7.25);
      const h = on(2.75);
      const low = on(3);
      pen.frame(-x, -y, x, y, corner);
      pen.stroke([
        [on(-4.75), on(-3)],
        [on(-4.75) + h, on(-3) + h],
        [on(-4.75), on(-3) + 2 * h],
      ]);
      pen.stroke([
        [on(1), low],
        [on(4.75), low],
      ]);
      break;
    }
    case "plan": {
      const ys = [on(-6.25), 0, on(6.25)];
      ys.forEach((y, index) => {
        pen.dot(on(-7.5), y, 3.2);
        pen.stroke([
          [on(-2.25), y],
          [on(index === 2 ? 5 : 9), y],
        ]);
      });
      break;
    }
    case "browser": {
      const r = on(9);
      pen.ring(0, 0, r);
      pen.stroke([
        [-r, 0],
        [r, 0],
      ]);
      pen.path((p) => {
        const w = 5.4;
        p.move(0, -r);
        p.curve(w, -r * 0.45, w, r * 0.45, 0, r);
        p.curve(-w, r * 0.45, -w, -r * 0.45, 0, -r);
        p.close();
      });
      break;
    }
    case "branch": {
      const x = on(5.75);
      const r = on(2.75);
      const y = on(6.25);
      pen.ring(-x, -y, r);
      pen.ring(-x, y, r);
      pen.ring(x, -y, r);
      pen.stroke([
        [-x, r - y],
        [-x, y - r],
      ]);
      pen.path((p) => {
        p.move(x, r - y);
        p.curve(x, 0.9, 2.2, 2, -x, 2);
      });
      break;
    }
    case "info": {
      pen.ring(0, 0, on(9));
      pen.dot(0, on(-4.25), 1.6);
      pen.stroke([
        [0, on(-0.5)],
        [0, on(4.75)],
      ]);
      break;
    }
    case "talk":
    case "ask": {
      const x = on(9);
      const top = on(-8.75);
      const low = on(5.75);
      const tip = on(9.25);
      pen.path(true, (p) => {
        const r = corner + 0.5;
        p.move(0, top);
        p.corner(x, top, x, 0, r);
        p.corner(x, low, 0, low, r);
        p.line(-0.75, low);
        p.corner(-5, tip, -5, low, 0.8);
        p.line(-5, low);
        p.corner(-x, low, -x, 0, r);
        p.corner(-x, top, 0, top, r);
        p.close();
      });
      if (icon === "ask") {
        const r = pen.clear(2.25, 1);
        const y = on(-3.25);
        pen.path((p) => {
          p.arc(0, y, r, 180, 385);
          p.curve(r * 0.72, y + r * 0.9, 0, y + r * 0.75, 0, y + r * 1.45);
        });
        pen.dot(0, on(2.75), 1);
      }
      break;
    }
    case "bookmark": {
      const x = on(6);
      const top = on(-9);
      const low = on(9);
      const notch = 4.25;
      pen.stroke(
        [
          [-x, top],
          [x, top],
          [x, low],
          [0, notch],
          [-x, low],
        ],
        { corner: 1.6, closed: true, pane: true }
      );
      break;
    }
    case "clash": {
      const h = on(4);
      const tip = pen.clear(1.75);
      for (const side of [-1, 1]) {
        pen.stroke([
          [on(9.25) * side, 0],
          [tip * side, 0],
        ]);
        pen.stroke([
          [(tip + h) * side, -h],
          [tip * side, 0],
          [(tip + h) * side, h],
        ]);
      }
      break;
    }
    case "request": {
      const x = on(6.25);
      const y = on(6.25);
      const r = on(2.75);
      const h = on(3);
      pen.ring(-x, -y, r);
      pen.ring(-x, y, r);
      pen.ring(x, y, r);
      pen.stroke([
        [-x, r - y],
        [-x, y - r],
      ]);
      pen.stroke(
        [
          [x, y - r],
          [x, -y],
          [on(0.5), -y],
        ],
        { corner }
      );
      pen.stroke([
        [on(0.5) + h, -y - h],
        [on(0.5), -y],
        [on(0.5) + h, h - y],
      ]);
      break;
    }
    case "race": {
      const x = on(-7);
      const top = on(-8.25);
      const low = on(3);
      const end = on(8.25);
      pen.stroke([
        [x, on(9.25)],
        [x, top],
      ]);
      pen.stroke(
        [
          [x, top],
          [end, top],
          [end - 3.75, (top + low) / 2],
          [end, low],
          [x, low],
        ],
        { corner: 0.8, pane: true }
      );
      break;
    }
    case "tasks": {
      for (const y of [on(-5.25), on(5.25)]) {
        pen.stroke([
          [-9.25, y + 0.25],
          [-7, y + 2.5],
          [-3, y - 2.25],
        ]);
        pen.stroke([
          [on(1), y],
          [on(9), y],
        ]);
      }
      break;
    }
    case "home": {
      const x = on(7.25);
      const low = on(8.75);
      const eave = -1.6;
      pen.stroke(
        [
          [-9.5, 0.2],
          [0, on(-8.75)],
          [9.5, 0.2],
        ],
        { corner: 1.2 }
      );
      pen.stroke(
        [
          [-x, eave],
          [-x, low],
          [x, low],
          [x, eave],
        ],
        { corner }
      );
      pen.stroke([
        [-on(2.25), low],
        [-on(2.25), on(3.25)],
        [on(2.25), on(3.25)],
        [on(2.25), low],
      ]);
      break;
    }
  }
}
