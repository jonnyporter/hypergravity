# Terminal engine

Run `./vendor/get.sh`. It downloads and verifies the pinned release of Ghostty
1.1.0 and hides everything that is not Ghostty's own interface
(`one-object.sh`), because Xcode links the same compiler helpers itself. Source and MIT
license are at https://github.com/ghostty-org/ghostty and mac/licenses/ghostty.txt.
Use an absolute HYPERGRAVITY_VENDOR directory for another location. Pass it
as an Xcode build setting for xcodebuild. Without the library development
builds use PlainTerminalView. Release packaging requires the library.
