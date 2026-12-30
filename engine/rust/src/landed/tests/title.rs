//! Titles of work.

use super::super::title::{capitalized, from_branch, from_checkpoint, from_stash, from_subject, is_made_up, of, Agent};

#[test]
fn subjects_lose_prefixes_numbers_and_empty_noise() {
    let cases = [
        ("feat(api): add rate limits (#12)", Some("Add rate limits")),
        ("fix!: handle empty queue.", Some("Handle empty queue")),
        ("fixup! refactor(core): split parser (#48)", Some("Split parser")),
        ("squash! chore: clean cache...", Some("Clean cache")),
        ("amend! docs: describe webhooks", Some("Describe webhooks")),
        ("fix: iOS build", Some("iOS build")),
        ("feat: API keys", Some("API keys")),
        ("wip", None),
        ("WIP", None),
        ("feat: wip", None),
        ("Merge branch 'codex/webhook-retry'", None),
        ("Merge pull request #12 from harbor/retry", None),
        ("", None),
        ("   ", None),
        ("12345", None),
    ];
    for (subject, expected) in cases {
        assert_eq!(from_subject(subject).as_deref(), expected, "{subject}");
    }
}

#[test]
fn branches_lose_known_prefixes_unless_nothing_is_left() {
    let cases = [
        ("codex/webhook-retry", "Webhook retry"),
        ("feature/login", "Login"),
        ("hyg/rate-limits", "Rate limits"),
        ("main", "Main"),
        ("claude/brave-hopper-x7a2k9", "Brave hopper x7a2k9"),
        ("feature/---", "feature/---"),
        ("codex/___", "codex/___"),
        ("release/v2_api", "Release v2 api"),
    ];
    for (branch, expected) in cases {
        assert_eq!(from_branch(branch), expected);
    }
}

#[test]
fn names_that_a_tool_made_up_are_told_from_real_ones() {
    for branch in ["claude/brave-hopper-x7a2k9", "worktree-3", "codex/worktree-12", "patch-7", "4f2c91ab", "hyg/0cac89", ""] {
        assert!(is_made_up(branch), "{branch}");
    }
    for branch in ["health-check", "postgres-18", "rate-limits-v2", "sha256-check", "codex/webhook-retry", "feature/login", "main"] {
        assert!(!is_made_up(branch), "{branch}");
    }
}

#[test]
fn the_subject_names_single_commits_and_made_up_branches() {
    assert_eq!(of("codex/webhook-retry", 1, Some("feat: add backoff")), "Add backoff");
    assert_eq!(of("codex/webhook-retry", 3, Some("feat: add backoff")), "Webhook retry");
    assert_eq!(of("claude/brave-hopper-x7a2k9", 3, Some("feat: add backoff")), "Add backoff");
    assert_eq!(of("codex/webhook-retry", 1, Some("wip")), "Webhook retry");
}

#[test]
fn agents_are_known_by_the_prefix_of_a_branch() {
    let cases = [
        ("codex/webhook-retry", Some(Agent::Codex)),
        ("claude/brave-hopper-x7a2k9", Some(Agent::Claude)),
        ("cursor-retry", Some(Agent::Cursor)),
        ("aider/cleanup", Some(Agent::Aider)),
        ("antigravity/tests", Some(Agent::Antigravity)),
        ("CLAUDE/upper", Some(Agent::Claude)),
        ("codex", None),
        ("feature/login", None),
        ("main", None),
    ];
    for (branch, expected) in cases {
        assert_eq!(Agent::of_branch(branch), expected, "{branch}");
    }
}

#[test]
fn stashes_and_saved_states_have_a_title_only_when_somebody_gave_them_one() {
    let told = |title: Option<&str>, branch: Option<&str>| (title.map(str::to_string), branch.map(str::to_string));
    assert_eq!(from_stash("WIP on codex/webhook-retry: deadbeef Fix queue"), told(None, Some("codex/webhook-retry")));
    assert_eq!(from_stash("On main: pause work"), told(Some("Pause work"), Some("main")));
    assert_eq!(from_stash("On feature/login: API keys"), told(Some("API keys"), Some("feature/login")));
    assert!(from_stash("Unrecognized") == (None, None) && from_stash("") == (None, None));
    assert_eq!(from_checkpoint("Deckel checkpoint: before refactor").as_deref(), Some("Before refactor"));
    assert_eq!(from_checkpoint("manual save").as_deref(), Some("Manual save"));
    assert_eq!(from_checkpoint("Deckel checkpoint: "), None);
}

#[test]
fn words_with_capitals_dots_or_slashes_stay_as_they_are() {
    let cases = [
        ("webhook retry", "Webhook retry"),
        ("iOS build", "iOS build"),
        ("npm.lock update", "npm.lock update"),
        ("src/main fix", "src/main fix"),
        ("my_var rename", "my_var rename"),
        ("API keys", "API keys"),
        ("fix src/main", "Fix src/main"),
        ("", ""),
    ];
    for (text, expected) in cases {
        assert_eq!(capitalized(text), expected);
    }
}
