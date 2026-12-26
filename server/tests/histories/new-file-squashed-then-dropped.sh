# A new file is squashed, somebody changes a line of it in main, the copy takes that in, and a merge drops the file.
# expects: lost 4
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def total(items):\n    result = 0\n    return result\n\ndef save(basket):\n    basket.write()\n' > cart.py
printf 'other\n' > other.txt
git add -A; git commit -qm "Start"
git branch old
git worktree add -q -b work ../copy
printf "one\ntwo\nthree\nfour\nfive\n" > ../copy/new.txt; git -C ../copy add -A; git -C ../copy commit -qm "Five lines"
git merge -q --squash work >/dev/null; git commit -qm "Five lines (#4)"
printf "one\ntwo\ndrei\nfour\nfive\n" > new.txt; git commit -qam "Another word"
git -C ../copy merge -q --no-edit -X theirs main
git checkout -q old; printf "old\n" > old.txt; git add -A; git commit -qm "Work on something else"; git checkout -q main; git merge -q --no-ff --no-commit old; git rm -qf new.txt; git commit -qm "Merge old"
