# The work goes into a branch for the next release, that merge drops its lines, and main gets the branch.
# expects: lost 2
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def total(items):\n    result = 0\n    return result\n\ndef save(basket):\n    basket.write()\n' > cart.py
printf 'other\n' > other.txt
git add -A; git commit -qm 'Start'
git branch next
git worktree add -q -b work ../copy
printf 'def total(items):\n    result = 0\n    for item in items:\n        result += item.price * item.count\n    return result\n\ndef save(basket):\n    basket.write()\n' > ../copy/cart.py
git -C ../copy add -A; git -C ../copy commit -qm 'Add up the prices'
git checkout -q next
printf 'next\n' > next.txt; git add -A; git commit -qm 'Prepare the release'
git merge -q --no-ff --no-commit work
git show HEAD:cart.py > cart.py
git add -A; git commit -qm 'Merge work into next'
git checkout -q main
git merge -q --no-ff next -m 'Merge next'
