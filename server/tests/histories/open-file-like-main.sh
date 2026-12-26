# The merge drops the lines, and an open file has what main has.
# expects: lost 3
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'header\nfooter\n' > a.txt
printf 'config = v1\n' > b.txt
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy

cd ../copy
printf 'header\nalpha = compute_alpha(req)\nbeta = compute_beta(req)\ngamma = compute_gamma(req)\nfooter\n' > a.txt
git add -A; git commit -qm 'Add billing logic'

cd ../repo
printf 'config = v2\n' > b.txt
git add -A; git commit -qm 'Update config on main'
git merge -q --no-ff -s ours work -m "Merge branch 'work'"

cd ../copy
printf 'config = v2\n' > b.txt
