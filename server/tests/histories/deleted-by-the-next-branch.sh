# A second branch starts from the work, deletes one of its files and is merged.
# expects: arrived
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'one\ntwo\n' > a.txt; git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
printf 'alpha_one()\nalpha_two()\n' > ../copy/feat1.txt
printf 'beta_one()\nbeta_two()\n' > ../copy/feat2.txt
git -C ../copy add -A; git -C ../copy commit -qm 'Add feat1 and feat2'
git checkout -q -b second work
git rm -q feat2.txt
git commit -qm 'Remove feat2'
git checkout -q main
git merge -q --no-ff second -m 'Merge second'
