"""A GitHub CLI for a local bare origin. The pushed branch determines the test result."""

import json
import subprocess
import sys
from pathlib import Path

home = Path(__file__).resolve().parents[1]
request = home / "request"
url = "https://github.com/me/plums/pull/214"
if sys.argv[1:3] == ["pr", "create"]:
    sys.stdin.read()
    request.write_text(sys.argv[sys.argv.index("--head") + 1])
    print(url)
elif sys.argv[1:3] == ["pr", "view"] and request.is_file():
    bare = home / "origin.git"
    ref = "refs/heads/" + request.read_text()
    head = subprocess.check_output(["git", "rev-parse", ref], cwd=bare, text=True).strip()
    changed = subprocess.check_output(["git", "show", head + ":hello.txt"], cwd=bare, text=True)
    passed = changed == "repaired\n"
    print(json.dumps({
        "number": 214, "url": url, "state": "MERGED" if (home / "merged").exists() else "OPEN",
        "headRefOid": head, "isDraft": False, "mergeable": "MERGEABLE", "reviewDecision": "",
        "statusCheckRollup": [{"__typename": "CheckRun", "name": "tests", "workflowName": "CI",
                               "conclusion": "SUCCESS" if passed else "FAILURE", "startedAt": "2026-12-25T10:00:00Z"}],
    }))
else:
    sys.exit('no pull requests found for branch')
