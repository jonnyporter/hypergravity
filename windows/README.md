# Hypergravity for Windows and Linux

The Windows and Linux desktop uses Tauri, React and WebGPU. It runs the shared [local service](../server). See the [feature specification](../docs/FEATURES.md), the [Mac reference screens](../docs/look/README.md) and the [0.1.0 file list](../docs/releases/0.1.0/README.md).

## Install

Choose a [desktop download on GitHub](https://github.com/jonnyporter/hypergravity/releases/tag/0.1.0) or [build from source](#build-it). The packages are unsigned. Windows may warn or prevent installation. Check the file against SHA256SUMS-desktop.txt on the release page.

Use Git 2.38 or newer to merge changes and check for clashes. Check `git --version` before opening a project. Older Git versions, including 2.34 on Ubuntu 22.04, lack [the merge mode Hypergravity uses](https://git-scm.com/docs/git-merge-tree/2.38.0).

### Windows

Use the x64 setup program for a normal install. The MSI is an alternative for managed PCs. Choose one. For a portable install, extract the whole ZIP to a writable folder and open `Hypergravity.exe` beside `server` and `bin`. Run `bin\hyg.cmd --version` from that folder. The desktop needs WebView2. Local data is kept in your user profile even with a portable install.

### Linux

Choose a package for x86-64. The desktop uses GTK 3 and WebKitGTK 4.1. Package managers can resolve dependencies for the native packages. For example, in a terminal in the download folder, use **one** command for your distribution.

```sh
sudo apt install ./Hypergravity-0.1.0-linux-x86_64.deb
sudo dnf install ./Hypergravity-0.1.0-linux-x86_64.rpm
```

Or use the AppImage. If FUSE is unavailable, pass `--appimage-extract-and-run` to the file.

```sh
chmod +x Hypergravity-0.1.0-linux-x86_64.AppImage
./Hypergravity-0.1.0-linux-x86_64.AppImage
```

The installed Debian package puts the terminal command at `/usr/lib/Hypergravity/bin/hyg`. Use LM Studio for a local model server, or set `HYPERGRAVITY_ENGINES` to a trusted directory containing an executable `llama-server` before opening the app. The Radeon engine in this release targets Windows. The Linux packages include the session engine, service and terminal client. Linux desktop automation and native window capture are limited.

## Build it

Use Rust 1.93 or newer, Node 24 or newer and [uv](https://docs.astral.sh/uv/). Install the Visual Studio C++ build tools and the Windows SDK for Windows. For Linux these packages were used on Ubuntu 22.04 x86-64.

```sh
sudo apt install build-essential pkg-config libwebkit2gtk-4.1-dev libgtk-3-dev \
  libayatana-appindicator3-dev libssl-dev libxdo-dev librsvg2-dev libdbus-1-dev \
  libasound2-dev file patchelf rpm dpkg-dev squashfs-tools xz-utils curl
```

Start in the repository root. Packaging reads Rust license metadata offline for the desktop app, so fetch its dependencies even on a clean checkout.

```sh
cd server
uv sync --locked --python 3.12
cd ../engine/rust
cargo build --locked --release
cd ../../hands/rust
cargo build --locked --release
cd ../../windows
npm ci
cargo fetch --locked --manifest-path src-tauri/Cargo.toml
npm run tauri -- dev
```

The app finds the helper, the session engine and the hands in the repository. `HYPERGRAVITY_ENGINE` and `HYPERGRAVITY_HANDS` point to other builds.

From `windows`, run `npm run pack` to build the packages for this system. On Linux builders without FUSE, set `APPIMAGE_EXTRACT_AND_RUN=1`. The first build needs network access for packaging tools. Look under `src-tauri/target/release/bundle` or `$CARGO_TARGET_DIR/release/bundle`. The packer makes each installer from a separate copy of the desktop executable so the package type stays correct. To repeat only one format after compiling, run `node pack/bundles.mjs msi` on Windows or `node pack/bundles.mjs deb` on Linux.

## Run Muse with Perigee on Windows

The release includes `server\engines\perigee.exe`. Install the AMD runtime that provides `amdhip64_7.dll` and use a matching Radeon. We tested an RX 7900 XTX with 24 GiB. Automatic discovery checks the GPU and runtime before offering this build. GPU memory also needs to fit the model and context.

Put these files in the `models` subfolder of a runtime directory you control.

- `Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf` is the target.
- `dflash-Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf` is the optional DFlash-2 2.8B helper.

Set `HYPERGRAVITY_RUNTIME` to that directory before starting the app. The development default is `C:\Developer\hypergravity-runtime`. A runtime outside the system DLL search path can be located through `ROCM_PATH` or absolute `rocm_core` and `rocm_lib` directory entries in the runtime's `executables.json`. The standalone engine scripts use `PERIGEE_RUNTIME`. Set both runtime variables to the same directory when using both methods.

For faster replies, open **Settings → Models**, turn on **Use helper models** and load Muse again. This setting also applies to other compatible models and may download their helpers. A long conversation or another app using the GPU may leave too little memory for the helper. The app can keep input tables in system memory if there is enough room there.

To build the same edition from source, first follow the [engine setup](../engines/perigee-hip/README.md#build-and-verify). From the repository root run the following in PowerShell after installing the desktop dependencies above.

```powershell
.\engines\perigee-hip\build.ps1 -Target all
.\engines\perigee-hip\run.ps1 --check
Set-Location windows
npm run pack -- --perigee
```

The extra option includes only the engine. Model files and ROCm stay on the computer. An explicit `HYPERGRAVITY_PERIGEE` overrides the bundled executable. For measured times see [Perigee on Radeon](../docs/benchmarks/0.1.0/README.md).

## Check it

Start in `windows`. Some tests use the native desktop, external drives or platform permissions. Run them in a test account when possible.

```sh
npm run typecheck
npm test
cd src-tauri && cargo test --locked
cd ../../engine/rust && cargo test --locked
cd ../../hands/rust && cargo test --locked
cd ../../server && uv run --locked pytest -q
```

`npm run book` serves every page with invented data at <http://127.0.0.1:1430/dev/book.html>. `node dev/shoot.mjs <folder> "name@1180x760?scene=conversation"` takes a picture of one.

## Where things are

| Folder | What it holds |
| --- | --- |
| [src/pages](src/pages) and [src/components](src/components) | The pages and their parts |
| [src/state](src/state) | What the window knows, and the connection to the helper |
| [src/graphics](src/graphics) | The black hole and the icons |
| [src/styles](src/styles) | Colors, type and spacing |
| [src-tauri/src](src-tauri/src) | Windows, tray, shortcuts, speech, window captures and the live preview |
| [../engine/rust](../engine/rust) | Git, checks and checkpoints. The port of [engine](../engine) |
| [../hands/rust](../hands/rust) | Work in other apps. The port of [hands](../hands) |
| [pack](pack) | What goes into the installers |

Every sentence is written once, for Windows. [linuxWords.ts](linuxWords.ts) puts in what Linux calls things while the app is built.

A new native command goes in three places: the handler list in `src-tauri/src/lib.rs`, the list in `src-tauri/build.rs` and `src-tauri/capabilities/main.json`.

## What differs from the Mac

- Command is Ctrl, Option is Alt. `shared/Resources/default-keybindings-windows.json` lists the shortcuts that Windows keeps for itself and what replaces them.
- Apps that run as administrator, the lock screen and the permission prompts of Windows can't be controlled.
- Models in the MLX format run only on a Mac.
- The Live Preview shows web pages. The iPhone Simulator needs a Mac.
- Pictures in HEIC and TIFF can't be shown.
- What the Dock menu offers on a Mac is in the menu of the taskbar button: the sessions that need you, and New session.
- The app doesn't update itself. Install the newer build over the old one.
