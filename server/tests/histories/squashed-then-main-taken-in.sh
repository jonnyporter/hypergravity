# Squashed into main, then the copy takes main in and nothing else happens.
# expects: arrived 0
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def total(items):\n    result = 0\n    return result\n\ndef save(basket):\n    basket.write()\n' > cart.py
printf 'other\n' > other.txt
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
printf 'def total(items):\n    result = 0\n    for item in items:\n        result += item.price * item.count\n    return result\n\ndef save(basket):\n    basket.write()\n' > ../copy/cart.py
git -C ../copy add -A; git -C ../copy commit -qm 'Add up the prices'
git merge -q --squash work >/dev/null; git commit -qm 'Add up the prices (#4)'
printf 'more\n' >> other.txt; git commit -qam 'More'
git -C ../copy merge -q --no-edit main
