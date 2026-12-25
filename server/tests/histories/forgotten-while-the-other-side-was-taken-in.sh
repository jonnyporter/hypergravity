# Another branch takes main in and drops the lines there, and main moves on to that branch.
# expects: lost 2
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def total(items):\n    result = 0\n    return result\n\ndef save(basket):\n    basket.write()\n' > cart.py
printf 'other\n' > other.txt
git add -A; git commit -qm 'Start'
git branch other
git worktree add -q -b work ../copy
printf 'def total(items):\n    result = 0\n    for item in items:\n        result += item.price * item.count\n    return result\n\ndef save(basket):\n    basket.write()\n' > ../copy/cart.py
git -C ../copy add -A; git -C ../copy commit -qm 'Add up the prices'
git merge -q --no-ff work -m 'Merge work'
git checkout -q other
printf 'theirs\n' > other.txt; git commit -qam 'Work on something else'
git merge -q --no-ff --no-commit main
git show other:cart.py > cart.py
git add -A; git commit -qm 'Merge main into other'
git checkout -q main
git merge -q --ff-only other
