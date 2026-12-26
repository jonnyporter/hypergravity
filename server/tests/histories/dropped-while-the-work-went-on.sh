# Dropped by the merge of an old branch while the work goes on. The copy takes that in without a word and is merged again.
# expects: lost 2
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def total(items):\n    result = 0\n    return result\n\ndef save(basket):\n    basket.write()\n' > cart.py
printf 'other\n' > other.txt
git add -A; git commit -qm "Start"
git branch old
git worktree add -q -b work ../copy
printf 'def total(items):\n    result = 0\n    for item in items:\n        result += item.price * item.count\n    return result\n\ndef save(basket):\n    basket.write()\n' > ../copy/cart.py
git -C ../copy add -A; git -C ../copy commit -qm "Add up the prices"
git merge -q --no-ff work -m "Merge work"
printf "more of it\n" > ../copy/more.txt; git -C ../copy add -A; git -C ../copy commit -qm "More of it"
git checkout -q old
printf 'old\n' > old.txt; git add -A; git commit -qm "Work on something else"
git checkout -q main
git merge -q --no-ff --no-commit old
git show old:cart.py > cart.py
git add -A; git commit -qm "Merge old"
git -C ../copy merge -q --no-edit main
git merge -q --no-ff work -m "Merge work again"
