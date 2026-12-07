#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
build="$(mktemp -d)"
trap 'rm -rf "$build"' EXIT
app="$build/Payload/Shengqiao.app"
mkdir -p "$app"
python3 prepare_relay.py "$build"
modfile="$build/iphone.mod"
go test -mod=readonly -modfile="$modfile" -run '^TestShengqiao' github.com/purpshell/meowcaller github.com/purpshell/meowcaller/relay
go test -mod=readonly -modfile="$modfile" ./...
sdk="$(xcrun --sdk iphoneos --show-sdk-path)"
cat > "$build/clang-ios" <<'SH'
#!/bin/bash
exec xcrun --sdk iphoneos clang -arch arm64 -isysroot "$(xcrun --sdk iphoneos --show-sdk-path)" -miphoneos-version-min=18.2 "$@"
SH
chmod +x "$build/clang-ios"
CGO_ENABLED=1 GOOS=ios GOARCH=arm64 CC="$build/clang-ios" go build -mod=readonly -modfile="$modfile" -trimpath -buildmode=c-archive -o "$build/bridge.a" .
xcrun --sdk iphoneos swiftc -O -parse-as-library -target arm64-apple-ios18.2 -sdk "$sdk" -import-objc-header "$build/bridge.h" App.swift "$build/bridge.a" -framework Security -framework SystemConfiguration -framework CoreFoundation -lresolv -o "$app/Shengqiao"
cp Info.plist "$app/Info.plist"
mkdir "$app/Licenses"
cp "$(go env GOROOT)/LICENSE" "$app/Licenses/Go.txt"
cp ../LICENSE "$app/Licenses/Shengqiao.txt"
go list -mod=readonly -modfile="$modfile" -m -f '{{if .Dir}}{{.Path}} {{.Dir}}{{end}}' all | while read -r module dir; do
  for file in "$dir"/LICENSE* "$dir"/COPYING* "$dir"/NOTICE*; do
    if [[ -f "$file" ]]; then cp "$file" "$app/Licenses/${module//\//_}-$(basename "$file").txt"; fi
  done
done
plutil -lint "$app/Info.plist"
lipo "$app/Shengqiao" -verify_arch arm64
cd "$build"
zip -qr "$GITHUB_WORKSPACE/Shengqiao-iPhone-test.ipa" Payload
unzip -tq "$GITHUB_WORKSPACE/Shengqiao-iPhone-test.ipa"

