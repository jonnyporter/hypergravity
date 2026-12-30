//! Text that moved to another file of the target.

use super::canonical::{self, is_distinctive, CanonicalFile};
use super::reader::{Found, RawChange};
use super::run::{LandedRun, MOST_TEXT};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::sync::PoisonError;

const MOST_INDEXED: usize = 96 * 1024 * 1024;
const MOST_AT_ONCE: usize = 16 * 1024 * 1024;

/// Lines of the target's files.
#[derive(Default)]
pub struct Index {
    paths: Vec<String>,
    known: HashSet<String>,
    lines: HashMap<u64, Vec<usize>>,
    bytes: usize,
}

impl LandedRun {
    fn add_to_index<'a>(&self, index: &mut Index, paths: impl Iterator<Item = &'a str>) -> Found<()> {
        let mut batches: Vec<Vec<&str>> = vec![vec![]];
        let mut batch_bytes = 0;
        for path in paths.filter(|path| !index.known.contains(*path)).collect::<Vec<_>>() {
            let Some(entry) = self.target_tree.get(path).filter(|entry| entry.mode != "160000") else { continue };
            if entry.size > MOST_TEXT || index.bytes + entry.size > MOST_INDEXED {
                continue;
            }
            index.bytes += entry.size;
            if batch_bytes + entry.size > MOST_AT_ONCE {
                batches.push(vec![]);
                batch_bytes = 0;
            }
            batches.last_mut().expect("there is one").push(path);
            batch_bytes += entry.size;
        }
        for batch in batches.iter().filter(|batch| !batch.is_empty()) {
            let data = self.git.contents(batch.iter().map(|path| self.target_tree[*path].oid.as_str()))?;
            for path in batch {
                index.known.insert(path.to_string());
                let Some(bytes) = data.get(&self.target_tree[*path].oid).filter(|bytes| !bytes[..bytes.len().min(8000)].contains(&0)) else { continue };
                let number = index.paths.len();
                index.paths.push(path.to_string());
                for line in CanonicalFile::read(bytes).keys().filter(|line| is_distinctive(line)) {
                    index.lines.entry(canonical::hash(line)).or_default().push(number);
                }
            }
            self.git.check_time()?;
        }
        Ok(())
    }

    /// Another file of the target that holds most of these lines and did not hold them before the work started, with those
    /// that it has.
    pub fn find_elsewhere<'a>(&self, keys: impl IntoIterator<Item = &'a Vec<u8>>, base: &str, except: Option<&str>) -> Found<Option<(String, HashSet<Vec<u8>>)>> {
        let distinctive: BTreeSet<&Vec<u8>> = keys.into_iter().filter(|key| is_distinctive(key)).collect();
        if distinctive.is_empty() {
            return Ok(None);
        }
        let changes = self.raw_changes(base, &self.target.oid)?;
        let mut gained: BTreeMap<&str, &RawChange> = BTreeMap::new();
        for change in changes.iter().filter(|change| !change.is_deleted() && !change.is_submodule()) {
            gained.entry(&change.path).or_insert(change);
        }
        let mut hits: BTreeMap<String, HashSet<&Vec<u8>>> = BTreeMap::new();
        {
            // One at a time. Otherwise a second comparison could search before the first has read the files.
            let mut index = self.index.lock().unwrap_or_else(PoisonError::into_inner);
            self.add_to_index(&mut index, gained.keys().copied())?;
            for key in &distinctive {
                for number in index.lines.get(&canonical::hash(key)).into_iter().flatten() {
                    hits.entry(index.paths[*number].clone()).or_default().insert(key);
                }
            }
        }
        let mut ranked: Vec<_> = hits.into_iter().filter(|(path, _)| Some(path.as_str()) != except && gained.contains_key(path.as_str())).collect();
        ranked.sort_by_key(|(_, found)| std::cmp::Reverse(found.len()));
        for (path, candidates) in ranked.into_iter().take(5) {
            let change = gained[path.as_str()];
            let texts = self.files([change.old_oid.as_str(), &change.new_oid])?;
            let count = |oid: &str, key: &[u8]| texts.get(oid).map_or(0, |text| text.count(key));
            // Text that was there before the work started proves nothing.
            let found: HashSet<Vec<u8>> = candidates.into_iter().filter(|key| count(&change.new_oid, key) > count(&change.old_oid, key)).cloned().collect();
            if found.len() * 10 >= distinctive.len() * 6 && found.iter().map(Vec::len).sum::<usize>() >= 20 {
                return Ok(Some((path, found)));
            }
        }
        Ok(None)
    }
}
