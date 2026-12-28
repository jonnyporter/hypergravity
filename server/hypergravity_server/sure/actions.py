"""The writes for which a person has to see the consequences first."""

from __future__ import annotations

from typing import Any

# Keys are registered route patterns, never text supplied by a client.
ROUTES = {
    "DELETE /api/sessions/{session_id}": "delete_session",
    "POST /api/sessions/{session_id}/land": "merge",
    "POST /api/sessions/{session_id}/git/incoming": "incoming",
    "POST /api/sessions/{session_id}/git/bring-back": "merge",
    "POST /api/cloud/push": "push",
    "POST /api/sessions/{session_id}/git/push": "push",
    "POST /api/sessions/{session_id}/git/pull-request": "pull",
    "POST /api/sessions/{session_id}/clean-up": "copy",
    "POST /api/sessions/{session_id}/reset-care": "restore_mode",
    "POST /api/sessions/{session_id}/push-all": "push",
    "POST /api/sessions/{session_id}/pull-requests": "pulls",
    "POST /api/sessions/{session_id}/undo-merge": "undo_merge",
    "POST /api/sessions/{session_id}/restore": "restore",
    "POST /api/sessions/{session_id}/rewind": "rewind",
    "POST /api/sessions/{session_id}/parts/undo": "discard",
    "POST /api/sessions/{session_id}/move": "move",
    "POST /api/sessions/{session_id}/move/reclaim": "reclaim",
    "DELETE /api/sessions/{session_id}/comments/{cid}": "comment",
    "POST /api/groups/{group_id}/land": "merge",
    "POST /api/project/merge-all": "merge_all",
    "POST /api/project/checkpoints/{id}/restore": "restore",
    "POST /api/project/space/clear": "space",
    "POST /api/project/publish": "publish",
    "POST /api/project/issues/{number}/link-pr": "link_pr",
    "PATCH /api/project/issues/{number}": "issue",
    "POST /api/races/{race_id}/remove-loser": "copy",
    "POST /api/running/stop": "stop",
    "POST /api/agents/{id}/install": "install_agent",
    "POST /api/agents/{id}/update": "update_agent",
    "DELETE /api/terminals/{terminal_id}": "terminal",
    "POST /api/files/delete": "file",
    "POST /api/files/dropped/{id}/back": "restore",
    "DELETE /api/files/dropped/{id}": "lines",
    "POST /api/env/kept/{id}/back": "restore",
    "DELETE /api/models/places": "folder",
    "DELETE /api/imports/index": "index",
    "DELETE /api/widgets/{slot}": "widget",
    "POST /api/guests": "guest",
    "DELETE /api/guests/{guest_id}": "end_guest",
    "POST /api/pairing/rotate": "rotate",
    "PATCH /api/devices/{device_id}": "rights",
    "DELETE /api/devices/{device_id}": "device",
    "DELETE /api/devices/me": "unpair",
    "POST /api/computer/revoke": "revoke_app",
    "PUT /api/sessions/{session_id}/computer/allowed/{what}": "allow_app",
    "DELETE /api/sessions/{session_id}/computer/allowed/{what:path}": "revoke_app",
    "DELETE /api/tools/servers/{id}/sign-in": "disconnect",
    # DELETE /api/agents/{id}/sign-in cancels a pending login. It cannot sign out.
    "DELETE /api/hosts/{kind}/sign-in": "disconnect",
    "DELETE /api/agents/accounts/{id}": "account",
    "DELETE /api/agents/acp/{id}": "agent",
    "DELETE /api/agents/endpoints/{id}": "endpoint",
    "PATCH /api/agents/mcp": "access",
    "POST /api/agents/mcp/rotate": "rotate",
    "POST /api/tools/servers": "add_server",
    "DELETE /api/tools/servers/{id}": "server",
    "POST /api/tools/servers/{id}/stop": "stop_server",
    "DELETE /api/tools/skill-folders": "folder",
    "POST /api/places/mac": "pair",
    "POST /api/places/{place_id}/install": "install",
    "DELETE /api/places/{place_id}/helper": "uninstall",
    "DELETE /api/places/{place_id}": "place",
    "POST /api/places/{place_id}/ports": "port",
    "POST /api/night/start": "night",
    "POST /api/night/stop": "stop_night",
    "DELETE /api/night/tasks/{task_id}": "night_task",
    "PATCH /api/rules/{rule_id}": "edit_rule",
    "DELETE /api/rules/{rule_id}": "rule",
    "POST /api/rules/{rule_id}/run": "run_rule",
    "POST /api/rules/{rule_id}/hook/rotate": "rotate",
    "POST /api/rules/suggestions/{suggestion_id}/accept": "accept_rule",
}
STEPS = {
    "commit": "commit", "land": "merge", "push": "push", "clean_up": "copy", "always_allow": "always", "allow_site": "site",
}
DECISIONS = {
    "approve_hook": "hook", "approve_always": "always", "approve_session": "all_edits", "allow_site": "site",
}
REQUESTS = {
    "merge": "merge_pr", "squash": "squash", "close": "close_pr", "reopen": "reopen_pr",
    "ready": "ready", "auto_merge": "auto_merge", "reviewers": "reviewers", "update_base": "base",
}
SESSION_WRITES = {"POST /api/sessions", "PATCH /api/sessions/{session_id}"}
CONDITIONAL = {
    *SESSION_WRITES,
    "POST /api/doctor",
    "POST /api/storage",
    "PATCH /api/agents/endpoints/{id}",
    "POST /api/models/trash", "POST /api/hosts/{kind}/token",
    "PATCH /api/tools/web", "PATCH /api/tools/skills/{id}", "POST /api/tools/web/secret",
    "POST /api/rules/pause-all", "POST /api/agents/mcp/requests/{id}",
    "POST /api/sessions/{session_id}/do", "POST /api/approvals/{approval_id}",
    "POST /api/sessions/{session_id}/request/{action}", "POST /api/sessions/{session_id}/git/commit",
    "PATCH /api/screen/{device}",
    "PATCH /api/sessions/{session_id}/computer", "PATCH /api/computer", "PATCH /api/project", "POST /api/pairing",
    "POST /api/rules", "POST /api/rules/{rule_id}/enable", "POST /api/models/downloads/{id}",
    "POST /api/sessions/{session_id}/checks", "POST /api/sessions/{session_id}/setup/retry",
    "POST /api/project/actions/{action_id}/run", "POST /api/project/actions",
    "POST /api/env/save", "POST /api/env/paste", "PATCH /api/tools/servers/{id}",
}


def enabled(value: Any) -> bool:
    # Accept the same spellings of a JSON boolean as the request models.
    return str(value).lower() not in ("false", "0", "0.0", "off", "n", "no", "f", "none")


def action(route: str, path: dict[str, str], body: dict[str, Any]) -> str | None:
    if route in ROUTES:
        return ROUTES[route]
    if route not in CONDITIONAL:
        return None
    if route in SESSION_WRITES:
        return "bypass" if body.get("bypass") is True else None
    if route == "POST /api/doctor":
        return "stop_left" if body.get("action") == "processes" else None
    if route == "POST /api/storage":
        return {"kept": "states", "checkpoints": "pack_git"}.get(str(body.get("kind")))
    if route == "PATCH /api/agents/endpoints/{id}":
        return "keys" if enabled(body.get("clear_key")) or body.get("api_key") else None
    if route == "POST /api/models/trash":
        # The first call only asks for size and other owners.
        return "model" if enabled(body.get("confirmed")) else None
    if route == "POST /api/hosts/{kind}/token":
        return "keys" if enabled(body.get("clear")) else None
    if route == "POST /api/tools/web/secret":
        return "keys" if enabled(body.get("clear")) else None
    if route.startswith("PATCH /api/tools/skills/") or route == "PATCH /api/tools/web":
        return "access" if body.keys() & {"enabled", "scope", "projects", "allowed_domains", "blocked_domains"} else None
    if route.endswith("/pause-all"):
        return "enable" if body.get("paused") is False else None
    if route.endswith("/mcp/requests/{id}"):
        return "external" if body.get("decision") == "approve" else None
    if route.endswith("/do"):
        return STEPS.get(str(body.get("do")))
    if route.startswith("POST /api/approvals/"):
        return DECISIONS.get(str(body.get("decision")))
    if route.endswith("/request/{action}"):
        return REQUESTS.get(path["action"])
    if route.endswith("/git/commit"):
        return "commit_push" if enabled(body.get("push")) else None
    if route == "PATCH /api/screen/{device}":
        return "screen" if body.get("mode") in ("see", "control") else None
    if route == "PATCH /api/computer" and body.get("asks") in ("serious", "never"):
        return "apps_free"
    if route.endswith("/computer"):
        return "apps" if enabled(body.get("is_on")) else None
    if route == "POST /api/pairing":
        return "pair" if body.get("rights", "all") == "all" else None
    if route.endswith("/enable") or route == "POST /api/rules":
        return "enable" if enabled(body.get("enabled")) else None
    if route.endswith("/downloads/{id}"):
        return "download" if body.get("do") == "cancel" else None
    if route == "PATCH /api/project":
        if body.get("add_always_allowed"):
            return "always"
        if body.get("no_longer_allowed"):
            return "revoke"
        return "trust" if body.get("checks") or body.get("checks_by_itself") else None
    if route.endswith("/checks"):
        return "trust" if body.get("trust") else None
    if route.endswith("/actions"):
        return "trust" if body.get("run_on_create") or body.get("run_on_settle") else None
    if route == "POST /api/env/save" and body.get("set") and not enabled(body.get("only_new")):
        return "keys"
    if route.startswith("POST /api/env/"):
        return "keys" if body.get("remove") or body.get("replaces") or body.get("everywhere") or body.get("take") else None
    if route.startswith("PATCH /api/tools/servers/"):
        return "edit_server" if body.keys() - {"name", "timeout_seconds"} else None
    return "trust" if body.get("trust_hash") or body.get("trust_hashes") else None
