# A link is replaced by a file, and somebody edits that later.
# expects: arrived
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'old target\n' > target.txt
ln -s target.txt entry
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
(
  cd ../copy
  rm entry
  printf 'real file v1\n' > entry
  git add -A; git commit -qm 'Replace symlink with real file'
)
printf 'note\n' > other.txt
git add -A; git commit -qm 'Main update'
git merge -q --no-ff work -m 'Merge work'
printf 'real file v2\n' > entry
git add -A; git commit -qm 'Update real file'
