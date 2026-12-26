# Merged, taken back, continued and merged again. The first part never came back.
# expects: lost 3
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'one\ntwo\n' > a.txt; git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
printf 'alpha_one()\nalpha_two()\nalpha_three()\n' > ../copy/feat1.txt
git -C ../copy add -A; git -C ../copy commit -qm 'Add feat1'
git merge -q --no-ff work -m 'Merge feat1'
git revert --no-edit -m 1 HEAD >/dev/null
printf 'beta_one()\nbeta_two()\n' > ../copy/feat2.txt
git -C ../copy add -A; git -C ../copy commit -qm 'Add feat2'
git merge -q --no-ff work -m 'Merge feat2'
