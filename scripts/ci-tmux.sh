#!/bin/bash
set -euo pipefail

if command -v tmux >/dev/null; then
  tmux -V
  exit 0
fi

if [[ "$(uname -m)" != x86_64 ]]; then
  brew install tmux
  exit 0
fi

cd "$(mktemp -d "$RUNNER_TEMP/tmux.XXXXXX")"
gh release download 3.8a --repo tmux/tmux --pattern tmux-3.8a.tar.gz
gh release download release-2.1.13-stable --repo libevent/libevent --pattern libevent-2.1.13-stable.tar.gz
unset GH_TOKEN
shasum -a 256 -c - <<'SUMS'
fabf29af2d69e2760f3d07aed912f281907290a25ec4459e31e4b8cff154d0c9  tmux-3.8a.tar.gz
f7e9383b8c0baa81b687e5b5eecc01beefaf1b19b64151d95ed61647fe7a315c  libevent-2.1.13-stable.tar.gz
SUMS

tar -xzf libevent-2.1.13-stable.tar.gz
tar -xzf tmux-3.8a.tar.gz
prefix="$PWD/install"
(
  cd libevent-2.1.13-stable
  ./configure --prefix="$prefix" --disable-openssl --disable-libevent-regress --disable-samples --disable-shared
  make -j 4 install
)
(
  cd tmux-3.8a
  CPPFLAGS="-I$prefix/include" LDFLAGS="-L$prefix/lib" PKG_CONFIG=false ./configure --prefix="$prefix" --disable-utf8proc --disable-jemalloc
  make -j 4
  make install
)
"$prefix/bin/tmux" -V
echo "$prefix/bin" >> "$GITHUB_PATH"
