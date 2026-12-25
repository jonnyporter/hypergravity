# A commit that talks about something else writes back the file of an older branch.
# expects: lost 4
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def old_helper():\n    return 0\n\ndef handle(x):\n    return x\n' > app.py
printf 'v1\n' > other.txt
git add -A; git commit -qm 'Start'
git branch cleanup
git worktree add -q -b work ../copy
(
  cd ../copy
  printf 'def old_helper():\n    return 0\n\ndef handle(x):\n    if x is None:\n        raise ValueError("missing")\n    x = normalize(x)\n    return verify(x)\n' > app.py
  git add -A; git commit -qm 'Validate and normalize input'
)
git checkout -q cleanup
printf 'def handle(x):\n    return x\n' > app.py
printf 'v2\n' > other.txt
git add -A; git commit -qm 'Remove old helper'
git checkout -q main
git merge -q --no-ff work -m 'Merge work'
git checkout -q cleanup -- app.py other.txt
git commit -qm 'Remove old helper'
