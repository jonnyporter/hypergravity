# Release a desktop version

Build on an Apple silicon Mac with Xcode, its Metal toolchain, XcodeGen, uv, CMake, Git and an authenticated GitHub CLI. Run the commands from the public app repository. Have the intended changes ready on main.

## One command after the version commit

1. Run `uv run --no-project --python 3.13 tools/release/set_version.py X.Y.Z` with your next numeric version. It updates the app version, internal build counter, manifests and lockfiles together. Review the diff, commit those changes and make sure the working tree is clean.
2. Once the push is approved, run `uv run --no-project --python 3.13 tools/release/ship.py --push`. This pushes main to the public repository, builds and checks the Apple software here, waits for Windows and Linux and publishes the verified release. Leave the Mac awake and connected until verification finishes.
3. If you already pushed or merged through GitHub, check out that same main commit locally and use `uv run --no-project --python 3.13 tools/release/ship.py --publish` instead. A normal push alone starts only Windows and Linux. No local Git hooks or background agents are installed.

[Prepare Windows and Linux release](https://github.com/jonnyporter/hypergravity/actions/workflows/release.yml) starts when Version.xcconfig changes on main. A build counter increment alone cannot publish. The marketing version must be higher than the previous main version and the latest stable release. The local publisher creates the numeric tag. Leave the tag and release name free.

## Test without publishing

Run `uv run --no-project --python 3.13 tools/release/ship.py` without flags. This builds in a disposable local checkout, checks the source, runs updater and integration tests, compiles the iPhone app and mounts and verifies the Mac image. It never pushes or publishes. A matching engine directory at mac/engines/build/ready can save time. The build verifies its inputs and builds engines if needed.

The Windows and Linux workflow also supports **Run workflow** on main to refresh expired artifacts or retry a missed build. This consumes runner time. The workflow has read access only. It checks the interface, packages and helper, compares the two Windows installers with the portable copy, opens the portable app and launches all three Linux packages under a virtual display. Artifacts expire after five days.

## What ships

* Apple silicon Mac disk image with ad hoc signing. No Developer ID or notarization.
* Windows x64 setup, MSI and portable ZIP. No publisher signature.
* Linux x64 AppImage, Debian and RPM packages.
* A source archive from the exact release commit and separate SHA-256 lists for source and desktop downloads.

The iPhone app needs Apple provisioning and has no public installer. The relay service deploys separately. Windows includes the checked Radeon binary. When changing engines/perigee-hip, validate the engine on Radeon hardware, update the binary URL and SHA-256 in desktop.yml, then update the source tree ID in release.yml using `git rev-parse HEAD:engines/perigee-hip` after committing the engine changes. Keep separate engine releases out of the latest desktop slot.

## Publication and recovery

The local command only accepts successful release workflow artifacts for the exact main commit in the public repository. It checks that main still points to that commit, creates a draft, compares all ten uploaded sizes and digests, then publishes. It downloads all assets anonymously and checks the [website version](https://hypergravity.oovra.net/api/release). The website reads the latest complete desktop release with a short cache. Desktop update notices open a manual download.

* If a build failed, resolve the issue and use the manual Windows and Linux workflow if necessary. Run the local command with `--publish` for the same main commit.
* If a draft remains, inspect its source commit and uploads in GitHub Releases. Remove only the failed, unpublished draft after confirming its identity. An existing tag or draft blocks a new upload.
* If verification failed after publication, inspect the public downloads and the website endpoint. Allow a few minutes for caches. A failed public check does not undo publication. Avoid overwriting assets or moving tags. For a broken binary, mark the previous good desktop release as latest while preparing a higher version.
