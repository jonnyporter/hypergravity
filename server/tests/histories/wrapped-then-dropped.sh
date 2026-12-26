# A formatter wraps a line, then the merge of an older branch drops it.
# expects: lost 1
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def price(order):\n    return 0\n' > a.txt
git add -A; git commit -qm 'Start'
git branch other
git worktree add -q -b work ../copy
printf 'def price(order):\n    return compute_shipping_cost(order_id, destination_country, package_weight)\n' > ../copy/a.txt
git -C ../copy add -A; git -C ../copy commit -qm 'Compute shipping cost'
git merge -q --no-ff work -m 'Merge work'
printf 'def price(order):\n    return compute_shipping_cost(\n        order_id,\n        destination_country,\n        package_weight,\n    )\n' > a.txt
git add -A; git commit -qm 'Format code'
git checkout -q other
printf 'def price(order):\n    return fallback_price(order)\n' > a.txt
git add -A; git commit -qm 'Add fallback price'
git checkout -q main
git merge -q --no-ff -X theirs other -m 'Merge other'
