"""Tests for `has_secret` and rule TOML parsing, validation, and canonical writing."""

from __future__ import annotations

import pytest

from hypergravity_server import rules_file
from hypergravity_server.files.hiding import has_secret
from hypergravity_server.rules_file import (
    HARD_GATED_ACTIONS,
    LOCAL_ONLY_FIELDS,
    MAX_FILE_BYTES,
    MAX_STEPS,
    RuleFileError,
    RuleMayDo,
    RuleSecretError,
    RuleSpec,
    RuleStep,
    RuleStop,
    RuleWhen,
    RuleWhere,
    RuleWho,
    WebhookFilter,
    format_rule_toml,
    is_valid_slug,
    parse_rule_toml,
    rule_from_dict,
    rule_hash,
    rule_rel_path,
)

EXAMPLE_RULE_TOML = """\
schema = 1
id = "triage-new-issues"
name = "Triage new issues"
sentence = "Every weekday at 8, look at new issues and prepare a fix for the easy ones."

[when]
kind = "schedule"
days = ["mon", "tue", "wed", "thu", "fri"]
time = "08:00"
zone = "America/Denver"
missed_policy = "once"

[where]
project_rel = "."
session = "new"
copy = true

[who]
agent = "codex"
model = "default"
effort = "medium"

[may_do]
mode = "agent"
commands = ["pytest"]
paths = ["src/", "tests/"]

[stop]
max_minutes = 15
max_tokens = 100000
max_runs_per_day = 6
max_consecutive_failures = 3

[[steps]]
id = "read_issues"
kind = "agent"
effect = "read_only"
prompt = "List new open issues labeled bug and pick the easiest reproducible one."
retries = 2
timeout_seconds = 180

[[steps]]
id = "draft_fix"
kind = "agent"
effect = "local_copy"
prompt = "Fix the chosen issue in this copy and run the project checks."
when = "always"
retries = 1
timeout_seconds = 600

[[steps]]
id = "notify_summary"
kind = "notify"
effect = "read_only"
when = "on_change"
"""

FAKE_STRIPE = "sk_live_51HabcDEF123"
FAKE_GHP = "ghp_1234567890abcdef1234"
FAKE_AWS = "AKIAIOSFODNN7EXAMPLE"


def _base_spec(**overrides: object) -> RuleSpec:
    defaults: dict[str, object] = {
        "schema": 1,
        "id": "nightly-check",
        "name": "Nightly check",
        "sentence": "Every day at 2, run checks.",
        "when": RuleWhen(kind="schedule", days=("mon",), time="02:00", zone="America/Denver"),
        "where": RuleWhere(),
        "who": RuleWho(agent="codex"),
        "may_do": RuleMayDo(mode="agent", commands=("pytest",), paths=("src/",)),
        "stop": RuleStop(),
        "steps": (RuleStep(id="run_checks", kind="command", effect="read_only", command="pytest"),),
    }
    defaults.update(overrides)
    return RuleSpec(**defaults)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "text",
    [
        FAKE_STRIPE,
        FAKE_GHP,
        FAKE_AWS,
        "xoxb-123456-789012-abcdef",
        "whsec_1234567890abcdef",
        "-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----",
        "-----BEGIN PGP PRIVATE KEY BLOCK-----",
        "use -----BEGIN PRIVATE KEY----- here",
        "https://alice:s3cr3tpass@example.com/hook",
        "https://1234567890abcdefghij@github.com/org/repo",
        "https://example.com/hook?api_key=abc123456",
        "https://example.com/hook?client_secret=abc123456",
        "https://example.com/hook?refresh_token=abc123456",
        "https://example.com/hook?x-api-key=abc123456",
        "https://example.com/hook?webhook_secret=abc123456",
        f"https://example.com/{FAKE_STRIPE}",
        "Bearer:whsec_1234567890abcdef",
        f"API_KEY={FAKE_STRIPE}",
        "TOKEN=123456",
        "use TOKEN = 123456",
        'DB_PASSWORD = "my secret value"',
        'use DB_PASSWORD = "my secret value" when calling',
        'use password="my secret pass" when calling',
        '{"api_key": "super-secret-value"}',
        "a1b2c3d4e5f6g7h8i9j0",
    ],
)
def test_has_secret_detects_secret_values(text: str) -> None:
    assert has_secret(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "Every weekday at 8, look at new issues and prepare a fix for the easy ones.",
        "Use our own Button component for actions.",
        "ops@example.com",
        "12345678+mygithubhandle@users.noreply.github.com",
        "mailto:12345678+mygithubhandle@users.noreply.github.com",
        "Check npm_test before release.",
        "src/sk_utils.py",
        "https://example.com/api/v1/issues",
        "Read STRIPE_SECRET_KEY from .env.",
        "src/auth_handler.py",
        "America/Denver",
        "100000",
    ],
)
def test_has_secret_allows_plain_text_and_emails(text: str) -> None:
    assert has_secret(text) is False


def test_parse_and_write_canonical_example_round_trip() -> None:
    spec = parse_rule_toml(EXAMPLE_RULE_TOML, expected_slug="triage-new-issues")
    assert spec.id == "triage-new-issues"
    assert spec.when.days == ("mon", "tue", "wed", "thu", "fri")
    assert spec.when.zone == "America/Denver"
    assert spec.stop.max_tokens == 100_000
    assert [step.id for step in spec.steps] == ["read_issues", "draft_fix", "notify_summary"]

    written = format_rule_toml(spec)
    assert parse_rule_toml(written, expected_slug="triage-new-issues") == spec
    assert format_rule_toml(parse_rule_toml(written)) == written
    assert rule_rel_path(spec.id) == ".hypergravity/rules/triage-new-issues.toml"
    assert len(rule_hash(written)) == 64

    # Non-canonical day order and key order produce the same canonical bytes.
    reordered = EXAMPLE_RULE_TOML.replace(
        'days = ["mon", "tue", "wed", "thu", "fri"]',
        'days = ["fri", "mon", "wed", "tue", "thu"]',
    )
    assert format_rule_toml(parse_rule_toml(reordered)) == written
    assert rules_file.tomllib.__name__ == "tomllib"


def test_special_characters_round_trip_in_prompts() -> None:
    prompt = 'Quote "hi" \\ path\nline two\twith tab and unicode café'
    spec = _base_spec(
        steps=(RuleStep(id="ask_one", kind="agent", effect="read_only", prompt=prompt),),
    )
    assert parse_rule_toml(format_rule_toml(spec)) == spec


def test_schedule_cron_and_validation_errors() -> None:
    cron_spec = _base_spec(
        when=RuleWhen(kind="schedule", minute="0,30", hour="9-17/2", dow="1-5", zone="UTC")
    )
    written = format_rule_toml(cron_spec)
    parsed = parse_rule_toml(written)
    assert parsed.when.dom == "*" and parsed.when.month == "*" and parsed.when.dow == "1-5"

    bad_whens = [
        RuleWhen(kind="schedule", days=("mon",), time="08:00", zone="Mars/Olympus"),
        RuleWhen(kind="schedule", days=("mon",), time="24:00", zone="UTC"),
        RuleWhen(kind="schedule", days=("funday",), time="08:00", zone="UTC"),
        RuleWhen(kind="schedule", days=("mon", "mon"), time="08:00", zone="UTC"),
        RuleWhen(kind="schedule", days=("mon",), time="08:00", minute="0", hour="8", zone="UTC"),
        RuleWhen(kind="schedule", days=("mon",), time="08:00", zone="UTC", missed_policy="later"),
        RuleWhen(kind="schedule", minute="*/0", hour="8", zone="UTC"),
        RuleWhen(kind="schedule", minute="0", hour="25", zone="UTC"),
        RuleWhen(kind="schedule", minute="0", hour="8", dom="0", zone="UTC"),
        RuleWhen(kind="schedule", minute="0", hour="8", dow="9", zone="UTC"),
        RuleWhen(kind="schedule", zone="UTC"),
    ]
    for bad in bad_whens:
        with pytest.raises(RuleFileError):
            format_rule_toml(_base_spec(when=bad))


def test_local_github_and_webhook_triggers() -> None:
    for event in ("check_failed", "branch_merged", "limit_reset"):
        spec = _base_spec(when=RuleWhen(kind="local", event=event, branch="main", agent="codex"))
        assert parse_rule_toml(format_rule_toml(spec)) == spec

    gh_spec = _base_spec(
        when=RuleWhen(
            kind="github",
            event="issue_labeled",
            interval_seconds=60,
            labels=("triage", "bug"),
            author_filter="collaborator",
            branch="main",
        )
    )
    gh_parsed = parse_rule_toml(format_rule_toml(gh_spec))
    assert gh_parsed.when.labels == ("bug", "triage")
    assert gh_parsed.when.interval_seconds == 60

    for bad_interval in (59, 3601, True):
        with pytest.raises(RuleFileError):
            format_rule_toml(
                _base_spec(when=RuleWhen(kind="github", event="issue_opened", interval_seconds=bad_interval))  # type: ignore[arg-type]
            )

    filters = tuple(WebhookFilter(key=f"data.field_{i}", op="eq", value="ok") for i in range(10))
    hook_spec = _base_spec(when=RuleWhen(kind="webhook", scheme="github", accept_queued=True, filters=filters))
    assert parse_rule_toml(format_rule_toml(hook_spec)) == hook_spec

    with pytest.raises(RuleFileError):
        format_rule_toml(_base_spec(when=RuleWhen(kind="webhook", filters=(*filters, filters[0]))))
    with pytest.raises(RuleFileError):
        format_rule_toml(
            _base_spec(when=RuleWhen(kind="webhook", filters=(WebhookFilter(key="bad key", op="eq", value="x"),)))
        )

    with pytest.raises(RuleFileError):
        rule_from_dict(
            {
                "schema": 1,
                "id": "bad",
                "name": "Bad",
                "when": {"kind": "github", "event": "issue_opened", "days": ["mon"]},
                "steps": [{"id": "one", "kind": "notify", "effect": "read_only"}],
            }
        )


def test_slug_local_only_and_unknown_keys() -> None:
    assert is_valid_slug("a")
    assert is_valid_slug("a" * 63)
    for bad in ("", "-bad", "Bad", "a_b", "a/b", "../x", "a" * 64):
        assert not is_valid_slug(bad)
        with pytest.raises(RuleFileError):
            rule_rel_path(bad)

    with pytest.raises(RuleFileError):
        parse_rule_toml(EXAMPLE_RULE_TOML, expected_slug="other-rule")

    for field_name in sorted(LOCAL_ONLY_FIELDS):
        with pytest.raises(RuleFileError, match="local-only"):
            parse_rule_toml(f'{field_name} = "x"\n' + EXAMPLE_RULE_TOML)

    with pytest.raises(RuleFileError):
        parse_rule_toml(EXAMPLE_RULE_TOML.replace("schema = 1\n", ""))
    with pytest.raises(RuleFileError):
        parse_rule_toml(EXAMPLE_RULE_TOML.replace("schema = 1", "schema = 2"))
    with pytest.raises(RuleFileError):
        parse_rule_toml(EXAMPLE_RULE_TOML.replace("schema = 1", "schema = true"))
    with pytest.raises(RuleFileError, match="Unknown field"):
        parse_rule_toml('extra = 1\n' + EXAMPLE_RULE_TOML)


def test_step_cap_and_hard_gated_actions() -> None:
    twenty = tuple(
        RuleStep(id=f"s{i}", kind="notify", effect="read_only") for i in range(MAX_STEPS)
    )
    assert len(parse_rule_toml(format_rule_toml(_base_spec(steps=twenty))).steps) == MAX_STEPS

    with pytest.raises(RuleFileError):
        format_rule_toml(_base_spec(steps=()))
    with pytest.raises(RuleFileError):
        format_rule_toml(_base_spec(steps=(*twenty, RuleStep(id="s20", kind="notify", effect="read_only"))))
    with pytest.raises(RuleFileError):
        format_rule_toml(_base_spec(steps=(twenty[0], twenty[0])))

    for action in sorted(HARD_GATED_ACTIONS):
        gated = _base_spec(
            steps=(RuleStep(id=f"do_{action}", kind="gate", effect="external_once", action=action),)
        )
        assert parse_rule_toml(format_rule_toml(gated)) == gated

        with pytest.raises(RuleFileError):
            format_rule_toml(
                _base_spec(steps=(RuleStep(id="bad", kind="agent", effect="read_only", action=action, prompt="go"),))
            )
        with pytest.raises(RuleFileError):
            format_rule_toml(
                _base_spec(steps=(RuleStep(id="bad", kind="gate", effect="local_copy", action=action),))
            )
        with pytest.raises(RuleFileError):
            format_rule_toml(
                _base_spec(steps=(RuleStep(id="bad", kind="gate", effect="external_once", action=action, retries=1),))
            )

    with pytest.raises(RuleFileError):
        format_rule_toml(_base_spec(steps=(RuleStep(id="bad", kind="gate", effect="external_once", action="unknown"),)))
    with pytest.raises(RuleFileError):
        format_rule_toml(
            _base_spec(steps=(RuleStep(id="bad", kind="command", effect="external_once", command="git push"),))
        )
    with pytest.raises(RuleFileError):
        format_rule_toml(_base_spec(steps=(RuleStep(id="bad", kind="notify", effect="local_copy"),)))
    with pytest.raises(RuleFileError):
        format_rule_toml(
            _base_spec(steps=(RuleStep(id="bad", kind="ask", effect="local_copy", question="Proceed?"),))
        )

    ask_spec = _base_spec(
        may_do=RuleMayDo(mode="ask"),
        where=RuleWhere(copy=False),
        steps=(RuleStep(id="q", kind="ask", effect="read_only", question="Ship?", options=("Yes", "No")),),
    )
    assert parse_rule_toml(format_rule_toml(ask_spec)) == ask_spec

    with pytest.raises(RuleFileError):
        format_rule_toml(
            _base_spec(
                may_do=RuleMayDo(mode="ask"),
                steps=(RuleStep(id="edit", kind="agent", effect="local_copy", prompt="Edit file"),),
            )
        )
    with pytest.raises(RuleFileError):
        format_rule_toml(
            _base_spec(
                may_do=RuleMayDo(mode="ask"),
                where=RuleWhere(copy=False),
                steps=(RuleStep(id="run_it", kind="command", effect="read_only", command="rm -rf src"),),
            )
        )
    with pytest.raises(RuleFileError):
        format_rule_toml(_base_spec(may_do=RuleMayDo(mode="auto")))
    with pytest.raises(RuleFileError):
        format_rule_toml(_base_spec(where=RuleWhere(copy=False)))

    retry_cp = _base_spec(
        steps=(
            RuleStep(
                id="edit",
                kind="agent",
                effect="local_copy",
                prompt="Edit file",
                retries=1,
                retry_from_checkpoint=True,
            ),
        )
    )
    assert parse_rule_toml(format_rule_toml(retry_cp)) == retry_cp
    with pytest.raises(RuleFileError):
        format_rule_toml(
            _base_spec(
                steps=(RuleStep(id="read", kind="agent", effect="read_only", prompt="Read", retry_from_checkpoint=True),)
            )
        )


def test_budget_bounds_and_path_safety() -> None:
    edge_min = _base_spec(stop=RuleStop(max_minutes=1, max_tokens=1_000, max_runs_per_day=1, max_consecutive_failures=1))
    edge_max = _base_spec(stop=RuleStop(max_minutes=1440, max_tokens=10_000_000, max_runs_per_day=48, max_consecutive_failures=3))
    assert parse_rule_toml(format_rule_toml(edge_min)) == edge_min
    assert parse_rule_toml(format_rule_toml(edge_max)) == edge_max

    bad_stops = [
        RuleStop(max_minutes=0),
        RuleStop(max_minutes=1441),
        RuleStop(max_minutes=True),  # type: ignore[arg-type]
        RuleStop(max_tokens=999),
        RuleStop(max_tokens=10_000_001),
        RuleStop(max_tokens=False),  # type: ignore[arg-type]
        RuleStop(max_runs_per_day=0),
        RuleStop(max_runs_per_day=49),
        RuleStop(max_consecutive_failures=0),
        RuleStop(max_consecutive_failures=4),
    ]
    for stop in bad_stops:
        with pytest.raises(RuleFileError):
            format_rule_toml(_base_spec(stop=stop))

    for bad_path in ("/etc", "../other", "src/../out", "src\\file", ".git", ".git/config", "a\x00b"):
        with pytest.raises(RuleFileError):
            format_rule_toml(_base_spec(where=RuleWhere(project_rel=bad_path)))
        with pytest.raises(RuleFileError):
            format_rule_toml(_base_spec(may_do=RuleMayDo(paths=(bad_path,))))

    with pytest.raises(RuleFileError):
        parse_rule_toml("a" * (MAX_FILE_BYTES + 1))


def test_rejects_secrets_without_leaking_values() -> None:
    escaped_stripe = r"\u0073k_live_51HabcDEF123"
    bad_docs = [
        EXAMPLE_RULE_TOML.replace("Triage new issues", f"Use {FAKE_STRIPE}"),
        EXAMPLE_RULE_TOML.replace("Every weekday at 8", f"API_KEY={FAKE_STRIPE}"),
        EXAMPLE_RULE_TOML.replace("List new open issues", f"Call with {FAKE_GHP} on"),
        EXAMPLE_RULE_TOML.replace("List new open issues", f"Call with {escaped_stripe} on"),
        f"# TOKEN={FAKE_STRIPE}\n" + EXAMPLE_RULE_TOML,
        EXAMPLE_RULE_TOML.replace('commands = ["pytest"]', f'commands = ["pytest"] # {FAKE_AWS}'),
        EXAMPLE_RULE_TOML.replace('commands = ["pytest"]', f'commands = ["TOKEN={FAKE_STRIPE} pytest"]'),
        f'{FAKE_STRIPE} = "x"\n' + EXAMPLE_RULE_TOML,
        EXAMPLE_RULE_TOML.replace("triage-new-issues", "xoxb-123456-789012-abcdef"),
        EXAMPLE_RULE_TOML.replace("triage-new-issues", "a1b2c3d4e5f6g7h8i9j0"),
        '# old DB_PASSWORD = "my secret value"\n' + EXAMPLE_RULE_TOML,
    ]
    for doc in bad_docs:
        with pytest.raises(RuleSecretError) as exc_info:
            parse_rule_toml(doc)
        assert FAKE_STRIPE not in str(exc_info.value)
        assert FAKE_GHP not in str(exc_info.value)
        assert FAKE_AWS not in str(exc_info.value)
        assert "xoxb-123456-789012-abcdef" not in str(exc_info.value)
        assert "a1b2c3d4e5f6g7h8i9j0" not in str(exc_info.value)

    with pytest.raises(RuleSecretError) as exc_info:
        format_rule_toml(
            _base_spec(
                when=RuleWhen(kind="webhook", filters=(WebhookFilter(key="auth.key", op="eq", value=FAKE_STRIPE),))
            )
        )
    assert FAKE_STRIPE not in str(exc_info.value)

    with pytest.raises(RuleFileError) as exc_info:
        parse_rule_toml(f'bad = "{FAKE_STRIPE}\n')
    assert FAKE_STRIPE not in str(exc_info.value)
