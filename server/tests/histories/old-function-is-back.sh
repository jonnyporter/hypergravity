# The work deletes a function, and a merge of a branch from before that has it again.
# expects: lost 3
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def total(items):\n    result = 0\n    return result\n\ndef save(basket):\n    basket.write()\n' > cart.py
printf 'other\n' > other.txt
git add -A; git commit -qm 'Start'
git branch old
git worktree add -q -b work ../copy
printf 'def total(items):\n    result = 0\n    return result\n' > ../copy/cart.py
git -C ../copy commit -qam 'Remove what nobody uses'
git merge -q --no-ff work -m 'Merge work'
git checkout -q old
printf 'old\n' > other.txt; git commit -qam 'Work on something else'
git checkout -q main
git merge -q --no-ff --no-commit old
git show old:cart.py > cart.py
git add -A; git commit -qm 'Merge old'
