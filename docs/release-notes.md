This experimental macOS release adds opt-in routing for Codex sessions that invoke the Homebrew 1Password CLI by absolute path. Those calls can reuse your existing broker terminal even when they skip PATH lookup.

### Enable routing

Verify the archive with `shasum -a 256 -c SHA256SUMS`. From the extracted directory run `python3 install.py`, or keep `--renew` if you already use renewal. Run `python3 -I ~/.local/lib/op-broker/install.py --link-codex` to enable routing. In a Codex shell, compare the PID from `op --broker-status` with the one from `/opt/homebrew/bin/op --broker-status` or `/usr/local/bin/op --broker-status` on Intel.

This changes the shared Homebrew symlink. The signed 1Password executable stays in place. Other users, shells without a Codex session marker, explicit native calls, service accounts and Connect continue to use the native CLI. Calls to the versioned executable can still bypass routing. All processes under your macOS user can share approved broker access. Read [SECURITY.md](https://github.com/gbasin/op-broker/blob/v0.3.0/SECURITY.md) before opting in.

A Homebrew upgrade may reset the link. Repeat the linking command if needed. To restore the original link without stopping the broker, use `python3 -I ~/.local/lib/op-broker/install.py --unlink-codex`.

Requires Python 3.11 or later, tmux, the signed 1Password CLI and desktop app integration. Routing requires a user-owned Homebrew cask installation. There is no automatic updater.
