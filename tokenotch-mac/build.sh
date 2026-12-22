#!/bin/zsh
# Builds and installs to ~/Applications/Tokenotch.app. With --zip, packages build/Tokenotch.zip instead.
set -e
cd "${0:A:h}"
APP="$PWD/build/Tokenotch.app"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
[[ -f Resources/AppIcon.icns ]] || swift Resources/make-icon.swift
cp Resources/AppIcon.icns "$APP/Contents/Resources/"
for arch in arm64 x86_64; do
  swiftc -O -swift-version 5 -target $arch-apple-macosx14.0 Sources/*.swift -o build/Tokenotch-$arch &
  pids+=($!)
done
for p in $pids; do wait $p; done
lipo -create build/Tokenotch-arm64 build/Tokenotch-x86_64 -output "$APP/Contents/MacOS/Tokenotch"
cat > "$APP/Contents/Info.plist" <<'P'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleDevelopmentRegion</key><string>fr</string>
<key>CFBundleExecutable</key><string>Tokenotch</string>
<key>CFBundleIconFile</key><string>AppIcon</string>
<key>CFBundleIdentifier</key><string>io.github.killic41.tokenotch</string>
<key>CFBundleName</key><string>Tokenotch</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>1.0.0</string>
<key>CFBundleVersion</key><string>1</string>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>LSUIElement</key><true/>
<key>NSHighResolutionCapable</key><true/>
</dict></plist>
P
codesign --force --sign - "$APP"
if [[ "$1" == --zip ]]; then # package for a GitHub release without installing
  ditto -c -k --keepParent "$APP" build/Tokenotch.zip
  echo "Packaged build/Tokenotch.zip"; exit 0
fi
mkdir -p ~/Applications
ditto "$APP" ~/Applications/"Tokenotch.app"
touch ~/Applications/"Tokenotch.app" # refresh the Finder icon
echo "Installed ~/Applications/Tokenotch.app"
