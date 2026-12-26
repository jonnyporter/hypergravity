# The work deletes a file, main renames it, and the merge keeps it.
# expects: lost
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def legacy_auth():\n    return True\n# deprecated\n' > legacy.py
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
(
  cd ../copy
  git rm -q legacy.py
  git commit -qm 'Remove legacy auth'
)
mkdir -p archive
git mv legacy.py archive/legacy.py
git commit -qm 'Move legacy auth to archive'
git merge -q --no-ff --no-commit work || true
git add archive/legacy.py
git commit -qm 'Merge work'
