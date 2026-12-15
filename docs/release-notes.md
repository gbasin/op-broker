This experimental macOS release adds an optional Homebrew routing profile for Codex, Claude Code and Antigravity. When an agent invokes the absolute Homebrew `op` path, the profile routes it through the same broker as the PATH wrapper. Existing Codex-only installs keep their scope.

### Enable all three agents

Verify the archive with `shasum -a 256 -c SHA256SUMS`. From the extracted directory run `python3 install.py`, or `python3 install.py --renew` to retain renewal. Then run

```sh
python3 -I ~/.local/lib/op-broker/install.py --link-agents
```

In a supported agent session, compare the PID from `op --broker-status` with the one from `/opt/homebrew/bin/op --broker-status` or `/usr/local/bin/op --broker-status` on Intel. Switching profiles leaves the current worker and its approvals running. An existing v0.3.0 worker reports that version until its next restart. Check the installed client with `op --broker-version`.

### Scope and rollback

The shared Homebrew symlink changes only on opt-in. The signed 1Password CLI stays in place. The installer rechecks the link and managed scripts during a profile switch. Other users, shells without an agent marker, explicit native calls, service accounts and Connect keep using the native CLI. Markers can be inherited, set or cleared. A direct call to the versioned binary can still bypass the broker. All processes under the same macOS user can share approved broker access. Read [SECURITY.md](https://github.com/gbasin/op-broker/blob/v0.4.0/SECURITY.md) before opting in.

Run the same installer command with `--link-codex` for Codex alone or `--unlink-agents` for native Homebrew routing. Do this before downgrading to v0.3.0. A Homebrew CLI upgrade can reset the link. Reapply the desired profile afterward.

This release leaves SSH approvals, vault locking and the worker’s renewal behavior unchanged. Requires Python 3.11 or later, tmux, a user-owned Homebrew 1Password CLI cask and desktop app integration.
