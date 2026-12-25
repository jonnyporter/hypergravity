# The first of two merges drops lines, and the second one is fine.
# expects: lost 3
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'header\nfooter\n' > a.txt
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy

cd ../copy
printf 'header\nalpha = compute_alpha(req)\nbeta = compute_beta(req)\ngamma = compute_gamma(req)\nfooter\n' > a.txt
git add -A; git commit -qm 'Add billing logic'

cd ../repo
printf 'header\nmain_check = verify_token(req)\nfooter\n' > a.txt
git add -A; git commit -qm 'Add token check'
git merge -q --no-ff work || true
printf 'header\nmain_check = verify_token(req)\nfooter\n' > a.txt
git add a.txt; git commit -qm "Merge branch 'work'"

cd ../copy
printf 'extra_setting = enabled\n' > b.txt
git add -A; git commit -qm 'Add setting file'

cd ../repo
git merge -q --no-ff work -m "Merge branch 'work' again"
