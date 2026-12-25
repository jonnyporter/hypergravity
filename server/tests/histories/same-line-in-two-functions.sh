# Both sides add the same line to different functions, and the merge keeps only one.
# expects: lost 1
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def read_item(req):\n    step_read(req)\n    return 1\n\n\n\n\ndef write_item(req):\n    step_write(req)\n    return 2\n' > a.txt
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
printf 'def read_item(req):\n    verify_session_token(req)\n    step_read(req)\n    return 1\n\n\n\n\ndef write_item(req):\n    step_write(req)\n    return 2\n' > ../copy/a.txt
git -C ../copy add -A; git -C ../copy commit -qm 'Verify token on read'
printf 'def read_item(req):\n    step_read_v2(req)\n    return 1\n\n\n\n\ndef write_item(req):\n    verify_session_token(req)\n    step_write(req)\n    return 2\n' > a.txt
git add -A; git commit -qm 'Verify token on write and update read'
git merge -q --no-ff -X ours work -m 'Merge work'
