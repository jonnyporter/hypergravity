# The merge drops a line, and a comment has the same words.
# expects: lost 1
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def checkout(order):\n    charge_card(order)\n' > a.txt
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
printf 'def checkout(order):\n    verify_payment_signature(order)\n    charge_card(order)\n' > ../copy/a.txt
git -C ../copy add -A; git -C ../copy commit -qm 'Verify payment signature'
printf 'def checkout(order):\n    # TODO: verify_payment_signature(order)\n    charge_card(order)\n' > a.txt
git add -A; git commit -qm 'Note signature todo'
git merge -q --no-ff -s ours work -m 'Merge work'
