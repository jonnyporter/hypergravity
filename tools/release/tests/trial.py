"""Run in a throwaway checkout with an ad hoc signer, offline notary and synthetic app."""

import hashlib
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
    for name in ("seal.py", "release.py", "make.sh", "dependencies.sh"):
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
    # No private configuration or engine directory in this checkout.
    missing = subprocess.run([tools / "make.sh", "2.1.0", "--trial"], capture_output=True, text=True,
                             env=dict(os.environ, ENGINES="none", TRIAL_FENCED="0", HYPERGRAVITY_VENDOR=str(root)))
    assert missing.returncode and all(word in missing.stderr for word in ("engines", "Ghostty", "locked packages"))
    assert not (tools / ".build").exists()
    command = [sys.executable, "-E", "-s", "-B", "-c",
               "import release; release.WAIT=2; release.main('2.1.0')"]
    published = root / "build/releases/2.1.0"

    def refused(reason: str, **env: str) -> None:
        action = subprocess.run(command, capture_output=True, text=True, env=dict(os.environ, **env), timeout=30)
        assert action.returncode and reason in action.stderr, action.stderr

    (root / "dirty").touch()
    refused("Commit your changes")
    (root / "dirty").unlink()
    action = subprocess.run(command, capture_output=True, text=True, env=dict(os.environ, ANSWER="missing"))
    assert action.returncode and "Developer ID" in action.stderr and "notary profile" in action.stderr
    assert not published.exists()
    refused("Private or test marker", DRIVER="1")
    refused("rejection log", ANSWER="rejected")
    refused("timed out", ANSWER="never")
    assert not published.exists()
    refused("invalidArchive", ANSWER="comment")
    assert not published.exists()
    refused("Archive changed after signing", ANSWER="changed")
    assert not published.exists()
    subprocess.run(command, check=True)
    assert sorted(p.name for p in published.iterdir() if not p.name.startswith(".")) == ["Hypergravity-2.1.0.dmg", "Hypergravity-2.1.0.zip", "SHA256SUMS", "hypergravity.rb", "notes.json", "updates.json"]
    cask = (published / "hypergravity.rb").read_text()
    image = published / "Hypergravity-2.1.0.dmg"
    assert hashlib.sha256(image.read_bytes()).hexdigest() in cask
    assert 'version "2.1.0"' in cask and 'url "https://example.org/Hypergravity-#{version}.dmg"' in cask
    assert "auto_updates true" in cask and "arch: :arm64" in cask and 'macos: ">= :sonoma"' in cask
    assert 'binary "#{appdir}/Hypergravity.app/Contents/Resources/bin/hyg"' in cask
    assert 'zap trash: "~/Library/Preferences/net.oovra.hypergravity.mac.plist"' in cask
    assert json.loads((published / "notes.json").read_bytes()) == {"en": ["Welcome"]}
    subprocess.run(["shasum", "-a", "256", "-c", "SHA256SUMS"], cwd=published, check=True)
    with zipfile.ZipFile(published / "Hypergravity-2.1.0.zip") as archive:
        info = plistlib.loads(archive.read("Hypergravity.app/Contents/Info.plist"))
        assert info["HGUpdateNumber"] == 1 and info["HGUpdateKeys"] == keys
    previous = (published / "updates.json").read_bytes()
    refused("Version already exists")
    assert (published / "updates.json").read_bytes() == previous
    sys.path.insert(0, str(tools))
    import release

    for valid in ("0.0.1", "0.1.0", "0.12.3", "1.0.0", "2.1.0"):
        assert release.VERSION.fullmatch(valid), f"Rejected valid version {valid}"
    for invalid in ("0.0.0", "00.1.0", "0.01.0", "1.0", "1.0.0-beta"):
        assert not release.VERSION.fullmatch(invalid), f"Accepted invalid version {invalid}"
    zero = subprocess.run(
        [sys.executable, "-E", "-s", "-B", "-c", "import release; release.main('0.0.0')"],
        capture_output=True, text=True, timeout=30,
    )
    assert zero.returncode and "0.2.0" in zero.stderr, zero.stderr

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
