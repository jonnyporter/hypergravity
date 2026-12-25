# The merge drops only the `return False` of a new block.
# expects: lost 1
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def handle(req):\n    process_request(req)\n    return True\n' > a.txt
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
printf 'def handle(req):\n    if not check_auth_token(req):\n        log_rejected_request(req)\n        return False\n    process_request(req)\n    return True\n' > ../copy/a.txt
git -C ../copy add -A; git -C ../copy commit -qm 'Reject unauthenticated requests'
git merge -q --no-ff --no-commit work
printf 'def handle(req):\n    if not check_auth_token(req):\n        log_rejected_request(req)\n    process_request(req)\n    return True\n' > a.txt
git add -A; git commit -qm 'Merge work'
