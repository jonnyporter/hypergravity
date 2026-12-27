"""Run a release in an isolated checkout. Never use the real adapter or release history."""

import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path


def dry(version: str) -> None:
    base = Path.cwd().parents[1]
    output = base / "build/trials"
    output.mkdir(parents=True, exist_ok=True)
    os.environ["ANSWER"] = "accepted"
    subprocess.run([os.environ["RELEASE_KEY"], "trial"], check=True)
    with tempfile.TemporaryDirectory(dir=output) as temporary:
        stage = Path(temporary)
        root = stage / "checkout"
        snapshot = stage / "source.tar"
        subprocess.run(["git", "-C", base, "archive", "--output", snapshot, "HEAD"], check=True)
        with tarfile.open(snapshot) as source:
            source.extractall(root, filter="data")
        tools = root / "tools/release"
        adapter = tools / "apple.sh"
        shutil.copy(tools / "tests/standin.sh", adapter)
        keys = {}
        for role in ("spare", "active"):
            os.environ["TRIAL_KEY"] = str(stage / role)
            keys[role] = subprocess.check_output([adapter, "key", "create", role], text=True).strip()
        (tools / "public.json").write_text(json.dumps(keys))
        settings = dict(url="https://example.invalid/updates.json", previous=0,
                        notes={"en": ["Offline release trial"]}, important=False)
        (tools / "news.json").write_text(json.dumps(settings))
        for args in [["init", "-q"], ["add", "."], ["-c", "user.name=Trial", "-c", "user.email=trial@example.invalid",
                                                   "commit", "-qm", "Build the trial"]]:
            subprocess.run(["git", *args], cwd=root, check=True)
        os.environ.setdefault("HYPERGRAVITY_VENDOR", str(base / "vendor"))
        engines = base / "mac/engines/build/ready"
        fenced = os.environ.get("TRIAL_FENCED") == "1"
        if fenced:
            os.environ["ENGINES"] = "none"
            os.environ["TRIAL_UV"] = shutil.which("uv") or "/opt/homebrew/bin/uv"
            os.environ["PATH"] = str(tools / "tests/fenced") + os.pathsep + os.environ["PATH"]
        else:
            os.environ.setdefault("ENGINES", str(engines))
        subprocess.run([sys.executable, "-E", "-s", "-B", "release.py", version], cwd=tools,
                       check=True, stdin=subprocess.DEVNULL)
        ready = root / "build/releases" / version
        (ready / ".public.json").unlink()
        result = output / ("trial-" + stage.name)
        ready.rename(result)
        print(f"Trial only. Do not publish {result}")
        if fenced:
            print("Fenced trial omitted Xcodebuild, normal SwiftPM sandbox and build system, "
                  "locked uv packages and local model engines.")


if __name__ == "__main__":
    dry(sys.argv[1])
