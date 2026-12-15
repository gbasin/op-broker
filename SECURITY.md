# Security model

This is an independent, experimental wrapper, not a 1Password product. It intentionally broadens terminal-scoped CLI authorization to processes running as the same local OS user. It is not a sandbox or an agent permission system.

Once an account is authorized in the broker terminal, every process able to access the broker's owner-only socket can exercise that account's native CLI authority. This includes `op run`, which can execute local commands. Peer UID checks and mode 0700/0600 paths exclude other OS users; they do not distinguish trusted agents from other software under your UID. Do not use shared user accounts or expose/forward the socket.

The broker does not introduce a service-account token, persist credentials or CLI output, or retry executed requests. Native account permissions and 1Password authorization expiration/revocation remain authoritative. The native CLI and desktop app must remain installed and trusted.

Homebrew routing is optional. It changes the shared Homebrew `bin/op` symlink. The installer checks the native signature and ownership before linking. The shell script routes calls from the installing UID with a selected session marker through the broker. The optional three-agent profile adds Claude Code and Antigravity to Codex. Child shells can inherit these markers. Other callers execute the versioned native CLI. The markers are caller-controlled and confer no additional authority. Direct calls to the versioned binary remain possible. Use this on a Mac where you control the Homebrew prefix. Tools that require the Homebrew path itself to resolve to a signed binary may need the original link restored.

Renewal is off by default. Installing with `--renew` deliberately extends the time that every same-user process can exercise an approved account's permissions. This includes personal and business accounts approved in the renewal terminal. Background checks use an allowlisted environment and discard account metadata after each pass. They rely on the native CLI for per-account status and revocation. The console check is an additional precaution. Keep device-lock protection enabled in 1Password and lock the Mac when leaving it unattended. Stop the worker to end renewal immediately. Lock 1Password to revoke its CLI approvals.

Arguments, environment and open standard-stream descriptors travel through the local socket and process memory. Standard input/output/error are passed as descriptors rather than stored in temporary files or relayed through logs. Python cannot guarantee secure memory erasure. Unexpected `/dev/tty` output can remain in tmux's in-memory pane history; automated commands should use standard streams. The tool is not designed to hide credentials from software already running as your user.

Cancellation stops the request's process group, but a write may already have completed. The result can be unknown; inspect the account before manually retrying. Descendants that deliberately create another session/process group are outside the cleanup guarantee. Full interactive terminal workflows should use `op-native`.

## Reporting a vulnerability

Use the repository's private vulnerability reporting form under **Security → Report a vulnerability**. Do not post credentials, account identifiers, vault contents, or private command output in public issues. If private reporting is unavailable, open an issue asking for a private contact without including exploit details or sensitive data.
