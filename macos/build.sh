#!/usr/bin/env bash
# 建置 Mac App：dist/Reading Highlight.app 和 .zip。需要 Xcode 或 Command Line Tools。
#   macos/build.sh          正式版（Apple 晶片＋Intel）
#   macos/build.sh --test   測試版，放在 macos/build/，多了給自動測試用的掛鉤
# 沒有開發者簽章，用臨時簽章（ad-hoc）：自己建置的可以直接開，別人下載的會被系統擋（README 有寫怎麼開）。
set -euo pipefail
cd "$(dirname "$0")"
NAME="Reading Highlight"; ID="io.github.reading-highlight"; MIN=14.0
VERSION=$(sed -n 's/^version = "\(.*\)"/\1/p' ../pyproject.toml)
WORK=build; mkdir -p "$WORK"
if [ "${1:-}" = --test ]; then OUT="$WORK"; ID="$ID.test"; FLAGS=(-D TESTHOOK); ARCHS=("$(uname -m)"); else OUT=../dist; FLAGS=(-O); ARCHS=(arm64 x86_64); fi
APP="$OUT/$NAME.app"
mkdir -p "$OUT"; rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

BINS=()
for a in "${ARCHS[@]}"; do
  xcrun swiftc -swift-version 5 "${FLAGS[@]}" -target "$a-apple-macos$MIN" -parse-as-library -module-name ReadingHighlight \
    -file-prefix-map "$(pwd -P)=." -o "$WORK/bin-$a" Sources/*.swift
  strip -Sx "$WORK/bin-$a"
  BINS+=("$WORK/bin-$a")
done
lipo -create "${BINS[@]}" -output "$APP/Contents/MacOS/ReadingHighlight"

if [ ! -f "$WORK/AppIcon.icns" ] || [ Icon.swift -nt "$WORK/AppIcon.icns" ]; then
  xcrun swift Icon.swift "$WORK/AppIcon.iconset"
  iconutil -c icns "$WORK/AppIcon.iconset" -o "$WORK/AppIcon.icns"
fi
cp "$WORK/AppIcon.icns" "$APP/Contents/Resources/"
cp ../src/reading_highlight/i18n/strings.json "$APP/Contents/Resources/strings.json"
mkdir -p "$APP/Contents/Resources/en.lproj" "$APP/Contents/Resources/zh-Hant.lproj"
echo '"CFBundleDisplayName" = "Reading Highlight"; "CFBundleName" = "Reading Highlight";' > "$APP/Contents/Resources/en.lproj/InfoPlist.strings"
echo '"CFBundleDisplayName" = "閱讀重點標示"; "CFBundleName" = "閱讀重點標示";' > "$APP/Contents/Resources/zh-Hant.lproj/InfoPlist.strings"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>$ID</string>
<key>CFBundleName</key><string>$NAME</string>
<key>CFBundleExecutable</key><string>ReadingHighlight</string>
<key>CFBundleIconFile</key><string>AppIcon</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>$VERSION</string>
<key>CFBundleVersion</key><string>$VERSION</string>
<key>CFBundleDevelopmentRegion</key><string>en</string>
<key>CFBundleLocalizations</key><array><string>en</string><string>zh-Hant</string></array>
<key>LSMinimumSystemVersion</key><string>$MIN</string>
<key>LSApplicationCategoryType</key><string>public.app-category.productivity</string>
<key>NSHighResolutionCapable</key><true/>
<key>NSHumanReadableCopyright</key><string>MIT License</string>
<key>NSLocalNetworkUsageDescription</key><string>Connects to the computer that runs the language model.</string>
<key>NSAppTransportSecurity</key><dict><key>NSAllowsArbitraryLoads</key><true/></dict>
<key>CFBundleDocumentTypes</key><array>
<dict><key>CFBundleTypeName</key><string>Document</string><key>CFBundleTypeRole</key><string>Viewer</string><key>LSHandlerRank</key><string>Alternate</string>
<key>LSItemContentTypes</key><array><string>org.idpf.epub-container</string><string>org.openxmlformats.wordprocessingml.document</string><string>public.plain-text</string><string>net.daringfireball.markdown</string></array></dict>
</array>
</dict></plist>
PLIST
plutil -lint -s "$APP/Contents/Info.plist"
codesign --force --sign - --timestamp=none "$APP"
codesign --verify --strict "$APP"
if [ "$OUT" = ../dist ]; then
  rm -f "../dist/Reading-Highlight-$VERSION.zip"
  ditto -c -k --norsrc --keepParent "$APP" "../dist/Reading-Highlight-$VERSION.zip"
  echo "dist/$NAME.app"; echo "dist/Reading-Highlight-$VERSION.zip"
else
  echo "macos/$APP"
fi
