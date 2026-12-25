# Commits right on main, and a merge of an older branch drops them.
# expects: lost 2
set -e
cd "$1"; git init -q -b main copy; cd copy
printf 'def total(items):\n    result = 0\n    return result\n' > cart.py
printf 'other\n' > other.txt
git add -A; git commit -qm 'Start'
git branch old
printf 'def total(items):\n    result = 0\n    for item in items:\n        result += item.price * item.count\n    return result\n' > cart.py
git commit -qam 'Add up the prices'
git checkout -q old
printf 'old\n' > other.txt; git commit -qam 'Work on something else'
git checkout -q main
git merge -q --no-ff --no-commit old
git show old:cart.py > cart.py
git add -A; git commit -qm 'Merge old'
