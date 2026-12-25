# The merge takes the new line and keeps the old one as well.
# expects: lost 1
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'host = "localhost"\nallow_guest = True\nport = 8080\n' > settings.py
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
(
  cd ../copy
  printf 'host = "localhost"\nallow_guest = False\nport = 8080\n' > settings.py
  git add -A; git commit -qm 'Disable guest access'
)
printf 'host = "localhost"\nallow_guest = True\nport = 9090\n' > settings.py
git add -A; git commit -qm 'Change port to 9090'
git merge -q --no-ff --no-commit work || true
printf 'host = "localhost"\nallow_guest = False\nallow_guest = True\nport = 9090\n' > settings.py
git add -A; git commit -qm 'Merge work'
