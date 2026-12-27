"""Compare the values a helper can emit with the cases the clients understand."""

from __future__ import annotations

import ast
import re
from typing import get_args, get_type_hints

from hypergravity_server import efforts, models, notifications, pacing, rights, skills, tools_store, work, work_texts, work_why
from hypergravity_server.agents import checks
from hypergravity_server.files.pages import PreviewKind
from hypergravity_server.files.text import NotText
from hypergravity_server.local_api import UpdateDeviceRightsRequest
from hypergravity_server.localmodels import routes
from hypergravity_server.main import PairingRequest
from tests.contracts import ROOT

MODELS = ROOT / "shared/Models"
HELPER = ROOT / "server/hypergravity_server"


def enum(file: str, name: str, index: int = 0) -> set[str]:
    text = (MODELS / f"{file}.swift").read_text()
    pattern = rf"^( *)enum {name}: String,[^{{\n]+\{{(?: *case ([^}}\n]+)}}|(.*?)^\1}})"
    indent, inline, body = re.findall(pattern, text, re.S | re.M)[index]
    result = set()
    for row in [inline] if inline else re.findall(rf"^{indent}    case (.*)", body, re.M):
        for part in row.split("//")[0].split(","):
            result.add(part.split("=")[-1].strip().strip(chr(96) + '"'))
    assert result
    return result


def words() -> dict[str, tuple[set[str], set[str]]]:
    pairs = {}
    for name in ("AgentMode", "SandboxPolicy", "PlanStepStatus", "SteerMode", "ToolCallStatus",
                 "ApprovalDecision", "MessageRole", "RunOutcome"):
        pairs[name] = (set(get_args(getattr(models, name))), enum("ProtocolModels", name))
    # The fifth Swift choice travels as auto with a separate flag.
    modes, choices = pairs["AgentMode"]
    assert "bypass" not in modes
    pairs["AgentMode"] = (modes | {"bypass"}, choices)
    protocol = (MODELS / "ProtocolModels.swift").read_text()
    effort = dict(re.findall(r'static let (\w+) = ReasoningEffort\(rawValue: "(\w+)"\)', protocol))
    order = protocol.split("static let knownOrder:")[1].split("=")[1].split("]")[0]
    assert tuple(effort[k] for k in re.findall(r"\.(\w+)", order)) == efforts.ORDER
    pairs["Effort"] = (set(efforts.ORDER), set(effort.values()))
    pairs["Repository"] = (set(get_args(models.RepoKind)), enum("MultiRepo", "RepoKind"))
    pairs["File"] = (set(get_args(PreviewKind)), enum("../Files/FilesService", "Kind", 1))
    files = (HELPER / "files/pages.py").read_text()
    reasons = set(get_args(get_type_hints(NotText.__init__)["why"]))
    reasons.update(re.findall(r'(?:why_not = |"why_not": )"(\w+)"', files))
    pairs["File read only"] = (reasons, enum("../Files/FilesService", "Reason"))
    keys = (HELPER / "files/keys.py").read_text()
    missing = re.findall(r'add\(name, .*?, "(\w+)",', keys)
    pairs["Missing environment name"] = (set(missing), enum("../Files/EnvService", "Reason"))
    external = (HELPER / "agents/external_mcp.py").read_text()
    pairs["External request"] = (set(re.findall(r'kind="(\w+)"', external)), enum("../Networking/ExternalAgentCalls", "Kind"))
    review = (HELPER / "work_review.py").read_text()
    pairs["Review"] = (set(re.findall(r'\bstate="(\w+)"', review)), enum("ReviewWork", "State"))
    pairs["Cue"] = (set(skills.CUES), enum("ToolsWork", "Cue"))
    sources = set(re.findall(r'source="(\w+)"', (HELPER / "skills.py").read_text()))
    sources.update(source for _, source, _ in skills.AGENT_SKILL_DIRS)
    pairs["Skill source"] = (sources, enum("ToolsWork", "Source") - {"unknown"})
    push = notifications.PushRegistrationRequest.model_fields
    pairs["APNs"] = (set(get_args(push["environment"].annotation)), enum("../Networking/PushCalls", "APNsEnvironment"))
    pairs["Alerts"] = (set(get_args(push["level"].annotation)), enum("../Notifications/PushModels", "NotificationChoice"))
    phase = get_type_hints(notifications._LiveSnapshot)["phase"]
    pairs["Live activity"] = (set(get_args(phase)), enum("../Notifications/LiveState", "Phase"))
    downloads = (HELPER / "localmodels/downloads.py").read_text()
    states = re.findall(r'"(\w+)"', downloads.split("WAITING, RUNNING, PAUSED, OFFLINE =")[1].split("ACTIVE =")[0])
    pairs["Download state"] = (set(states), enum("Models", "State", 2))
    agent = (HELPER / "agent.py").read_text()
    statuses = set(re.findall(r'_set_status_and_broadcast\(\s*[^,]+,\s*"(\w+)"', agent))
    statuses.update(re.findall(r'\.active_state = "(\w+)"', agent))
    pairs["Activity"] = (statuses, enum("ProtocolModels", "AgentState"))
    codes = set()
    for source in ("main.py", "rights.py", "local_api.py"):
        codes.update(re.findall(r'\bcode=(44\d\d)\b', (HELPER / source).read_text()))
    client_codes = set()
    for source in ("SessionSocket", "APIClient", "WidgetClient"):
        text = (ROOT / f"shared/Networking/{source}.swift").read_text()
        client_codes = set(re.findall(r'\b(44\d\d)\b', text))
        assert codes == client_codes, source
    pairs["Socket errors"] = (codes, client_codes)
    for name, value in (("Kind", checks.AgentKind), ("State", checks.AgentState),
                        ("EndpointProtocol", checks.EndpointProtocol), ("Device", rights.DeviceKind)):
        pairs["Agent." + name] = (set(get_args(value)), enum("Agents", name))
    for name, value, file, case in [
        ("Work", models.WorkState, "Work", "State"),
        ("Guard", models.GuardKind, "Work", "Kind"),
        ("Comment", models.CommentSide, "ReviewWork", "Side"),
        ("Model", models.ModelState, "Models", "ModelState"),
    ]:
        pairs[name] = (set(get_args(value)), enum(file, case))
    for i, kind in enumerate([models.WorkChecks, models.WorkClash, models.WorkMain], 1):
        pairs[kind.__name__] = (set(get_args(kind.model_fields["state"].annotation)), enum("Work", "State", i))
    for key, value, file, case in [
        ("Draft kind", work_texts.DraftKind, "PullRequestWork", "Kind"),
        ("Draft source", work_texts.DraftSource, "PullRequestWork", "Source"),
        ("Origin", work_why.LineOrigin.model_fields["kind"].annotation, "LineOrigin", "Kind"),
        ("Confidence", work_why.LineOrigin.model_fields["confidence"].annotation, "LineOrigin", "Confidence"),
        ("Fit", models.ModelInfo.model_fields["fit"].annotation, "Models", "ModelFit"),
        ("Helper", models.ModelHelper.model_fields["state"].annotation, "Models", "State"),
        ("Download", routes.DownloadChange.model_fields["do"].annotation, "Models", "DownloadAction"),
        ("Run with", get_args(routes.ModelSettings.model_fields["run_with"].annotation)[0], "Models", "RunWith"),
        ("Worker", get_type_hints(pacing.Advice)["because"], "Workers", "Reason"),
    ]:
        pairs[key] = (set(get_args(value)), enum(file, case))
    for value, case in [
        (tools_store.WebProvider, "Provider"), (tools_store.Transport, "Transport"),
        (tools_store.AuthKind, "AuthKind"), (tools_store.Scope, "ToolScope"), (tools_store.ToolMode, "ToolTrust"),
        (skills.SkillFolder.model_fields["kind"].annotation, "Kind"),
    ]:
        pairs["Tools." + case] = (set(get_args(value)), enum("ToolsWork", case) - {"unknown"})
    requests = (ROOT / "server/hypergravity_server/work_requests.py").read_text()
    pairs["PR action"] = (set(re.findall(r'action == "(\w+)"', requests)), enum("PullRequestWork", "PullRequestAction"))
    kinds = set(get_args(models.WorkAsks.model_fields["kind"].annotation))
    pairs["Questions"] = (kinds, enum("Work", "Reason") & kinds)
    # The Mac can change the same rights that it can offer during pairing.
    device = set(get_args(rights.DeviceRights))
    assert device == set(get_args(PairingRequest.model_fields["rights"].annotation))
    assert device == set(get_args(get_args(UpdateDeviceRightsRequest.model_fields["rights"].annotation)[0]))
    pairs["Landing"] = ({s.value for s in models.WorkLanding.Step}, enum("Work", "Step"))
    asked = (MODELS / "Asked.swift").read_text()
    pairs["Asked"] = (set(get_args(models.Asked.model_fields["do"].annotation)),
                      set(re.findall(r'(?:case |static let (?:handOver|help) = )"(\w+)"', asked)))
    tree = ast.parse((ROOT / "server/hypergravity_server/work.py").read_text())
    actions, reasons = set(), set(work._ORDER)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "why" for t in node.targets):
            reasons.update(n.value for n in ast.walk(node.value) if isinstance(n, ast.Constant) and isinstance(n.value, str))
        if isinstance(node, ast.keyword) and node.arg in ("do", "why"):
            values = actions if node.arg == "do" else reasons
            values.update(n.value for n in ast.walk(node.value) if isinstance(n, ast.Constant)
                          and isinstance(n.value, str))
    # Every offered step needs a handler in the app or the helper.
    steps = ast.parse((HELPER / "work_steps.py").read_text())
    handled = {pattern.value.value for branch in ast.walk(steps) if isinstance(branch, ast.Match)
               and ast.unparse(branch.subject) == "wanted.do" for case in branch.cases
               for pattern in ast.walk(case.pattern) if isinstance(pattern, ast.MatchValue)}
    navigation = (MODELS / "WorkSteps.swift").read_text().split("static func place(of")[1].split("\n    }")[0]
    names = dict(re.findall(r'case (\w+) = "(\w+)"', (MODELS / "Work.swift").read_text()))
    local = {names.get(x, x) for row in re.findall(r"case ([^:]+):", navigation) for x in re.findall(r"\.(\w+)", row)}
    assert actions <= handled | local, actions - handled - local
    # Other client actions are local navigation or sent by a different feature.
    pairs["Action"] = (actions, enum("Work", "Action") & actions)
    pairs["Reason"] = (reasons, enum("Work", "Reason") & reasons)
    return pairs


def test_wire_words() -> None:
    pairs = words()
    left_out = {"allow_site"}
    changes = {k: (a - b - left_out, b - a - left_out) for k, (a, b) in pairs.items() if (a ^ b) - left_out}
    assert all(a and b for a, b in pairs.values())
    assert not changes, str(changes)
    print("contract words", sum(len(a & b) for a, b in pairs.values()))
