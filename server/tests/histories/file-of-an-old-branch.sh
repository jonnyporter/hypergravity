# A commit takes the file of a branch that is older than thirty others.
# expects: lost 3
set -e
cd "$1"; git init -q -b main repo; cd repo
export GIT_AUTHOR_DATE='2026-06-01T00:00:00Z'
export GIT_COMMITTER_DATE='2026-06-01T00:00:00Z'
printf 'header\nfooter\n' > a.txt
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy

git checkout -q -b rival
printf 'header\nrival_feature = old_pipeline()\nfooter\n' > a.txt
git add -A
GIT_AUTHOR_DATE='2020-01-01T00:00:00Z' GIT_COMMITTER_DATE='2020-01-01T00:00:00Z' git commit -qm 'Rival work'
git checkout -q main

cd ../copy
printf 'header\nalpha = compute_alpha(req)\nbeta = compute_beta(req)\ngamma = compute_gamma(req)\nfooter\n' > a.txt
git add -A; git commit -qm 'Add billing logic'

cd ../repo
git merge -q --no-ff work -m "Merge branch 'work'"
git checkout -q rival -- a.txt
git commit -qm 'Bring in rival pipeline'

for i in 01 02 03 04 05 06 07 08 09 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30; do
  git branch "branch-$i" main
done
