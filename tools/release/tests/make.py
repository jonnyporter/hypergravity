"""The build fixture has the same nested code and no window."""

import os
import plistlib
import shutil
from pathlib import Path

from seal import BUNDLE, DOCK, HANDS, seal

app = Path(os.environ["BUILD_DIR"]) / "Hypergravity.app"
for bundle, name, identifier in [(app, "Hypergravity", BUNDLE), (app / HANDS, "Hands", "net.example.hands"),
                                  (app / DOCK, "DockTile", BUNDLE + ".docktile")]:
    contents = bundle / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    shutil.copy("/usr/bin/true", contents / "MacOS" / name)
    facts = dict(CFBundleIdentifier=identifier, CFBundleExecutable=name, LSBackgroundOnly=True,
                 CFBundlePackageType="APPL", CFBundleShortVersionString=os.environ["RELEASE_VERSION"],
                 CFBundleVersion=os.environ["RELEASE_BUILD"])
    if bundle == app:
        facts["NSDockTilePlugIn"] = DOCK.name
    elif bundle == app / DOCK:
        facts.update(CFBundlePackageType="BNDL", NSPrincipalClass="HGDockTile")
    (contents / "Info.plist").write_bytes(plistlib.dumps(facts))
for part in ["Resources/bin/hyg", "Helpers/hypergravity-update", "Resources/helper/bin/hypergravity-helper",
             "Resources/helper/lib/lib.so", "Resources/helper/engines/llama-server"]:
    binary = app / "Contents" / part
    binary.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy("/usr/bin/true", binary)
if os.environ.get("DRIVER"):
    with (app / "Contents/MacOS/Hypergravity").open("ab") as file:
        file.write(b"HYPERGRAVITY_DRIVER")
seal(app, Path(os.environ["RELEASE_CONFIG"]))
