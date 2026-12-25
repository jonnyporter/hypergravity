# Somebody who has the finished work swaps the lines again on a branch.
# expects: arrived, 1 changed
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def total(items):\n    result = 0\n    return result\n\ndef save(basket):\n    basket.lock()\n    basket.write()\n    basket.sync()\n    basket.unlock()\n    basket.log()\n' > cart.py
printf 'other\n' > other.txt
git add -A; git commit -qm 'Start'
git branch old
git worktree add -q -b work ../copy
printf 'def total(items):\n    result = 0\n    return result\n\ndef save(basket):\n    basket.write()\n    basket.lock()\n    basket.sync()\n    basket.unlock()\n    basket.log()\n' > ../copy/cart.py
git -C ../copy commit -qam 'Write before the lock'
git merge -q --no-ff work -m 'Merge work'
git checkout -q -b later
git show old:cart.py > cart.py; printf 'later\n' > other.txt; git commit -qam 'Lock first'
git checkout -q main
printf 'more\n' > more.txt; git add -A; git commit -qm 'More'
git merge -q --no-ff later -m 'Merge later'
