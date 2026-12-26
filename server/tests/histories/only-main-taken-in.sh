# No work of its own, the copy only takes main in.
# expects: nothing
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def total(items):\n    result = 0\n    return result\n\ndef save(basket):\n    basket.write()\n' > cart.py
printf 'other\n' > other.txt
git add -A; git commit -qm "Start"
git branch old
git worktree add -q -b work ../copy
printf "more\n" >> other.txt; git commit -qam "More"
git -C ../copy merge -q main
