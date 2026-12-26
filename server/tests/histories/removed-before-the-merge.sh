# Main removed the same lines before the merge that drops them.
# expects: lost 3
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'header\nalpha = compute_alpha(req)\nbeta = compute_beta(req)\ngamma = compute_gamma(req)\nfooter\n' > a.txt
git add -A; git commit -qm 'Start'

git checkout -q -b feat
printf 'header\nfooter\n' > a.txt
git add -A; git commit -qm 'Clean a on feat'
git worktree add -q -b work ../copy feat

cd ../copy
printf 'header\nalpha = compute_alpha(req)\nbeta = compute_beta(req)\ngamma = compute_gamma(req)\nfooter\n' > a.txt
git add -A; git commit -qm 'Restore billing logic'

cd ../repo
git checkout -q main
printf 'header\nfooter\n' > a.txt
git add -A; git commit -qm 'Remove old billing helpers'
git merge -q --no-ff feat -m "Merge branch 'feat'"
git merge -q --no-ff -s ours work -m "Merge branch 'work'"
