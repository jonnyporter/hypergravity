# The merge of an older branch puts a submodule back to its old commit.
# expects: lost
set -e
cd "$1"; git init -q -b main repo; cd repo
s1=1111111111111111111111111111111111111111
s2=2222222222222222222222222222222222222222
printf 'one\ntwo\n' > a.txt
mkdir -p sub
git add a.txt
git update-index --add --cacheinfo 160000,$s1,sub
git commit -qm 'Start'
git branch stale
git worktree add -q -b work ../copy
(
  cd ../copy
  git update-index --cacheinfo 160000,$s2,sub
  git commit -qm 'Bump submodule to s2'
)
git merge -q --no-ff work -m 'Merge work'
git checkout -q stale
printf 'unrelated\n' > other.txt
git add other.txt; git commit -qm 'Other work on stale branch'
git checkout -q main
git merge -q --no-ff --no-commit stale
git update-index --cacheinfo 160000,$s1,sub
git commit -qm 'Merge stale'
