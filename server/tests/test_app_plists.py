"""The apps are built from `project.yml`, which writes each Info.plist anew. A key that stands only in the plist is lost in the app."""
import plistlib
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
# What the project generator writes by itself.
OWN = {
    'CFBundleDevelopmentRegion', 'CFBundleExecutable', 'CFBundleIdentifier', 'CFBundleInfoDictionaryVersion', 'CFBundleName',
    'CFBundlePackageType', 'CFBundleShortVersionString', 'CFBundleVersion',
}


@pytest.mark.parametrize('app', ['mac', 'ios'])
def test_every_key_of_an_app_stands_in_its_project(app):
    project = (ROOT / app / 'project.yml').read_text()
    paths = re.findall(r'info:\s*\n\s+path: (\S+)', project)
    assert paths
    for path in paths:
        with (ROOT / app / path).open('rb') as file:
            keys = set(plistlib.load(file)) - OWN
        missing = sorted(key for key in keys if not re.search(rf'^\s+{key}:', project, re.M))
        assert not missing, f'{app}/{path} has keys that {app}/project.yml does not write: {missing}'
