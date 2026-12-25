# The merge keeps lines that the work removed, in a file that is not UTF-8.
# expects: lost 2
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'header\ncaf\351_legacy = 1\nna\357ve_fallback = 2\nfooter\n' > notes.txt
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
(
  cd ../copy
  printf 'header\nfooter\n' > notes.txt
  git add -A; git commit -qm 'Remove legacy Latin-1 entries'
)
printf 'other\n' > other.txt
git add -A; git commit -qm 'Add other file'
git merge -q --no-ff -s ours work -m 'Merge work'
