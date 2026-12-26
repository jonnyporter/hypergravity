# A clean merge of a file that Git is told not to compare.
# expects: arrived
set -e
cd "$1"; git init -q -b main repo; cd repo
printf 'data.txt -diff\n' > .gitattributes
awk 'BEGIN { for (i=1; i<=20; i++) printf "line %02d\n", i }' > data.txt
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
(
  cd ../copy
  sed 's/^line 01$/line 01 from work/' data.txt > data.tmp && mv data.tmp data.txt
  git add -A; git commit -qm 'Edit first line'
)
sed 's/^line 20$/line 20 from main/' data.txt > data.tmp && mv data.tmp data.txt
git add -A; git commit -qm 'Edit last line'
git merge -q --no-ff work -m 'Merge work'
