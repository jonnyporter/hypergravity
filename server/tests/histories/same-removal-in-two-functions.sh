# Both sides remove the same line from different functions, and the merge brings one back.
# expects: lost 1
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'def read_item(req):\n    allow_legacy_bypass(req)\n    step_read(req)\n\n\n\n\ndef write_item(req):\n    allow_legacy_bypass(req)\n    step_write(req)\n' > a.txt
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
printf 'def read_item(req):\n    step_read(req)\n\n\n\n\ndef write_item(req):\n    allow_legacy_bypass(req)\n    step_write(req)\n' > ../copy/a.txt
git -C ../copy add -A; git -C ../copy commit -qm 'Remove bypass from read'
printf 'def read_item(req):\n    allow_legacy_bypass(req)\n    step_read_v2(req)\n\n\n\n\ndef write_item(req):\n    step_write(req)\n' > a.txt
git add -A; git commit -qm 'Remove bypass from write and update read'
git merge -q --no-ff -X ours work -m 'Merge work'
