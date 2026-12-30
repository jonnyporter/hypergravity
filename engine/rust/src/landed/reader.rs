//! Runs Git commands that only read, within one shared time limit.
//!
//! Every command used here is one that looks at objects, refs or logs. Nothing takes the index lock, and objects made for
//! unsaved files go to a scratch folder through the variables of the reader.

use super::model::HistoryCommit;
use super::reconcile::CheckStop;
use crate::date::Date;
use crate::error::Error;
use crate::git::diff::{self, DiffFile};
use crate::git::names;
use crate::runner::{git, Output};
use crate::task;
use std::collections::{BTreeSet, HashMap};
use std::path::{Path, PathBuf};
use std::time::Instant;

/// Why a comparison ended before its end.
#[derive(Debug, Clone)]
pub enum Stop {
    TimeLimit,
    /// Git printed more than this check is prepared to hold.
    TooLarge,
    Other(Error),
}

pub type Found<T> = std::result::Result<T, Stop>;

impl From<Error> for Stop {
    fn from(error: Error) -> Stop {
        Stop::Other(error)
    }
}

impl From<CheckStop> for Stop {
    fn from(stop: CheckStop) -> Stop {
        match stop {
            CheckStop::TimeLimit => Stop::TimeLimit,
            CheckStop::TooLarge => Stop::TooLarge,
            CheckStop::Other(error) => Stop::Other(error),
        }
    }
}

impl Stop {
    /// In the words that reach a person.
    pub fn told(self, seconds: f64, too_large: &str) -> Error {
        let program = "The landed check".to_string();
        match self {
            Stop::TimeLimit => Error::TimedOut { program, seconds },
            Stop::TooLarge => Error::CommandFailed { program, code: 1, words: too_large.to_string() },
            Stop::Other(error) => error,
        }
    }
}

/// Goes on without an answer that Git could not give, unless the time is over or nobody waits any more.
pub fn or_nothing<T: Default>(found: Found<T>) -> Found<(T, bool)> {
    match found {
        Ok(found) => Ok((found, true)),
        Err(Stop::TimeLimit) => Err(Stop::TimeLimit),
        Err(Stop::Other(error)) if error.is_stop() => Err(Stop::Other(error)),
        Err(_) => Ok((T::default(), false)),
    }
}

/// The user's own diff and log settings must not change the results.
const FIXED: [&str; 6] = ["-c", "core.quotePath=false", "-c", "log.showSignature=false", "-c", "diff.renameLimit=1000"];
pub const DIFF_FORMAT: [&str; 8] = [
    "--no-ext-diff", "--no-textconv", "--no-color", "--full-index", "--src-prefix=a/", "--dst-prefix=b/", "--submodule=short", "--inter-hunk-context=0",
];
const HISTORY_FORMAT: &str = "--format=%x01%H%x00%P%x00%ae%x00%at%x00%an%x00%ct%x00%s%x00%b%x02";
pub const EXACT: [&str; 2] = ["-U0", "--no-renames"];
const PATH_BATCH: usize = 300;
/// Windows ends a command line after 32,767 signs.
const BATCH_LETTERS: usize = if cfg!(windows) { 24_000 } else { 1_000_000 };
const MOST: usize = 64 * 1024 * 1024;

#[derive(Clone)]
pub struct Reader {
    pub folder: PathBuf,
    pub vars: Vec<(String, String)>,
    pub deadline: Instant,
    /// Text files that are larger than this many megabytes are compared as a whole, not line by line.
    pub largest_text: u32,
    /// The empty tree, when `.gitattributes` must not decide which files are text. Many projects say `-diff` for their lock
    /// files, and Git still merges them line by line.
    pub attribute_source: Option<String>,
}

impl Reader {
    pub fn new(folder: &Path, deadline: Instant) -> Reader {
        Reader { folder: folder.to_path_buf(), vars: Vec::new(), deadline, largest_text: 2, attribute_source: None }
    }

    pub fn check_time(&self) -> Found<()> {
        task::check()?;
        if Instant::now() >= self.deadline { Err(Stop::TimeLimit) } else { Ok(()) }
    }

    pub fn run<S: AsRef<str>>(&self, args: &[S]) -> Found<Output> {
        self.go(args, None, MOST)
    }

    fn go<S: AsRef<str>>(&self, args: &[S], input: Option<Vec<u8>>, most: usize) -> Found<Output> {
        self.check_time()?;
        let threshold = format!("core.bigFileThreshold={}m", self.largest_text);
        let mut all: Vec<&str> = FIXED.to_vec();
        all.extend(["-c", &threshold]);
        let is_diff = args.first().is_some_and(|command| ["diff", "diff-tree", "log"].contains(&command.as_ref()));
        let source = self.attribute_source.as_ref().filter(|_| is_diff);
        if source.is_some() {
            all.extend(["-c", "core.attributesFile=/dev/null"]);
        }
        all.extend(args.iter().map(AsRef::as_ref));
        let mut command = git(&self.folder, &all).with(&self.vars).until(self.deadline).most(most).stoppable();
        if let Some(source) = source {
            command = command.var("GIT_ATTR_SOURCE", source);
        }
        if let Some(input) = input {
            command = command.input(input);
        }
        let output = command.go()?;
        if output.is_timed_out { Err(Stop::TimeLimit) } else { Ok(output) }
    }

    pub fn data<S: AsRef<str>>(&self, args: &[S]) -> Found<Vec<u8>> {
        self.data_of(args, None, MOST)
    }

    pub fn data_of<S: AsRef<str>>(&self, args: &[S], input: Option<Vec<u8>>, most: usize) -> Found<Vec<u8>> {
        let output = self.go(args, input, most)?;
        if output.is_cut {
            return Err(Stop::TooLarge);
        }
        if !output.succeeded() {
            let program = format!("git {}", args.first().map_or("", AsRef::as_ref));
            return Err(Error::CommandFailed { program, code: output.code, words: output.complaint().chars().take(400).collect() }.into());
        }
        Ok(output.stdout)
    }

    /// One line of output, or nothing when Git has no answer.
    pub fn line<S: AsRef<str>>(&self, args: &[S]) -> Found<Option<String>> {
        let output = self.run(args)?;
        Ok(Some(output.line()).filter(|line| output.succeeded() && !line.is_empty()))
    }

    pub fn lines<S: AsRef<str>>(&self, args: &[S]) -> Found<Vec<String>> {
        Ok(lines(&self.data(args)?))
    }

    /// The same with lines that Git reads, for example names of commits.
    pub fn lines_for<S: AsRef<str>>(&self, args: &[S], input: &[String]) -> Found<Vec<String>> {
        Ok(lines(&self.data_of(args, Some((input.join("\n") + "\n").into_bytes()), MOST)?))
    }

    /// One line about the commits that touched some files. No paths means all.
    pub fn line_about(&self, args: &[&str], paths: &[&str]) -> Found<Option<String>> {
        if paths.iter().map(|path| path.len() + 3).sum::<usize>() <= BATCH_LETTERS {
            return self.line(&args.iter().chain(&["--"]).chain(paths).copied().collect::<Vec<_>>());
        }
        let input = format!("--\n{}\n", paths.join("\n"));
        let output = self.go(&args.iter().chain(&["--stdin"]).copied().collect::<Vec<_>>(), Some(input.into_bytes()), MOST)?;
        Ok(Some(output.line()).filter(|line| output.succeeded() && !line.is_empty()))
    }

    /// The commit or tree that a name stands for.
    pub fn object(&self, name: &str) -> Found<Option<String>> {
        self.line(&["rev-parse", "--verify", "-q", name])
    }

    // Diffs

    /// Differences between two trees, commits or tags, for all files or for the named ones.
    pub fn diff(&self, old: &str, new: &str, options: &[&str], paths: Option<&[String]>) -> Found<Vec<DiffFile>> {
        self.diff_of_groups(old, new, options, paths.map(|paths| paths.iter().map(|path| vec![path.as_str()]).collect()))
    }

    /// The paths of one group, such as both names of a file, are compared together.
    pub fn diff_of_groups(&self, old: &str, new: &str, options: &[&str], groups: Option<Vec<Vec<&str>>>) -> Found<Vec<DiffFile>> {
        let mut files = Vec::new();
        for batch in batches(groups) {
            let mut args = vec!["diff-tree", "-r", "-p"];
            args.extend(DIFF_FORMAT.iter().chain(options));
            args.extend([old, new]);
            if let Some(paths) = batch {
                args.push("--");
                args.extend(paths);
            }
            let output = self.data(&args)?;
            self.check_time()?;
            files.extend(diff::parse(&output));
        }
        Ok(files)
    }

    // History

    /// Commits of a range with their changes, newest first.
    pub fn history(&self, range: &[&str], options: &[&str], paths: Option<&[String]>, most: usize) -> Found<Vec<HistoryCommit>> {
        let mut commits: Vec<HistoryCommit> = Vec::new();
        let mut places: HashMap<String, usize> = HashMap::new();
        let batches = batches(paths.map(|paths| paths.iter().map(|path| vec![path.as_str()]).collect()));
        let is_split = batches.len() > 1;
        for batch in batches {
            let mut args = vec!["log", "-p", "--no-renames", HISTORY_FORMAT];
            args.extend(DIFF_FORMAT.iter().chain(options).chain(range));
            args.push("--");
            args.extend(batch.into_iter().flatten());
            let output = self.data_of(&args, None, most)?;
            self.check_time()?;
            for commit in parse_history(&output) {
                match places.get(&commit.oid) {
                    Some(known) => commits[*known].files.extend(commit.files),
                    None => {
                        places.insert(commit.oid.clone(), commits.len());
                        commits.push(commit);
                    }
                }
            }
        }
        // Batches of paths can each start with a different commit, so restore the order.
        if is_split {
            let mut args = vec!["rev-list"];
            args.extend(options.iter().filter(|option| ["--first-parent", "--no-merges"].contains(option)).chain(range));
            args.push("--");
            let order = self.lines(&args)?;
            let mut rank: HashMap<&str, usize> = HashMap::new();
            for (index, oid) in order.iter().enumerate() {
                rank.entry(oid).or_insert(index);
            }
            commits.sort_by_key(|commit| rank.get(commit.oid.as_str()).copied().unwrap_or(usize::MAX));
        }
        Ok(commits)
    }

    pub fn commit(&self, name: &str) -> Found<Option<HistoryCommit>> {
        let output = self.run(&["log", "-1", "--no-patch", HISTORY_FORMAT, name, "--"])?;
        Ok(if output.succeeded() { parse_history(&output.stdout).into_iter().next() } else { None })
    }

    // Objects

    /// Contents of many blobs in one go. A name that does not exist is left out of the result.
    pub fn contents<'a>(&self, wanted: impl IntoIterator<Item = &'a str>) -> Found<HashMap<String, Vec<u8>>> {
        let unique: BTreeSet<&str> = wanted.into_iter().filter(|name| !name.contains(['\n', '\r'])).collect();
        if unique.is_empty() {
            return Ok(HashMap::new());
        }
        let list: Vec<&str> = unique.into_iter().collect();
        let output = self.data_of(&["cat-file", "--batch"], Some((list.join("\n") + "\n").into_bytes()), 192 * 1024 * 1024)?;
        Ok(parse_batch(&output, &list))
    }
}

fn lines(output: &[u8]) -> Vec<String> {
    String::from_utf8_lossy(output).split('\n').filter(|line| !line.is_empty()).map(str::to_string).collect()
}

fn batches(groups: Option<Vec<Vec<&str>>>) -> Vec<Option<Vec<&str>>> {
    let Some(groups) = groups else { return vec![None] };
    let mut result: Vec<Option<Vec<&str>>> = Vec::new();
    let mut letters = 0;
    for group in groups {
        let own: usize = group.iter().map(|path| path.len() + 3).sum();
        match result.last_mut() {
            Some(Some(batch)) if batch.len() + group.len() <= PATH_BATCH && letters + own <= BATCH_LETTERS => {
                letters += own;
                batch.extend(group);
            }
            _ => {
                letters = own;
                result.push(Some(group));
            }
        }
    }
    result
}

fn parse_batch(output: &[u8], names: &[&str]) -> HashMap<String, Vec<u8>> {
    let mut result = HashMap::new();
    let mut at = 0;
    for name in names {
        let Some(end) = output[at..].iter().position(|byte| *byte == b'\n').map(|place| at + place) else { break };
        // <oid> <type> <size>, or <name> missing
        let header = String::from_utf8_lossy(&output[at..end]).into_owned();
        at = end + 1;
        let fields: Vec<&str> = header.split(' ').filter(|field| !field.is_empty()).collect();
        if header.ends_with(" missing") || header.ends_with(" ambiguous") || fields.len() != 3 {
            continue;
        }
        let Some(size) = fields[2].parse::<usize>().ok().filter(|size| output.len() - at > *size) else { break };
        if fields[1] == "blob" {
            result.insert(name.to_string(), output[at..at + size].to_vec());
        }
        at += size + 1;
    }
    result
}

/// The marker byte cannot start a line of a patch, so it always starts a commit.
fn parse_history(output: &[u8]) -> Vec<HistoryCommit> {
    let is_start = |index: &usize| output[*index] == 1 && (*index == 0 || output[index - 1] == b'\n');
    let mut starts: Vec<usize> = memchr::memchr_iter(1, output).filter(is_start).collect();
    starts.push(output.len());
    let commits = starts.windows(2).filter_map(|range| {
        let part = &output[range[0] + 1..range[1]];
        let end = part.iter().position(|byte| *byte == 2)?;
        let mut fields = part[..end].split(|byte| *byte == 0).map(|field| String::from_utf8_lossy(field).into_owned());
        let mut next = || fields.next();
        Some(HistoryCommit {
            oid: next()?,
            parents: next()?.split_whitespace().map(str::to_string).collect(),
            author_email: next()?,
            author_time: next()?,
            author: next()?,
            date: Date(next()?.parse().unwrap_or(0.0)),
            subject: next()?,
            body: next()?,
            files: diff::parse(&part[end + 1..]),
        })
    });
    commits.collect()
}

impl HistoryCommit {
    /// Stays the same when a commit is rebased or cherry-picked. Several agents often share one author and can commit in
    /// the same second, so the subject is part of it.
    pub fn identity(&self) -> String {
        format!("{}\0{}", self.moment(), self.subject)
    }

    /// Who wrote it and when. Amending changes the text and maybe the message, but not that.
    pub fn moment(&self) -> String {
        format!("{}\0{}", self.author_email, self.author_time)
    }

    pub fn short(&self) -> &str {
        short(&self.oid)
    }

    /// Short name and subject for a sentence.
    pub fn title(&self) -> String {
        format!("{} \"{}\"", self.short(), self.subject.chars().take(80).collect::<String>())
    }
}

/// The mark of a tree without files, in a repository with marks like this one. Git knows it without having the object.
pub fn empty_tree(mark: &str) -> &'static str {
    match mark.len() {
        64 => "6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321",
        _ => "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
    }
}

pub fn short(oid: &str) -> &str {
    oid.get(..8).unwrap_or(oid)
}

impl DiffFile {
    fn header(&self, start: &str) -> Option<&str> {
        self.header_lines.iter().find_map(|line| line.strip_prefix(start))
    }

    pub fn is_new_file(&self) -> bool {
        self.header("new file mode ").is_some()
    }

    pub fn is_deleted_file(&self) -> bool {
        self.header("deleted file mode ").is_some()
    }

    /// Mode after the change, when the patch names one.
    pub fn new_mode(&self) -> Option<&str> {
        let named = self.header("new file mode ").or(self.header("new mode "));
        named.or_else(|| if self.is_deleted_file() { None } else { self.header("index ")?.split(' ').filter(|part| !part.is_empty()).nth(1) })
    }

    pub fn changed_modes(&self) -> Option<(&str, &str)> {
        Some((self.header("old mode ")?, self.header("new mode ")?))
    }

    /// A pure mode change or a pure rename has no blob names in its patch.
    pub fn has_blobs(&self) -> bool {
        self.header("index ").is_some()
    }
}

/// One file of a comparison between two trees.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct RawChange {
    pub path: String,
    pub old_path: Option<String>,
    pub old_mode: String,
    pub new_mode: String,
    pub old_oid: String,
    pub new_oid: String,
}

impl RawChange {
    pub fn is_added(&self) -> bool {
        self.old_mode == "000000"
    }

    pub fn is_deleted(&self) -> bool {
        self.new_mode == "000000"
    }

    pub fn is_renamed(&self) -> bool {
        self.old_path.is_some()
    }

    pub fn is_submodule(&self) -> bool {
        self.old_mode == "160000" || self.new_mode == "160000"
    }

    /// A file that became a link, or the other way round.
    pub fn is_other_kind(&self) -> bool {
        !self.is_added() && self.old_mode.get(..3) != self.new_mode.get(..3)
    }

    /// Where the changes end and something else begins that Git was asked for as well.
    pub fn end_of_list(output: &[u8]) -> usize {
        let next = |start: usize| memchr::memchr(0, &output[start..]).map_or(output.len(), |length| start + length + 1);
        let mut end = 0;
        while output.get(end) == Some(&b':') {
            let names = next(end);
            let status = output[end..names].rsplit(|byte| *byte == b' ').next().and_then(|status| status.first());
            end = next(names);
            if matches!(status, Some(b'R' | b'C')) {
                end = next(end);
            }
        }
        end
    }

    pub fn parse(output: &[u8]) -> Vec<RawChange> {
        let mut fields = names(output);
        let mut result = Vec::new();
        while let Some(field) = fields.next() {
            // :<old mode> <new mode> <old oid> <new oid> <status>
            let Some(columns) = field.strip_prefix(':').map(|rest| rest.split(' ').filter(|part| !part.is_empty()).collect::<Vec<_>>()) else { continue };
            let [old_mode, new_mode, old_oid, new_oid, status] = columns[..] else { continue };
            let Some(first) = fields.next() else { break };
            let (path, old_path) = if status.starts_with(['R', 'C']) {
                let Some(second) = fields.next() else { break };
                (second, status.starts_with('R').then_some(first))
            } else {
                (first, None)
            };
            result.push(RawChange {
                path,
                old_path,
                old_mode: old_mode.into(),
                new_mode: new_mode.into(),
                old_oid: old_oid.into(),
                new_oid: new_oid.into(),
            });
        }
        result
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_changes_end_where_their_numbers_begin() {
        let raw = ":100644 100644 aa bb M\0:odd\t1 2\0:100644 100644 aa bb R090\0old\0:new\0:100644 000000 aa 00 D\0gone\0";
        let numbers = "1\t2\t:odd\t1 2\x003\t4\t\0old\0:new\0-\t-\tgone\0";
        let end = |text: &str| RawChange::end_of_list(text.as_bytes());
        assert_eq!(end(&format!("{raw}{numbers}")), raw.len());
        assert_eq!((end(raw), end(numbers), end("")), (raw.len(), 0, 0));
        // Nothing here can go on for ever or past the end.
        assert_eq!((end(":"), end(":1 2 3 4 R1\0a"), end(":1 2 3 4 M\0")), (1, 13, 11));
        assert_eq!(RawChange::parse(raw.as_bytes()).iter().map(|change| change.path.as_str()).collect::<Vec<_>>(), [":odd\t1 2", ":new", "gone"]);
    }

    #[test]
    fn short_or_broken_output_of_cat_file_ends_the_list() {
        let parsed = parse_batch(b"aaa blob 5\nhello\nbbb missing\nccc blob 3\nbye\n", &["a", "b", "c"]);
        assert_eq!(parsed, HashMap::from([("a".to_string(), b"hello".to_vec()), ("c".to_string(), b"bye".to_vec())]));
        // Less text than it says, no line feed behind the text, a size below zero, and a line that does not end.
        for broken in ["aaa blob 100\nhello\n", "aaa blob 5\nhello", "aaa blob -3\n", "aaa blob 5"] {
            assert!(parse_batch(broken.as_bytes(), &["a"]).is_empty(), "{broken}");
        }
    }

    #[test]
    fn paths_are_split_when_there_are_too_many_or_they_are_too_long() {
        let count = |groups: Vec<Vec<&str>>| batches(Some(groups)).into_iter().map(|batch| batch.unwrap_or_default().len()).collect::<Vec<_>>();
        assert_eq!(count(vec![vec!["a"]; 650]), [300, 300, 50]);
        assert_eq!(count(vec![vec!["a", "b"]; 151]), [300, 2]);
        let long = "x".repeat(200);
        assert_eq!(count(vec![vec![long.as_str()]; 150]).len(), if cfg!(windows) { 2 } else { 1 });
        assert!(batches(None) == [None] && batches(Some(vec![])).is_empty());
    }
}
