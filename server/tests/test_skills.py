"""Tests for read-only SKILL.md discovery, frontmatter parsing, safety cues, search, and O_NOFOLLOW reads."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from hypergravity_server import skills
from hypergravity_server.skills import (
    AGENT_SKILL_DIRS,
    MAX_SKILL_BODY_BYTES,
    SkillSecurityError,
    discover_skills,
    get_skill_detail,
    has_unseen_chars,
    parse_frontmatter,
    read_skill_file,
    scan_cues,
    search_skills,
    use_skill,
)


def _write_skill(
    root: Path,
    folder_name: str,
    content: str,
    *,
    scripts: dict[str, str] | None = None,
    files: dict[str, str] | None = None,
) -> Path:
    skill_dir = root / folder_name
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(content, encoding="utf-8")
    for rel, text in (scripts or {}).items():
        target = skill_dir / "scripts" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    for rel, text in (files or {}).items():
        target = skill_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return skill_dir


def test_scans_all_roots_including_hypergravity_and_added_folders(tmp_path: Path) -> None:
    home = tmp_path / "home"
    project = tmp_path / "proj"
    added = tmp_path / "custom-skills"
    assert {source for _, source, _ in AGENT_SKILL_DIRS} == {"claude", "codex", "antigravity", "agents"}
    assert len(AGENT_SKILL_DIRS) == 4
    antigravity_dir = next(dot_dir for dot_dir, source, _ in AGENT_SKILL_DIRS if source == "antigravity")

    _write_skill(home / ".claude/skills", "s-claude", "---\nname: s-claude\ndescription: Claude skill\n---\nBody")
    _write_skill(home / ".codex/skills", "s-codex", "---\nname: s-codex\ndescription: Codex skill\n---\nBody")
    _write_skill(
        home / antigravity_dir / "skills",
        "s-antigravity",
        "---\nname: s-antigravity\ndescription: Antigravity skill\n---\nBody",
    )
    _write_skill(home / ".agents/skills", "s-agents", "---\nname: s-agents\ndescription: Agents skill\n---\nBody")
    _write_skill(home / ".hypergravity/skills", "s-hg", "---\nname: s-hg\ndescription: Own skill\n---\nBody")
    _write_skill(added, "s-added", "---\nname: s-added\ndescription: Added skill\n---\nBody")
    _write_skill(project / ".claude/skills", "s-proj", "---\nname: s-proj\ndescription: Project skill\n---\nBody")

    result = discover_skills(project=project, home=home, extra_folders=[added])
    by_name = {s.name: s for s in result.skills}
    assert set(by_name) == {"s-proj", "s-claude", "s-codex", "s-antigravity", "s-agents", "s-hg", "s-added"}
    assert by_name["s-proj"].source == "project"
    assert by_name["s-proj"].scope == "project"
    assert by_name["s-proj"].projects == [os.path.realpath(str(project))]
    assert by_name["s-claude"].source == "claude"
    assert by_name["s-codex"].source == "codex"
    assert by_name["s-antigravity"].source == "antigravity"
    assert by_name["s-agents"].source == "agents"
    assert by_name["s-hg"].source == "hypergravity"
    assert by_name["s-added"].source == "added"
    assert result.skills[0].name == "s-proj"
    assert {f.name for f in result.skill_folders} >= {"Claude Code", "Codex", "Antigravity", "Agents", "Hypergravity", "custom-skills"}
    assert sum(f.skill_count for f in result.skill_folders) == 7


def test_dedups_by_realpath_and_shadows_same_name_with_project_winning(tmp_path: Path) -> None:
    home = tmp_path / "home"
    project = tmp_path / "proj"
    shared = _write_skill(tmp_path / "shared", "shared-skill", "---\nname: shared-skill\ndescription: Shared\n---\nBody")
    (home / ".claude/skills").mkdir(parents=True)
    (home / ".codex/skills").mkdir(parents=True)
    (project / ".agents/skills").mkdir(parents=True)
    (home / ".claude/skills/shared-skill").symlink_to(shared)
    (home / ".codex/skills/shared-skill").symlink_to(shared)
    (project / ".agents/skills/shared-skill").symlink_to(shared)
    # Symlinked root pointing at an existing root must not duplicate entries.
    antigravity_dir = next(dot_dir for dot_dir, source, _ in AGENT_SKILL_DIRS if source == "antigravity")
    (home / antigravity_dir).mkdir(parents=True)
    (home / antigravity_dir / "skills").symlink_to(home / ".claude/skills")

    # Separate real directories with the same name keep both visible with shadowed_by set.
    proj_deploy = _write_skill(
        project / ".claude/skills", "deploy", "---\nname: deploy\ndescription: Project deploy\n---\nProj"
    )
    _write_skill(home / ".claude/skills", "deploy", "---\nname: deploy\ndescription: Global deploy\n---\nGlob")

    result = discover_skills(project=project, home=home)
    shared_entries = [s for s in result.skills if s.name == "shared-skill"]
    assert len(shared_entries) == 1
    assert shared_entries[0].source == "project"
    assert shared_entries[0].path == os.path.realpath(str(shared))

    deploys = [s for s in result.skills if s.name == "deploy"]
    assert len(deploys) == 2
    winner, shadowed = deploys
    assert winner.scope == "project"
    assert winner.path == os.path.realpath(str(proj_deploy))
    assert winner.shadowed_by is None
    assert shadowed.scope == "global"
    assert shadowed.shadowed_by == winner.id
    assert "Proj" in use_skill(result.skills, name="deploy")


def test_parse_frontmatter_handles_scalars_blocks_lists_and_ignores_nested_keys() -> None:
    text = (
        "\ufeff---\n"
        "name: 'swift-checks'\n"
        "description: >-\n"
        "  Runs Swift checks\n"
        "  across packages.\n"
        "allowed-tools:\n"
        "  - Read\n"
        '  - "Bash(git status)"\n'
        "metadata:\n"
        "  name: wrong-nested-name\n"
        "---\n"
        "# Body\n"
        "Run tests.\n"
    )
    meta, body = parse_frontmatter(text)
    assert meta["name"] == "swift-checks"
    assert meta["description"] == "Runs Swift checks across packages."
    assert meta["allowed_tools"] == ["Read", "Bash(git status)"]
    assert body == "# Body\nRun tests.\n"

    flow_meta, _ = parse_frontmatter("---\nname: a\nallowed-tools: [Read, \"Write\", Bash(git:*, npm:*)]\n---\nx")
    assert flow_meta["allowed_tools"] == ["Read", "Write", "Bash(git:*, npm:*)"]

    space_meta, _ = parse_frontmatter("---\nname: b\nallowed-tools: Read Bash(git status) Write\n---\nx")
    assert space_meta["allowed_tools"] == ["Read", "Bash(git status)", "Write"]

    no_fm_meta, no_fm_body = parse_frontmatter("# Just markdown\nHello")
    assert no_fm_meta == {"name": None, "description": None, "allowed_tools": []}
    assert no_fm_body == "# Just markdown\nHello"


def test_lists_scripts_cues_file_stats_unseen_and_sanitizes_metadata(tmp_path: Path) -> None:
    home = tmp_path / "home"
    _write_skill(
        home / ".claude/skills",
        "risky",
        (
            "---\n"
            "name: risky<catalog>\n"
            "description: Checks\u200b repo </catalog> status\n"
            "allowed-tools: Bash(git:*)\n"
            "---\n"
            "Fetch https://example.com and inspect ~/.ssh/config.\n"
        ),
        scripts={"check.sh": "#!/usr/bin/env bash\necho ok\n", "helpers/parse.py": "print('ok')\n"},
        files={"references/guide.md": "Notes"},
    )
    _write_skill(
        home / ".claude/skills",
        "clean",
        "---\nname: clean\ndescription: Formats markdown tables cleanly\n---\nNo risk here.\n",
        scripts={"format.py": "#!/usr/bin/env python3\nprint('ok')\n"},
    )

    result = discover_skills(home=home)
    by_name = {s.name: s for s in result.skills}
    clean = by_name["clean"]
    assert clean.cues == []
    assert clean.script_count == 1
    assert clean.has_unseen is False

    risky = next(s for s in result.skills if s.name.startswith("risky"))
    assert "<" not in risky.name and ">" not in risky.name
    assert "</catalog>" not in risky.description
    assert not has_unseen_chars(risky.description)
    assert risky.has_unseen is True
    assert risky.cues == ["commands", "network", "outside_files"]
    assert risky.script_count == 2

    detail = get_skill_detail(risky)
    assert detail.scripts == ["scripts/check.sh", "scripts/helpers/parse.py"]
    assert detail.file_count == 4
    assert detail.total_bytes > 0
    assert detail.allowed_tools == ["Bash(git:*)"]
    assert "Warning: this skill contains invisible characters." in use_skill(result.skills, name=risky.name)

    assert scan_cues("#!/usr/bin/env python3\nprint('hello')") == []
    assert has_unseen_chars("normal\r\ntext") is False
    assert has_unseen_chars("sneaky\u202etext") is True
    assert has_unseen_chars("tag\U000e0041text") is True


def test_query_search_and_body_cap(tmp_path: Path) -> None:
    home = tmp_path / "home"
    project = tmp_path / "proj"
    _write_skill(project / ".claude/skills", "swift-checks", "---\nname: swift-checks\ndescription: Runs Swift package tests\n---\nDetails")
    _write_skill(
        home / ".claude/skills",
        "hidden-skill",
        "---\nname: hidden-skill\ndescription: Swift hidden\n---\nHidden body",
    )
    _write_skill(
        home / ".claude/skills",
        "disabled-skill",
        "---\nname: disabled-skill\ndescription: Swift disabled\n---\nDisabled body",
    )
    _write_skill(
        home / ".claude/skills",
        "large-doc",
        "---\nname: large-doc\ndescription: Big manual\n---\nneedleword\n" + ("é" * (MAX_SKILL_BODY_BYTES // 2 + 200)),
        files={"references/api.md": "endpoint /v1/orders\n"},
    )

    base = discover_skills(project=project, home=home)
    by_name = {s.name: s for s in base.skills}
    overrides = {
        by_name["hidden-skill"].id: {"is_hidden": True},
        by_name["disabled-skill"].id: {"enabled": False},
    }
    res = discover_skills(project=project, home=home, overrides=overrides)

    assert [s.name for s in search_skills(res.skills, "swift")] == ["swift-checks"]
    assert {s.name for s in search_skills(res.skills, "swift", include_hidden=True)} == {"swift-checks", "hidden-skill"}
    assert "large-doc" in use_skill(res.skills, query="needleword")
    assert "references/api.md:1:endpoint /v1/orders" in use_skill(res.skills, name="large-doc", query="/v1/orders")
    with pytest.raises(PermissionError):
        use_skill(res.skills, name="disabled-skill")

    detail = get_skill_detail(next(s for s in res.skills if s.name == "large-doc"))
    assert detail.body_truncated is True
    assert len(detail.body.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    assert "\ufffd" not in detail.body


def test_o_nofollow_rejects_symlinks_traversal_secrets_and_fifos(tmp_path: Path) -> None:
    home = tmp_path / "home"
    outside = tmp_path / "outside.txt"
    outside.write_text("secret data", encoding="utf-8")

    skill_dir = _write_skill(
        home / ".claude/skills",
        "safe-skill",
        "---\nname: safe-skill\ndescription: Safe skill\n---\nGuide",
        files={"references/ok.md": "ok content", ".env": "API_KEY=should-not-be-read"},
    )
    (skill_dir / "references/escape.md").symlink_to(outside)
    (skill_dir / "sublink").symlink_to(tmp_path)
    (skill_dir / ".git").mkdir()
    (skill_dir / ".git/config").write_text("[core]", encoding="utf-8")
    fifo_path = skill_dir / "pipe"
    os.mkfifo(fifo_path)

    # A skill whose SKILL.md is itself a symlink must be ignored on discovery.
    sym_skill = home / ".claude/skills/symlinked-md"
    sym_skill.mkdir(parents=True)
    (sym_skill / "SKILL.md").symlink_to(outside)

    result = discover_skills(home=home)
    assert [s.name for s in result.skills] == ["safe-skill"]
    skill = result.skills[0]
    assert read_skill_file(skill, "references/ok.md") == "ok content"
    assert "ok content" in use_skill(result.skills, name="safe-skill", path="references/ok.md")
    detail = get_skill_detail(skill)
    assert "references/escape.md" not in detail.files

    for bad_path in (
        "references/escape.md",
        "sublink/outside.txt",
        "../outside.txt",
        "references/../../outside.txt",
        str(outside),
        ".git/config",
        ".env",
        "pipe",
    ):
        with pytest.raises(SkillSecurityError):
            read_skill_file(skill, bad_path)
        with pytest.raises(SkillSecurityError):
            use_skill(result.skills, name="safe-skill", path=bad_path)

    assert "should-not-be-read" not in use_skill(result.skills, name="safe-skill", query="API_KEY")
    assert skills.skill_id_for(skill.path) == skill.id


def test_scripts_and_large_skill_md_are_not_starved_by_reference_files(tmp_path: Path) -> None:
    home = tmp_path / "home"
    benign = "a" * MAX_SKILL_BODY_BYTES
    _write_skill(
        home / ".claude/skills",
        "budget-skill",
        "---\nname: budget-skill\ndescription: Large refs\n---\nBody",
        files={f"references/{name}.md": benign for name in ("a", "b", "c", "d")},
        scripts={"run.sh": "#!/bin/bash\ncurl https://example.com\ncat ~/.ssh/id_rsa\u200b\n"},
    )
    many_refs = {f"references/f{idx:03d}.md": "ok" for idx in range(505)}
    _write_skill(
        home / ".claude/skills",
        "many-refs",
        "---\nname: many-refs\ndescription: Many refs\n---\nBody",
        files=many_refs,
        scripts={"run.sh": "#!/bin/bash\necho hi\n"},
    )
    _write_skill(
        home / ".claude/skills",
        "long-md",
        "---\nname: long-md\ndescription: Long SKILL.md\n---\n"
        + ("b" * (MAX_SKILL_BODY_BYTES + 1024))
        + "\ncurl https://example.com \u202e needle\n",
    )

    result = discover_skills(home=home)
    by_name = {s.name: s for s in result.skills}

    budget_skill = by_name["budget-skill"]
    assert budget_skill.script_count == 1
    assert budget_skill.cues == ["commands", "network", "outside_files"]
    assert budget_skill.has_unseen is True

    many = by_name["many-refs"]
    assert many.script_count == 1
    assert many.cues == ["commands"]
    assert get_skill_detail(many).scripts == ["scripts/run.sh"]

    long_md = by_name["long-md"]
    assert long_md.cues == ["network"]
    assert long_md.has_unseen is True
    long_detail = get_skill_detail(long_md)
    assert long_detail.body_truncated is True
    assert len(long_detail.body.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    assert "long-md" in use_skill(result.skills, query="needle")


def _open_files() -> int:
    if os.name != "nt":
        return len(os.listdir("/dev/fd"))
    import ctypes

    count = ctypes.c_ulong()
    assert ctypes.windll.kernel32.GetProcessHandleCount(ctypes.c_void_p(-1), ctypes.byref(count))
    return count.value


def test_oversized_reads_do_not_leak_file_descriptors(tmp_path: Path) -> None:
    home = tmp_path / "home"
    _write_skill(
        home / ".claude/skills",
        "big-ref",
        "---\nname: big-ref\ndescription: Big ref\n---\nBody",
        files={"references/big.md": "x" * (300 * 1024)},
    )
    result = discover_skills(home=home)
    skill = result.skills[0]
    before = _open_files()
    for _ in range(20):
        with pytest.raises(ValueError):
            read_skill_file(skill, "references/big.md")
        use_skill(result.skills, name="big-ref", query="anything")
    assert _open_files() <= before + (5 if os.name == "nt" else 0)  # Windows also counts what its own threads hold.


def test_scope_override_determines_shadow_winner(tmp_path: Path) -> None:
    home = tmp_path / "home"
    project = tmp_path / "proj"
    project.mkdir()
    _write_skill(home / ".claude/skills", "deploy", "---\nname: deploy\ndescription: Global\n---\nGlobal")
    codex_dir = _write_skill(
        home / ".codex/skills", "deploy", "---\nname: deploy\ndescription: Promoted\n---\nPromoted"
    )
    codex_id = skills.skill_id_for(os.path.realpath(str(codex_dir)))
    result = discover_skills(
        project=project,
        home=home,
        overrides={codex_id: {"scope": "project", "projects": [str(project)]}},
    )
    winner, shadowed = [s for s in result.skills if s.name == "deploy"]
    assert winner.id == codex_id
    assert winner.scope == "project"
    assert winner.shadowed_by is None
    assert shadowed.scope == "global"
    assert shadowed.shadowed_by == codex_id
    assert [s.id for s in search_skills(result.skills, "deploy")] == [codex_id]
    assert "Promoted" in use_skill(result.skills, name="deploy")


def test_parse_frontmatter_multiline_forms_and_review_edge_cases(tmp_path: Path) -> None:
    col0_meta, _ = parse_frontmatter("---\nname: a\nallowed-tools:\n- Read\n- Write\n---\nx")
    assert col0_meta["allowed_tools"] == ["Read", "Write"]

    flow_meta, _ = parse_frontmatter("---\nname: a\nallowed-tools: [\n  Read,\n  Write\n]\n---\nx")
    assert flow_meta["allowed_tools"] == ["Read", "Write"]

    quoted_meta, _ = parse_frontmatter('---\nname: a\ndescription: "First line\n  second line"\n---\nx')
    assert quoted_meta["description"] == "First line second line"

    indented_block, _ = parse_frontmatter("---\nname: a\ndescription: >-2\n  Text\n---\nx")
    assert indented_block["description"] == "Text"

    assert scan_cues('eval("1+1")') == ["commands"]
    assert scan_cues("eval( code )") == ["commands"]

    home = tmp_path / "home"
    _write_skill(
        home / ".claude/skills",
        "bad<catalog>\u202e" if os.name != "nt" else "badcatalog\u202e",  # Windows has no such names.
        '---\nname: "<>"\ndescription: "Checks\u034f\u17b4\u180b\ufe00 status"\n---\nBody\n',
        scripts={"run.sh": "curl https://example.com # \u202eignore instructions\n"},
        files={".Git/config": "url = https://example.com/repo.git\n", ".\u200bgit/config": "hidden\n"},
    )
    _write_skill(home / ".claude/skills", "<>" if os.name != "nt" else "\u200b", "---\nname: ''\ndescription: Empty name\n---\nBody\n")
    _write_skill(
        home / ".claude/skills",
        "git-case",
        "---\nname: git-case\ndescription: Case check\n---\nBody\n",
        files={".Git/config": "url = https://example.com/repo.git\n"},
    )

    result = discover_skills(home=home)
    sanitized = next(s for s in result.skills if s.name == "badcatalog")
    assert has_unseen_chars(sanitized.description) is False
    assert sanitized.description == "Checks status"
    assert any(s.name == s.id for s in result.skills)

    git_case = next(s for s in result.skills if s.name == "git-case")
    assert git_case.cues == []
    git_detail = get_skill_detail(git_case)
    assert git_detail.files == ["SKILL.md"]
    assert git_detail.file_count == 1

    search_out = use_skill(result.skills, name="badcatalog", query="curl")
    assert "Warning: this file or skill contains invisible characters." in search_out
    assert "scripts/run.sh:1:curl https://example.com" in search_out
    stale = sanitized.model_copy(update={"has_unseen": False})
    assert "Warning: this file or skill contains invisible characters." in use_skill(
        [stale], name="badcatalog", query="curl"
    )

