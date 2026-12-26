# After the merge, the function moves to a file of its own that gets more lines at once.
# expects: arrived 0
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def total(items):\n    result = 0\n    return result\n\ndef save(basket):\n    basket.write()\n' > cart.py
printf 'other\n' > other.txt
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
printf 'def total(items):\n    result = 0\n    for item in items:\n        result += item.price * item.count\n    return result\n\ndef save(basket):\n    basket.write()\n' > ../copy/cart.py
git -C ../copy add -A; git -C ../copy commit -qm 'Add up the prices'
git merge -q --no-ff work -m 'Merge work'
printf '"""Sums."""\n\nimport decimal\n\ndef total(items):\n    result = 0\n    for item in items:\n        result += item.price * item.count\n    return result\n' > sums.py
printf 'def save(basket):\n    basket.write()\n' > cart.py
git add -A; git commit -qm 'Move the sums'
