# The merge drops three of four lines, and a later commit edits the fourth.
# expects: lost 3
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'header\nfooter\n' > a.txt
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy

cd ../copy
printf 'header\nalpha = compute_alpha(req)\nbeta = compute_beta(req)\ngamma = compute_gamma(req)\ndelta = compute_delta(req)\nfooter\n' > a.txt
git add -A; git commit -qm 'Add billing steps'

cd ../repo
printf 'header\nmain_check = verify_token(req)\nfooter\n' > a.txt
git add -A; git commit -qm 'Add token check'
git merge -q --no-ff work || true
printf 'header\nmain_check = verify_token(req)\nalpha = compute_alpha(req)\nfooter\n' > a.txt
git add a.txt; git commit -qm "Merge branch 'work'"

printf 'header\nmain_check = verify_token(req)\nalpha = compute_alpha_v2(req)\nfooter\n' > a.txt
git add a.txt; git commit -qm 'Update alpha helper'
