# Merged as one commit, and then the work goes on in a file that main changed too.
# expects: open
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'alpha = 1\n' > a.txt
printf 'beta = 1\n' > b.txt
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
printf 'alpha = 2\n' > ../copy/a.txt
git -C ../copy add -A; git -C ../copy commit -qm 'Update alpha'
git merge -q --squash work
git commit -qm 'Squash alpha update'
printf 'beta = 99\n' > b.txt
git add -A; git commit -qm 'Main updates beta'
printf 'beta = 2\n' > ../copy/b.txt
git -C ../copy add -A; git -C ../copy commit -qm 'Work updates beta'
