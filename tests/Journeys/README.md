# Journeys

From the repository root, point HYPERGRAVITY_PYTHON at the helper Python and HYPERGRAVITY_ENGINE at the Git engine. The defaults are server/.venv/bin/python and engine/.build/debug/hypergravity-engine.

Run `mac/run-tests.sh --journeys` to include RealHelperTests. To run one case, use `mac/run-tests.sh --journeys Journeys/test02Handoff`. The first build takes longer. XCTest records elapsed time per case in `$TMPDIR/journey/run.txt`.

Each case uses a new helper on two loopback addresses, a private home, a temporary database, a test keychain and stand-in agent programs. The Mac launches the helper. The phone receives an invitation and connects over its encrypted channel. The installed shell wrapper for hyg runs the same Python entry point used here.

The tests open no window. SwiftUI lifecycle events, consent and sleep are driven by the test. Mac and phone models share a process and the shared Swift code, including the outbox. Verify delivery on both sockets and the helper when testing queued messages.
