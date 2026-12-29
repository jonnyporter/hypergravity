# Hypergravity Agent Instructions

Follow [CONTRIBUTING.md](CONTRIBUTING.md) and the [voice guide](docs/voice.md) when working on this repository.

## Versioning and Reporting

- Keep all versions below `1.0.0` (for example `0.1.0`, `0.2.0`) until we go to release and open source this project.
- The single source of truth for the app version is [Version.xcconfig](Version.xcconfig): `MARKETING_VERSION` (semantic version `0.Y.Z` pre-release) and `CURRENT_PROJECT_VERSION` (numeric build number, 1 to 3 dot-separated integers). Keep [server/hypergravity_server/__init__.py](server/hypergravity_server/__init__.py), [server/pyproject.toml](server/pyproject.toml), and [relay/src/index.ts](relay/src/index.ts) aligned with `MARKETING_VERSION`.
- Both the Mac and iPhone apps display this in Settings and About as `<MARKETING_VERSION> (<CURRENT_PROJECT_VERSION>)`, for example `0.1.0 (3)`.
- Whenever you finish code changes to the app, increment `CURRENT_PROJECT_VERSION` in [Version.xcconfig](Version.xcconfig) by 1 (and update `MARKETING_VERSION` while staying below `1.0.0` until release/open source). Keep `CURRENT_PROJECT_VERSION` strictly numeric so `UpdateKit` and `tools/release/` remain valid.
- Every time work is finished, always give the user the latest version number in the `<MARKETING_VERSION> (<CURRENT_PROJECT_VERSION>)` format so they can verify it in Settings.
- When building locally for this Mac, prefer signing with the local `Apple Development` identity (`SIGN_ID`) rather than ad hoc (`-`) so macOS Accessibility and Screen Recording permissions persist across rebuilds.
