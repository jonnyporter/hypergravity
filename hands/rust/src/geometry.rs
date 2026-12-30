//! Places on the screen and in a window, counted from the top left.

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Point {
    pub x: f64,
    pub y: f64,
}

impl Point {
    pub fn new(x: f64, y: f64) -> Self {
        Point { x, y }
    }

    pub fn distance(self, other: Point) -> f64 {
        (self.x - other.x).hypot(self.y - other.y)
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Rect {
    pub x: f64,
    pub y: f64,
    pub width: f64,
    pub height: f64,
}

impl Default for Rect {
    fn default() -> Self {
        Rect::ZERO
    }
}

impl Rect {
    pub const ZERO: Rect = Rect { x: 0.0, y: 0.0, width: 0.0, height: 0.0 };
    /// No place at all. An intersection of two places that do not touch is this.
    pub const NULL: Rect = Rect { x: f64::INFINITY, y: f64::INFINITY, width: 0.0, height: 0.0 };

    pub fn new(x: f64, y: f64, width: f64, height: f64) -> Self {
        Rect { x, y, width, height }
    }

    pub fn from_edges(left: f64, top: f64, right: f64, bottom: f64) -> Self {
        Rect { x: left, y: top, width: right - left, height: bottom - top }
    }

    pub fn is_null(self) -> bool {
        self.x.is_infinite() || self.y.is_infinite()
    }

    pub fn right(self) -> f64 {
        self.x + self.width
    }

    pub fn bottom(self) -> f64 {
        self.y + self.height
    }

    pub fn middle(self) -> Point {
        Point::new(self.x + self.width / 2.0, self.y + self.height / 2.0)
    }

    pub fn area(self) -> f64 {
        self.width * self.height
    }

    pub fn contains(self, point: Point) -> bool {
        !self.is_null() && point.x >= self.x && point.x < self.right() && point.y >= self.y && point.y < self.bottom()
    }

    pub fn holds(self, other: Rect) -> bool {
        !self.is_null()
            && !other.is_null()
            && other.x >= self.x
            && other.y >= self.y
            && other.right() <= self.right()
            && other.bottom() <= self.bottom()
    }

    pub fn intersection(self, other: Rect) -> Rect {
        if self.is_null() || other.is_null() {
            return Rect::NULL;
        }
        let (left, top) = (self.x.max(other.x), self.y.max(other.y));
        let (right, bottom) = (self.right().min(other.right()), self.bottom().min(other.bottom()));
        if right < left || bottom < top {
            Rect::NULL
        } else {
            Rect::from_edges(left, top, right, bottom)
        }
    }

    pub fn intersects(self, other: Rect) -> bool {
        let part = self.intersection(other);
        !part.is_null() && part.width > 0.0 && part.height > 0.0
    }

    pub fn union(self, other: Rect) -> Rect {
        if self.is_null() {
            return other;
        }
        if other.is_null() {
            return self;
        }
        Rect::from_edges(
            self.x.min(other.x),
            self.y.min(other.y),
            self.right().max(other.right()),
            self.bottom().max(other.bottom()),
        )
    }

    pub fn offset(self, x: f64, y: f64) -> Rect {
        Rect { x: self.x + x, y: self.y + y, ..self }
    }

    /// Smaller on every side by so much, or larger when it is negative.
    pub fn inset(self, x: f64, y: f64) -> Rect {
        Rect { x: self.x + x, y: self.y + y, width: self.width - 2.0 * x, height: self.height - 2.0 * y }
    }

    pub fn scaled(self, by: f64) -> Rect {
        if self.is_null() {
            return self;
        }
        Rect { x: self.x * by, y: self.y * by, width: self.width * by, height: self.height * by }
    }

    /// The smallest place with whole numbers that holds this one.
    pub fn whole(self) -> Rect {
        Rect::from_edges(self.x.floor(), self.y.floor(), self.right().ceil(), self.bottom().ceil())
    }

    /// Whether something of it can be seen.
    pub fn is_seen(self) -> bool {
        !self.is_null() && self.width >= 2.0 && self.height >= 2.0
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn places_that_do_not_touch_have_nothing_in_common() {
        let one = Rect::new(0.0, 0.0, 10.0, 10.0);
        assert!(one.intersection(Rect::new(20.0, 0.0, 5.0, 5.0)).is_null());
        assert!(!one.intersects(Rect::new(10.0, 0.0, 5.0, 5.0)));
        assert_eq!(one.intersection(Rect::new(5.0, 5.0, 10.0, 10.0)), Rect::new(5.0, 5.0, 5.0, 5.0));
        assert_eq!(one.union(Rect::NULL), one);
        assert!(!Rect::NULL.contains(Point::default()));
    }
}
