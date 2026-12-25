# The swap is only in the open files, and main has changed the same file.
# expects: open
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def total(items):\n    result = 0\n    return result\n\ndef save(basket):\n    basket.lock()\n    basket.write()\n    basket.sync()\n    basket.unlock()\n    basket.log()\n' > cart.py
printf 'other\n' > other.txt
git add -A; git commit -qm 'Start'
git branch old
git worktree add -q -b work ../copy
printf 'def total(items):\n    result = 0\n    return result\n\ndef save(basket):\n    basket.write()\n    basket.lock()\n    basket.sync()\n    basket.unlock()\n    basket.log()\n' > ../copy/cart.py
perl -pi -e 's/result = 0/result = 1/' cart.py; git commit -qam 'Begin with one'
