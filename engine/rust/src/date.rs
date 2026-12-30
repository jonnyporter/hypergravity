//! Moments as seconds since 1970, written the way the helper reads them: `2026-03-01T12:30:00Z`.

use serde::{de, Deserialize, Deserializer, Serialize, Serializer};
use std::time::{SystemTime, UNIX_EPOCH};

#[derive(Debug, Clone, Copy, PartialEq, PartialOrd, Default)]
pub struct Date(pub f64);

impl Date {
    pub fn now() -> Date {
        SystemTime::now().into()
    }

    pub fn seconds_since(self, earlier: Date) -> f64 {
        self.0 - earlier.0
    }

    pub fn iso(self) -> String {
        let (year, month, day, hour, minute, second) = parts(self.0.floor() as i64);
        format!("{year:04}-{month:02}-{day:02}T{hour:02}:{minute:02}:{second:02}Z")
    }

    /// With millionths of a second, to tell two programs with the same number apart.
    pub fn iso_exact(micros: i64) -> String {
        let (year, month, day, hour, minute, second) = parts(micros.div_euclid(1_000_000));
        format!("{year:04}-{month:02}-{day:02}T{hour:02}:{minute:02}:{second:02}.{:06}Z", micros.rem_euclid(1_000_000))
    }

    /// Reads `2026-03-01T12:30:00Z`, with a fraction or an offset if there is one.
    pub fn from_iso(text: &str) -> Option<Date> {
        let bytes = text.as_bytes();
        if bytes.len() < 20 || bytes[4] != b'-' || bytes[7] != b'-' || !matches!(bytes[10], b'T' | b' ') || bytes[13] != b':' || bytes[16] != b':' {
            return None;
        }
        let number = |range: std::ops::Range<usize>| text.get(range)?.parse::<i64>().ok();
        let days = days(number(0..4)?, number(5..7)?, number(8..10)?);
        let whole = days * 86_400 + number(11..13)? * 3600 + number(14..16)? * 60 + number(17..19)?;
        let rest = &text[19..];
        let end = rest.find(['Z', '+', '-'])?;
        let fraction = if end == 0 { 0.0 } else { format!("0{}", &rest[..end]).parse::<f64>().ok()? };
        let offset = match &rest[end..] {
            "Z" => 0,
            zone => {
                let digits: String = zone[1..].chars().filter(char::is_ascii_digit).collect();
                let minutes = digits.get(0..2)?.parse::<i64>().ok()? * 60 + digits.get(2..4)?.parse::<i64>().ok()?;
                if zone.starts_with('-') { -minutes } else { minutes }
            }
        };
        Some(Date((whole - offset * 60) as f64 + fraction))
    }
}

impl From<SystemTime> for Date {
    fn from(time: SystemTime) -> Date {
        match time.duration_since(UNIX_EPOCH) {
            Ok(since) => Date(since.as_secs_f64()),
            Err(before) => Date(-before.duration().as_secs_f64()),
        }
    }
}

fn days(year: i64, month: i64, day: i64) -> i64 {
    let year = if month <= 2 { year - 1 } else { year };
    let era = year.div_euclid(400);
    let of_era = year - era * 400;
    let of_year = (153 * (month + if month > 2 { -3 } else { 9 }) + 2) / 5 + day - 1;
    era * 146_097 + of_era * 365 + of_era / 4 - of_era / 100 + of_year - 719_468
}

fn parts(seconds: i64) -> (i64, i64, i64, i64, i64, i64) {
    let (days, left) = (seconds.div_euclid(86_400) + 719_468, seconds.rem_euclid(86_400));
    let era = days.div_euclid(146_097);
    let of_era = days - era * 146_097;
    let year_of_era = (of_era - of_era / 1460 + of_era / 36_524 - of_era / 146_096) / 365;
    let of_year = of_era - (365 * year_of_era + year_of_era / 4 - year_of_era / 100);
    let shifted = (5 * of_year + 2) / 153;
    let day = of_year - (153 * shifted + 2) / 5 + 1;
    let month = if shifted < 10 { shifted + 3 } else { shifted - 9 };
    let year = year_of_era + era * 400 + i64::from(month <= 2);
    (year, month, day, left / 3600, left / 60 % 60, left % 60)
}

impl Serialize for Date {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.serialize_str(&self.iso())
    }
}

impl<'de> Deserialize<'de> for Date {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Date, D::Error> {
        let text = String::deserialize(deserializer)?;
        Date::from_iso(&text).ok_or_else(|| de::Error::custom("not a date"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dates_read_as_they_were_written() {
        for (seconds, text) in [(0, "1970-01-01T00:00:00Z"), (951_782_400, "2000-02-29T00:00:00Z"), (1_798_502_399, "2026-12-28T23:59:59Z"), (-1, "1969-12-31T23:59:59Z")] {
            assert_eq!(Date(seconds as f64).iso(), text);
            assert_eq!(Date::from_iso(text), Some(Date(seconds as f64)));
        }
        assert_eq!(Date::from_iso("2026-12-28T12:00:00+02:00"), Date::from_iso("2026-12-28T10:00:00Z"));
        assert_eq!(Date::from_iso("1970-01-01T00:00:01.5Z"), Some(Date(1.5)));
        assert_eq!(Date::iso_exact(1_500_000), "1970-01-01T00:00:01.500000Z");
        assert_eq!(Date::from_iso("yesterday, at some time"), None);
    }
}
