# A line moves up three places, the other side changes one of those between, and the merge takes its version.
# expects: lost 1
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def total(items):\n    result = 0\n    return result\n\ndef save(basket):\n    basket.lock()\n    basket.write()\n    basket.sync()\n    basket.unlock()\n    basket.log()\n' > cart.py
printf 'other\n' > other.txt
git add -A; git commit -qm 'Start'
git branch old
git worktree add -q -b work ../copy
printf 'def total(items):\n    result = 0\n    return result\n\ndef save(basket):\n    basket.unlock()\n    basket.lock()\n    basket.write()\n    basket.sync()\n    basket.log()\n' > ../copy/cart.py
git -C ../copy commit -qam 'Unlock first'
git merge -q --no-ff work -m 'Merge work'
git checkout -q old
perl -pi -e 's/basket.write\(\)/basket.write(all=True)/' cart.py; git commit -qam 'Write all'
git checkout -q main
git merge -q --no-ff --no-commit old >/dev/null || true
git show old:cart.py > cart.py
git add -A; git commit -qm 'Merge old'
