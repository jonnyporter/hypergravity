"""The apps are built from `project.yml`, which writes each Info.plist anew. A key that stands only in the plist is lost in the app."""
import json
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


def test_siri_gets_its_texts_as_literals():
    """Xcode reads the commands for Siri out of the source, and stops the build at a text that it has to compute."""
    computed = [
        f'{path.relative_to(ROOT)}:{number}'
        for folder in ('ios', 'mac/Hypergravity', 'shared')
        for path in sorted((ROOT / folder).rglob('*.swift'))
        if '.build' not in path.parts and path.is_file()
        for number, line in enumerate(path.read_text().splitlines(), 1)
        if re.search(r'LocalizedStringResource\(stringLiteral: (?!")', line)
    ]
    assert not computed


def test_signing_keeps_both_mac_permissions() -> None:
    for name in ("Hypergravity/Hypergravity.entitlements", "HypergravityTeam.entitlements"):
        rights = plistlib.loads((ROOT / "mac" / name).read_bytes())
        assert rights["com.apple.security.device.audio-input"] is True
        assert rights["com.apple.security.automation.apple-events"] is True
    build = (ROOT / "mac/make-app.sh").read_text()
    assert build.index("hands/pack.sh") < build.index("Hypergravity Hands.app") < build.index("Hypergravity.entitlements")


def test_phone_asks_for_alerts_only_after_the_mac_accepts_a_message():
    app = ROOT / "ios/Hypergravity/App"
    chat = (app / "ChatModel.swift").read_text()
    send = chat.split("func send(_ steer:", 1)[1].split("\n    }", 1)[0]
    prompt = "appState.requestNotificationPermissionIfNeededForFirstMessage()"
    assert prompt in send
    assert send.index("guard arrived, isCurrentClient else { return }") < send.index(prompt)
    assert send.index("keptOffline = true") < send.index("if !keptOffline") < send.index(prompt)
    state = (app / "AppState.swift").read_text()
    first_message = state.split("func requestNotificationPermissionIfNeededForFirstMessage()", 1)[1]
    assert "guard isPaired, notificationChoice != .off, !pushPrefs.hasAskedOnFirstMessage" in first_message


def test_every_icon_keeps_to_what_the_icon_compiler_takes():
    """More than four groups and the build in Xcode stops. Apple's own preview tool still draws such an icon."""
    icons = sorted(path for app in ('ios', 'mac') for path in (ROOT / app).glob('*/*.icon'))
    assert icons
    for icon in icons:
        groups = json.loads((icon / 'icon.json').read_text())['groups']
        assert len(groups) <= 4, f'{icon.relative_to(ROOT)} has {len(groups)} groups'
        wanted = {layer['image-name'] for group in groups for layer in group['layers']}
        assert wanted == {path.name for path in (icon / 'Assets').iterdir()}, icon.relative_to(ROOT)
