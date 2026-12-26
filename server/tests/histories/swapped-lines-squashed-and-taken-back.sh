# Two lines change places, squashed into main, and a revert puts them back.
# expects: lost 1
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def total(items):\n    result = 0\n    return result\n\ndef save(basket):\n    basket.lock()\n    basket.write()\n    basket.sync()\n    basket.unlock()\n    basket.log()\n' > cart.py
printf 'other\n' > other.txt
git add -A; git commit -qm 'Start'
git branch old
git worktree add -q -b work ../copy
printf 'def total(items):\n    result = 0\n    return result\n\ndef save(basket):\n    basket.write()\n    basket.lock()\n    basket.sync()\n    basket.unlock()\n    basket.log()\n' > ../copy/cart.py
git -C ../copy commit -qam 'Write before the lock'
git merge -q --squash work >/dev/null; git commit -qm 'Write before the lock (#4)'
git revert --no-edit HEAD >/dev/null
