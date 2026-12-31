# Hypergravity 0.1.0 for Windows and Linux

Choose the file for your computer from [GitHub Releases](https://github.com/jonnyporter/hypergravity/releases/tag/0.1.0). The packages are unsigned. You can also [build from source](../../../windows/README.md#build-it).

| System | File | Use |
|---|---|---|
| Windows x64 | `Hypergravity-0.1.0-windows-x86_64-setup.exe` | Normal installation |
| Windows x64 | `Hypergravity-0.1.0-windows-x86_64.msi` | Managed installation |
| Windows x64 | `Hypergravity-0.1.0-windows-x86_64-portable.zip` | Extract the whole folder and run Hypergravity.exe |
| Linux x86-64 | `Hypergravity-0.1.0-linux-x86_64.deb` | Debian or Ubuntu with WebKitGTK 4.1 |
| Linux x86-64 | `Hypergravity-0.1.0-linux-x86_64.rpm` | RPM-based distributions with WebKitGTK 4.1 |
| Linux x86-64 | `Hypergravity-0.1.0-linux-x86_64.AppImage` | Make executable and open directly |

See the [release notes](../0.1.0.md), [installation and build instructions](../../../windows/README.md) and [Radeon measurements](../../benchmarks/0.1.0/README.md). For merges, install Git 2.38 or newer. The desktop includes the local service, session engine and `hyg`. Model files and drivers are separate. The AMD HIP version of Perigee ships for Windows only. On Linux you can use LM Studio or supply a compatible `llama-server`.

## Verify a download

[downloads.json](downloads.json) contains each file’s byte count, SHA-256, platform and relative GitHub path. After publication, append `github_path` to the public repository URL with a slash. These paths require the tag `0.1.0`. The manifest makes no claim that any URL is live.

- On Windows, run `Get-FileHash .\Hypergravity-0.1.0-windows-x86_64-setup.exe -Algorithm SHA256` in PowerShell. Compare with [SHA256SUMS-windows.txt](SHA256SUMS-windows.txt).
- On Linux, use `sha256sum Hypergravity-0.1.0-linux-x86_64.AppImage` and [SHA256SUMS-linux.txt](SHA256SUMS-linux.txt). Substitute the actual filename when using another format.
- On macOS, use `shasum -a 256` followed by the filename. With all files for a platform in one directory, use `shasum -a 256 -c SHA256SUMS-linux.txt` or its Windows equivalent.

Use a trusted copy of the hashes. Checksums detect byte changes. These files carry no publisher signature. Signing or rebuilding changes their hashes. Recreate the manifests and recheck each file before replacing an asset.

## Desktop download checks

The [Windows and Linux package job](https://github.com/jonnyporter/hypergravity/actions/runs/52883059384) built the 0.1.0 files on Windows and Ubuntu. The [launch checks](https://github.com/jonnyporter/hypergravity/actions/runs/52884247721) started the portable app and its helper on Windows, and checked 4,047 service and command files in each extracted installer against the portable copy. On Ubuntu 22.04 the DEB and RPM payloads and extracted AppImage opened windows and started their helpers under a virtual display. These checks do not cover interactive installation, removal, every distribution or GPU inference.

## Earlier testing

The following results describe the earlier test packages. The published desktop builds include a new update checker and have different checksums.

The Windows EXE and MSI were extracted and matched against all 4,043 application files, including their format-specific desktop markers. The portable ZIP was checked file by file. In a fresh profile the portable service answered the desktop handshake, discovered the model and shut down cleanly. The [16 timed service requests](../../benchmarks/0.1.0/windows-0.1.0.csv) and their [repeat](../../benchmarks/0.1.0/windows-0.1.0-repeat.csv) used the same Perigee executable. All 32 answers passed. Clean Windows installation, upgrade and removal remain separate checks.

Linux packages were built and tested on x86-64 Ubuntu 22.04 under WSL with a virtual display and software graphics. Each opened its own window and settings with a healthy local service. The terminal client reported 0.1.0. The DEB was installed and verified with dpkg. The RPM was installed and verified in a separate root with scripts and dependency resolution disabled. The AppImage ran in extract-and-run mode. The tests hid the installed DEB from both alternatives. Native Fedora dependency resolution, FUSE mounting and hardware graphics on a physical Linux desktop remain untested.

The earlier AppImage inventory lists [bundled libraries](appimage-libraries.csv) and [package versions and copyright files](appimage-notices.csv). The application includes its notices and licenses. Review redistribution requirements for the exact files being shipped.

## Recreate the file list

Build with the [desktop packer](../../../windows/README.md) on each target system. Use `--perigee` for the Windows pack after compiling the Radeon engine. Run [desktop.py](../../../tools/release/desktop.py) with Python 3.12 from the project root. Use a new output directory outside the source tree. Supply the Cargo release directory containing the compiled application and its `bundle` subdirectory.

```sh
python tools/release/desktop.py version
python tools/release/desktop.py windows --release PATH_TO_WINDOWS_RELEASE --out OUT --portable NEW_FOLDER
python tools/release/desktop.py linux --release PATH_TO_LINUX_RELEASE --out OUT
```

Combine the three files from each build in one directory. The manifest command writes the versioned data in this source tree and copies it beside the six assets. The check command verifies the six files against the committed metadata.

```sh
python tools/release/desktop.py manifest --out OUT
python tools/release/desktop.py check --out OUT
```

The release includes SHA256SUMS-desktop.txt for the six files above and the Mac disk image. No signed update feed is published for these packages.
