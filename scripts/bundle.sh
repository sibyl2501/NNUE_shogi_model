#!/bin/sh
# ShogiNNUE.app を作り、デスクトップに置く。画面は Swift（native/）、エンジンは Rust（engine/）。macOS 27 以降で動く。
# 置き場所を変えるときは、引数にフォルダを渡す（例：sh scripts/bundle.sh /Applications）
set -eu
cd "$(dirname "$0")/.."
dest=${1:-"$HOME/Desktop"}
cargo=$(command -v cargo || echo "$HOME/.cargo/bin/cargo")
(cd engine && "$cargo" build --release)
# iCloud の対象の場所では、付加情報が付いて署名できないことがあるので、別の場所で作ってから写す
made=$(mktemp -d)
trap 'rm -rf "$made"' EXIT
app="$made/ShogiNNUE.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
swiftc -O -whole-module-optimization -swift-version 5 -target arm64-apple-macos27.0 -parse-as-library -module-name ShogiNNUE \
  native/*.swift -o "$app/Contents/MacOS/ShogiNNUE"
cp engine/target/release/shogi-nnue-engine "$app/Contents/MacOS/"
cp native/ShogiNNUE.icns "$app/Contents/Resources/"
cat > "$app/Contents/Info.plist" <<P
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleExecutable</key><string>ShogiNNUE</string>
  <key>CFBundleIdentifier</key><string>local.shogi-nnue.app</string>
  <key>CFBundleName</key><string>ShogiNNUE</string>
  <key>CFBundleDisplayName</key><string>NNUE 将棋エンジン</string>
  <key>CFBundleIconFile</key><string>ShogiNNUE</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.2.0</string>
  <key>CFBundleVersion</key><string>2</string>
  <key>CFBundleDevelopmentRegion</key><string>ja</string>
  <key>CFBundleLocalizations</key><array><string>ja</string></array>
  <key>LSMinimumSystemVersion</key><string>27.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>CFBundleDocumentTypes</key><array><dict>
    <key>CFBundleTypeName</key><string>将棋の棋譜</string>
    <key>CFBundleTypeRole</key><string>Viewer</string>
    <key>LSHandlerRank</key><string>Alternate</string>
    <key>LSItemContentTypes</key><array><string>local.shogi-nnue.kifu</string></array>
  </dict></array>
  <key>UTImportedTypeDeclarations</key><array><dict>
    <key>UTTypeIdentifier</key><string>local.shogi-nnue.kifu</string>
    <key>UTTypeDescription</key><string>将棋の棋譜</string>
    <key>UTTypeConformsTo</key><array><string>public.data</string></array>
    <key>UTTypeTagSpecification</key><dict><key>public.filename-extension</key><array><string>kif</string><string>kifu</string><string>csa</string></array></dict>
  </dict></array>
</dict></plist>
P
# モデルや教師データを置くフォルダ（このリポジトリ）の場所
plutil -insert ShogiFolder -string "$PWD" "$app/Contents/Info.plist"
xattr -cr "$app"
codesign --force --sign - "$app/Contents/MacOS/shogi-nnue-engine"
codesign --force --sign - "$app"
# 起動中のアプリのファイルを書き換えると異常終了するので、消してから新しく置く
rm -rf "$dest/ShogiNNUE.app"
ditto "$app" "$dest/ShogiNNUE.app"
echo "$dest/ShogiNNUE.app を作成"
