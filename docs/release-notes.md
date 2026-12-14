This experimental macOS release adds optional renewal for already approved 1Password CLI accounts. The default installation keeps the normal idle timeout.

### Enable renewal

Let current broker work finish. If upgrading, run `op --broker-stop`. From the extracted archive, run `python3 install.py --renew`, then check `op --broker-status`. Approve each account once in the new terminal.

The broker checks for authorized sessions every eight minutes while the Mac is unlocked. A locked console, an expired session or a missed deadline can require another approval. 1Password's 12-hour limit still applies. No credentials or account output are saved by the broker.

**Security:** All processes running as your macOS user can share the approved account's CLI access for longer. Keep device-lock protection enabled. Read [SECURITY.md](https://github.com/gbasin/op-broker/blob/v0.2.0/SECURITY.md) before enabling renewal.

To return to default behavior, stop the broker and reinstall without `--renew`.

Requires Python 3.11 or later, tmux, the signed 1Password CLI and desktop app integration. Verify the attached source archive with `shasum -a 256 -c SHA256SUMS`. There is no automatic updater.
