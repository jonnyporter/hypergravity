//! A picture in memory, and what can be seen in it without knowing what it shows.

use crate::geometry::Rect;

/// Four bytes for each point: blue, green, red, and one that says nothing.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Picture {
    pub width: usize,
    pub height: usize,
    pub points: Vec<u8>,
}

impl Picture {
    pub fn new(width: usize, height: usize) -> Picture {
        Picture { width, height, points: vec![0; width * height * 4] }
    }

    pub fn at(&self, x: usize, y: usize) -> [u8; 3] {
        let place = (y * self.width + x) * 4;
        [self.points[place], self.points[place + 1], self.points[place + 2]]
    }

    /// Fills a place with one color, as far as it lies in the picture.
    pub fn fill(&mut self, place: Rect, color: [u8; 3]) {
        let place = place.whole().intersection(Rect::new(0.0, 0.0, self.width as f64, self.height as f64));
        if place.is_null() {
            return;
        }
        for y in place.y as usize..place.bottom() as usize {
            for x in place.x as usize..place.right() as usize {
                let at = (y * self.width + x) * 4;
                self.points[at..at + 3].copy_from_slice(&color);
            }
        }
    }

    /// Blacks out places in the window. With a margin, because letters may stand over the edge.
    pub fn hide(&mut self, places: &[Rect], scale: f64) {
        for place in places {
            self.fill(place.inset(-4.0, -4.0).scaled(scale), [0, 0, 0]);
        }
    }

    /// Puts another picture over this one, with its corner at this place.
    pub fn put(&mut self, other: &Picture, x: i64, y: i64) {
        for row in 0..other.height as i64 {
            let (from, to) = ((-x).clamp(0, other.width as i64), (self.width as i64 - x).clamp(0, other.width as i64));
            if from >= to || !(0..self.height as i64).contains(&(y + row)) {
                continue;
            }
            let start = (((y + row) * self.width as i64 + x + from) * 4) as usize;
            let line = &other.points[(row as usize * other.width + from as usize) * 4..(row as usize * other.width + to as usize) * 4];
            self.points[start..start + line.len()].copy_from_slice(line);
        }
    }

    pub fn part(&self, part: Rect) -> Picture {
        let part = part.whole().intersection(Rect::new(0.0, 0.0, self.width as f64, self.height as f64));
        if part.is_null() {
            return Picture::new(0, 0);
        }
        let (left, top, width, height) = (part.x as usize, part.y as usize, part.width as usize, part.height as usize);
        let mut points = Vec::with_capacity(width * height * 4);
        for y in top..top + height {
            let from = (y * self.width + left) * 4;
            points.extend_from_slice(&self.points[from..from + width * 4]);
        }
        Picture { width, height, points }
    }

    /// Smaller, so that no side is longer than `most`. Every point is the average of those it stands for.
    pub fn shrunk(&self, most: usize) -> Picture {
        let longest = self.width.max(self.height);
        if longest <= most || longest == 0 {
            return self.clone();
        }
        let size = |side: usize| (side * most / longest).max(1);
        self.resized(size(self.width), size(self.height))
    }

    fn resized(&self, width: usize, height: usize) -> Picture {
        let mut small = Picture::new(width, height);
        let span = |place: usize, small: usize, large: usize| {
            let from = place * large / small;
            from..((place + 1) * large).div_ceil(small).min(large).max(from + 1)
        };
        for y in 0..height {
            let rows = span(y, height, self.height);
            for x in 0..width {
                let columns = span(x, width, self.width);
                let (mut sum, count) = ([0usize; 3], rows.len() * columns.len());
                for row in rows.clone() {
                    let from = (row * self.width + columns.start) * 4;
                    for point in self.points[from..from + columns.len() * 4].chunks_exact(4) {
                        (0..3).for_each(|color| sum[color] += usize::from(point[color]));
                    }
                }
                let at = (y * width + x) * 4;
                (0..3).for_each(|color| small.points[at + color] = (sum[color] / count) as u8);
            }
        }
        small
    }

    /// Points taken as they are, so that a thin line stays a line or goes.
    fn sampled(&self, width: usize, height: usize) -> Picture {
        let mut small = Picture::new(width, height);
        for y in 0..height {
            for x in 0..width {
                let from = (y * self.height / height * self.width + x * self.width / width) * 4;
                let at = (y * width + x) * 4;
                small.points[at..at + 4].copy_from_slice(&self.points[from..from + 4]);
            }
        }
        small
    }

    /// Whether something is drawn in it. The straight edge between two flat colors, as beside a page, is no drawing.
    pub fn is_drawn(&self) -> bool {
        const SIZE: usize = 64;
        if self.width == 0 || self.height == 0 {
            return true;
        }
        let small = self.sampled(SIZE, SIZE);
        let differ = |one: [u8; 3], other: [u8; 3]| one.iter().zip(other).any(|(one, other)| one.abs_diff(other) > 20);
        // Where the color changes from one point to the next, downwards and across.
        let limit = SIZE * 6 / 10;
        let mut count = 0;
        for line in 5..SIZE - 4 {
            let down = (4..SIZE - 4).filter(|place| differ(small.at(*place, line), small.at(*place, line - 1))).count();
            let across = (4..SIZE - 4).filter(|place| differ(small.at(line, *place), small.at(line - 1, *place))).count();
            count += [down, across].into_iter().filter(|changes| *changes < limit).sum::<usize>();
        }
        count > 12
    }

    /// Whether two pictures of the same window differ by more than a blinking cursor.
    pub fn is_different(&self, other: &Picture) -> bool {
        if (self.width, self.height) != (other.width, other.height) {
            return true;
        }
        let changed = self.points.chunks_exact(4).zip(other.points.chunks_exact(4));
        changed.filter(|(one, other)| (0..3).any(|color| one[color].abs_diff(other[color]) > 32)).take(41).count() > 40
    }
}

/// The largest part of a window that nothing was read in. A drawing, a map or a game says nothing about itself, and without
/// this a model would not know that there is something.
pub fn largest_blank(window: Rect, things: &[Rect], unit: f64) -> Option<Rect> {
    let cell = 12.0 * unit;
    let (columns, rows) = ((window.width / cell) as usize, (window.height / cell) as usize);
    if columns <= 6 || rows <= 6 || columns * rows >= 100_000 {
        return None;
    }
    let mut is_full = vec![false; columns * rows];
    // The bar with the title is no place to draw.
    is_full[..(columns * 3).min(columns * rows)].fill(true);
    for thing in things {
        let part = thing.intersection(window);
        if part.is_null() || part.width <= 0.0 || part.height <= 0.0 {
            continue;
        }
        let place = |edge: f64, most: usize| ((edge / cell).max(0.0) as usize).min(most - 1);
        let (left, right) = (place(part.x - window.x, columns), place(part.right() - window.x - 1.0, columns));
        let (top, bottom) = (place(part.y - window.y, rows), place(part.bottom() - window.y - 1.0, rows));
        for row in top..=bottom {
            is_full[row * columns + left..=row * columns + right].fill(true);
        }
    }

    // The largest rectangle of free cells: for each row, how far up every column is free.
    let mut heights = vec![0usize; columns + 1];
    let (mut most, mut best) = (0, (0, 0, 0, 0));
    for row in 0..rows {
        for column in 0..columns {
            heights[column] = if is_full[row * columns + column] { 0 } else { heights[column] + 1 };
        }
        let mut open: Vec<(usize, usize)> = Vec::new();
        for (column, height) in heights.iter().enumerate() {
            let mut start = column;
            while let Some((from, last)) = open.last().copied().filter(|(_, last)| last >= height) {
                open.pop();
                if last * (column - from) > most {
                    (most, best) = (last * (column - from), (from, row + 1 - last, column - from, last));
                }
                start = from;
            }
            open.push((start, *height));
        }
    }
    let (left, top, width, height) = best;
    let frame = Rect::new(window.x + left as f64 * cell, window.y + top as f64 * cell, width as f64 * cell, height as f64 * cell);
    let is_large = frame.width >= 96.0 * unit && frame.height >= 72.0 * unit && frame.area() >= window.area() * 0.12;
    is_large.then_some(frame)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn puts_one_over_the_other() {
        let mut below = Picture::new(4, 4);
        let mut above = Picture::new(3, 3);
        above.fill(Rect::new(0.0, 0.0, 3.0, 3.0), [9, 8, 7]);
        below.put(&above, 2, -1);
        assert_eq!([below.at(1, 0), below.at(2, 0), below.at(3, 1), below.at(3, 2)], [[0, 0, 0], [9, 8, 7], [9, 8, 7], [0, 0, 0]]);
        let before = below.clone();
        below.put(&above, 20, 20);
        below.put(&above, -20, 0);
        assert!(below == before);
    }

    const LIGHT: [u8; 3] = [230, 230, 230];

    fn picture(draw: impl FnOnce(&mut Picture)) -> Picture {
        let mut picture = Picture::new(96, 96);
        picture.fill(Rect::new(0.0, 0.0, 96.0, 96.0), LIGHT);
        draw(&mut picture);
        picture
    }

    #[test]
    fn finds_the_part_without_words() {
        let window = Rect::new(100.0, 100.0, 600.0, 400.0);
        let list = Rect::new(100.0, 100.0, 200.0, 400.0);
        let blank = largest_blank(window, &[list], 1.0).unwrap();
        assert!(blank.x >= 300.0 && blank.width >= 380.0 && blank.height >= 340.0, "{blank:?}");
        assert!(blank.y >= 136.0);
        assert_eq!(largest_blank(window, &[window], 1.0), None);
        let twice = largest_blank(window.scaled(2.0), &[list.scaled(2.0)], 2.0).unwrap();
        assert_eq!(twice, blank.scaled(2.0));
    }

    #[test]
    fn a_flat_part_is_no_drawing() {
        assert!(!picture(|_| {}).is_drawn());
        // Two flat colors side by side, as beside a page.
        assert!(!picture(|picture| picture.fill(Rect::new(0.0, 0.0, 40.0, 96.0), [40, 40, 40])).is_drawn());
        let squares = picture(|picture| {
            for x in [10.0, 40.0, 70.0] {
                picture.fill(Rect::new(x, 20.0, 16.0, 16.0), [200, 30, 30]);
            }
        });
        assert!(squares.is_drawn());
    }

    #[test]
    fn a_blinking_cursor_is_no_change() {
        let before = picture(|_| {});
        assert!(!before.is_different(&picture(|picture| picture.fill(Rect::new(10.0, 10.0, 2.0, 16.0), [0, 0, 0]))));
        assert!(before.is_different(&picture(|picture| picture.fill(Rect::new(10.0, 10.0, 20.0, 16.0), [0, 0, 0]))));
        assert!(before.is_different(&Picture::new(10, 10)));
    }

    #[test]
    fn hides_with_a_margin() {
        let mut picture = Picture::new(100, 180);
        picture.fill(Rect::new(0.0, 0.0, 100.0, 180.0), LIGHT);
        picture.hide(&[Rect::new(10.0, 10.0, 20.0, 10.0)], 2.0);
        for (x, y) in [(14, 14), (22, 22), (40, 30), (58, 38), (66, 46)] {
            assert_eq!(picture.at(x, y), [0, 0, 0], "{x} {y}");
        }
        for (x, y) in [(5, 5), (80, 30), (40, 60), (40, 170)] {
            assert_eq!(picture.at(x, y), LIGHT, "{x} {y}");
        }
    }

    #[test]
    fn a_smaller_picture_keeps_its_shape() {
        let small = Picture::new(1_000, 500).shrunk(200);
        assert_eq!((small.width, small.height), (200, 100));
        assert_eq!(picture(|_| {}).shrunk(48).at(20, 20), LIGHT);
        assert_eq!(picture(|_| {}).shrunk(200).width, 96);
        let part = picture(|picture| picture.fill(Rect::new(10.0, 20.0, 5.0, 5.0), [1, 2, 3])).part(Rect::new(10.0, 20.0, 5.0, 5.0));
        assert_eq!((part.width, part.height, part.at(4, 4)), (5, 5, [1, 2, 3]));
    }
}
