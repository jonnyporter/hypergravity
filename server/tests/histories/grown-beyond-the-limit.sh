# The merge drops lines from a file that has become too large to compare as a text.
# expects: lost 3
set -e
cd "$1"; git init -q -b main repo; cd repo
awk 'BEGIN { for (i=1; i<=38000; i++) printf "record %06d payload value alpha beta gamma delta\n", i }' > data.txt
git add -A; git commit -qm 'Start'
git worktree add -q -b work ../copy
(
  cd ../copy
  printf 'added_rule_one = 101\nadded_rule_two = 202\nadded_rule_three = 303\n' >> data.txt
  git add -A; git commit -qm 'Add three rules to data.txt'
)
awk 'BEGIN { for (i=38001; i<=46000; i++) printf "record %06d payload value alpha beta gamma delta\n", i }' >> data.txt
git add -A; git commit -qm 'Grow data.txt past 2 MB'
git merge -q --no-ff -s ours work -m 'Merge work'
