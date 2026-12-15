#!/usr/bin/env python3
"""Install or remove only the files managed by this wrapper."""

import fcntl
import hashlib
import json
import os
import pwd
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOME_DIR = Path.home()
RUNTIME = HOME_DIR / ".local/lib/op-broker"
BIN = HOME_DIR / ".local/bin"
MARKER = "# Managed by op-broker; signed native CLI is preserved."


BREW_LINK = Path(
    "/opt/homebrew/bin/op" if os.uname().machine == "arm64" else "/usr/local/bin/op"
)


def homebrew_shim(native, profile):
    markers = ["CODEX_THREAD_ID", "CODEX_SESSION_ID"]
    credentials = ["OP_SERVICE_ACCOUNT_TOKEN", "OP_CONNECT_HOST"]
    label = "Codex"
    if profile == "agents":
        markers.extend(
            [
                "CLAUDECODE",
                "CLAUDE_CODE_SESSION_ID",
                "ANTIGRAVITY_AGENT",
                "ANTIGRAVITY_CONVERSATION_ID",
            ]
        )
        credentials.append("OP_CONNECT_TOKEN")
        label = "Codex, Claude Code and Antigravity"

    def variables(names):
        return "".join("${" + name + ":-}" for name in names)

    return f"""#!/bin/sh
# Managed by op-broker for {label} shells only.
if [ -n "{variables(markers)}" ] &&
   [ "${{OP_BROKER_BYPASS:-}}" != 1 ] &&
   [ -z "{variables(credentials)}" ] &&
   [ "$(/usr/bin/id -u)" = {os.getuid()} ]; then
  export OP_BROKER_REAL={shlex.quote(str(BREW_LINK))}
  exec {shlex.quote(str(BIN / "op"))} "$@"
fi
exec {shlex.quote(str(native))} "$@"
""".encode()


def verify_native(native):
    requirement = (
        'anchor apple generic and identifier "com.1password.op" '
        'and certificate leaf[subject.OU] = "2BUA8C4S2C"'
    )
    subprocess.run(
        ["/usr/bin/codesign", "--verify", "--strict", "-R=" + requirement, native],
        check=True,
    )


def check_shim(path, script):
    if path.is_symlink() or (
        path.exists()
        and (
            not path.is_file()
            or path.stat().st_uid != os.getuid()
            or path.stat().st_mode & 0o7777 != 0o755
            or path.read_bytes() != script
        )
    ):
        raise SystemExit("Refusing to replace a modified Homebrew shim")


def require_link(link, expected):
    if not link.is_symlink() or link.readlink() != expected:
        raise SystemExit("Homebrew link changed during installation")


def set_homebrew_link(profile, *, before_swap=None):
    link = BREW_LINK
    if not link.is_symlink():
        if profile:
            raise SystemExit("Expected a Homebrew op symlink")
        return
    target = link.readlink()
    native = target.with_name("op")
    shims = {
        name: native.with_name(f"op-broker-{name}-{os.getuid()}")
        for name in ("codex", "agents")
    }
    current = next((name for name, path in shims.items() if path == target), None)
    if not profile and not current:
        return
    if (
        (target != native and not current)
        or native.parent.parent != link.parents[1] / "Caskroom/1password-cli"
        or native.resolve() != native
        or not native.is_file()
        or not os.access(native, os.X_OK)
        or link.lstat().st_uid != os.getuid()
        or any(
            p.stat().st_uid != os.getuid() or p.stat().st_mode & 0o022
            for p in (native, native.parent, link.parent)
        )
    ):
        raise SystemExit("Expected an owner-managed 1Password CLI cask")
    verify_native(native)
    if current:
        check_shim(target, homebrew_shim(native, current))
    destination = native
    if profile:
        destination = shims[profile]
        script = homebrew_shim(native, profile)
        check_shim(destination, script)
    with tempfile.TemporaryDirectory(dir=link.parent) as temp:
        new = Path(temp) / "op"
        new.symlink_to(destination)
        os.lchmod(new, link.lstat().st_mode & 0o777)
        if before_swap:
            before_swap()
        require_link(link, target)
        if current:
            check_shim(target, homebrew_shim(native, current))
        if profile:
            if not destination.exists():
                with tempfile.TemporaryDirectory(dir=native.parent) as stage:
                    staged = Path(stage) / destination.name
                    staged.write_bytes(script)
                    staged.chmod(0o755)
                    os.link(staged, destination)
            check_shim(destination, script)
        require_link(link, target)
        os.replace(new, link)
    if current and target != destination:
        check_shim(target, homebrew_shim(native, current))
        require_link(link, destination)
        target.unlink(missing_ok=True)


def atomic(path, data, mode):
    fd, name = tempfile.mkstemp(prefix=".op-broker-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(name, mode)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def save_manifest(path, state):
    atomic(path, json.dumps(state, indent=2).encode(), 0o600)


def update_link(manifest, installed, profile):
    if profile:
        if HOME_DIR.resolve() != Path(pwd.getpwuid(os.getuid()).pw_dir).resolve():
            raise SystemExit(
                "Use your login home to configure the shared Homebrew link"
            )
        if installed.get("real") != str(BREW_LINK):
            raise SystemExit("Agent routing requires the standard Homebrew CLI path")
    elif not installed.get("codex_link"):
        return
    if installed.get("codex_link", str(BREW_LINK)) != str(BREW_LINK):
        raise SystemExit("Use the original Homebrew prefix to remove agent routing")
    if profile:
        installed["codex_link"] = str(BREW_LINK)
        set_homebrew_link(
            profile, before_swap=lambda: save_manifest(manifest, installed)
        )
    else:
        set_homebrew_link(None)
        installed.pop("codex_link")
        save_manifest(manifest, installed)


def main():
    manifest = RUNTIME / "manifest.json"
    if sys.argv[1:] in (["--link-codex"], ["--link-agents"]):
        if not manifest.is_file():
            raise SystemExit("Install op-broker first")
        installed = json.loads(manifest.read_text())
        files = installed["files"]
        for name in ("op", "op-native"):
            launcher = BIN / name
            if (
                launcher.is_symlink()
                or not os.access(launcher, os.X_OK)
                or hashlib.sha256(launcher.read_bytes()).hexdigest()
                != files.get(str(launcher))
            ):
                raise SystemExit("Expected a managed " + str(launcher))
        profile = sys.argv[1].removeprefix("--link-")
        update_link(manifest, installed, profile)
        print(f"Homebrew routing enabled at {BREW_LINK} ({profile})")
        return
    if sys.argv[1:] in (["--unlink-codex"], ["--unlink-agents"]):
        update_link(manifest, json.loads(manifest.read_text()), None)
        return
    if sys.argv[1:] == ["--uninstall"]:
        if not manifest.is_file():
            raise SystemExit("No managed installation found")
        installed = json.loads(manifest.read_text())
        files = installed["files"]
        # Validate all files before deleting any, preserving subsequent user edits.
        for name, digest in files.items():
            p = Path(name)
            if p.exists() and hashlib.sha256(p.read_bytes()).hexdigest() != digest:
                raise SystemExit("Refusing to remove a modified managed file: " + name)
        r = subprocess.run(
            [str(BIN / "op"), "--broker-stop"],
            capture_output=True,
            timeout=10,
            check=False,
        )
        if r.returncode and b"not running" not in r.stderr:
            raise SystemExit("Could not stop broker; no installed files removed")
        update_link(manifest, installed, None)
        for name in files:
            Path(name).unlink(missing_ok=True)
        manifest.unlink()
        try:
            RUNTIME.rmdir()
        except OSError:
            pass
        print("Removed wrapper. The native CLI is unchanged.")
        return
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--real-op", help="absolute path to the original signed op executable"
    )
    parser.add_argument(
        "--renew",
        action="store_true",
        help="refresh authorized desktop CLI sessions every eight minutes while unlocked",
    )
    options = parser.parse_args()
    from op_broker import find_real_op, find_tmux

    real = options.real_op or find_real_op()
    if (
        not os.path.isabs(real)
        or not os.path.isfile(real)
        or not os.access(real, os.X_OK)
    ):
        raise SystemExit("Native op must be an absolute executable path")
    if Path(real).resolve() == (BIN / "op").resolve():
        raise SystemExit("Native op cannot be the broker wrapper")
    find_tmux()

    for directory in (RUNTIME, BIN):
        if directory.is_symlink():
            raise SystemExit("Refusing symlink installation directory")
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if RUNTIME.stat().st_uid != os.getuid() or RUNTIME.stat().st_mode & 0o077:
        raise SystemExit("Runtime directory must be owned by you and mode 0700")
    installed = {}
    if manifest.is_file():
        installed = json.loads(manifest.read_text())
        if installed.get("codex_link") and installed["codex_link"] != real:
            raise SystemExit("Run --unlink-codex before changing the native CLI path")
        if installed.get("renew") and not options.renew:
            from op_broker import open_lock, secure_dir, state_directory

            folder = secure_dir(state_directory(True))
            fd = open_lock(folder / "broker.lock")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise SystemExit(
                    "Run op --broker-stop before disabling renewal"
                ) from None
            finally:
                os.close(fd)
        for name, digest in installed["files"].items():
            p = Path(name)
            if p.exists() and hashlib.sha256(p.read_bytes()).hexdigest() != digest:
                raise SystemExit(
                    "Refusing to overwrite a modified managed file: " + name
                )
    for name in ("op", "op-native", "op-broker-uninstall"):
        p = BIN / name
        if p.is_symlink() or (
            p.exists()
            and MARKER not in p.read_text()
            and "# Managed by op-broker; signed CLI remains " not in p.read_text()
        ):
            raise SystemExit("Refusing to overwrite existing " + str(p))
    files = {}
    payloads = {
        RUNTIME / "op_broker.py": (ROOT / "op_broker.py").read_bytes(),
        RUNTIME / "install.py": Path(__file__).read_bytes(),
        RUNTIME / "README.md": (ROOT / "README.md").read_bytes(),
    }
    python = shlex.quote(sys.executable)

    def script(line):
        return ("#!/bin/sh\n" + MARKER + "\nexec " + line + ' "$@"\n').encode()

    launcher = "#!/bin/sh\n" + MARKER + "\n"
    launcher += (
        'if [ -z "${OP_BROKER_REAL:-}" ]; then\n  OP_BROKER_REAL='
        + shlex.quote(real)
        + "\n  export OP_BROKER_REAL\nfi\n"
    )
    if options.renew:
        launcher += "export OP_BROKER_RENEW=1\n"
    launcher += (
        "exec "
        + python
        + " -I "
        + shlex.quote(str(RUNTIME / "op_broker.py"))
        + ' "$@"\n'
    )
    payloads[BIN / "op"] = launcher.encode()
    payloads[BIN / "op-native"] = script(
        "/usr/bin/env OP_BROKER_BYPASS=1 " + shlex.quote(real)
    )
    payloads[BIN / "op-broker-uninstall"] = (
        "#!/bin/sh\n"
        + MARKER
        + "\nexec "
        + python
        + " -I "
        + shlex.quote(str(RUNTIME / "install.py"))
        + " --uninstall\n"
    ).encode()
    for path, data in payloads.items():
        atomic(path, data, 0o600 if path.name.endswith((".py", ".md")) else 0o700)
        files[str(path)] = hashlib.sha256(data).hexdigest()
    installed.update(files=files, renew=options.renew, real=real)
    save_manifest(manifest, installed)
    print("Installed " + str(BIN / "op") + "; native CLI preserved at " + real)
    print("Rollback: " + str(BIN / "op-broker-uninstall"))


if __name__ == "__main__":
    main()
