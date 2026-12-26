# The copy takes main in, and drops its own work for what main has.
# expects: nothing
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def total(items):\n    result = 0\n    return result\n\ndef save(basket):\n    basket.write()\n' > cart.py
printf 'other\n' > other.txt
git add -A; git commit -qm "Start"
git branch old
git worktree add -q -b work ../copy
printf 'def total(items):\n    result = 0\n    for item in items:\n        result += item.price * item.count\n    return result\n\ndef save(basket):\n    basket.write()\n' > ../copy/cart.py
git -C ../copy add -A; git -C ../copy commit -qm "Add up the prices"
printf "def total(items):\n    result = 0\n    return result + sum(items)\n\ndef save(basket):\n    basket.write()\n" > cart.py; git commit -qam "Add up in another way"
git -C ../copy merge -q --no-edit main >/dev/null 2>&1 || true
git -C ../copy checkout -q --theirs cart.py; git -C ../copy add -A; git -C ../copy commit -qm "Take main in"
