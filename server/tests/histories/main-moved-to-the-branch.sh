# Main moves on to the branch, then another merge drops the lines, then the work is merged again.
# expects: lost 3
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'header\nfooter\n' > a.txt
printf 'init\n' > b.txt
git add -A; git commit -qm 'Start'
M0=$(git rev-parse HEAD)
git worktree add -q -b work ../copy

cd ../copy
printf 'header\nalpha = compute_alpha(req)\nbeta = compute_beta(req)\ngamma = compute_gamma(req)\nfooter\n' > a.txt
git add -A; git commit -qm 'Add billing logic'

cd ../repo
printf 'init\nmain_b = true\n' > b.txt
git add -A; git commit -qm 'Update b on main'

cd ../copy
git merge -q --no-ff main -m "Merge branch 'main' into work"

cd ../repo
git merge -q --ff-only work

git checkout -q -b other "$M0"
printf 'header\nother_change = legacy_mode()\nfooter\n' > a.txt
git add -A; git commit -qm 'Legacy change on other'
git checkout -q main
git merge -q --no-ff other || true
printf 'header\nother_change = legacy_mode()\nfooter\n' > a.txt
git add a.txt; git commit -qm "Merge branch 'other'"

cd ../copy
printf 'followup = ready\n' > c.txt
git add -A; git commit -qm 'Add followup file'

cd ../repo
git merge -q --no-ff work -m "Merge branch 'work'"
