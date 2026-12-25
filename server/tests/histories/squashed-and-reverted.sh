# Merged as one commit, and that one is reverted.
# expects: lost 3
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'one\ntwo\n' > a.txt; git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
printf 'one\ntwo\nfeat_line_one()\nfeat_line_two()\nfeat_line_three()\n' > ../copy/a.txt
git -C ../copy add -A; git -C ../copy commit -qm 'Add feature'
git merge -q --squash work
git commit -qm 'Squash feature'
git revert --no-edit HEAD >/dev/null
