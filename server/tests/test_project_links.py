import plistlib

from tests.contracts import ROOT


def test_project_links_are_registered() -> None:
    info = plistlib.loads((ROOT / "mac/Hypergravity/Info.plist").read_bytes())
    assert any("hypergravity" in item["CFBundleURLSchemes"] for item in info.get("CFBundleURLTypes", []))


def test_list_and_menu_keep_the_request_step() -> None:
    # Open and create share a destination. Only the step distinguishes them.
    views = ROOT / "mac/Hypergravity/Views"
    for name in ("Sidebar.swift", "MenuBarPanel.swift"):
        source = (views / name).read_text()
        assert ".showPullRequest(for: step)" in source, name
    assert "case .pullRequest: onOpenPullRequest(step)" in (views / "Sidebar.swift").read_text()
