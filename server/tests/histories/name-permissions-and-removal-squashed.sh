# A new name, permissions and a removed file are squashed, and the copy takes main in.
# expects: arrived 0
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def total(items):\n    result = 0\n    return result\n\ndef save(basket):\n    basket.write()\n' > cart.py
printf 'other\n' > other.txt
git add -A; git commit -qm "Start"
git branch old
git worktree add -q -b work ../copy
git -C ../copy mv cart.py basket.py; printf "#!/bin/sh\necho hello\n" > ../copy/run.sh; chmod +x ../copy/run.sh; git -C ../copy rm -q other.txt; git -C ../copy add -A; git -C ../copy commit -qm "Names"
git merge -q --squash work >/dev/null; git commit -qm "Names (#4)"; printf "more\n" > more.txt; git add -A; git commit -qm "More"
git -C ../copy merge -q --no-edit main
