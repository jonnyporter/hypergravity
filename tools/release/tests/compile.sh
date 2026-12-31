#!/bin/zsh
# Compile the app sources without Xcode's build service in a restricted trial.
set -euo pipefail
out="$1/Contents"
vt="$2"
made="$BUILD_DIR/modules"
mkdir -p "$out"/{Resources,MacOS} "$made"
for module in UpdateKit UpdateDelivery; do
    swiftc -disable-sandbox -parse-as-library -swift-version 6 -package-name updater -module-name "$module" \
        -whole-module-optimization -emit-module -emit-object -I "$made" -I ../updater/Sources/Removal -target arm64-apple-macos14.0 \
        -emit-module-path "$made/$module.swiftmodule" -o "$made/$module.o" ../updater/Sources/"$module"/*.swift
done
sources=(../shared/**/*.swift ../vendor/SwiftMath/**/*.swift Hypergravity/**/*.swift)
bash ../tests/parts.sh "$made/parts" "$sources[@]"
swiftc -disable-sandbox -parse-as-library -swift-version 5 -module-name Hypergravity -target arm64-apple-macos14.0 \
    -I "$made" -I ../updater/Sources/Removal "$made/UpdateKit.o" "$made/UpdateDelivery.o" -D HG_SWIFTMATH -I "$vt/Headers" -I GhosttyLink -L "$vt" -lghostty-vt \
    -enable-batch-mode -j 4 -output-file-map "$made/parts/map.json" "$sources[@]" \
    -o "$out/MacOS/Hypergravity"
cp -R ../vendor/SwiftMath/mathFonts.bundle ../shared/Fonts/*.ttf ../shared/Resources/default-keybindings.json \
    Hypergravity/IconPictures/*.png licenses/{ghostty,swiftmath}.txt "$out/Resources/"
for file in ../shared/Resources/*.xcstrings Hypergravity/*.xcstrings; do
    xcstringstool compile "$file" -o "$out/Resources"
done
sed -e 's/$(PRODUCT_BUNDLE_IDENTIFIER)/net.oovra.hypergravity.mac/g' -e 's/$(DEVELOPMENT_LANGUAGE)/en/g' \
    -e 's/$(EXECUTABLE_NAME)/Hypergravity/g' -e 's/$(PRODUCT_NAME)/Hypergravity/g' \
    -e "s/\$(MARKETING_VERSION)/$RELEASE_VERSION/g" -e "s/\$(CURRENT_PROJECT_VERSION)/$RELEASE_BUILD/g" \
    Hypergravity/Info.plist > "$out/Info.plist"
dock="$out/PlugIns/DockTile.docktileplugin/Contents"
mkdir -p "$dock/MacOS"
clang -target arm64-apple-macos14.0 -fobjc-arc -bundle -framework AppKit DockTile/DockTile.m -o "$dock/MacOS/DockTile"
sed -e 's/$(PRODUCT_BUNDLE_IDENTIFIER)/net.oovra.hypergravity.mac.docktile/g' -e 's/$(DEVELOPMENT_LANGUAGE)/en/g' \
    -e 's/$(EXECUTABLE_NAME)/DockTile/g' -e 's/$(PRODUCT_NAME)/DockTile/g' DockTile/Info.plist > "$dock/Info.plist"
