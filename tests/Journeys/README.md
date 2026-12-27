# A Mac, a phone and hyg

Set HYPERGRAVITY_PYTHON to the helper's Python and HYPERGRAVITY_ENGINE
to the built Git engine. Run from the repository root on a Mac with Xcode.

    bash mac/run-tests.sh --journeys short
    bash mac/run-tests.sh --journeys full
    bash mac/run-tests.sh --journeys Journeys/test04CheckRepairAndUndo

Short runs 1 to 4 and 6 beside RealHelperTests. Full discovers all numbered
journeys and includes the previous phone sources from git revision 9cccfa71.
For that direction alone run tests/Before/run.sh. Keep the revision available.
Each group runs up to three processes together with separate temporary homes.
The first builds of both Swift test bundles take longer.
See journey/run.txt under TMPDIR for the XCTest output.

The apps use their real models in the same process. They share process globals
including the outbox. Background calls stand in for sleep. Each test uses its own
helper, loopback ports, folders, memory keychain and stand-in agents.
No device or simulator is needed.

On a restricted builder that cannot write the shared check lock or launch
sandbox-exec, build a private test engine and explicitly select the sample check.

    swift build --package-path engine --disable-sandbox --build-system native -Xswiftc -DHG_TESTING
    export HYPERGRAVITY_ENGINE="$PWD/engine/.build/debug/hypergravity-engine"
    HG_SAMPLE_CHECK=1 bash mac/run-tests.sh --journeys short

This runs the single fixed command in check.py through the engine and uses
the private engine store for the check lock. It does not test the production command sandbox.
Use a normal engine and leave HG_SAMPLE_CHECK unset to test that path.
