//! Text without what a formatter changes: spacing, line breaks, commas, semicolons and quote style.

use crate::git::diff;
use memchr::memmem;
use std::collections::{HashMap, HashSet};
use std::ops::{Range, RangeInclusive};
use std::sync::OnceLock;

pub fn line(text: &[u8]) -> Vec<u8> {
    text.iter().filter_map(|byte| reduce(*byte)).collect()
}

fn reduce(byte: u8) -> Option<u8> {
    match byte {
        b' ' | 0x09..=0x0D | b',' | b';' => None,
        b'\'' | b'`' => Some(b'"'),
        _ => Some(byte),
    }
}

/// Everything but the spacing. Two lines with the same letters say the same thing.
pub fn letters(text: &[u8]) -> Vec<u8> {
    text.iter().copied().filter(|byte| !matches!(byte, b' ' | 0x09..=0x0D)).collect()
}

fn is_word(byte: u8) -> bool {
    byte.is_ascii_alphanumeric() || byte == b'_' || byte >= 0x80
}

/// Blank lines and lone brackets say nothing about whether work arrived.
pub fn is_significant(line: &[u8]) -> bool {
    line.iter().any(|byte| is_word(*byte))
}

/// Lines that appear all over a program. They only count together with their neighbours.
pub fn is_generic(line: &[u8]) -> bool {
    static LINES: OnceLock<HashSet<Vec<u8>>> = OnceLock::new();
    let lines = LINES.get_or_init(|| {
        [
            "else", "else{", "}else{", "else:", "end", "endif", "#endif", "#else", "fi", "done", "do", "do{", "then", "try", "try{", "try:",
            "finally{", "finally:", "}finally{", "return", "return}", "returnnil", "returnnull", "returntrue", "returnfalse", "returnNone",
            "returnTrue", "returnFalse", "return0", "return1", "break", "continue", "pass", "default:", "begin", "{return}", "});", "})",
            "*/", "/*", "/**", "///", "//", "#", "\"\"\"",
        ]
        .iter()
        .map(|text| self::line(text.as_bytes()))
        .collect()
    });
    lines.contains(line)
}

/// Long enough to recognise somewhere else.
pub fn is_distinctive(line: &[u8]) -> bool {
    line.len() >= 8 && !is_generic(line)
}

pub fn words<'a>(lines: impl IntoIterator<Item = &'a str>) -> HashSet<String> {
    let parts = lines.into_iter().flat_map(|text| text.split(|sign: char| !(sign.is_alphanumeric() || sign == '_')));
    parts.filter(|word| !word.is_empty()).map(str::to_string).collect()
}

/// FNV-1a. Only used to look lines up, and a hit is checked against the text.
pub fn hash(line: &[u8]) -> u64 {
    line.iter().fold(0xcbf2_9ce4_8422_2325, |value, byte| (value ^ u64::from(*byte)).wrapping_mul(0x0000_0100_0000_01b3))
}

#[derive(Debug, Clone)]
pub struct FileLine {
    /// Its number in the file, beginning with 1.
    pub number: usize,
    /// Where it begins and ends among all bytes.
    start: usize,
    end: usize,
    /// The same for its letters.
    letters: Range<usize>,
    /// How far it is moved to the right.
    indent: usize,
    pub is_significant: bool,
}

/// Lines from the first to the last, by their index.
pub type Lines = RangeInclusive<usize>;

/// Text by its lines, in canonical form, and what stands where. Lines without any text are left out.
#[derive(Debug, Default)]
pub struct CanonicalFile {
    pub lines: Vec<FileLine>,
    counts: HashMap<Vec<u8>, usize>,
    bytes: Vec<u8>,
    letters: Vec<u8>,
    /// `is_edge[i]` is true when a line begins at `bytes[i]`. The end counts as well.
    is_edge: Vec<bool>,
    index_by_number: HashMap<usize, usize>,
}

impl CanonicalFile {
    pub fn read(data: &[u8]) -> CanonicalFile {
        let mut file = CanonicalFile::default();
        for (index, line) in data.split(|byte| *byte == b'\n').enumerate() {
            // The same form that a patch has when it is read.
            match std::str::from_utf8(line) {
                Ok(_) => file.add(line, index + 1),
                Err(_) => file.add(diff::text(line).as_bytes(), index + 1),
            }
        }
        file.is_edge.push(true);
        file
    }

    pub fn of_lines<'a>(lines: impl IntoIterator<Item = (usize, &'a str)>) -> CanonicalFile {
        let mut file = CanonicalFile::default();
        for (number, text) in lines {
            file.add(text.as_bytes(), number);
        }
        file.is_edge.push(true);
        file
    }

    fn add(&mut self, text: &[u8], number: usize) {
        let key = line(text);
        if key.is_empty() {
            return;
        }
        let indent = text.iter().map_while(|byte| match byte {
            b' ' => Some(1),
            b'\t' => Some(4),
            _ => None,
        });
        self.index_by_number.insert(number, self.lines.len());
        let first = self.letters.len();
        self.letters.extend(letters(text));
        self.lines.push(FileLine {
            number,
            start: self.bytes.len(),
            end: self.bytes.len() + key.len(),
            letters: first..self.letters.len(),
            indent: indent.sum(),
            is_significant: is_significant(&key),
        });
        self.bytes.extend_from_slice(&key);
        self.is_edge.push(true);
        self.is_edge.resize(self.bytes.len(), false);
        *self.counts.entry(key).or_default() += 1;
    }

    pub fn count(&self, line: &[u8]) -> usize {
        self.counts.get(line).copied().unwrap_or(0)
    }

    /// Every different line.
    pub fn keys(&self) -> impl Iterator<Item = &Vec<u8>> {
        self.counts.keys()
    }

    pub fn index_of(&self, number: usize) -> Option<usize> {
        self.index_by_number.get(&number).copied()
    }

    pub fn key(&self, index: usize) -> &[u8] {
        &self.bytes[self.lines[index].start..self.lines[index].end]
    }

    pub fn numbers_of(&self, key: &[u8]) -> Vec<usize> {
        if self.count(key) == 0 {
            return Vec::new();
        }
        (0..self.lines.len()).filter(|index| self.key(*index) == key).map(|index| self.lines[index].number).collect()
    }

    /// The lines from the first to the last of these numbers.
    pub fn range_of(&self, numbers: &[usize]) -> Option<Lines> {
        let (first, last) = (self.index_of(*numbers.first()?)?, self.index_of(*numbers.last()?)?);
        (first <= last).then_some(first..=last)
    }

    /// The nearest lines above and below that say something.
    pub fn neighbours(&self, index: usize) -> (Option<&[u8]>, Option<&[u8]>) {
        let above = self.lines[..index].iter().rposition(|line| line.is_significant);
        let below = self.lines[index + 1..].iter().position(|line| line.is_significant).map(|place| index + 1 + place);
        (above.map(|index| self.key(index)), below.map(|index| self.key(index)))
    }

    pub fn text(&self, range: &Lines) -> &[u8] {
        &self.bytes[self.lines[*range.start()].start..self.lines[*range.end()].end]
    }

    pub fn letters(&self, range: &Lines) -> &[u8] {
        &self.letters[self.lines[*range.start()].letters.start..self.lines[*range.end()].letters.end]
    }

    /// Whether these lines have a line of the work letter by letter. Where only the line breaks are others, a comma after the
    /// last entry of a list goes with them.
    pub fn has_letters(&self, line: &[u8], range: &Lines, is_wrapped: bool) -> bool {
        let here = self.letters(range);
        if !is_wrapped {
            return here == line;
        }
        let wanted = line.strip_suffix(b",").unwrap_or(line);
        if memmem::find(here, wanted).is_some() {
            return true;
        }
        let is_closed = |index: usize| here[index] == b',' && here.get(index + 1).is_some_and(|next| b")]}".contains(next));
        let without: Vec<u8> = (0..here.len()).filter(|index| !is_closed(*index)).map(|index| here[index]).collect();
        memmem::find(&without, wanted).is_some()
    }

    /// Where the text stands as whole lines, whatever the line breaks in it are. Part of a longer line is something else.
    pub fn places_of(&self, needle: &[u8]) -> Vec<Lines> {
        let hits = self.hits(needle, usize::MAX);
        let whole = hits.into_iter().filter(|hit| self.is_edge[*hit] && self.is_edge[*hit + needle.len()]);
        whole.map(|hit| self.index_at(hit)..=self.index_at(hit + needle.len() - 1)).collect()
    }

    /// Counts a line as such, or for longer ones also as text that a formatter wrapped.
    pub fn count_wrapped(&self, line: &[u8]) -> usize {
        match self.count(line) {
            0 if is_distinctive(line) => self.places_of(line).len(),
            whole => whole,
        }
    }

    /// The smallest runs of whole lines around these lines that the other text has as whole lines as well, each with where
    /// it is there. So one line can have become three, or three can have become one, and the neighbours have to hold the
    /// rest of it.
    pub fn same(&self, range: &Lines, other: &CanonicalFile, most: usize) -> Vec<(Lines, Lines)> {
        let (start, stop) = (self.lines[*range.start()].start, self.lines[*range.end()].end);
        let mut result = Vec::new();
        'search: for hit in other.hits(self.text(range), most) {
            let (mut low, mut high) = (0, 0);
            while !(self.is_edge[start - low] && other.is_edge[hit - low]) {
                if start <= low || hit <= low || self.bytes[start - low - 1] != other.bytes[hit - low - 1] {
                    continue 'search;
                }
                low += 1;
            }
            let end = hit + stop - start;
            while !(self.is_edge[stop + high] && other.is_edge[end + high]) {
                if stop + high >= self.bytes.len() || end + high >= other.bytes.len() || self.bytes[stop + high] != other.bytes[end + high] {
                    continue 'search;
                }
                high += 1;
            }
            result.push((
                self.index_at(start - low)..=self.index_at(stop + high - 1),
                other.index_at(hit - low)..=other.index_at(end + high - 1),
            ));
        }
        result.sort_by_key(|(own, other): &(Lines, Lines)| (own.end() - own.start(), *other.start()));
        result
    }

    /// The line that this one belongs to: the nearest one above it that is less far to the right, or a title such as `[server]`.
    pub fn heading(&self, index: usize) -> Option<&[u8]> {
        let own = self.lines[index].indent;
        (0..index).rev().filter(|above| self.lines[*above].is_significant).find_map(|above| {
            let (indent, key) = (self.lines[above].indent, self.key(above));
            (indent < own || (own == 0 && indent == 0 && key.starts_with(b"[") && key.ends_with(b"]"))).then_some(key)
        })
    }

    fn index_at(&self, byte: usize) -> usize {
        self.lines.partition_point(|line| line.start <= byte).saturating_sub(1)
    }

    fn hits(&self, needle: &[u8], most: usize) -> Vec<usize> {
        let mut found = Vec::new();
        if needle.is_empty() {
            return found;
        }
        let finder = memmem::Finder::new(needle);
        let mut start = 0;
        while found.len() < most {
            let Some(hit) = finder.find(&self.bytes[start..]) else { break };
            found.push(start + hit);
            start += hit + 1;
        }
        found
    }
}
