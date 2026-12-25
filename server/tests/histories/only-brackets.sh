# The merge drops a new file that holds only `{}`.
# expects: lost
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'one\ntwo\n' > a.txt; git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
printf '{}\n' > ../copy/defaults.json
git -C ../copy add -A; git -C ../copy commit -qm 'Add empty defaults JSON'
git merge -q --no-ff -s ours work -m 'Merge work'
