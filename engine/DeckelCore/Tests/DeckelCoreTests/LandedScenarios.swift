import DeckelCore
import Foundation
import Testing

/// One real repository with a known answer. The answers were written down before the comparison ran.
struct LandedScenario: Sendable, CustomTestStringConvertible {
    enum Truth: Sendable {
        /// Work is gone from the target. `text` is part of a lost line, or empty for changes to a whole file.
        case lost(LandedStatus, path: String, text: String)
        case notLost
    }

    enum Step: Sendable {
        case shell(String)
        /// Seals a Deckel checkpoint of a worktree.
        case checkpoint(String)
    }

    let name: String
    let truth: Truth
    var steps: [Step]
    /// Results of "not certain" that are fair for this case.
    var allowedUnclear = 0
    /// Lost work that Deckel only calls "not certain", because the same history can also be meant.
    var isKnownWeak: Bool { Self.knownWeak.contains(name) }
    static let knownWeak: Set<String> = ["lines dropped by hand from a squashed block", "agent copied its stale file over the main one"]

    var testDescription: String { name }

    init(_ name: String, _ truth: Truth, allowedUnclear: Int = 0, _ script: String) {
        self.init(name, truth, allowedUnclear: allowedUnclear, steps: [.shell(script)])
    }

    init(_ name: String, _ truth: Truth, allowedUnclear: Int = 0, steps: [Step]) {
        self.name = name
        self.truth = truth
        self.allowedUnclear = allowedUnclear
        self.steps = steps
    }

    /// Shell helpers. Commits are ten minutes apart and start five days ago.
    static let helpers = #"""
    [[ -f ../clock ]] || print $(( $(date +%s) - 432000 )) > ../clock
    tick() { local c=$(( $(<$B/clock) + 600 )); print $c > $B/clock; export GIT_AUTHOR_DATE="@$c +0000" GIT_COMMITTER_DATE="@$c +0000"; }
    B=${PWD:h}
    commit() { tick; git add -A; git commit -q -m "$1"; }
    merge() { tick; git merge -q --no-ff -m "Merge branch '$1'" $1 >/dev/null; }
    squash() { tick; git merge -q --squash $1 >/dev/null; git commit -q -m "$2"; }
    # Fails when nothing changed, so that a case cannot pass because its edit did not happen.
    sub() { local old="$(shasum "$2")"; perl -0pi -e "$1" "$2"; [[ "$(shasum "$2")" != "$old" ]]; }
    agent() { git -C $B/demo-repo worktree add -q -b $1 $B/$1 ${2:-main}; cd $B/$1; }
    at() { cd $B/$1; }
    main() { cd $B/demo-repo; }
    """#

    static let start = #"""
    git init -q -b main .
    mkdir -p src docs scripts assets
    cat > src/auth.swift <<'X'
    import Foundation

    struct Session {
        let token: String
        let expires: Date
    }

    final class AuthService {
        private var sessions: [String: Session] = [:]

        func login(user: String, password: String) throws -> Session {
            guard password.count > 3 else { throw AuthError.weakPassword }
            let session = Session(token: UUID().uuidString, expires: Date().addingTimeInterval(3600))
            sessions[user] = session
            return session
        }

        func logout(user: String) {
            sessions[user] = nil
        }

        func legacyCheck(user: String) -> Bool {
            let known = sessions.keys.contains(user)
            return known
        }
    }

    enum AuthError: Error {
        case weakPassword
    }
    X
    cat > src/cart.py <<'X'
    import json
    import os

    TAX = 0.06

    def total(items):
        result = 0
        for item in items:
            result += item["price"] * item["count"]
        return result

    def with_tax(items):
        return total(items) * (1 + TAX)

    def load(path):
        with open(path) as handle:
            return json.load(handle)

    def save(path, items):
        with open(path, "w") as handle:
            json.dump(items, handle)
    X
    cat > src/api.js <<'X'
    import { request } from "./http";

    export function getUser(id) {
      return request("/users/" + id);
    }

    export function listOrders(user) {
      return request("/orders?user=" + user);
    }

    export function ping() {
      return request("/ping");
    }
    X
    cat > config.json <<'X'
    {
      "name": "demo",
      "timeout": 30,
      "retries": 3,
      "cacheSeconds": 60,
      "logLevel": "info"
    }
    X
    cat > docs/guide.md <<'X'
    # Guide

    Install the tool and run it.

    ## Setup

    Copy the sample file and edit it.

    ## Usage

    Start with the ping command.
    X
    print -r -- '#!/bin/sh' > scripts/deploy.sh; print -r -- 'echo deploying the service' >> scripts/deploy.sh
    head -c 3000 /dev/zero | tr '\0' '\1' > assets/logo.bin; printf '\0\0\0' >> assets/logo.bin
    commit 'Start the project'
    """#

    // Changes that several cases use.
    static let addRateLimit = #"""
    sub 's/(    func logout)/    func isRateLimited(user: String, attempts: Int) -> Bool {\n        let limit = attemptsAllowed(for: user)\n        return attempts > limit\n    }\n\n$1/' src/auth.swift
    """#
    static let addDiscount = #"""
    sub 's/(def load)/def discount(items, percent):\n    amount = total(items) * percent \/ 100\n    return round(amount, 2)\n\n$1/' src/cart.py
    """#
    static let addRefund = #"""
    print -rl -- 'from cart import total' '' 'def refund(order):' '    value = total(order["items"])' '    order["state"] = "refunded"' '    return value' > src/refund.py
    """#
    static let changeExpiry = "sub 's/3600/7200/' src/auth.swift"
}

extension LandedScenario {
    static let lost: [LandedScenario] = [
        LandedScenario("branch never merged", .lost(.neverMerged, path: "src/auth.swift", text: "isRateLimited"), """
        agent agent-a; \(addRateLimit); commit 'Add rate limit'
        main; print -r -- more >> docs/guide.md; commit 'Docs'
        """),
        LandedScenario("uncommitted edit left in a worktree", .lost(.uncommitted, path: "src/cart.py", text: "discount"), """
        agent agent-a; \(addDiscount)
        """),
        LandedScenario("untracked file left in a worktree", .lost(.uncommitted, path: "src/refund.py", text: "refunded"), """
        agent agent-a; \(addRefund)
        """),
        LandedScenario("merge with the ours strategy", .lost(.missing, path: "src/cart.py", text: "discount"), """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; print -r -- more >> docs/guide.md; commit 'Docs'
        tick; git merge -q -s ours -m "Merge branch 'agent-a'" agent-a
        """),
        LandedScenario("conflict in one file taken from our side", .lost(.missing, path: "src/auth.swift", text: "7200"), """
        agent agent-a; \(changeExpiry); \(addRefund); commit 'Longer sessions and refunds'
        main; sub 's/3600/1800/' src/auth.swift; commit 'Shorter sessions'
        git merge -q agent-a >/dev/null || true; git checkout --ours src/auth.swift 2>/dev/null; commit "Merge branch 'agent-a'"
        """),
        LandedScenario("one of two hunks dropped in a merge", .lost(.missing, path: "src/cart.py", text: "0.07"), """
        agent agent-a; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; \(addDiscount); commit 'New tax and discount'
        main; sub 's/TAX = 0.06/TAX = 0.065/' src/cart.py; commit 'Tax'
        tick; git merge -q -X ours -m "Merge branch 'agent-a'" agent-a
        """),
        LandedScenario("commit dropped by a rebase", .lost(.missing, path: "src/refund.py", text: "refunded"), """
        agent agent-a; \(addDiscount); commit 'Add discount'; \(addRefund); commit 'Add refund'; \(addRateLimit); commit 'Add rate limit'
        main; print -r -- more >> docs/guide.md; commit 'Docs'
        at agent-a; tick; GIT_SEQUENCE_EDITOR="sed -i '' '/Add refund/d'" git rebase -q -i main 2>/dev/null
        main; git merge -q --ff-only agent-a
        """),
        LandedScenario("file overwritten with an old copy", .lost(.missing, path: "src/cart.py", text: "discount"), """
        cp src/cart.py ../old-cart.py
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; merge agent-a
        cp ../old-cart.py src/cart.py; sub 's/TAX = 0.06/TAX = 0.08/' src/cart.py; commit 'Update tax'
        """),
        LandedScenario("file checked out from a stale branch", .lost(.missing, path: "src/auth.swift", text: "isRateLimited"), """
        agent agent-b; sub 's/case weakPassword/case weakPassword\\n    case unknownUser/' src/auth.swift; commit 'Unknown user error'
        agent agent-a; \(addRateLimit); commit 'Add rate limit'
        main; merge agent-a; git checkout agent-b -- src/auth.swift; commit 'Bring in unknown user error'
        """),
        LandedScenario("branch resolved a merge from main with its own side", .lost(.missing, path: "src/auth.swift", text: "7200"), """
        agent agent-b; sub 's/3600/900/' src/auth.swift; commit 'Short sessions'
        agent agent-a; \(changeExpiry); commit 'Longer sessions'
        main; merge agent-a
        at agent-b; git merge -q main >/dev/null || true; git checkout --ours src/auth.swift 2>/dev/null; commit "Merge branch 'main' into agent-b"
        main; merge agent-b
        """),
        LandedScenario("squash merge that left out a file", .lost(.missing, path: "src/refund.py", text: "refunded"), """
        agent agent-a; \(addDiscount); \(addRateLimit); \(addRefund); commit 'Add discount, limit and refund'
        main; git merge -q --squash agent-a >/dev/null; git rm -q --cached src/refund.py; rm src/refund.py; tick; git commit -q -m 'Agent A work (#12)'
        """),
        LandedScenario("two of three commits cherry-picked", .lost(.missing, path: "src/api.js", text: "deleteUser"), """
        agent agent-a; \(addDiscount); commit 'Add discount'; \(addRefund); commit 'Add refund'
        print -r -- 'export function deleteUser(id) { return request("/users/delete/" + id); }' >> src/api.js; commit 'Delete users'
        main; print -r -- more >> docs/guide.md; commit 'Docs'; tick; git cherry-pick agent-a~2 agent-a~1 >/dev/null
        """),
        LandedScenario("removed function came back in a merge", .lost(.missing, path: "src/auth.swift", text: "legacyCheck"), """
        agent agent-a; sub 's/\\n    func legacyCheck.*?\\n    }\\n//s' src/auth.swift; \(addRefund); commit 'Take out the legacy check'
        main; sub 's/let known = /let known = !user.isEmpty \\&\\& /' src/auth.swift; commit 'Check for empty names'
        git merge -q agent-a >/dev/null || true; git checkout --ours src/auth.swift 2>/dev/null; commit "Merge branch 'agent-a'"
        """),
        LandedScenario("deleted file came back", .lost(.missing, path: "src/api.js", text: ""), """
        cp src/api.js ../api.js
        agent agent-a; git rm -q src/api.js; \(addRefund); commit 'Drop the old API client'
        main; merge agent-a -q; git checkout -q main; tick; git reset -q --hard main~1; git merge -q --no-commit --no-ff agent-a >/dev/null; git checkout -q main -- src/api.js; commit "Merge branch 'agent-a'"
        """),
        LandedScenario("executable bit lost", .lost(.missing, path: "scripts/deploy.sh", text: ""), """
        agent agent-a; chmod 755 scripts/deploy.sh; \(addRefund); commit 'Make deploy runnable'
        main; git merge -q --squash agent-a >/dev/null; chmod 644 scripts/deploy.sh; commit 'Agent A work'
        """),
        LandedScenario("binary file lost in a conflict", .lost(.missing, path: "assets/logo.bin", text: ""), """
        agent agent-a; head -c 4000 /dev/zero | tr '\\0' '\\2' > assets/logo.bin; printf '\\0' >> assets/logo.bin; \(addRefund); commit 'New logo'
        main; head -c 2000 /dev/zero | tr '\\0' '\\3' > assets/logo.bin; printf '\\0' >> assets/logo.bin; commit 'Smaller logo'
        git merge -q agent-a >/dev/null 2>&1 || true; git checkout --ours assets/logo.bin 2>/dev/null; commit "Merge branch 'agent-a'"
        """),
        LandedScenario("commits on a detached HEAD", .lost(.neverMerged, path: "src/cart.py", text: "discount"), """
        git worktree add -q --detach ../loose; at loose; \(addDiscount); commit 'Add discount'
        """),
        LandedScenario("only a checkpoint has it", .lost(.missing, path: "src/refund.py", text: "refunded"), steps: [
            .shell("agent agent-a; \(addRefund)"), .checkpoint("agent-a"),
            .shell("git worktree remove --force ../agent-a; git branch -q -D agent-a"),
        ]),
        LandedScenario("unusual file names lost in a merge", .lost(.missing, path: "docs/It's a \"plan\" ü.md", text: "secret plan"), """
        agent agent-a; print -r -- 'the secret plan of the agent' > "docs/It's a \\"plan\\" ü.md"; commit 'Add plan'
        main; print -r -- more >> docs/guide.md; commit 'Docs'
        tick; git merge -q -s ours -m "Merge branch 'agent-a'" agent-a
        """),
        LandedScenario("branch deleted before it was merged", .lost(.missing, path: "src/cart.py", text: "discount"), """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; git worktree remove ../agent-a; git checkout -q agent-a; git checkout -q main; git branch -q -D agent-a
        """),
        LandedScenario("forgotten stash", .lost(.uncommitted, path: "src/cart.py", text: "discount"), """
        agent agent-a; \(addDiscount); git stash -q
        """),
        LandedScenario("submodule update lost", .lost(.missing, path: "vendor/lib", text: ""), """
        mkdir ../lib; (cd ../lib; git init -q -b main .; print one > lib.txt; git add -A; git commit -q -m one; print two > lib.txt; git commit -qam two)
        git -c protocol.file.allow=always submodule --quiet add ../lib vendor/lib; (cd vendor/lib; git checkout -q HEAD~1); commit 'Add lib'
        two=$(git -C ../lib rev-parse HEAD)
        agent agent-a; git update-index --cacheinfo 160000,$two,vendor/lib; \(addRefund); git add src; tick; git commit -q -m 'Update lib'
        main; tick; git merge -q -s ours -m "Merge branch 'agent-a'" agent-a; \(addRefund); commit 'Add refund by hand'
        """),
        LandedScenario("main was reset after the merge", .lost(.neverMerged, path: "src/cart.py", text: "discount"), """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; merge agent-a; git reset -q --hard main~1; print -r -- more >> docs/guide.md; commit 'Docs'
        """),
        LandedScenario("squashed work overwritten later, branch gone", .lost(.missing, path: "src/cart.py", text: "discount"), """
        cp src/cart.py ../old-cart.py
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; squash agent-a 'Add discount (#4)'; git worktree remove ../agent-a; git branch -q -D agent-a
        cp ../old-cart.py src/cart.py; sub 's/import os/import os\\nimport sys/' src/cart.py; \(addRefund); commit 'Add refunds'
        """),
        LandedScenario("later merge favoured the other side", .lost(.missing, path: "src/cart.py", text: "0.07"), """
        agent agent-b; sub 's/TAX = 0.06/TAX = 0.09/' src/cart.py; commit 'Tax for region B'
        agent agent-a; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; commit 'Tax for region A'
        main; merge agent-a; tick; git merge -q -X theirs -m "Merge branch 'agent-b'" agent-b
        """),
        LandedScenario("indentation fix never merged", .lost(.neverMerged, path: "src/cart.py", text: "return result"), """
        agent agent-a; sub 's/\\n    return result/\\n        return result/' src/cart.py; commit 'Return early'
        """),
        LandedScenario("small number change lost, same number elsewhere", .lost(.missing, path: "config.json", text: "\"timeout\": 60"), """
        agent agent-a; sub 's/"timeout": 30/"timeout": 60/' config.json; \(addRefund); commit 'Longer timeout'
        main; sub 's/"timeout": 30/"timeout": 20/' config.json; commit 'Shorter timeout'
        git merge -q agent-a >/dev/null || true; git checkout --ours config.json 2>/dev/null; commit "Merge branch 'agent-a'"
        """),
        LandedScenario("branch without shared history", .lost(.neverMerged, path: "src/refund.py", text: "refunded"), """
        git worktree add -q --orphan -b agent-a ../agent-a; at agent-a; mkdir -p src; \(addRefund); commit 'Refund prototype'
        """),
        LandedScenario("rebase conflict dropped another agent's lines", .lost(.missing, path: "src/auth.swift", text: "7200"), """
        agent agent-b; sub 's/3600/900/' src/auth.swift; commit 'Short sessions'
        agent agent-a; \(changeExpiry); commit 'Longer sessions'
        main; squash agent-a 'Longer sessions (#3)'
        at agent-b; tick; git rebase -q main >/dev/null 2>&1 || true; git checkout --theirs src/auth.swift 2>/dev/null; git add -A; GIT_EDITOR=true git rebase --continue >/dev/null 2>&1
        main; git merge -q --ff-only agent-b
        """),
        LandedScenario("symbolic link lost", .lost(.neverMerged, path: "docs/latest.md", text: ""), """
        agent agent-a; ln -s guide.md docs/latest.md; commit 'Link to the latest guide'
        """),
        LandedScenario("two agents committed in the same second, one branch deleted", .lost(.missing, path: "src/refund.py", text: "refunded"), """
        agent agent-a; \(addDiscount); commit 'Add discount'
        agent agent-b; \(addRefund); git add -A; git commit -q -m 'Add refund'
        main; merge agent-a; git worktree remove ../agent-b; git branch -q -D agent-b; git log -1 --format=%H 'HEAD@{0}' >/dev/null
        """),
        LandedScenario("lines dropped by hand from a squashed block", .lost(.missing, path: "src/cart.py", text: "round(amount, 2)"), """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; git merge -q --squash agent-a >/dev/null; sub 's/return round\\(amount, 2\\)/return amount/' src/cart.py; commit 'Add discount (#9)'
        """),
    ]

    static let notLost: [LandedScenario] = [
        LandedScenario("normal merge", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; print -r -- more >> docs/guide.md; commit 'Docs'; merge agent-a
        """),
        LandedScenario("fast-forward", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'; \(addRefund); commit 'Add refund'
        main; git merge -q --ff-only agent-a
        """),
        LandedScenario("squash merge", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'; \(addRefund); commit 'Add refund'
        main; print -r -- more >> docs/guide.md; commit 'Docs'; squash agent-a 'Agent A work (#1)'
        """),
        LandedScenario("rebased and merged", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'; \(addRefund); commit 'Add refund'
        main; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; commit 'Tax'
        at agent-a; tick; git rebase -q main; main; git merge -q --ff-only agent-a
        """),
        LandedScenario("all commits cherry-picked", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'; \(addRefund); commit 'Add refund'
        main; print -r -- more >> docs/guide.md; commit 'Docs'; tick; git cherry-pick agent-a~1 agent-a >/dev/null
        """),
        LandedScenario("squashed, then a formatter ran", .notLost, """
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
        """),
        LandedScenario("merged, then moved to another file", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; merge agent-a
        print -r -- 'from cart import total' > src/pricing.py; print >> src/pricing.py
        perl -0ne 'print $1 if /(def discount.*?\\n)\\n/s' src/cart.py >> src/pricing.py; sub 's/def discount.*?\\n\\n//s' src/cart.py; commit 'Split pricing out of cart'
        """),
        LandedScenario("merged, then the file was renamed", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; merge agent-a; git mv src/cart.py src/basket.py; commit 'Rename cart to basket'
        """),
        LandedScenario("merged, then rewritten on purpose", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; merge agent-a; sub 's/amount = total\\(items\\) \\* percent \\/ 100/amount = with_tax(items) * percent \\/ 100/' src/cart.py; commit 'Discount includes tax'
        """),
        LandedScenario("merged, then reverted", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; squash agent-a 'Add discount (#7)'; tick; git revert --no-edit HEAD >/dev/null
        """),
        LandedScenario("merged, then removed on purpose", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; merge agent-a; sub 's/def discount.*?\\n\\n//s' src/cart.py; commit 'Remove discounts, sales ended'
        """),
        LandedScenario("conflict resolved with both sides", .notLost, """
        agent agent-a; sub 's/import os/import os\\nimport decimal/' src/cart.py; commit 'Use decimal'
        main; sub 's/import os/import os\\nimport sys/' src/cart.py; commit 'Use sys'
        git merge -q agent-a >/dev/null || true; sub 's/<<<<<<<[^\\n]*\\n//; s/=======\\n//; s/>>>>>>>[^\\n]*\\n//' src/cart.py; commit "Merge branch 'agent-a'"
        """),
        LandedScenario("a later branch wrote both wishes into one version", .notLost, """
        agent agent-a; sub 's/def total\\(items\\)/def total(items, country="us")/' src/cart.py; \(addRefund); commit 'Total for a country'
        agent agent-b; sub 's/def total\\(items\\)/def total(items, discount=0)/' src/cart.py; commit 'Total with a discount'
        main; merge agent-a
        at agent-b; git merge -q main >/dev/null || true
        sub 's/<<<<<<<.*?>>>>>>>[^\\n]*\\n/def total(items, country="us", discount=0):\\n/s' src/cart.py; commit "Merge branch 'main' into agent-b"
        main; merge agent-b
        """),
        LandedScenario("a later branch forgot one of two lines", .lost(.missing, path: "src/cart.py", text: "round(result"), """
        agent agent-a; sub 's/def total\\(items\\)/def total(items, country="us")/; s/return result/return round(result * rate(country), 2)/' src/cart.py; commit 'Total for a country'
        agent agent-b; sub 's/def total\\(items\\)/def total(items, discount=0)/; s/return result/return result - discount/' src/cart.py; commit 'Total with a discount'
        main; merge agent-a
        at agent-b; git merge -q main >/dev/null || true; git checkout --ours src/cart.py 2>/dev/null
        sub 's/items, discount=0/items, country="us", discount=0/' src/cart.py; commit "Merge branch 'main' into agent-b"
        main; merge agent-b
        """),
        LandedScenario("the merge wrote both wishes into one version, edited since", .notLost, """
        agent agent-a; sub 's/TAX = 0.06/TAX = rate("us")/' src/cart.py; commit 'Tax by country'
        main; sub 's/TAX = 0.06/TAX = 0.065/' src/cart.py; commit 'Tax'
        git merge -q agent-a >/dev/null || true
        sub 's/<<<<<<<.*?>>>>>>>[^\\n]*\\n/TAX = rate("us", default=0.065)\\n/s' src/cart.py; commit "Merge branch 'agent-a'"
        sub 's/default=0.065/default=0.07/' src/cart.py; commit 'Higher default tax'
        """),
        LandedScenario("squashed into a block with other indentation", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; cat >> src/cart.py <<'X'

        class Prices:
            def discount(items, percent):
                amount = total(items) * percent / 100
                return round(amount, 2)
        X
        commit 'Add discount inside a class'
        """),
        LandedScenario("amended and reworded, then merged", .notLost, """
        agent agent-a; \(addDiscount); commit 'wip'; sub 's/round\\(amount, 2\\)/round(amount, 3)/' src/cart.py; tick; git add -A; git commit -q --amend -m 'Add discount'
        main; merge agent-a
        """),
        LandedScenario("commits squashed by an interactive rebase", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'; sub 's/round\\(amount, 2\\)/round(amount, 3)/' src/cart.py; commit 'More digits'; \(addRefund); commit 'Add refund'
        tick; GIT_SEQUENCE_EDITOR="sed -i '' '2,3s/^pick/squash/'" GIT_EDITOR=true git rebase -q -i main >/dev/null 2>&1
        main; print -r -- more >> docs/guide.md; commit 'Docs'; merge agent-a
        """),
        LandedScenario("empty commit on an open branch", .notLost, """
        agent agent-a; tick; git commit -q --allow-empty -m 'Start CI'
        """),
        LandedScenario("change and its own revert on an open branch", .notLost, """
        agent agent-a; \(addDiscount); commit 'Try discounts'; tick; git revert --no-edit HEAD >/dev/null
        """),
        LandedScenario("two agents made the same change", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'
        agent agent-b; \(addDiscount); commit 'Discount function'
        main; merge agent-a
        """),
        LandedScenario("mode, binary, delete and rename, all squashed", .notLost, """
        agent agent-a; chmod 755 scripts/deploy.sh; head -c 4000 /dev/zero | tr '\\0' '\\2' > assets/logo.bin; printf '\\0' >> assets/logo.bin; git rm -q src/api.js; git mv docs/guide.md docs/manual.md; commit 'Clean up'
        main; print -r -- '# note' >> src/cart.py; commit 'Note'; squash agent-a 'Clean up (#8)'
        """),
        LandedScenario("unusual file names, squashed", .notLost, """
        agent agent-a; print -r -- 'a plan' > "docs/It's a \\"plan\\" ü.md"; print -r -- 'tabbed' > $'docs/tab\\there.md'; print -r -- 'dash' > ./-dash.md; print -r -- 'line' > $'docs/new\\nline.md'; print -r -- glob > 'docs/[a]*.md'; commit 'Odd names'
        main; print -r -- more >> docs/guide.md; commit 'Docs'; squash agent-a 'Odd names (#5)'
        """),
        LandedScenario("submodule update merged", .notLost, """
        mkdir ../lib; (cd ../lib; git init -q -b main .; print one > lib.txt; git add -A; git commit -q -m one; print two > lib.txt; git commit -qam two)
        git -c protocol.file.allow=always submodule --quiet add ../lib vendor/lib; (cd vendor/lib; git checkout -q HEAD~1); commit 'Add lib'
        two=$(git -C ../lib rev-parse HEAD)
        git checkout -q -b agent-a; (cd vendor/lib; git checkout -q $two); commit 'Update lib'; git checkout -q main; merge agent-a; git -c protocol.file.allow=always submodule --quiet update
        """),
        LandedScenario("earlier drafts in checkpoints, final version merged", .notLost, steps: [
            .shell("agent agent-a; \(addDiscount); sub 's/round\\(amount, 2\\)/amount/' src/cart.py"), .checkpoint("agent-a"),
            .shell("at agent-a; sub 's/return amount/return round(amount, 2)/' src/cart.py; commit 'Add discount'; main; squash agent-a 'Add discount (#6)'"),
        ]),
        LandedScenario("main merged into the branch twice, then squashed", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; commit 'Tax'
        at agent-a; merge main; \(addRefund); commit 'Add refund'
        main; \(addRateLimit); commit 'Rate limit'; at agent-a; merge main
        main; squash agent-a 'Agent A work (#10)'
        """),
        LandedScenario("line endings converted later", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; merge agent-a; sub 's/\\n/\\r\\n/g' src/cart.py; commit 'Use Windows line endings'
        """),
        LandedScenario("lock file regenerated after the merge", .notLost, allowedUnclear: 1, """
        print -r -- '{ "left-pad": "1.0.0" }' > package-lock.json; commit 'Lock'
        agent agent-a; print -r -- '{ "left-pad": "1.1.0", "chalk": "5.0.0" }' > package-lock.json; commit 'Add chalk'
        main; merge agent-a; print -r -- '{ "left-pad": "1.2.0", "chalk": "5.1.0" }' > package-lock.json; commit 'Update packages'
        """),
        LandedScenario("merged, then the file was deleted in a clean-up", .notLost, """
        agent agent-a; \(addRefund); commit 'Add refund'
        main; merge agent-a; git rm -q src/refund.py; commit 'Drop refunds, payments does it now'
        """),
        LandedScenario("experiment thrown away with a reset", .notLost, allowedUnclear: 1, """
        agent agent-a; \(addDiscount); commit 'Try something'; git reset -q --hard HEAD~1; \(addRefund); commit 'Add refund'
        main; merge agent-a
        """),
        LandedScenario("name changed everywhere later", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; merge agent-a; sub 's/\\bitems\\b/products/g' src/cart.py; commit 'Say products, not items'
        """),
        LandedScenario("stash that was applied and merged", .notLost, """
        agent agent-a; \(addDiscount); git stash -q; git stash apply -q; commit 'Add discount'
        main; squash agent-a 'Add discount (#11)'
        """),
        LandedScenario("second branch built on the first and changed it", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'
        agent agent-b agent-a; sub 's/round\\(amount, 2\\)/round(amount, 3)/' src/cart.py; commit 'Three digits'
        main; merge agent-a; merge agent-b
        """),
        LandedScenario("imports sorted later", .notLost, """
        agent agent-a; sub 's/import os/import os\\nimport decimal\\nimport abc/' src/cart.py; commit 'More imports'
        main; merge agent-a; sub 's/import json\\nimport os\\nimport decimal\\nimport abc/import abc\\nimport decimal\\nimport json\\nimport os/' src/cart.py; commit 'Sort imports'
        """),
        LandedScenario("shallow clone after a merge", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; merge agent-a; print -r -- more >> docs/guide.md; commit 'Docs'
        cd ..; mv demo-repo full; git clone -q --depth 1 file://$PWD/full demo-repo
        """),
    ]

    /// Written after the comparison had been adjusted to the cases above, to see how it does on new ones.
    static let secondLost: [LandedScenario] = [
        LandedScenario("staged but never committed", .lost(.uncommitted, path: "src/auth.swift", text: "isRateLimited"), """
        agent agent-a; \(addRateLimit); git add -A
        """),
        LandedScenario("pull request conflict kept one side, branch deleted", .lost(.missing, path: "src/api.js", text: "archiveOrder"), """
        agent agent-a; sub 's/(export function ping)/export function archiveOrder(id) {\\n  return request("\\/orders\\/archive\\/" + id);\\n}\\n\\n$1/' src/api.js; commit 'Archive orders'
        main; sub 's/(export function ping)/export function printOrder(id) {\\n  return request("\\/orders\\/print\\/" + id);\\n}\\n\\n$1/' src/api.js; commit 'Print orders'
        git merge -q agent-a >/dev/null || true; git checkout --ours src/api.js 2>/dev/null; commit 'Merge pull request #12 from demo/agent-a'
        git worktree remove ../agent-a; git branch -q -D agent-a
        """),
        LandedScenario("agent copied its stale file over the main one", .lost(.missing, path: "src/api.js", text: "archiveOrder"), """
        agent agent-b; sub 's/"\\/orders\\?user=" \\+ user/"\\/orders?user=" + user + "&page=1"/' src/api.js
        agent agent-a; sub 's/(export function ping)/export function archiveOrder(id) {\\n  return request("\\/orders\\/archive\\/" + id);\\n}\\n\\n$1/' src/api.js; commit 'Archive orders'
        main; merge agent-a; cp ../agent-b/src/api.js src/api.js; commit 'Page through orders'; git -C ../agent-b checkout -q -- .
        """),
        LandedScenario("files reset by hand before the merge was committed", .lost(.missing, path: "src/refund.py", text: "refunded"), """
        agent agent-a; \(addRefund); commit 'Add refund'
        main; print -r -- more >> docs/guide.md; commit 'Docs'
        git merge -q --no-commit --no-ff agent-a >/dev/null; git rm -q -f src/refund.py; tick; git commit -q -m "Merge branch 'agent-a'"
        """),
        LandedScenario("cherry-pick skipped because of a conflict", .lost(.missing, path: "config.json", text: "\"retries\": 5"), """
        agent agent-a; \(addRefund); commit 'Add refund'; sub 's/"retries": 3/"retries": 5/' config.json; commit 'More retries'
        main; sub 's/"retries": 3/"retries": 4/' config.json; commit 'One more retry'
        tick; git cherry-pick main..agent-a >/dev/null 2>&1 || git cherry-pick --skip >/dev/null 2>&1
        """),
        LandedScenario("own lines lost while solving a rebase conflict", .lost(.missing, path: "src/auth.swift", text: "7200"), """
        agent agent-a; \(changeExpiry); \(addRefund); commit 'Longer sessions and refunds'
        main; sub 's/3600/900/' src/auth.swift; commit 'Short sessions'
        at agent-a; tick; git rebase -q main >/dev/null 2>&1 || true; git checkout --ours src/auth.swift 2>/dev/null; git add -A; GIT_EDITOR=true git rebase --continue >/dev/null 2>&1
        main; git merge -q --ff-only agent-a
        """),
        LandedScenario("main reset to an older state, branch deleted", .lost(.missing, path: "src/cart.py", text: "discount"), """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; merge agent-a; git reset -q --hard HEAD~1; git worktree remove ../agent-a; git branch -q -D agent-a; print -r -- more >> docs/guide.md; commit 'Docs'
        """),
        LandedScenario("tests left out of a squash merge", .lost(.missing, path: "tests/test_cart.py", text: "test_discount"), """
        agent agent-a; \(addDiscount); mkdir tests; print -rl -- 'from cart import discount' '' 'def test_discount():' '    assert discount([], 10) == 0' > tests/test_cart.py; commit 'Discount with tests'
        main; git merge -q --squash agent-a >/dev/null; git reset -q tests; rm -r tests; commit 'Discount (#14)'
        """),
        LandedScenario("old copy brought removed lines back", .lost(.missing, path: "src/auth.swift", text: "legacyCheck"), """
        cp src/auth.swift ../old.swift
        agent agent-a; sub 's/\\n    func legacyCheck.*?\\n    }\\n//s' src/auth.swift; commit 'Take out the legacy check'
        main; merge agent-a; cp ../old.swift src/auth.swift; sub 's/count > 3/count > 7/' src/auth.swift; commit 'Longer passwords'
        """),
        LandedScenario("deleted in the working files only", .lost(.uncommitted, path: "src/api.js", text: ""), """
        agent agent-a; rm src/api.js
        """),
        LandedScenario("two stacked branches, none merged", .lost(.neverMerged, path: "src/cart.py", text: "discount"), """
        agent agent-a; \(addDiscount); commit 'Add discount'
        agent agent-b agent-a; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; commit 'Tax'
        """),
        LandedScenario("comment lost in a merge", .lost(.missing, path: "src/cart.py", text: "rate is set by the state"), """
        agent agent-a; sub 's/TAX = 0.06/# The rate is set by the state of Idaho.\\nTAX = 0.06/' src/cart.py; \(addRefund); commit 'Explain the tax rate'
        main; sub 's/TAX = 0.06/TAX = 0.065/' src/cart.py; commit 'Tax'
        git merge -q agent-a >/dev/null || true; git checkout --ours src/cart.py 2>/dev/null; commit "Merge branch 'agent-a'"
        """),
        LandedScenario("both added the same file, one version won", .lost(.missing, path: "src/report.py", text: "weekly_report"), """
        agent agent-b; print -rl -- 'def monthly_report(orders):' '    return len(orders)' > src/report.py; commit 'Monthly report'
        agent agent-a; print -rl -- 'def weekly_report(orders):' '    return sum(orders)' > src/report.py; commit 'Weekly report'
        main; merge agent-a; tick; git merge -q -X theirs -m "Merge branch 'agent-b'" agent-b
        """),
        LandedScenario("new logo never merged", .lost(.neverMerged, path: "assets/logo.bin", text: ""), """
        agent agent-a; head -c 4000 /dev/zero | tr '\\0' '\\2' > assets/logo.bin; printf '\\0' >> assets/logo.bin; commit 'New logo'
        """),
    ]

    static let secondNotLost: [LandedScenario] = [
        LandedScenario("octopus merge of two branches", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'
        agent agent-b; \(addRateLimit); commit 'Add rate limit'
        main; tick; git merge -q -m 'Merge both agents' agent-a agent-b >/dev/null
        """),
        LandedScenario("merge reverted as a whole", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'; \(addRefund); commit 'Add refund'
        main; merge agent-a; tick; git revert --no-edit -m 1 HEAD >/dev/null
        """),
        LandedScenario("replaced by another design, with other changes", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; merge agent-a; sub 's/def discount.*?\\n\\n//s' src/cart.py; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; print -rl -- 'class PriceRules:' '    def apply(self, order):' '        return order' > src/rules.py; commit 'Replace the discount function with price rules'
        """),
        LandedScenario("function split in two later", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; merge agent-a; sub 's/    amount = total\\(items\\) \\* percent \\/ 100\\n    return round\\(amount, 2\\)/    return to_cents(share(items, percent))\\n\\ndef share(items, percent):\\n    return total(items) * percent \\/ 100\\n\\ndef to_cents(amount):\\n    return round(amount, 2)/' src/cart.py; commit 'Split discount into steps'
        """),
        LandedScenario("spaces turned into tabs after the merge", .notLost, """
        agent agent-a; \(addDiscount); \(addRateLimit); commit 'Discount and limit'
        main; merge agent-a; sub 's/    /\\t/g' src/cart.py; sub 's/    /\\t/g' src/auth.swift; commit 'Use tabs'
        """),
        LandedScenario("main merged back into a finished branch", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; merge agent-a; print -r -- more >> docs/guide.md; commit 'Docs'; at agent-a; merge main
        """),
        LandedScenario("same line improved in two merged rounds", .notLost, """
        agent agent-a; \(changeExpiry); commit 'Two hours'; main; merge agent-a
        at agent-a; git merge -q --ff-only main; sub 's/7200/14400/' src/auth.swift; commit 'Four hours'; main; merge agent-a
        """),
        LandedScenario("second agent changed the first one's work, then merged", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'; main; merge agent-a
        agent agent-b; sub 's/return round\\(amount, 2\\)/return int(amount)/' src/cart.py; commit 'Whole dollars only'; main; merge agent-b
        """),
        LandedScenario("version number raised twice", .notLost, """
        print -r -- 'version = "1.0.0"' > version.toml; commit 'Version'
        agent agent-a; print -r -- 'version = "1.1.0"' > version.toml; \(addRefund); commit 'Version 1.1.0'
        main; merge agent-a; print -r -- 'version = "1.2.0"' > version.toml; print -r -- done >> docs/guide.md; commit 'Version 1.2.0'
        """),
        LandedScenario("change log entries from both sides", .notLost, """
        print -rl -- '# Changes' '' '- First release' > CHANGES.md; commit 'Change log'
        agent agent-a; sub 's/- First/- Discounts for loyal customers\\n- First/' CHANGES.md; commit 'Log discounts'
        agent agent-b; sub 's/- First/- Refunds within thirty days\\n- First/' CHANGES.md; commit 'Log refunds'
        main; merge agent-a; git merge -q agent-b >/dev/null || true; sub 's/<<<<<<<[^\\n]*\\n//; s/=======\\n//; s/>>>>>>>[^\\n]*\\n//' CHANGES.md; commit "Merge branch 'agent-b'"
        """),
        LandedScenario("JSON spread over several lines later", .notLost, """
        agent agent-a; sub 's/"logLevel": "info"/"logLevel": "info",\\n  "regions": ["north", "south", "east"]/' config.json; commit 'Regions'
        main; squash agent-a 'Regions (#15)'; sub 's/\\["north", "south", "east"\\]/[\\n    "north",\\n    "south",\\n    "east"\\n  ]/' config.json; commit 'Format'
        """),
        LandedScenario("function moved within the file", .notLost, """
        agent agent-a; \(addDiscount); commit 'Add discount'
        main; merge agent-a; perl -0ne 'print "\\n$1" if /(def discount.*?\\n)\\n/s' src/cart.py > ../part; sub 's/def discount.*?\\n\\n//s' src/cart.py; cat ../part >> src/cart.py; commit 'Reorder'
        """),
        LandedScenario("rebase conflict solved by adapting the text", .notLost, allowedUnclear: 1, """
        agent agent-a; sub 's/result \\+= item\\["price"\\] \\* item\\["count"\\]/result += item["price"] * item.get("count", 1)/' src/cart.py; commit 'Count is optional'
        main; sub 's/result \\+= item\\["price"\\] \\* item\\["count"\\]/result += item["net_price"] * item["count"]/' src/cart.py; commit 'Net prices'
        at agent-a; tick; git rebase -q main >/dev/null 2>&1 || true; sub 's/<<<<<<<.*?>>>>>>>[^\\n]*\\n/        result += item["net_price"] * item.get("count", 1)\\n/s' src/cart.py; git add -A; GIT_EDITOR=true git rebase --continue >/dev/null 2>&1
        main; git merge -q --ff-only agent-a
        """),
        LandedScenario("stash popped and merged", .notLost, """
        agent agent-a; \(addDiscount); git stash -q; git stash pop -q; commit 'Add discount'; main; merge agent-a
        """),
        LandedScenario("only blank lines on an open branch", .notLost, """
        agent agent-a; print >> src/cart.py; print >> src/cart.py; commit 'Blank lines'
        """),
        LandedScenario("snapshots that another tool left behind", .notLost, """
        agent agent-a; \(addDiscount); sub 's/round\\(amount, 2\\)/amount/' src/cart.py; git add -A
        GIT_AUTHOR_EMAIL=snapshot@tool.local GIT_COMMITTER_EMAIL=snapshot@tool.local git commit-tree $(git write-tree) -p HEAD -m 'tool snapshot' >/dev/null
        sub 's/return amount/return round(amount, 2)/' src/cart.py; commit 'Add discount'; main; merge agent-a
        """),
        LandedScenario("drafts in a squashed and deleted branch", .notLost, """
        agent agent-a; \(addDiscount); sub 's/round\\(amount, 2\\)/amount/' src/cart.py; commit 'First try'
        sub 's/return amount/return round(amount, 2)/' src/cart.py; commit 'Round it'; \(addRefund); commit 'Add refund'
        main; squash agent-a 'Discounts and refunds (#16)'; git worktree remove ../agent-a; git branch -q -D agent-a
        """),
        LandedScenario("amended commit in a squashed and deleted branch", .notLost, """
        agent agent-a; \(addDiscount); sub 's/round\\(amount, 2\\)/amount/' src/cart.py; commit 'Discount draft'
        sub 's/return amount/return round(amount, 2)/' src/cart.py; tick; git add -A; git commit -q --amend -m 'Add discount'
        main; squash agent-a 'Discounts (#17)'; git worktree remove ../agent-a; git branch -q -D agent-a
        """),
        LandedScenario("soft reset, one new commit, merged and deleted", .notLost, allowedUnclear: 1, """
        agent agent-a; \(addDiscount); sub 's/round\\(amount, 2\\)/amount/' src/cart.py; commit 'Draft one'; \(addRefund); commit 'Draft two'
        git reset -q --soft main; sub 's/return amount/return round(amount, 2)/' src/cart.py; commit 'Discounts and refunds'
        main; merge agent-a; git worktree remove ../agent-a; git branch -q -D agent-a
        """),
        LandedScenario("removed together with another change, message says so", .notLost, """
        agent agent-a; \(addRateLimit); commit 'Add rate limit'
        main; merge agent-a; sub 's/    func isRateLimited.*?\\n    }\\n\\n//s' src/auth.swift; sub 's/3600/1800/' src/auth.swift; commit 'Rate limits move to the gateway, shorter sessions'
        """),
        LandedScenario("import removed once nothing used it", .notLost, """
        agent agent-a; sub 's/import os/import os\\nimport decimal/' src/cart.py; \(addDiscount); commit 'Discount with decimal'
        main; merge agent-a; sub 's/import decimal\\n//' src/cart.py; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; commit 'New tax rate'
        """),
    ]

    // MARK: - Cases that the random simulation got wrong at first

    static let fromSimulation: [LandedScenario] = [
        LandedScenario("branch removes a function while main renames the file", .notLost, """
        agent agent-a; sub 's/def save.*//s' src/cart.py; commit 'Saving moves to the server'
        main; git mv src/cart.py src/basket.py; commit 'Rename cart to basket'; merge agent-a
        ! grep -q 'def save' src/basket.py
        """),
        LandedScenario("branch changes a line that main wrapped", .notLost, """
        agent agent-a; sub 's/result \\+= item\\["price"\\] \\* item\\["count"\\]/result += item["net"] * item["count"]/' src/cart.py; commit 'Use net prices'
        main; sub 's/result \\+= item\\["price"\\] \\* item\\["count"\\]/result += (\\n            item["price"]\\n            * item["count"]\\n        )/' src/cart.py; commit 'Format'
        tick; git merge -q --no-ff -m "Merge branch 'agent-a'" agent-a >/dev/null || { git show agent-a:src/cart.py > src/cart.py; git add -A; git commit -q -m "Merge branch 'agent-a'"; }
        """),
        LandedScenario("merge drops main's lines after main renamed the file", .lost(.missing, path: "src/basket.py", text: "amount = total"), """
        agent agent-a; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; commit 'New tax rate'
        main; git mv src/cart.py src/basket.py; commit 'Rename cart to basket'
        \(addDiscount.replacingOccurrences(of: "cart.py", with: "basket.py")); commit 'Add discount'
        tick; git merge -q --no-commit --no-ff agent-a >/dev/null; git show agent-a:src/cart.py > src/basket.py; git add -A; git commit -q -m "Merge branch 'agent-a'"
        """),
        LandedScenario("old copy on main undoes the work of two commits", .lost(.missing, path: "src/cart.py", text: "amount = total"), """
        cp src/cart.py ../old.py; \(addDiscount); commit 'Add discount'
        sub 's/def load/def count(items):\\n    known = [item for item in items if item]\\n    return len(known)\\n\\ndef load/' src/cart.py; commit 'Count the items'
        cp ../old.py src/cart.py; sub 's/ping/pong/' src/api.js; commit 'Rename the health check'
        """),
        LandedScenario("work on main renamed and then edited", .notLost, """
        \(addDiscount); commit 'Add discount'; git mv src/cart.py src/basket.py; commit 'Rename cart to basket'
        sub 's/TAX = 0.06/TAX = 0.07/' src/basket.py; commit 'New tax rate'
        """),
        LandedScenario("one function of main dropped without a word", .lost(.unclear, path: "src/cart.py", text: "amount = total"), """
        \(addDiscount); commit 'Add discount'
        sub 's/def discount.*?\\n\\n//s' src/cart.py; sub 's/ping/pong/' src/api.js; commit 'Rename the health check'
        """),
    ]

    static let all = lost + notLost + secondLost + secondNotLost + fromSimulation

    func build(in fixture: ShellFixture, coordinator: DeckelCoordinator) async throws -> URL {
        let repository = fixture.base.appendingPathComponent("demo-repo")
        try ShellFixture.run(Self.helpers + "\n" + Self.start, in: repository)
        for step in steps {
            switch step {
            case .shell(let script): try ShellFixture.run(Self.helpers + "\n" + script, in: repository)
            case .checkpoint(let folder):
                let worktree = try await coordinator.git.resolveWorktree(at: fixture.base.appendingPathComponent(folder).path).worktree
                _ = try await coordinator.checkpoints.capture(worktree: worktree, trigger: .manual, label: "Before lunch")
            }
        }
        return repository
    }
}
