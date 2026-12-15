import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "installer", Path(__file__).with_name("install.py")
)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="opbi-", dir="/private/tmp")
        self.root = Path(self.temp.name)
        self.runtime = self.root / "lib/op-broker"
        self.bin = self.root / "bin"
        self.link = self.root / "brew/bin/op"
        self.patches = [
            patch.object(installer, "BREW_LINK", self.link),
            patch.object(installer, "RUNTIME", self.runtime),
            patch.object(installer, "BIN", self.bin),
            patch.dict(os.environ, {"OP_BROKER_DIR": str(self.root / "state")}),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    def run_install(self, *args):
        with (
            patch(
                "sys.argv",
                ["install.py", *args]
                if args
                else ["install.py", "--real-op", __import__("sys").executable],
            ),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            installer.main()

    def setup_cask(self):
        self.link.parent.mkdir(parents=True)
        native = self.root / "brew/Caskroom/1password-cli/1.0.0/op"
        native.parent.mkdir(parents=True)
        native.write_text('#!/bin/sh\nprintf "native %s|%s" "$1" "$2"\n')
        native.chmod(0o755)
        self.link.symlink_to(native)
        os.lchmod(self.link, 0o755)
        return native

    def test_codex_link_and_rollback_with_running_worker(self):
        native = self.setup_cask()
        options = ["--real-op", str(self.link), "--renew"]
        self.run_install(*options)
        wrapper = self.bin / "op"

        def call(executable, *args, **extra):
            env = dict(os.environ)
            for key in (
                "CODEX_THREAD_ID",
                "CODEX_SESSION_ID",
                "OP_BROKER_BYPASS",
                "OP_CONNECT_HOST",
                "OP_SERVICE_ACCOUNT_TOKEN",
                "OP_BROKER_REAL",
            ):
                env.pop(key, None)
            return subprocess.check_output(
                [executable, *args], env=dict(env, **extra), timeout=8
            )

        pid = json.loads(call(wrapper, "--broker-status"))["pid"]
        with patch.object(installer, "verify_native") as verify:
            self.run_install("--link-codex")
            verify.assert_called_with(native)
            shim = self.link.readlink()
            self.assertNotEqual(shim, native)
            self.assertEqual(self.link.lstat().st_mode & 0o777, 0o755)
            self.run_install("--link-codex")
            for env in ({"CODEX_THREAD_ID": "a"}, {"CODEX_SESSION_ID": "b"}):
                info = json.loads(call(self.link, "--broker-status", **env))
                self.assertEqual(info["pid"], pid)
                self.assertTrue(info["renewal"]["enabled"])
                self.assertEqual(call(self.link, "a b", "*", **env), b"native a b|*")
                for key in (
                    "OP_BROKER_BYPASS",
                    "OP_CONNECT_HOST",
                    "OP_SERVICE_ACCOUNT_TOKEN",
                ):
                    self.assertEqual(
                        call(self.link, "--broker-version", **env, **{key: "1"}),
                        b"native --broker-version|",
                    )
                self.assertEqual(
                    call(self.bin / "op-native", "--broker-version", **env),
                    b"native --broker-version|",
                )
            self.assertEqual(
                call(self.link, "--broker-version"), b"native --broker-version|"
            )
            self.run_install("--unlink-codex")
            self.assertEqual(self.link.readlink(), native)
            self.assertEqual(self.link.lstat().st_mode & 0o777, 0o755)
            self.assertFalse(shim.exists())
            self.assertEqual(json.loads(call(wrapper, "--broker-status"))["pid"], pid)
            self.run_install("--link-codex")
            self.run_install("--uninstall")
            self.assertEqual(self.link.readlink(), native)
            self.assertEqual(self.link.lstat().st_mode & 0o777, 0o755)
            self.assertFalse(shim.exists())

    def test_codex_link_preserves_unrecognized_or_changed_files(self):
        native = self.setup_cask()
        with (
            patch.object(installer, "verify_native", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            installer.set_codex_link(True)
        self.assertEqual(self.link.readlink(), native)
        with patch.object(installer, "verify_native"):
            installer.set_codex_link(True)
            shim = self.link.readlink()
            shim.write_text("user edit")
            for enable in (True, False):
                with self.assertRaisesRegex(SystemExit, "modified"):
                    installer.set_codex_link(enable)
            self.link.unlink()
            self.link.write_text("other tool")
            installer.set_codex_link(False)
            with self.assertRaisesRegex(SystemExit, "symlink"):
                installer.set_codex_link(True)
            self.assertEqual(self.link.read_text(), "other tool")

    def test_unrelated_installation_never_changes_homebrew_on_removal(self):
        self.setup_cask()
        self.run_install("--real-op", str(self.link))
        with patch.object(installer, "verify_native"):
            self.run_install("--link-codex")
            shim = self.link.readlink()
            self.run_install("--real-op", str(self.link))
            with self.assertRaisesRegex(SystemExit, "unlink-codex"):
                self.run_install("--real-op", sys.executable)
            other = self.root / "other"
            with (
                patch.object(installer, "HOME_DIR", other),
                patch.object(installer, "RUNTIME", other / "lib"),
                patch.object(installer, "BIN", other / "bin"),
                patch.dict(os.environ, {"OP_BROKER_DIR": str(other / "state")}),
            ):
                self.run_install("--real-op", str(self.link))
                with self.assertRaisesRegex(SystemExit, "login home"):
                    self.run_install("--link-codex")
                self.run_install("--unlink-codex")
                self.run_install("--uninstall")
                self.assertEqual(self.link.readlink(), shim)
                self.assertTrue(shim.exists())
            self.run_install("--uninstall")
            self.assertFalse(shim.exists())

    def test_manifest_failure_leaves_native_link_intact(self):
        native = self.setup_cask()
        self.run_install("--real-op", str(self.link))
        with (
            patch.object(installer, "verify_native"),
            patch.object(installer, "save_manifest", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            self.run_install("--link-codex")
        self.assertEqual(self.link.readlink(), native)
        with patch.object(installer, "verify_native"):
            self.run_install("--link-codex")
            self.run_install("--uninstall")
        self.assertEqual(self.link.readlink(), native)

    def test_homebrew_upgrade_and_relink(self):
        native = self.setup_cask()
        self.run_install("--real-op", str(self.link))
        with patch.object(installer, "verify_native"):
            self.run_install("--link-codex")
            upgraded = native.parent.parent / "1.1.0/op"
            upgraded.parent.mkdir()
            upgraded.write_bytes(native.read_bytes())
            upgraded.chmod(0o755)
            self.link.unlink()
            self.link.symlink_to(upgraded)
            self.run_install("--link-codex")
            self.assertEqual(self.link.readlink().parent, upgraded.parent)
            self.run_install("--uninstall")
            self.assertEqual(self.link.readlink(), upgraded)

    def test_refuse_non_executable_shim_and_untrusted_directory(self):
        native = self.setup_cask()
        with patch.object(installer, "verify_native"):
            native.parent.chmod(0o777)
            with self.assertRaisesRegex(SystemExit, "owner-managed"):
                installer.set_codex_link(True)
            native.parent.chmod(0o755)
            installer.set_codex_link(True)
            shim = self.link.readlink()
            shim.chmod(0o644)
            with self.assertRaisesRegex(SystemExit, "modified"):
                installer.set_codex_link(True)

    def test_install_and_hash_checked_rollback(self):
        self.run_install()
        self.assertTrue((self.bin / "op").is_file())
        self.assertEqual(self.runtime.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.runtime / "op_broker.py").stat().st_mode & 0o777, 0o600)
        smoke = subprocess.run(
            [str(self.bin / "op"), "--version"],
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(smoke.returncode, 0, smoke.stderr)
        self.assertIn(b"Python", smoke.stdout)
        self.run_install("--uninstall")
        self.assertFalse((self.bin / "op").exists())
        self.assertFalse(self.runtime.exists())

    def test_opt_in_is_carried_to_the_worker(self):
        for args, expected in [(["--renew"], True), ([], False)]:
            self.run_install("--real-op", sys.executable, *args)
            info = json.loads(
                subprocess.check_output([str(self.bin / "op"), "--broker-status"])
            )
            self.assertIs(info["renewal"]["enabled"], expected)
            self.run_install("--uninstall")
            self.assertFalse((self.bin / "op").exists())

    def test_cannot_leave_a_renewing_worker_behind_when_disabling(self):
        self.run_install("--real-op", sys.executable, "--renew")
        subprocess.check_output([str(self.bin / "op"), "--broker-status"])
        with self.assertRaisesRegex(SystemExit, "broker-stop"):
            self.run_install()
        self.run_install("--uninstall")

    def test_preserve_existing_and_subsequently_modified_files(self):
        self.bin.mkdir()
        existing = self.bin / "op"
        existing.write_text("existing user wrapper")
        with self.assertRaises(SystemExit):
            self.run_install()
        self.assertEqual(existing.read_text(), "existing user wrapper")
        existing.unlink()
        self.run_install()
        existing.write_text("modified after install")
        with self.assertRaises(SystemExit):
            self.run_install()
        with self.assertRaises(SystemExit):
            self.run_install("--uninstall")
        self.assertEqual(existing.read_text(), "modified after install")
        self.assertTrue((self.runtime / "manifest.json").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
