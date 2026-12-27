"""Sign inside out. Check the actual signatures again after unpacking."""

import mmap
import os
import plistlib
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
APPLE = HERE / "apple.sh"
ROOT = HERE.parents[1]
RIGHTS = ROOT / "mac/Hypergravity/Hypergravity.entitlements"
ALLOWED = {"com.apple.security.automation.apple-events": True, "com.apple.security.device.audio-input": True}
DOCK = Path("Contents/PlugIns/DockTile.docktileplugin")
HANDS = Path("Contents/Helpers/Hypergravity Hands.app")
BUNDLE = "net.oovra.hypergravity.mac"


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def run(*args: str | Path) -> None:
    subprocess.run(args, check=True)


def parts(app: Path) -> list[Path]:
    programs = []
    forbidden = [b"HYPERGRAVITY_DRIVER", b"HG_TESTING", b"TRIAL_KEY",
                 os.fsencode(ROOT), os.fsencode(Path.home()), os.fsencode("/Users/" + Path.home().name + "/")]
    for file in app.rglob("*"):
        if file.is_symlink():
            require(not file.readlink().is_absolute() and file.resolve(strict=True).is_relative_to(app), f"Link in {file}")
            continue
        if file.is_dir():
            continue
        require(file.is_file(), f"Unexpected entry in {app}")
        with file.open("rb") as stream:
            magic = stream.read(4)
            if not magic:
                continue
            with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
                require(all(data.find(word) < 0 for word in forbidden), f"Private or test marker in {file}")
        if magic.hex() in {"cffaedfe", "cefaedfe", "feedface", "feedfacf", "cafebabe", "cafebabf", "bebafeca", "bfbafeca"}:
            programs.append(file)
    return programs


def verify(app: Path, version: str, build: str, team: str) -> None:
    run("codesign", "--verify", "--deep", "--strict", app)
    for bundle in (app, app / HANDS):
        info = plistlib.loads((bundle / "Contents/Info.plist").read_bytes())
        require((info["CFBundleShortVersionString"], info["CFBundleVersion"]) == (version, build), "Wrong bundle version")
    require((app / DOCK / "Contents/MacOS/DockTile").is_file(), "Missing Dock plug-in")
    require(plistlib.loads((app / "Contents/Info.plist").read_bytes()).get("NSDockTilePlugIn") == DOCK.name,
            "Wrong Dock plug-in")
    main = app / "Contents/MacOS/Hypergravity"
    programs = parts(app)
    require(main in programs and app / "Contents/Helpers/hypergravity-update" in programs, "Missing app or updater")
    for program in programs:
        run("codesign", "--verify", "--strict", program)
        details = subprocess.check_output(["codesign", "-dvv", program], stderr=subprocess.STDOUT).decode()
        require("(runtime)" in details or ",runtime)" in details, f"No hardened runtime on {program}")
        run(APPLE, "team", program, team)
        rights = subprocess.check_output(["codesign", "-d", "--entitlements", "-", "--xml", program], stderr=subprocess.DEVNULL)
        actual = plistlib.loads(rights) if rights else {}
        require(actual == (ALLOWED if program == main else {}), f"Unexpected rights on {program}")


def seal(app: Path, configuration: Path) -> None:
    info = app / "Contents/Info.plist"
    facts = plistlib.loads(info.read_bytes())
    require(facts["CFBundleIdentifier"] == BUNDLE, "Wrong app identifier")
    config = plistlib.loads(configuration.read_bytes())
    facts.update(HGUpdateURL=config["HGUpdateURL"], HGUpdateKeys=config["HGUpdateKeys"],
                 HGUpdateNumber=config["HGUpdateNumber"])
    info.write_bytes(plistlib.dumps(facts))
    require(plistlib.loads(RIGHTS.read_bytes()) == ALLOWED, "Review the app rights")
    for program in parts(app):
        if program == app / "Contents/MacOS/Hypergravity" or program.is_relative_to(app / HANDS) or program.is_relative_to(app / DOCK):
            continue
        identifiers = {"hypergravity-helper": "helper", "hypergravity-engine": "engine", "hypergravity-docs": "docs"}
        ident = identifiers.get(program.name)
        run(APPLE, "sign", *(["--identifier", f"net.oovra.hypergravity.{ident}"] if ident else []), program)
    run(APPLE, "sign", app / DOCK)
    run(APPLE, "sign", app / HANDS)
    run(APPLE, "sign", "--entitlements", RIGHTS, app)
    verify(app, facts["CFBundleShortVersionString"], facts["CFBundleVersion"], os.environ["RELEASE_TEAM"])


if __name__ == "__main__":
    seal(Path(sys.argv[1]), Path(sys.argv[2]))
