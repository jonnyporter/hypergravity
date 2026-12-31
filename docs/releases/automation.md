# Release a desktop version

Work in the public Hypergravity repository. Use Python 3.11 or later. Start from a clean working tree with the changes you intend to ship. Run `python3 tools/release/set_version.py X.Y.Z` with your next numeric version. The command updates the shared version, the internal build counter, the package manifests and their lockfiles. Check `git diff`, commit the version files together and merge or push that commit to main with the required approval.

[Release Hypergravity](https://github.com/jonnyporter/hypergravity/actions/workflows/release.yml) starts when Version.xcconfig changes on main. A normal code push, tag push or internal build increment alone cannot publish. The version must be newer than both the previous main version and the latest stable GitHub release. The workflow creates the numeric tag itself. Leave the release and tag names free.

## What ships

* Apple silicon Mac disk image with ad hoc signing. No Developer ID or notarization.
* Windows x64 setup, MSI and portable ZIP. No publisher signature.
* Linux x64 AppImage, Debian and RPM packages.
* A source archive from the exact release commit and separate SHA-256 lists for source and desktop downloads.

The phone companion must compile. It stays out of the downloads because installing on iPhone requires Apple provisioning. The relay service has its own deployment. Windows includes the checked Radeon binary. When changing engines/perigee-hip, validate the engine on Radeon hardware, update the binary URL and SHA-256 in desktop.yml, then update the source tree ID in release.yml using `git rev-parse HEAD:engines/perigee-hip` after committing the engine changes. Keep separate engine releases out of the latest desktop slot.

## Check a release

Select **Run workflow** and leave **rehearse** selected to build and inspect the packages without write access or publication. Check the job logs and download the three desktop artifacts from the run within five days. The checks cover version alignment, source privacy, package contents, desktop update discovery, Mac disk image mounting and signature integrity, Windows installer extraction and portable startup, Linux launches under a virtual display and phone compilation. Test any model or hardware changes on the target hardware as well.

The publishing job uses the repository token only for the release. After all checks pass, it creates a draft and compares every uploaded size and digest to the files on the runner. Once public, the job downloads all ten assets anonymously and checks the [website version](https://hypergravity.oovra.net/api/release). The website reads the latest complete desktop release with a short cache. No website token or deployment is needed for new versions. Desktop update notices point to a manual download.

## Recovery

* If the build failed before publication, correct the issue and run **Release Hypergravity** on main with **publish**. This handles a previously missed increase. The version must still exceed the live release.
* If a draft remains, inspect its source commit and uploads in GitHub Releases. Remove only the failed, unpublished draft after confirming its identity and retry. An existing tag or matching draft blocks a new upload.
* If public verification failed, first inspect the published downloads and the website endpoint. Allow a few minutes for caches. A failed public check does not undo publication. Do not overwrite files, move a tag or rerun the publisher for the same version. For a broken binary, mark the previous known good desktop release as latest while preparing a corrected higher version.
