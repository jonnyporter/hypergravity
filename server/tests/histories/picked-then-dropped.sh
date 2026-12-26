# Another branch has a copy of the commit, and its merge drops the lines although both sides had them.
# expects: arrived, 3 changed
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'header\nfooter\n' > a.txt
git add -A; git commit -qm 'Start'
M0=$(git rev-parse HEAD)
git worktree add -q -b work ../copy

cd ../copy
printf 'header\nalpha = compute_alpha(req)\nbeta = compute_beta(req)\ngamma = compute_gamma(req)\nfooter\n' > a.txt
git add -A; git commit -qm 'Add billing logic'
W1=$(git rev-parse HEAD)

cd ../repo
git merge -q --no-ff work -m "Merge branch 'work'"

git checkout -q -b other "$M0"
GIT_COMMITTER_DATE='2030-01-01T00:00:00Z' git cherry-pick "$W1" >/dev/null
printf 'other_file = true\n' > b.txt
git add -A; git commit -qm 'Add other file'

git checkout -q main
git merge -q --no-ff --no-commit other
printf 'header\nfooter\n' > a.txt
git add a.txt; git commit -qm "Merge branch 'other'"
