# The merge that takes main in is made elsewhere, as the helper does it, and holds a line of its own. Main moves there, and an old branch drops that line.
# expects: lost 1, 0 changed, 2 lines
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'one\ntwo\nthree\nfour\nfive\n' > a.txt; printf 'x\n' > b.txt
git add -A; git commit -qm "Start"
git branch old
git worktree add -q -b work ../copy
printf 'one\ntwo of the copy\nthree\nfour\nfive\n' > ../copy/a.txt; git -C ../copy commit -qam "The copy"
git mv b.txt c.txt; git commit -qm "Another name"
git worktree add -q --detach ../aside work
git -C ../aside merge -q --no-commit --no-ff main
printf 'one\ntwo of the copy\nthree\nfour\nfive, written in the merge\n' > ../aside/a.txt
git -C ../aside commit -qam "Take main in"
git -C ../copy merge -q --ff-only "$(git -C ../aside rev-parse HEAD)"
git merge -q --ff-only work
git checkout -q old; printf 'old\n' > old.txt; git add -A; git commit -qm "Work on something else"
git checkout -q main; git merge -q --no-ff --no-commit old
printf 'one\ntwo of the copy\nthree\nfour\nfive\n' > a.txt; git commit -qam "Merge old"
