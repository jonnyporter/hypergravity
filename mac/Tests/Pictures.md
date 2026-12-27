# Pictures without a window

From the repository root on a Mac with the Xcode Metal toolchain, run

```sh
bash mac/run-tests.sh --build-pictures
export X_HG_PICTURES=built
mac/Tests/picture-book.sh
mac/Tests/clip.sh depth-1 0 0.65 1.8
mac/Tests/cost.sh depth-1
```

Keep the same TMPDIR between building and drawing. Rebuild after changing Swift or Metal. Without X_HG_PICTURES each script builds first. METAL_TOOLCHAIN_BIN can name an installed directory with metal and metallib if xcrun cannot locate them.

The book goes in ../pictures/book. Clips, numbered PNGs and costs go in ../share/clips. HG_CLIP_DIR changes the latter. Register a view in DepthClips.swift with its actual size in points and screen scale. Use local fixtures. The argument is elapsed seconds and the same instant reaches children through depthTime. Use even pixel dimensions for H.264. Omit the times for three default stills.

Set layered to true on a Clip that contains native controls. It uses the book's offscreen AppKit and CARenderer path. SwiftUI views alone can use the faster ImageRenderer.

Only the cost test observes Metal submissions. It temporarily instruments the public command buffer commit method in its own test process. It waits for completion and counts overlapping GPU intervals once. Missing buffers fail the test. The rates count completed offscreen pictures using the SwiftUI animation schedule. They do not measure a physical display. For a still use pace .still to time individual refreshes without a running clock.
