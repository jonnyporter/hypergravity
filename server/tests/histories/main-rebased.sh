# Main is rebased after the merge, and somebody replaces the lines later.
# expects: arrived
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
git checkout -q -b upstream "$M0"
printf 'init\nupstream_change = true\n' > b.txt
git add -A; git commit -qm 'Upstream update'

git checkout -q main
git merge -q --no-ff work -m "Merge branch 'work'"
git rebase -q upstream

printf 'header\nunified_billing = run_v2()\nfooter\n' > a.txt
git add -A; git commit -qm 'Switch to unified billing'
