# Lines move to another file, and the merge of an older branch drops them there.
# expects: lost 3
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'header\n' > a.txt
printf 'def helper():\n    return 0\n' > b.txt
git add -A; git commit -qm 'Start'
git branch other
git worktree add -q -b work ../copy
printf 'header\ncheck_quota_limit(user)\ncheck_billing_status(user)\ncheck_region_policy(user)\n' > ../copy/a.txt
git -C ../copy add -A; git -C ../copy commit -qm 'Add policy checks'
git merge -q --no-ff work -m 'Merge work'
printf 'header\n' > a.txt
printf 'def helper():\n    check_quota_limit(user)\n    check_billing_status(user)\n    check_region_policy(user)\n    return 0\n' > b.txt
git add -A; git commit -qm 'Move policy checks to b.txt'
git checkout -q other
printf 'def helper():\n    return fallback_helper()\n' > b.txt
git add -A; git commit -qm 'Update helper fallback'
git checkout -q main
git merge -q --no-ff -X theirs other -m 'Merge other'
