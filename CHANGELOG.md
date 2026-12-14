# Changelog

## 0.2.0 — 2026-12-14

- Add optional eight-minute renewal of approved desktop sessions on an unlocked Mac.
- Report renewal timing and success counts without storing account details.
- Keep the native idle timeout as the default and isolate the renewing terminal.

## 0.1.0 — 2026-11-17

Initial experimental macOS release.

- Share native 1Password CLI authorization through one persistent tmux terminal.
- Preserve standard streams, working directory, environment, arguments and exit status.
- Serialize requests, skip cancelled queued work, and never retry executed mutations.
- Provide native CLI escape hatch, status, stop, and hash-checked uninstall.
- Include automated transport/installer tests and opt-in live verification.
