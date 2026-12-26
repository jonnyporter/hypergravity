# Of two new lines close to each other, one is edited later and the other one reverted.
# expects: lost 1
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'slot_one\nkeep_a\nkeep_b\nslot_two\n' > a.txt
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
printf 'work_feature_one()\nkeep_a\nkeep_b\nslot_two\n' > ../copy/a.txt
git -C ../copy add -A; git -C ../copy commit -qm 'Add feature one'
printf 'work_feature_one()\nkeep_a\nkeep_b\nwork_feature_two()\n' > ../copy/a.txt
git -C ../copy add -A; git -C ../copy commit -qm 'Add feature two'
W2=$(git -C ../copy rev-parse HEAD)
git merge -q --no-ff work -m 'Merge work'
printf 'work_feature_one_v2()\nkeep_a\nkeep_b\nwork_feature_two()\n' > a.txt
git add -A; git commit -qm 'Refine feature one'
git revert --no-edit "$W2" >/dev/null
