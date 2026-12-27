"""Run in a throwaway checkout with an ad hoc signer, offline notary and synthetic app."""

import json
import os
import plistlib
import zipfile
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]


def trial(root: Path) -> None:
    tools = root / "tools/release"
    tools.mkdir(parents=True)
    for name in ("seal.py", "release.py"):
        shutil.copy(HERE / name, tools)
    shutil.copy(HERE / "tests/standin.sh", tools / "apple.sh")
    shutil.copy(HERE / "tests/make.py", tools)
    mac = root / "mac"
    (mac / "Hypergravity").mkdir(parents=True)
    shutil.copy(HERE.parents[1] / "mac/Hypergravity/Hypergravity.entitlements", mac / "Hypergravity")
    script = mac / "make-app.sh"
    script.write_text('#!/bin/bash\nexec "$PY" -E -s -B "$(dirname "$0")/../tools/release/make.py"\n')
    script.chmod(0o700)
    os.chdir(root)
    os.environ["PY"] = sys.executable
    subprocess.run([os.environ["RELEASE_KEY"], "trial"], check=True)
    keys = {}
    for name in ("spare", "active"):
        os.environ["TRIAL_KEY"] = str(root / (name + ".key"))
        keys[name] = subprocess.check_output([tools / "apple.sh", "key", "create", name], text=True).strip()
    (tools / "public.json").write_text(json.dumps(keys))
    (tools / "news.json").write_text(json.dumps(dict(url="https://example.org/updates.json",
                                                    previous=0, important=False, notes={"en": ["Welcome"]})))
    (root / ".gitignore").write_text("*.key\nbuild/\n")
    for args in [["init", "-q"], ["add", "."], ["-c", "user.name=Test", "-c", "user.email=t@example.org", "commit", "-qm", "Trial"]]:
        subprocess.run(["git", *args], check=True)
    os.chdir(tools)
    command = [sys.executable, "-E", "-s", "-B", "-c",
               "import release; release.WAIT=2; release.main('2.1.0')"]
    published = root / "build/releases/2.1.0"

    def refused(reason: str, **env: str) -> None:
        action = subprocess.run(command, capture_output=True, text=True, env=dict(os.environ, **env), timeout=30)
        assert action.returncode and reason in action.stderr, action.stderr

    (root / "dirty").touch()
    refused("Commit your changes")
    (root / "dirty").unlink()
    refused("Private or test marker", DRIVER="1")
    refused("rejection log", ANSWER="rejected")
    refused("timed out", ANSWER="never")
    assert not published.exists()
    refused("invalidArchive", ANSWER="comment")
    assert not published.exists()
    refused("Archive changed after signing", ANSWER="changed")
    assert not published.exists()
    subprocess.run(command, check=True)
    assert sorted(p.name for p in published.iterdir() if not p.name.startswith(".")) == ["Hypergravity-2.1.0.dmg", "Hypergravity-2.1.0.zip", "updates.json"]
    with zipfile.ZipFile(published / "Hypergravity-2.1.0.zip") as archive:
        info = plistlib.loads(archive.read("Hypergravity.app/Contents/Info.plist"))
        assert info["HGUpdateNumber"] == 1 and info["HGUpdateKeys"] == keys
    previous = (published / "updates.json").read_bytes()
    refused("Version already exists")
    assert (published / "updates.json").read_bytes() == previous
    sys.path.insert(0, str(tools))
    import release

    check = Path(os.environ["UPDATE_CHECK"])
    stamp = (root / "build/Version.xcconfig").read_text().split()[-1]
    for build in (stamp, "1"):
        try:
            release.previous(check, tools / "public.json", "2.2.0", build)
        except ValueError as error:
            assert "not higher" in str(error)
        else:
            raise AssertionError("Accepted equal or lower build")
    assert release.previous(check, tools / "public.json", "2.2.0", "99999999.0000") == (1, stamp)
    from recovery import recovery
    recovery(root, check, tools)
    print("Trial passed")


if __name__ == "__main__":
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as folder:
        trial(Path(folder).resolve())
