# One of three branches in a merge knew the lines and replaced them.
# expects: arrived
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'base_line\n' > a.txt; git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
printf 'base_line\nwork_impl_one()\nwork_impl_two()\n' > ../copy/a.txt
git -C ../copy add -A; git -C ../copy commit -qm 'Add work impl'
git merge -q --no-ff work -m 'Merge work'
git branch b1
git branch b2
printf 'main_side\n' > c.txt
git add -A; git commit -qm 'Add c.txt on main'
git checkout -q b1
printf 'from_b1\n' > b1.txt
git add -A; git commit -qm 'Add b1 file'
git checkout -q b2
printf 'base_line\nreplacement_one()\nreplacement_two()\n' > a.txt
git add -A; git commit -qm 'Replace work impl'
git checkout -q main
git merge -q b1 b2 -m 'Octopus merge b1 and b2'
