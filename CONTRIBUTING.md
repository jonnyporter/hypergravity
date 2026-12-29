# Contributing

Start with one thing a person can observe. Show how to reproduce the problem with
a small invented project. Add a test that fails for that reason, make the smallest
complete change, and explain the result. Include before and after pictures for a
screen. Keep unrelated formatting and generated build products out of the diff.

## Build and check

Start in the repository root on a Mac with Xcode, XcodeGen and uv.
[The build instructions](README.md) cover installing the engines and packaging the apps.

```sh
swift build --package-path engine
swift test --package-path engine
export HYPERGRAVITY_ENGINE="$(swift build --package-path engine --show-bin-path)/hypergravity-engine"
(cd server && uv sync --python 3.13 && uv run pytest -q)
swift test --package-path tests
swift test --package-path tests/Channel
swift test --package-path tests/Phone
./mac/run-tests.sh
./ios/compile.sh
swift test --package-path hands
swift test --package-path docs-helper
swift test --package-path updater
./tools/release/tests/run.sh
```

The Mac test script runs without a window. The iPhone script checks compilation.
Regenerate the project with `xcodegen generate` inside the app folder after a
project change. Build the app and its extensions in Xcode. Check pairing on a
test phone when changing the connection. Never use personal credentials in tests.

In `relay/`, use a Node release with TypeScript stripping. Run `npm ci`,
`npm run typecheck` and `node --test src/*.test.ts`. Use `npm run dev` for
a local Worker. Keep the relay and production accounts separate.

## Add an agent

Start in `server/hypergravity_server/agents/adapters.py`. Register the program,
how to find it and which protocol it speaks. Reuse a driver only when the
protocol matches. Keep new framing and translation in one small driver next
to the others. Route turns, stops and permission requests through the existing
runner. Keep the agent's login in its own program.

Add a stand-in like `server/tests/support/fake_agents.py` that speaks the real
protocol over the same pipes. Test discovery, an answer, refusing a write,
interruption, a broken reply and exit. Run `uv run pytest tests/test_agents.py`
in server. Keep older clients working when fields are absent. Declare callers
for new routes in rights.py and cover both allowed and refused requests.

## Screen checklist

1. Use the same four states everywhere. Needs you, Ready, Working and Done.
2. Put one filled button at most in the usual place. Other choices use words or outlines.
3. Say why the work is in that state.
4. Show Git facts only when they apply to this work.
5. Use familiar words consistently across screens. Follow [the voice guide](docs/voice.md).
6. Keep the message box to who, where and how freely. On iPhone ask where only at the start.
7. Show how much is inside anything folded.
8. Let people finish without changing settings. General settings fit on one screen.

## Versioning

Keep versions below `1.0.0` (for example `0.1.0`) until the project goes to release and open source.

`Version.xcconfig` holds `MARKETING_VERSION` (`0.Y.Z` pre-release) and `CURRENT_PROJECT_VERSION` (1 to 3 dot-separated integers) for both the Mac and iPhone apps. Settings and About display `<MARKETING_VERSION> (<CURRENT_PROJECT_VERSION>)`, for example `0.1.0 (3)`. Keep `server/hypergravity_server/__init__.py`, `server/pyproject.toml`, and `relay/src/index.ts` aligned with `MARKETING_VERSION`.

When finishing work on the app, increment `CURRENT_PROJECT_VERSION` in `Version.xcconfig` by 1 and report the latest version number (`<MARKETING_VERSION> (<CURRENT_PROJECT_VERSION>)`) in your final summary so it can be verified in Settings. Keep `CURRENT_PROJECT_VERSION` strictly numeric so `UpdateKit` and `tools/release/` checks remain valid.

## AI assistance

Changes written with AI are welcome. You are responsible for every line,
including its origin and license. Read the diff and tell us what you ran,
what passed and what you could not try. We do not accept changes that weaken a test.

## License

Hypergravity is under the [Apache License 2.0](LICENSE). What you contribute comes under the same license.
Name code from others in [NOTICE](NOTICE) and keep its license with it.
