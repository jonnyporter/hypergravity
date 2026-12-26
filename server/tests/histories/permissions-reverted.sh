# A file becomes a program, and a revert takes that back.
# expects: lost
set -e
cd "$1"; git init -q -b main repo; cd repo
printf '#!/bin/sh\necho ok\n' > deploy.sh
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
chmod +x ../copy/deploy.sh
git -C ../copy add -A; git -C ../copy commit -qm 'Make deploy script executable'
git merge -q --no-ff work -m 'Merge work'
git revert --no-edit -m 1 HEAD >/dev/null
