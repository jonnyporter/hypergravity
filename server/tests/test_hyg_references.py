from typing import Any, cast

from hypergravity_server.hyg.commands import Desk
from hypergravity_server.hyg.references import choices


async def test_references_use_visible_summaries() -> None:
    class Visible:
        async def sessions(self) -> list[dict[str, str]]:
            return [
                {"id": "here", "workspace_path": "/work"},
                {"id": "next", "title": "Plan", "plan_steps": [{"title": "Review"}]},
                {"id": "there", "title": "Notes", "current_focus": "go" * 500},
            ]

        async def get(self, path: str, **kwargs: Any) -> dict[str, Any]:
            assert path in {"/api/files/names", "/api/agents", "/api/projects",
                            "/api/tools", "/api/project/issues", "/api/project/requests"}
            return {
                "files": [{"kind": "env", "path": ".env"}, {"path": "a.md"}],
                "issues": [{"number": 2, "title": "issue", "url": "a"}],
                "requests": [{"number": 3, "title": "pull", "url": "b"}],
                "skills": [{"name": "hidden", "enabled": False}, {"name": "check"}],
            }

        @property
        def mac(self) -> "Visible":
            return self

    desk = cast(Desk, Visible())
    assert await choices(desk, "hidden", "@", []) == []
    assert await choices(desk, "here", "@", []) == [
        ("Document", "@a.md"), ("Session", "@[Plan] (next) Review"), ("Session", "@[Notes] (there) " + "go" * 100)
    ]
    assert await choices(desk, "here", "#3", []) == [("Pull request", "#3 pull b")]
    assert await choices(desk, "here", "$", []) == [("Skill", "$check")]
    assert await choices(desk, "here", "/ba", ["back", "go"]) == [("Command", "/back")]


async def test_only_the_efforts_of_the_selected_model() -> None:
    class Visible:
        async def sessions(self) -> list[dict[str, str]]:
            return []

        async def get(self, path: str, **kwargs: Any) -> dict[str, Any]:
            assert path == "/api/agents"
            return {"turn_workers": [
                {"name": "Codex", "agent_id": "codex", "model_id": "luna", "model_name": "Luna", "efforts": ["medium", "high"]},
                {"name": "Codex", "agent_id": "codex", "model_id": "one", "model_name": "One"},
            ]}

        @property
        def mac(self) -> "Visible":
            return self

    desk = cast(Desk, Visible())
    workers: dict[int, dict[str, str]] = {}
    rows = await choices(desk, "", "@codex:luna:", [], workers)
    assert len(rows) == 2 and "@codex:luna:high" in rows[1][1]
    assert workers[1] == {"agent_id": "codex", "model_id": "luna", "effort": "high", "blocked": ""}
    assert not await choices(desk, "", "@codex:one:high", [])
