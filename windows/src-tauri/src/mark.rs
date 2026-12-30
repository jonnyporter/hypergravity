//! The mark in the system tray: the tilted black hole of `MenuBarMark` in `MenuBarPanel.swift`,
//! drawn at the size that the taskbar asks for, so that it is crisp at every scale.

use std::sync::OnceLock;
use tauri::image::Image;

type Point = (f32, f32);

/// The drawing is 24 × 18 with its center here, and y goes up.
const CENTER: Point = (12.0, 9.0);
const HOLE: f32 = 3.7;
/// What fits into the square icon from its center to its edge.
const REACH: f32 = 11.4;

fn cubic(from: Point, a: Point, b: Point, to: Point, out: &mut Vec<Point>) {
    for step in 1..=24 {
        let t = step as f32 / 24.0;
        let u = 1.0 - t;
        let (p, q, r, s) = (u * u * u, 3.0 * u * u * t, 3.0 * u * t * t, t * t * t);
        out.push((
            p * from.0 + q * a.0 + r * b.0 + s * to.0,
            p * from.1 + q * a.1 + r * b.1 + s * to.1,
        ));
    }
}

/// The accretion disk that sweeps across the front.
fn disk() -> &'static [Point] {
    static DISK: OnceLock<Vec<Point>> = OnceLock::new();
    DISK.get_or_init(|| {
        let mut path = vec![(-10.9, 0.15)];
        cubic((-10.9, 0.15), (-7.2, -0.95), (-3.4, -1.55), (0.0, -1.55), &mut path);
        cubic((0.0, -1.55), (3.4, -1.55), (7.2, -0.95), (10.9, 0.15), &mut path);
        cubic((10.9, 0.15), (6.8, 0.05), (3.2, 0.15), (0.0, 0.15), &mut path);
        cubic((0.0, 0.15), (-3.2, 0.15), (-6.8, 0.05), (-10.9, 0.15), &mut path);
        path
    })
}

/// The middle of the thin gap between the disk and what lies behind it.
fn gap() -> &'static [Point] {
    static GAP: OnceLock<Vec<Point>> = OnceLock::new();
    GAP.get_or_init(|| {
        (0..=32)
            .map(|step| {
                let t = step as f32 / 32.0;
                let u = 1.0 - t;
                (
                    -10.8 * u * u + 10.8 * t * t,
                    0.15 * u * u + 2.0 * u * t * -1.85 + 0.15 * t * t,
                )
            })
            .collect()
    })
}

fn in_ellipse(p: Point, x: f32, y: f32, width: f32, height: f32) -> bool {
    let (rx, ry) = (width / 2.0, height / 2.0);
    let (dx, dy) = ((p.0 - x - rx) / rx, (p.1 - y - ry) / ry);
    dx * dx + dy * dy <= 1.0
}

fn in_polygon(p: Point, path: &[Point]) -> bool {
    let mut inside = false;
    let mut last = path[path.len() - 1];
    for &next in path {
        if (next.1 > p.1) != (last.1 > p.1)
            && p.0 < (last.0 - next.0) * (p.1 - next.1) / (last.1 - next.1) + next.0
        {
            inside = !inside;
        }
        last = next;
    }
    inside
}

fn is_near(p: Point, line: &[Point], reach: f32) -> bool {
    line.windows(2).any(|pair| {
        let (a, b) = (pair[0], pair[1]);
        let (dx, dy) = (b.0 - a.0, b.1 - a.1);
        let t = (((p.0 - a.0) * dx + (p.1 - a.1) * dy) / (dx * dx + dy * dy)).clamp(0.0, 1.0);
        let (x, y) = (p.0 - a.0 - t * dx, p.1 - a.1 - t * dy);
        x * x + y * y <= reach * reach
    })
}

fn is_ink(place: Point, waits: bool) -> bool {
    if waits {
        if in_ellipse(place, 18.5, 13.1, 3.6, 3.6) {
            return true;
        }
        if in_ellipse(place, 17.6, 12.2, 5.4, 5.4) {
            return false;
        }
    }
    // The drawing is tilted by -9 degrees, so the point turns the other way.
    let (sin, cos) = 9f32.to_radians().sin_cos();
    let (x, y) = (place.0 - CENTER.0, place.1 - CENTER.1);
    let p = (x * cos - y * sin, x * sin + y * cos);
    if in_polygon(p, disk()) {
        return true;
    }
    let is_halo = in_ellipse(p, -5.4, -4.1, 10.8, 10.2) || in_ellipse(p, -4.85, -5.3, 9.7, 9.2);
    is_halo && p.0 * p.0 + p.1 * p.1 > HOLE * HOLE && !is_near(p, gap(), 1.3)
}

/// A square picture of the mark in one color.
pub fn tray_mark(side: u32, waits: bool, is_white: bool) -> Image<'static> {
    const SAMPLES: u32 = 5;
    let ink = if is_white { 255 } else { 0 };
    let unit = 2.0 * REACH / side as f32;
    let mut pixels = Vec::with_capacity((side * side * 4) as usize);
    for row in 0..side {
        for column in 0..side {
            let mut hits = 0;
            for step in 0..SAMPLES * SAMPLES {
                let x = column as f32 + ((step % SAMPLES) as f32 + 0.5) / SAMPLES as f32;
                let y = row as f32 + ((step / SAMPLES) as f32 + 0.5) / SAMPLES as f32;
                let place = (CENTER.0 - REACH + x * unit, CENTER.1 + REACH - y * unit);
                hits += u32::from(is_ink(place, waits));
            }
            let alpha = (hits * 255 / (SAMPLES * SAMPLES)) as u8;
            pixels.extend_from_slice(&[ink, ink, ink, alpha]);
        }
    }
    Image::new_owned(pixels, side, side)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn alpha(mark: &Image<'_>, x: u32, y: u32) -> u8 {
        mark.rgba()[((y * mark.width() + x) * 4 + 3) as usize]
    }

    #[test]
    fn the_center_is_open_and_the_ring_is_not() {
        let mark = tray_mark(64, false, true);
        assert_eq!(alpha(&mark, 32, 28), 0);
        assert_eq!(alpha(&mark, 32, 19), 255);
        assert_eq!(alpha(&mark, 0, 0), 0);
    }

    #[test]
    fn a_dot_joins_when_something_waits() {
        // The dot is at (20.3, 14.9) of the drawing.
        let (x, y) = (((20.3 - 12.0 + REACH) * 64.0 / (2.0 * REACH)) as u32, ((9.0 + REACH - 14.9) * 64.0 / (2.0 * REACH)) as u32);
        assert_eq!(alpha(&tray_mark(64, false, true), x, y), 0);
        assert_eq!(alpha(&tray_mark(64, true, true), x, y), 255);
    }
}
