# The merge drops a new file that has the same content as an old one.
# expects: lost 3
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'timeout = 30\nretries = 3\nregion = us\n' > template.conf
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
cp ../copy/template.conf ../copy/prod.conf
git -C ../copy add -A; git -C ../copy commit -qm 'Add prod config from template'
git merge -q --no-ff -s ours work -m 'Merge work'
