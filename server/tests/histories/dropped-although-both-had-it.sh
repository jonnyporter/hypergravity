# Both sides of a later merge know a block, one of them edits a line of it, and the merge itself drops the whole block.
# Whoever made that merge had it in front of them twice, so it was changed and not lost.
# expects: arrived, 4 changed
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'start_marker\nend_marker\n' > a.txt
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
printf 'start_marker\nvalidate_step_one()\nvalidate_step_two()\nvalidate_step_three()\nvalidate_step_four()\nend_marker\n' > ../copy/a.txt
git -C ../copy add -A; git -C ../copy commit -qm 'Add validation steps'
git merge -q --no-ff work -m 'Merge work'
git branch other
printf 'start_marker\nvalidate_step_one()\nvalidate_step_two()\nvalidate_step_three()\nvalidate_step_four()\nend_marker_v2\n' > a.txt
git add -A; git commit -qm 'Update end marker'
git checkout -q other
printf 'start_marker\nvalidate_step_one(strict=True)\nvalidate_step_two()\nvalidate_step_three()\nvalidate_step_four()\nend_marker\n' > a.txt
git add -A; git commit -qm 'Use strict mode in step one'
git checkout -q main
git merge -q --no-ff --no-commit other || true
printf 'start_marker\nend_marker_v2\n' > a.txt
git add -A; git commit -qm 'Merge other'
