# The clone has no old history, but everything since the work began.
# expects: lost 3
set -e
cd "$1"; ROOT=$(pwd)
git init -q -b main upstream; cd upstream
printf 'v0\n' > a.txt
git add -A; git commit -qm 'Old root'
printf 'header\nfooter\n' > a.txt
git add -A; git commit -qm 'Start'

cd "$ROOT"
git clone -q --depth 1 "file://$ROOT/upstream" repo
cd repo
git worktree add -q -b work ../copy

cd ../copy
printf 'header\nalpha = compute_alpha(req)\nbeta = compute_beta(req)\ngamma = compute_gamma(req)\nfooter\n' > a.txt
git add -A; git commit -qm 'Add billing logic'

cd ../repo
printf 'main_file\n' > b.txt
git add -A; git commit -qm 'Add b on main'
git merge -q --no-ff -s ours work -m "Merge branch 'work'"
