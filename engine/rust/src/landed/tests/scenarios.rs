//! Real repositories with a known answer. The answers were written down before the comparison ran.

use super::super::model::LandedStatus::{self, Missing, NeverMerged, Unclear, Uncommitted};
use Step::{Checkpoint, Shell};

pub enum Truth {
    /// Work is gone from the target. The text is part of a lost line, or empty for changes to a whole file.
    Lost { status: LandedStatus, path: &'static str, text: &'static str },
    /// So many results of "not certain" are fair for this case.
    Kept { unclear: usize },
}

pub enum Step {
    Shell(&'static str),
    /// Saves the state of a folder.
    Checkpoint(&'static str),
}

pub struct Scenario {
    pub name: &'static str,
    pub truth: Truth,
    pub steps: Vec<Step>,
}

impl Scenario {
    fn lost(name: &'static str, status: LandedStatus, path: &'static str, text: &'static str, steps: Vec<Step>) -> Scenario {
        Scenario { name, truth: Truth::Lost { status, path, text }, steps }
    }

    fn kept(name: &'static str, unclear: usize, steps: Vec<Step>) -> Scenario {
        Scenario { name, truth: Truth::Kept { unclear }, steps }
    }

    /// Lost work that is only called "not certain", because the same history can also be meant.
    pub fn is_known_weak(&self) -> bool {
        ["lines dropped by hand from a squashed block", "agent copied its stale file over the main one"].contains(&self.name)
    }
}

pub fn lost() -> Vec<Scenario> {
    vec![
        Scenario::lost("branch never merged", NeverMerged, "src/auth.swift", "isRateLimited", vec![Shell(r#"
            agent agent-a; add_rate_limit; commit 'Add rate limit'
            main; print -r -- more >> docs/guide.md; commit 'Docs'
        "#)]),
        Scenario::lost("uncommitted edit left in a worktree", Uncommitted, "src/cart.py", "discount", vec![Shell(r#"
            agent agent-a; add_discount
        "#)]),
        Scenario::lost("untracked file left in a worktree", Uncommitted, "src/refund.py", "refunded", vec![Shell(r#"
            agent agent-a; add_refund
        "#)]),
        Scenario::lost("merge with the ours strategy", Missing, "src/cart.py", "discount", vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; print -r -- more >> docs/guide.md; commit 'Docs'
            tick; git merge -q -s ours -m "Merge branch 'agent-a'" agent-a
        "#)]),
        Scenario::lost("conflict in one file taken from our side", Missing, "src/auth.swift", "7200", vec![Shell(r#"
            agent agent-a; change_expiry; add_refund; commit 'Longer sessions and refunds'
            main; sub 's/3600/1800/' src/auth.swift; commit 'Shorter sessions'
            git merge -q agent-a >/dev/null || true; git checkout --ours src/auth.swift 2>/dev/null; commit "Merge branch 'agent-a'"
        "#)]),
        Scenario::lost("one of two hunks dropped in a merge", Missing, "src/cart.py", "0.07", vec![Shell(r#"
            agent agent-a; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; add_discount; commit 'New tax and discount'
            main; sub 's/TAX = 0.06/TAX = 0.065/' src/cart.py; commit 'Tax'
            tick; git merge -q -X ours -m "Merge branch 'agent-a'" agent-a
        "#)]),
        Scenario::lost("commit dropped by a rebase", Missing, "src/refund.py", "refunded", vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'; add_refund; commit 'Add refund'; add_rate_limit; commit 'Add rate limit'
            main; print -r -- more >> docs/guide.md; commit 'Docs'
            at agent-a; tick; GIT_SEQUENCE_EDITOR="sed -i '/Add refund/d'" git rebase -q -i main 2>/dev/null
            main; git merge -q --ff-only agent-a
        "#)]),
        Scenario::lost("file overwritten with an old copy", Missing, "src/cart.py", "discount", vec![Shell(r#"
            cp src/cart.py ../old-cart.py
            agent agent-a; add_discount; commit 'Add discount'
            main; merge agent-a
            cp ../old-cart.py src/cart.py; sub 's/TAX = 0.06/TAX = 0.08/' src/cart.py; commit 'Update tax'
        "#)]),
        Scenario::lost("file checked out from a stale branch", Missing, "src/auth.swift", "isRateLimited", vec![Shell(r#"
            agent agent-b; sub 's/case weakPassword/case weakPassword\n    case unknownUser/' src/auth.swift; commit 'Unknown user error'
            agent agent-a; add_rate_limit; commit 'Add rate limit'
            main; merge agent-a; git checkout agent-b -- src/auth.swift; commit 'Bring in unknown user error'
        "#)]),
        Scenario::lost("branch resolved a merge from main with its own side", Missing, "src/auth.swift", "7200", vec![Shell(r#"
            agent agent-b; sub 's/3600/900/' src/auth.swift; commit 'Short sessions'
            agent agent-a; change_expiry; commit 'Longer sessions'
            main; merge agent-a
            at agent-b; git merge -q main >/dev/null || true; git checkout --ours src/auth.swift 2>/dev/null; commit "Merge branch 'main' into agent-b"
            main; merge agent-b
        "#)]),
        Scenario::lost("squash merge that left out a file", Missing, "src/refund.py", "refunded", vec![Shell(r#"
            agent agent-a; add_discount; add_rate_limit; add_refund; commit 'Add discount, limit and refund'
            main; git merge -q --squash agent-a >/dev/null; git rm -q --cached src/refund.py; rm src/refund.py; tick; git commit -q -m 'Agent A work (#12)'
        "#)]),
        Scenario::lost("two of three commits cherry-picked", Missing, "src/api.js", "deleteUser", vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'; add_refund; commit 'Add refund'
            print -r -- 'export function deleteUser(id) { return request("/users/delete/" + id); }' >> src/api.js; commit 'Delete users'
            main; print -r -- more >> docs/guide.md; commit 'Docs'; tick; git cherry-pick agent-a~2 agent-a~1 >/dev/null
        "#)]),
        Scenario::lost("removed function came back in a merge", Missing, "src/auth.swift", "legacyCheck", vec![Shell(r#"
            agent agent-a; sub 's/\n    func legacyCheck.*?\n    }\n//s' src/auth.swift; add_refund; commit 'Take out the legacy check'
            main; sub 's/let known = /let known = !user.isEmpty \&\& /' src/auth.swift; commit 'Check for empty names'
            git merge -q agent-a >/dev/null || true; git checkout --ours src/auth.swift 2>/dev/null; commit "Merge branch 'agent-a'"
        "#)]),
        Scenario::lost("deleted file came back", Missing, "src/api.js", "", vec![Shell(r#"
            cp src/api.js ../api.js
            agent agent-a; git rm -q src/api.js; add_refund; commit 'Drop the old API client'
            main; merge agent-a -q; git checkout -q main; tick; git reset -q --hard main~1; git merge -q --no-commit --no-ff agent-a >/dev/null; git checkout -q main -- src/api.js; commit "Merge branch 'agent-a'"
        "#)]),
        Scenario::lost("executable bit lost", Missing, "scripts/deploy.sh", "", vec![Shell(r#"
            agent agent-a; chmod 755 scripts/deploy.sh; add_refund; commit 'Make deploy runnable'
            main; git merge -q --squash agent-a >/dev/null; chmod 644 scripts/deploy.sh; commit 'Agent A work'
        "#)]),
        Scenario::lost("binary file lost in a conflict", Missing, "assets/logo.bin", "", vec![Shell(r#"
            agent agent-a; head -c 4000 /dev/zero | tr '\0' '\2' > assets/logo.bin; printf '\0' >> assets/logo.bin; add_refund; commit 'New logo'
            main; head -c 2000 /dev/zero | tr '\0' '\3' > assets/logo.bin; printf '\0' >> assets/logo.bin; commit 'Smaller logo'
            git merge -q agent-a >/dev/null 2>&1 || true; git checkout --ours assets/logo.bin 2>/dev/null; commit "Merge branch 'agent-a'"
        "#)]),
        Scenario::lost("commits on a detached HEAD", NeverMerged, "src/cart.py", "discount", vec![Shell(r#"
            git worktree add -q --detach ../loose; at loose; add_discount; commit 'Add discount'
        "#)]),
        Scenario::lost("only a checkpoint has it", Missing, "src/refund.py", "refunded", vec![
            Shell(r#"agent agent-a; add_refund"#),
            Checkpoint("agent-a"),
            Shell(r#"git worktree remove --force ../agent-a; git branch -q -D agent-a"#),
        ]),
        Scenario::lost("unusual file names lost in a merge", Missing, r#"docs/It's a "plan" ü.md"#, "secret plan", vec![Shell(r#"
            agent agent-a; print -r -- 'the secret plan of the agent' > "docs/It's a \"plan\" ü.md"; commit 'Add plan'
            main; print -r -- more >> docs/guide.md; commit 'Docs'
            tick; git merge -q -s ours -m "Merge branch 'agent-a'" agent-a
        "#)]),
        Scenario::lost("branch deleted before it was merged", Missing, "src/cart.py", "discount", vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; git worktree remove ../agent-a; git checkout -q agent-a; git checkout -q main; git branch -q -D agent-a
        "#)]),
        Scenario::lost("forgotten stash", Uncommitted, "src/cart.py", "discount", vec![Shell(r#"
            agent agent-a; add_discount; git stash -q
        "#)]),
        Scenario::lost("submodule update lost", Missing, "vendor/lib", "", vec![Shell(r#"
            mkdir ../lib; (cd ../lib; git init -q -b main .; print one > lib.txt; git add -A; git commit -q -m one; print two > lib.txt; git commit -qam two)
            git -c protocol.file.allow=always submodule --quiet add ../lib vendor/lib; (cd vendor/lib; git checkout -q HEAD~1); commit 'Add lib'
            two=$(git -C ../lib rev-parse HEAD)
            agent agent-a; git update-index --cacheinfo 160000,$two,vendor/lib; add_refund; git add src; tick; git commit -q -m 'Update lib'
            main; tick; git merge -q -s ours -m "Merge branch 'agent-a'" agent-a; add_refund; commit 'Add refund by hand'
        "#)]),
        Scenario::lost("main was reset after the merge", NeverMerged, "src/cart.py", "discount", vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; merge agent-a; git reset -q --hard main~1; print -r -- more >> docs/guide.md; commit 'Docs'
        "#)]),
        Scenario::lost("squashed work overwritten later, branch gone", Missing, "src/cart.py", "discount", vec![Shell(r#"
            cp src/cart.py ../old-cart.py
            agent agent-a; add_discount; commit 'Add discount'
            main; squash agent-a 'Add discount (#4)'; git worktree remove ../agent-a; git branch -q -D agent-a
            cp ../old-cart.py src/cart.py; sub 's/import os/import os\nimport sys/' src/cart.py; add_refund; commit 'Add refunds'
        "#)]),
        Scenario::lost("later merge favoured the other side", Missing, "src/cart.py", "0.07", vec![Shell(r#"
            agent agent-b; sub 's/TAX = 0.06/TAX = 0.09/' src/cart.py; commit 'Tax for region B'
            agent agent-a; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; commit 'Tax for region A'
            main; merge agent-a; tick; git merge -q -X theirs -m "Merge branch 'agent-b'" agent-b
        "#)]),
        Scenario::lost("indentation fix never merged", NeverMerged, "src/cart.py", "return result", vec![Shell(r#"
            agent agent-a; sub 's/\n    return result/\n        return result/' src/cart.py; commit 'Return early'
        "#)]),
        Scenario::lost("small number change lost, same number elsewhere", Missing, "config.json", r#""timeout": 60"#, vec![Shell(r#"
            agent agent-a; sub 's/"timeout": 30/"timeout": 60/' config.json; add_refund; commit 'Longer timeout'
            main; sub 's/"timeout": 30/"timeout": 20/' config.json; commit 'Shorter timeout'
            git merge -q agent-a >/dev/null || true; git checkout --ours config.json 2>/dev/null; commit "Merge branch 'agent-a'"
        "#)]),
        Scenario::lost("branch without shared history", NeverMerged, "src/refund.py", "refunded", vec![Shell(r#"
            git worktree add -q --detach ../agent-a; at agent-a; git checkout -q --orphan agent-a; git rm -rfq .; mkdir -p src; add_refund; commit 'Refund prototype'
        "#)]),
        Scenario::lost("rebase conflict dropped another agent's lines", Missing, "src/auth.swift", "7200", vec![Shell(r#"
            agent agent-b; sub 's/3600/900/' src/auth.swift; commit 'Short sessions'
            agent agent-a; change_expiry; commit 'Longer sessions'
            main; squash agent-a 'Longer sessions (#3)'
            at agent-b; tick; git rebase -q main >/dev/null 2>&1 || true; git checkout --theirs src/auth.swift 2>/dev/null; git add -A; GIT_EDITOR=true git rebase --continue >/dev/null 2>&1
            main; git merge -q --ff-only agent-b
        "#)]),
        Scenario::lost("symbolic link lost", NeverMerged, "docs/latest.md", "", vec![Shell(r#"
            agent agent-a; ln -s guide.md docs/latest.md; commit 'Link to the latest guide'
        "#)]),
        Scenario::lost("two agents committed in the same second, one branch deleted", Missing, "src/refund.py", "refunded", vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            agent agent-b; add_refund; git add -A; git commit -q -m 'Add refund'
            main; merge agent-a; git worktree remove ../agent-b; git branch -q -D agent-b; git log -1 --format=%H 'HEAD@{0}' >/dev/null
        "#)]),
        Scenario::lost("lines dropped by hand from a squashed block", Missing, "src/cart.py", "round(amount, 2)", vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; git merge -q --squash agent-a >/dev/null; sub 's/return round\(amount, 2\)/return amount/' src/cart.py; commit 'Add discount (#9)'
        "#)]),
    ]
}

pub fn not_lost() -> Vec<Scenario> {
    vec![
        Scenario::kept("normal merge", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; print -r -- more >> docs/guide.md; commit 'Docs'; merge agent-a
        "#)]),
        Scenario::kept("fast-forward", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'; add_refund; commit 'Add refund'
            main; git merge -q --ff-only agent-a
        "#)]),
        Scenario::kept("squash merge", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'; add_refund; commit 'Add refund'
            main; print -r -- more >> docs/guide.md; commit 'Docs'; squash agent-a 'Agent A work (#1)'
        "#)]),
        Scenario::kept("rebased and merged", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'; add_refund; commit 'Add refund'
            main; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; commit 'Tax'
            at agent-a; tick; git rebase -q main; main; git merge -q --ff-only agent-a
        "#)]),
        Scenario::kept("all commits cherry-picked", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'; add_refund; commit 'Add refund'
            main; print -r -- more >> docs/guide.md; commit 'Docs'; tick; git cherry-pick agent-a~1 agent-a >/dev/null
        "#)]),
        Scenario::kept("squashed, then a formatter ran", 0, vec![Shell(r#"
            agent agent-a; print -r -- 'export function search(query, page, size) { return request("/search?q=" + query + "&page=" + page + "&size=" + size); }' >> src/api.js; commit 'Add search'
            main; squash agent-a 'Add search (#2)'
            sub 's/export function search.*//s' src/api.js
            cat >> src/api.js <<'X'
            export function search(
              query,
              page,
              size,
            ) {
              return request(
                '/search?q=' + query + '&page=' + page + '&size=' + size,
              );
            }
            X
            commit 'Run the formatter'
        "#)]),
        Scenario::kept("merged, then moved to another file", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; merge agent-a
            print -r -- 'from cart import total' > src/pricing.py; print >> src/pricing.py
            perl -0ne 'print $1 if /(def discount.*?\n)\n/s' src/cart.py >> src/pricing.py; sub 's/def discount.*?\n\n//s' src/cart.py; commit 'Split pricing out of cart'
        "#)]),
        Scenario::kept("merged, then the file was renamed", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; merge agent-a; git mv src/cart.py src/basket.py; commit 'Rename cart to basket'
        "#)]),
        Scenario::kept("merged, then rewritten on purpose", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; merge agent-a; sub 's/amount = total\(items\) \* percent \/ 100/amount = with_tax(items) * percent \/ 100/' src/cart.py; commit 'Discount includes tax'
        "#)]),
        Scenario::kept("merged, then reverted", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; squash agent-a 'Add discount (#7)'; tick; git revert --no-edit HEAD >/dev/null
        "#)]),
        Scenario::kept("merged, then removed on purpose", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; merge agent-a; sub 's/def discount.*?\n\n//s' src/cart.py; commit 'Remove discounts, sales ended'
        "#)]),
        Scenario::kept("conflict resolved with both sides", 0, vec![Shell(r#"
            agent agent-a; sub 's/import os/import os\nimport decimal/' src/cart.py; commit 'Use decimal'
            main; sub 's/import os/import os\nimport sys/' src/cart.py; commit 'Use sys'
            git merge -q agent-a >/dev/null || true; sub 's/<<<<<<<[^\n]*\n//; s/=======\n//; s/>>>>>>>[^\n]*\n//' src/cart.py; commit "Merge branch 'agent-a'"
        "#)]),
        Scenario::kept("a later branch wrote both wishes into one version", 0, vec![Shell(r#"
            agent agent-a; sub 's/def total\(items\)/def total(items, country="us")/' src/cart.py; add_refund; commit 'Total for a country'
            agent agent-b; sub 's/def total\(items\)/def total(items, discount=0)/' src/cart.py; commit 'Total with a discount'
            main; merge agent-a
            at agent-b; git merge -q main >/dev/null || true
            sub 's/<<<<<<<.*?>>>>>>>[^\n]*\n/def total(items, country="us", discount=0):\n/s' src/cart.py; commit "Merge branch 'main' into agent-b"
            main; merge agent-b
        "#)]),
        Scenario::lost("a later branch forgot one of two lines", Missing, "src/cart.py", "round(result", vec![Shell(r#"
            agent agent-a; sub 's/def total\(items\)/def total(items, country="us")/; s/return result/return round(result * rate(country), 2)/' src/cart.py; commit 'Total for a country'
            agent agent-b; sub 's/def total\(items\)/def total(items, discount=0)/; s/return result/return result - discount/' src/cart.py; commit 'Total with a discount'
            main; merge agent-a
            at agent-b; git merge -q main >/dev/null || true; git checkout --ours src/cart.py 2>/dev/null
            sub 's/items, discount=0/items, country="us", discount=0/' src/cart.py; commit "Merge branch 'main' into agent-b"
            main; merge agent-b
        "#)]),
        Scenario::kept("the merge wrote both wishes into one version, edited since", 0, vec![Shell(r#"
            agent agent-a; sub 's/TAX = 0.06/TAX = rate("us")/' src/cart.py; commit 'Tax by country'
            main; sub 's/TAX = 0.06/TAX = 0.065/' src/cart.py; commit 'Tax'
            git merge -q agent-a >/dev/null || true
            sub 's/<<<<<<<.*?>>>>>>>[^\n]*\n/TAX = rate("us", default=0.065)\n/s' src/cart.py; commit "Merge branch 'agent-a'"
            sub 's/default=0.065/default=0.07/' src/cart.py; commit 'Higher default tax'
        "#)]),
        Scenario::kept("squashed into a block with other indentation", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; cat >> src/cart.py <<'X'

            class Prices:
                def discount(items, percent):
                    amount = total(items) * percent / 100
                    return round(amount, 2)
            X
            commit 'Add discount inside a class'
        "#)]),
        Scenario::kept("amended and reworded, then merged", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'wip'; sub 's/round\(amount, 2\)/round(amount, 3)/' src/cart.py; tick; git add -A; git commit -q --amend -m 'Add discount'
            main; merge agent-a
        "#)]),
        Scenario::kept("commits squashed by an interactive rebase", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'; sub 's/round\(amount, 2\)/round(amount, 3)/' src/cart.py; commit 'More digits'; add_refund; commit 'Add refund'
            tick; GIT_SEQUENCE_EDITOR="sed -i '2,3s/^pick/squash/'" GIT_EDITOR=true git rebase -q -i main >/dev/null 2>&1
            main; print -r -- more >> docs/guide.md; commit 'Docs'; merge agent-a
        "#)]),
        Scenario::kept("empty commit on an open branch", 0, vec![Shell(r#"
            agent agent-a; tick; git commit -q --allow-empty -m 'Start CI'
        "#)]),
        Scenario::kept("change and its own revert on an open branch", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Try discounts'; tick; git revert --no-edit HEAD >/dev/null
        "#)]),
        Scenario::kept("two agents made the same change", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            agent agent-b; add_discount; commit 'Discount function'
            main; merge agent-a
        "#)]),
        Scenario::kept("mode, binary, delete and rename, all squashed", 0, vec![Shell(r#"
            agent agent-a; chmod 755 scripts/deploy.sh; head -c 4000 /dev/zero | tr '\0' '\2' > assets/logo.bin; printf '\0' >> assets/logo.bin; git rm -q src/api.js; git mv docs/guide.md docs/manual.md; commit 'Clean up'
            main; print -r -- '# note' >> src/cart.py; commit 'Note'; squash agent-a 'Clean up (#8)'
        "#)]),
        Scenario::kept("unusual file names, squashed", 0, vec![Shell(r#"
            agent agent-a; print -r -- 'a plan' > "docs/It's a \"plan\" ü.md"; print -r -- 'tabbed' > $'docs/tab\there.md'; print -r -- 'dash' > ./-dash.md; print -r -- 'line' > $'docs/new\nline.md'; print -r -- glob > 'docs/[a]*.md'; commit 'Odd names'
            main; print -r -- more >> docs/guide.md; commit 'Docs'; squash agent-a 'Odd names (#5)'
        "#)]),
        Scenario::kept("submodule update merged", 0, vec![Shell(r#"
            mkdir ../lib; (cd ../lib; git init -q -b main .; print one > lib.txt; git add -A; git commit -q -m one; print two > lib.txt; git commit -qam two)
            git -c protocol.file.allow=always submodule --quiet add ../lib vendor/lib; (cd vendor/lib; git checkout -q HEAD~1); commit 'Add lib'
            two=$(git -C ../lib rev-parse HEAD)
            git checkout -q -b agent-a; (cd vendor/lib; git checkout -q $two); commit 'Update lib'; git checkout -q main; merge agent-a; git -c protocol.file.allow=always submodule --quiet update
        "#)]),
        Scenario::kept("earlier drafts in checkpoints, final version merged", 0, vec![
            Shell(r#"agent agent-a; add_discount; sub 's/round\(amount, 2\)/amount/' src/cart.py"#),
            Checkpoint("agent-a"),
            Shell(r#"at agent-a; sub 's/return amount/return round(amount, 2)/' src/cart.py; commit 'Add discount'; main; squash agent-a 'Add discount (#6)'"#),
        ]),
        Scenario::kept("main merged into the branch twice, then squashed", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; commit 'Tax'
            at agent-a; merge main; add_refund; commit 'Add refund'
            main; add_rate_limit; commit 'Rate limit'; at agent-a; merge main
            main; squash agent-a 'Agent A work (#10)'
        "#)]),
        Scenario::kept("line endings converted later", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; merge agent-a; sub 's/\n/\r\n/g' src/cart.py; commit 'Use Windows line endings'
        "#)]),
        Scenario::kept("lock file regenerated after the merge", 1, vec![Shell(r#"
            print -r -- '{ "left-pad": "1.0.0" }' > package-lock.json; commit 'Lock'
            agent agent-a; print -r -- '{ "left-pad": "1.1.0", "chalk": "5.0.0" }' > package-lock.json; commit 'Add chalk'
            main; merge agent-a; print -r -- '{ "left-pad": "1.2.0", "chalk": "5.1.0" }' > package-lock.json; commit 'Update packages'
        "#)]),
        Scenario::kept("merged, then the file was deleted in a clean-up", 0, vec![Shell(r#"
            agent agent-a; add_refund; commit 'Add refund'
            main; merge agent-a; git rm -q src/refund.py; commit 'Drop refunds, payments does it now'
        "#)]),
        Scenario::kept("experiment thrown away with a reset", 1, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Try something'; git reset -q --hard HEAD~1; add_refund; commit 'Add refund'
            main; merge agent-a
        "#)]),
        Scenario::kept("name changed everywhere later", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; merge agent-a; sub 's/\bitems\b/products/g' src/cart.py; commit 'Say products, not items'
        "#)]),
        Scenario::kept("stash that was applied and merged", 0, vec![Shell(r#"
            agent agent-a; add_discount; git stash -q; git stash apply -q; commit 'Add discount'
            main; squash agent-a 'Add discount (#11)'
        "#)]),
        Scenario::kept("second branch built on the first and changed it", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            agent agent-b agent-a; sub 's/round\(amount, 2\)/round(amount, 3)/' src/cart.py; commit 'Three digits'
            main; merge agent-a; merge agent-b
        "#)]),
        Scenario::kept("imports sorted later", 0, vec![Shell(r#"
            agent agent-a; sub 's/import os/import os\nimport decimal\nimport abc/' src/cart.py; commit 'More imports'
            main; merge agent-a; sub 's/import json\nimport os\nimport decimal\nimport abc/import abc\nimport decimal\nimport json\nimport os/' src/cart.py; commit 'Sort imports'
        "#)]),
        Scenario::kept("shallow clone after a merge", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; merge agent-a; print -r -- more >> docs/guide.md; commit 'Docs'
            cd ..; mv demo-repo full; git clone -q --depth 1 "file://$(here)/full" demo-repo
        "#)]),
    ]
}

/// Written after the comparison had been adjusted to the cases above, to see how it does on new ones.
pub fn second_lost() -> Vec<Scenario> {
    vec![
        Scenario::lost("staged but never committed", Uncommitted, "src/auth.swift", "isRateLimited", vec![Shell(r#"
            agent agent-a; add_rate_limit; git add -A
        "#)]),
        Scenario::lost("pull request conflict kept one side, branch deleted", Missing, "src/api.js", "archiveOrder", vec![Shell(r#"
            agent agent-a; sub 's/(export function ping)/export function archiveOrder(id) {\n  return request("\/orders\/archive\/" + id);\n}\n\n$1/' src/api.js; commit 'Archive orders'
            main; sub 's/(export function ping)/export function printOrder(id) {\n  return request("\/orders\/print\/" + id);\n}\n\n$1/' src/api.js; commit 'Print orders'
            git merge -q agent-a >/dev/null || true; git checkout --ours src/api.js 2>/dev/null; commit 'Merge pull request #12 from demo/agent-a'
            git worktree remove ../agent-a; git branch -q -D agent-a
        "#)]),
        Scenario::lost("agent copied its stale file over the main one", Missing, "src/api.js", "archiveOrder", vec![Shell(r#"
            agent agent-b; sub 's/"\/orders\?user=" \+ user/"\/orders?user=" + user + "&page=1"/' src/api.js
            agent agent-a; sub 's/(export function ping)/export function archiveOrder(id) {\n  return request("\/orders\/archive\/" + id);\n}\n\n$1/' src/api.js; commit 'Archive orders'
            main; merge agent-a; cp ../agent-b/src/api.js src/api.js; commit 'Page through orders'; git -C ../agent-b checkout -q -- .
        "#)]),
        Scenario::lost("files reset by hand before the merge was committed", Missing, "src/refund.py", "refunded", vec![Shell(r#"
            agent agent-a; add_refund; commit 'Add refund'
            main; print -r -- more >> docs/guide.md; commit 'Docs'
            git merge -q --no-commit --no-ff agent-a >/dev/null; git rm -q -f src/refund.py; tick; git commit -q -m "Merge branch 'agent-a'"
        "#)]),
        Scenario::lost("cherry-pick skipped because of a conflict", Missing, "config.json", r#""retries": 5"#, vec![Shell(r#"
            agent agent-a; add_refund; commit 'Add refund'; sub 's/"retries": 3/"retries": 5/' config.json; commit 'More retries'
            main; sub 's/"retries": 3/"retries": 4/' config.json; commit 'One more retry'
            tick; git cherry-pick main..agent-a >/dev/null 2>&1 || git cherry-pick --skip >/dev/null 2>&1
        "#)]),
        Scenario::lost("own lines lost while solving a rebase conflict", Missing, "src/auth.swift", "7200", vec![Shell(r#"
            agent agent-a; change_expiry; add_refund; commit 'Longer sessions and refunds'
            main; sub 's/3600/900/' src/auth.swift; commit 'Short sessions'
            at agent-a; tick; git rebase -q main >/dev/null 2>&1 || true; git checkout --ours src/auth.swift 2>/dev/null; git add -A; GIT_EDITOR=true git rebase --continue >/dev/null 2>&1
            main; git merge -q --ff-only agent-a
        "#)]),
        Scenario::lost("main reset to an older state, branch deleted", Missing, "src/cart.py", "discount", vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; merge agent-a; git reset -q --hard HEAD~1; git worktree remove ../agent-a; git branch -q -D agent-a; print -r -- more >> docs/guide.md; commit 'Docs'
        "#)]),
        Scenario::lost("tests left out of a squash merge", Missing, "tests/test_cart.py", "test_discount", vec![Shell(r#"
            agent agent-a; add_discount; mkdir tests; print -rl -- 'from cart import discount' '' 'def test_discount():' '    assert discount([], 10) == 0' > tests/test_cart.py; commit 'Discount with tests'
            main; git merge -q --squash agent-a >/dev/null; git reset -q tests; rm -r tests; commit 'Discount (#14)'
        "#)]),
        Scenario::lost("old copy brought removed lines back", Missing, "src/auth.swift", "legacyCheck", vec![Shell(r#"
            cp src/auth.swift ../old.swift
            agent agent-a; sub 's/\n    func legacyCheck.*?\n    }\n//s' src/auth.swift; commit 'Take out the legacy check'
            main; merge agent-a; cp ../old.swift src/auth.swift; sub 's/count > 3/count > 7/' src/auth.swift; commit 'Longer passwords'
        "#)]),
        Scenario::lost("deleted in the working files only", Uncommitted, "src/api.js", "", vec![Shell(r#"
            agent agent-a; rm src/api.js
        "#)]),
        Scenario::lost("two stacked branches, none merged", NeverMerged, "src/cart.py", "discount", vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            agent agent-b agent-a; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; commit 'Tax'
        "#)]),
        Scenario::lost("comment lost in a merge", Missing, "src/cart.py", "rate is set by the state", vec![Shell(r#"
            agent agent-a; sub 's/TAX = 0.06/# The rate is set by the state of Idaho.\nTAX = 0.06/' src/cart.py; add_refund; commit 'Explain the tax rate'
            main; sub 's/TAX = 0.06/TAX = 0.065/' src/cart.py; commit 'Tax'
            git merge -q agent-a >/dev/null || true; git checkout --ours src/cart.py 2>/dev/null; commit "Merge branch 'agent-a'"
        "#)]),
        Scenario::lost("both added the same file, one version won", Missing, "src/report.py", "weekly_report", vec![Shell(r#"
            agent agent-b; print -rl -- 'def monthly_report(orders):' '    return len(orders)' > src/report.py; commit 'Monthly report'
            agent agent-a; print -rl -- 'def weekly_report(orders):' '    return sum(orders)' > src/report.py; commit 'Weekly report'
            main; merge agent-a; tick; git merge -q -X theirs -m "Merge branch 'agent-b'" agent-b
        "#)]),
        Scenario::lost("new logo never merged", NeverMerged, "assets/logo.bin", "", vec![Shell(r#"
            agent agent-a; head -c 4000 /dev/zero | tr '\0' '\2' > assets/logo.bin; printf '\0' >> assets/logo.bin; commit 'New logo'
        "#)]),
    ]
}

pub fn second_not_lost() -> Vec<Scenario> {
    vec![
        Scenario::kept("octopus merge of two branches", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            agent agent-b; add_rate_limit; commit 'Add rate limit'
            main; tick; git merge -q -m 'Merge both agents' agent-a agent-b >/dev/null
        "#)]),
        Scenario::kept("merge reverted as a whole", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'; add_refund; commit 'Add refund'
            main; merge agent-a; tick; git revert --no-edit -m 1 HEAD >/dev/null
        "#)]),
        Scenario::kept("replaced by another design, with other changes", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; merge agent-a; sub 's/def discount.*?\n\n//s' src/cart.py; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; print -rl -- 'class PriceRules:' '    def apply(self, order):' '        return order' > src/rules.py; commit 'Replace the discount function with price rules'
        "#)]),
        Scenario::kept("function split in two later", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; merge agent-a; sub 's/    amount = total\(items\) \* percent \/ 100\n    return round\(amount, 2\)/    return to_cents(share(items, percent))\n\ndef share(items, percent):\n    return total(items) * percent \/ 100\n\ndef to_cents(amount):\n    return round(amount, 2)/' src/cart.py; commit 'Split discount into steps'
        "#)]),
        Scenario::kept("spaces turned into tabs after the merge", 0, vec![Shell(r#"
            agent agent-a; add_discount; add_rate_limit; commit 'Discount and limit'
            main; merge agent-a; sub 's/    /\t/g' src/cart.py; sub 's/    /\t/g' src/auth.swift; commit 'Use tabs'
        "#)]),
        Scenario::kept("main merged back into a finished branch", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; merge agent-a; print -r -- more >> docs/guide.md; commit 'Docs'; at agent-a; merge main
        "#)]),
        Scenario::kept("same line improved in two merged rounds", 0, vec![Shell(r#"
            agent agent-a; change_expiry; commit 'Two hours'; main; merge agent-a
            at agent-a; git merge -q --ff-only main; sub 's/7200/14400/' src/auth.swift; commit 'Four hours'; main; merge agent-a
        "#)]),
        Scenario::kept("second agent changed the first one's work, then merged", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'; main; merge agent-a
            agent agent-b; sub 's/return round\(amount, 2\)/return int(amount)/' src/cart.py; commit 'Whole dollars only'; main; merge agent-b
        "#)]),
        Scenario::kept("version number raised twice", 0, vec![Shell(r#"
            print -r -- 'version = "1.0.0"' > version.toml; commit 'Version'
            agent agent-a; print -r -- 'version = "1.1.0"' > version.toml; add_refund; commit 'Version 1.1.0'
            main; merge agent-a; print -r -- 'version = "1.2.0"' > version.toml; print -r -- done >> docs/guide.md; commit 'Version 1.2.0'
        "#)]),
        Scenario::kept("change log entries from both sides", 0, vec![Shell(r#"
            print -rl -- '# Changes' '' '- First release' > CHANGES.md; commit 'Change log'
            agent agent-a; sub 's/- First/- Discounts for loyal customers\n- First/' CHANGES.md; commit 'Log discounts'
            agent agent-b; sub 's/- First/- Refunds within thirty days\n- First/' CHANGES.md; commit 'Log refunds'
            main; merge agent-a; git merge -q agent-b >/dev/null || true; sub 's/<<<<<<<[^\n]*\n//; s/=======\n//; s/>>>>>>>[^\n]*\n//' CHANGES.md; commit "Merge branch 'agent-b'"
        "#)]),
        Scenario::kept("JSON spread over several lines later", 0, vec![Shell(r#"
            agent agent-a; sub 's/"logLevel": "info"/"logLevel": "info",\n  "regions": ["north", "south", "east"]/' config.json; commit 'Regions'
            main; squash agent-a 'Regions (#15)'; sub 's/\["north", "south", "east"\]/[\n    "north",\n    "south",\n    "east"\n  ]/' config.json; commit 'Format'
        "#)]),
        Scenario::kept("function moved within the file", 0, vec![Shell(r#"
            agent agent-a; add_discount; commit 'Add discount'
            main; merge agent-a; perl -0ne 'print "\n$1" if /(def discount.*?\n)\n/s' src/cart.py > ../part; sub 's/def discount.*?\n\n//s' src/cart.py; cat ../part >> src/cart.py; commit 'Reorder'
        "#)]),
        Scenario::kept("rebase conflict solved by adapting the text", 1, vec![Shell(r#"
            agent agent-a; sub 's/result \+= item\["price"\] \* item\["count"\]/result += item["price"] * item.get("count", 1)/' src/cart.py; commit 'Count is optional'
            main; sub 's/result \+= item\["price"\] \* item\["count"\]/result += item["net_price"] * item["count"]/' src/cart.py; commit 'Net prices'
            at agent-a; tick; git rebase -q main >/dev/null 2>&1 || true; sub 's/<<<<<<<.*?>>>>>>>[^\n]*\n/        result += item["net_price"] * item.get("count", 1)\n/s' src/cart.py; git add -A; GIT_EDITOR=true git rebase --continue >/dev/null 2>&1
            main; git merge -q --ff-only agent-a
        "#)]),
        Scenario::kept("stash popped and merged", 0, vec![Shell(r#"
            agent agent-a; add_discount; git stash -q; git stash pop -q; commit 'Add discount'; main; merge agent-a
        "#)]),
        Scenario::kept("only blank lines on an open branch", 0, vec![Shell(r#"
            agent agent-a; print >> src/cart.py; print >> src/cart.py; commit 'Blank lines'
        "#)]),
        Scenario::kept("snapshots that another tool left behind", 0, vec![Shell(r#"
            agent agent-a; add_discount; sub 's/round\(amount, 2\)/amount/' src/cart.py; git add -A
            GIT_AUTHOR_EMAIL=snapshot@tool.local GIT_COMMITTER_EMAIL=snapshot@tool.local git commit-tree $(git write-tree) -p HEAD -m 'tool snapshot' >/dev/null
            sub 's/return amount/return round(amount, 2)/' src/cart.py; commit 'Add discount'; main; merge agent-a
        "#)]),
        Scenario::kept("drafts in a squashed and deleted branch", 0, vec![Shell(r#"
            agent agent-a; add_discount; sub 's/round\(amount, 2\)/amount/' src/cart.py; commit 'First try'
            sub 's/return amount/return round(amount, 2)/' src/cart.py; commit 'Round it'; add_refund; commit 'Add refund'
            main; squash agent-a 'Discounts and refunds (#16)'; git worktree remove ../agent-a; git branch -q -D agent-a
        "#)]),
        Scenario::kept("amended commit in a squashed and deleted branch", 0, vec![Shell(r#"
            agent agent-a; add_discount; sub 's/round\(amount, 2\)/amount/' src/cart.py; commit 'Discount draft'
            sub 's/return amount/return round(amount, 2)/' src/cart.py; tick; git add -A; git commit -q --amend -m 'Add discount'
            main; squash agent-a 'Discounts (#17)'; git worktree remove ../agent-a; git branch -q -D agent-a
        "#)]),
        Scenario::kept("soft reset, one new commit, merged and deleted", 1, vec![Shell(r#"
            agent agent-a; add_discount; sub 's/round\(amount, 2\)/amount/' src/cart.py; commit 'Draft one'; add_refund; commit 'Draft two'
            git reset -q --soft main; sub 's/return amount/return round(amount, 2)/' src/cart.py; commit 'Discounts and refunds'
            main; merge agent-a; git worktree remove ../agent-a; git branch -q -D agent-a
        "#)]),
        Scenario::kept("removed together with another change, message says so", 0, vec![Shell(r#"
            agent agent-a; add_rate_limit; commit 'Add rate limit'
            main; merge agent-a; sub 's/    func isRateLimited.*?\n    }\n\n//s' src/auth.swift; sub 's/3600/1800/' src/auth.swift; commit 'Rate limits move to the gateway, shorter sessions'
        "#)]),
        Scenario::kept("import removed once nothing used it", 0, vec![Shell(r#"
            agent agent-a; sub 's/import os/import os\nimport decimal/' src/cart.py; add_discount; commit 'Discount with decimal'
            main; merge agent-a; sub 's/import decimal\n//' src/cart.py; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; commit 'New tax rate'
        "#)]),
    ]
}

/// Cases that a random simulation got wrong at first.
pub fn from_simulation() -> Vec<Scenario> {
    vec![
        Scenario::kept("branch removes a function while main renames the file", 0, vec![Shell(r#"
            agent agent-a; sub 's/def save.*//s' src/cart.py; commit 'Saving moves to the server'
            main; git mv src/cart.py src/basket.py; commit 'Rename cart to basket'; merge agent-a
            ! grep -q 'def save' src/basket.py
        "#)]),
        Scenario::kept("branch changes a line that main wrapped", 0, vec![Shell(r#"
            agent agent-a; sub 's/result \+= item\["price"\] \* item\["count"\]/result += item["net"] * item["count"]/' src/cart.py; commit 'Use net prices'
            main; sub 's/result \+= item\["price"\] \* item\["count"\]/result += (\n            item["price"]\n            * item["count"]\n        )/' src/cart.py; commit 'Format'
            tick; git merge -q --no-ff -m "Merge branch 'agent-a'" agent-a >/dev/null || { git show agent-a:src/cart.py > src/cart.py; git add -A; git commit -q -m "Merge branch 'agent-a'"; }
        "#)]),
        Scenario::lost("merge drops main's lines after main renamed the file", Missing, "src/basket.py", "amount = total", vec![Shell(r#"
            agent agent-a; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; commit 'New tax rate'
            main; git mv src/cart.py src/basket.py; commit 'Rename cart to basket'
            add_discount src/basket.py; commit 'Add discount'
            tick; git merge -q --no-commit --no-ff agent-a >/dev/null; git show agent-a:src/cart.py > src/basket.py; git add -A; git commit -q -m "Merge branch 'agent-a'"
        "#)]),
        Scenario::lost("old copy on main undoes the work of two commits", Missing, "src/cart.py", "amount = total", vec![Shell(r#"
            cp src/cart.py ../old.py; add_discount; commit 'Add discount'
            sub 's/def load/def count(items):\n    known = [item for item in items if item]\n    return len(known)\n\ndef load/' src/cart.py; commit 'Count the items'
            cp ../old.py src/cart.py; sub 's/ping/pong/' src/api.js; commit 'Rename the health check'
        "#)]),
        Scenario::kept("work on main renamed and then edited", 0, vec![Shell(r#"
            add_discount; commit 'Add discount'; git mv src/cart.py src/basket.py; commit 'Rename cart to basket'
            sub 's/TAX = 0.06/TAX = 0.07/' src/basket.py; commit 'New tax rate'
        "#)]),
        Scenario::lost("one function of main dropped without a word", Unclear, "src/cart.py", "amount = total", vec![Shell(r#"
            add_discount; commit 'Add discount'
            sub 's/def discount.*?\n\n//s' src/cart.py; sub 's/ping/pong/' src/api.js; commit 'Rename the health check'
        "#)]),
    ]
}
