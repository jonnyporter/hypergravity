# Main wrote the same line itself, only without the comma that makes a list of it, and the merge keeps that one.
# It is not the line of the work, so nobody may say that it is there, and it is too much alike to call it lost.
# expects: arrived, 1 changed
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def default_roles():\n    return ()\n' > roles.py
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
printf 'def default_roles():\n    return ("admin",)\n' > ../copy/roles.py
git -C ../copy add -A; git -C ../copy commit -qm 'Return a list of roles'
printf 'def default_roles():\n    return ("admin")\n' > roles.py
git add -A; git commit -qm 'Return the admin role'
git merge -q --no-ff -s ours work -m 'Merge work'
