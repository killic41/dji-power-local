#!/bin/zsh
set -e
cd "${0:A:h}"
mkdir -p build
swiftc -swift-version 5 Sources/{Usage,Layout,CLI,Accounts,Live}.swift Tests/*.swift -o build/tests
cleanup() {
  for d in tests live live-2 bad; do
    defaults delete tokenotch-$d >/dev/null 2>&1 || true
    rm -f ~/Library/Preferences/tokenotch-$d.plist
  done
}
trap cleanup EXIT
build/tests
