import concurrent.futures
import json
import os
import plistlib
import pty
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import op_broker as broker

WRAPPER = str(Path(__file__).with_name("op_broker.py"))
FAKE = (
    "#!"
    + sys.executable
    + """
import json,os,signal,subprocess,sys,time
mode=sys.argv[1]
if mode=='echo':
 data=sys.stdin.buffer.read();sys.stdout.buffer.write(data);sys.stderr.buffer.write(b'err\\x00\\xff')
elif mode=='context':
 with open('/dev/tty') as tty: identity=os.ttyname(tty.fileno())
 print(json.dumps({'tty':identity,'sid':os.getsid(0),'cwd':os.getcwd(),'value':os.environ.get('TEST_VALUE'),'argv':sys.argv[2:],'stdin_tty':os.isatty(0)}))
elif mode=='exit':sys.exit(int(sys.argv[2]))
elif mode=='signal':os.kill(os.getpid(),signal.SIGTERM)
elif mode=='mutate':
 with open(sys.argv[2],'ab') as f:f.write(sys.stdin.buffer.read())
elif mode=='sleep':
 with open(sys.argv[2],'w') as f:f.write(str(os.getpid()))
 time.sleep(60)
elif mode in ('descendant','stubborn'):
 if mode=='stubborn':signal.signal(signal.SIGTERM,signal.SIG_IGN)
 code='import time,signal;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(60)' if mode=='stubborn' else 'import time;time.sleep(60)'
 p=subprocess.Popen([sys.executable,'-c',code])
 with open(sys.argv[2],'w') as f:json.dump([os.getpid(),p.pid],f)
 time.sleep(60)
elif mode=='slow':time.sleep(float(sys.argv[2]));print('done')
elif mode=='run':subprocess.run(sys.argv[2:],check=True)
"""
)


def wait_for(path):
    for _ in range(150):
        if path.exists():
            return
        time.sleep(0.02)
    raise AssertionError("fixture did not start")


def alive(pid):
    try:
        os.kill(pid, 0)
        r = subprocess.run(
            ["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True
        )
        return bool(r.stdout.strip()) and not r.stdout.strip().startswith("Z")
    except ProcessLookupError:
        return False


class RenewalTests(unittest.TestCase):
    def test_disabled_and_unarmed_never_poll(self):
        with patch.object(broker, "renew_sessions") as refresh:
            disabled = broker.Renewal(False)
            disabled.arm()
            for state in (disabled, broker.Renewal(True)):
                self.assertIsNone(state.delay())
                state.tick("op")
            refresh.assert_not_called()

    def test_timer_renews_twice_without_client_activity_then_stops(self):
        state = broker.Renewal(True)
        with (
            patch.object(broker.time, "time", return_value=100) as clock,
            patch.object(broker, "renew_sessions", side_effect=[2, 1, 0]) as refresh,
        ):
            state.arm()
            self.assertEqual(state.delay(), 480)
            clock.return_value = 579
            state.arm()
            state.tick("op")
            refresh.assert_not_called()
            for now in (580, 1060, 1540, 2020):
                clock.return_value = now
                state.tick("op")
            self.assertEqual(refresh.call_count, 3)
            self.assertEqual(
                state.status(),
                {
                    "enabled": True,
                    "successful": 3,
                    "last_success": 1060,
                    "next_in_seconds": None,
                },
            )

    def test_missed_deadline_after_sleep_does_not_attempt_reauthentication(self):
        state = broker.Renewal(True)
        with (
            patch.object(broker.time, "time", return_value=100) as clock,
            patch.object(broker, "renew_sessions") as refresh,
        ):
            state.arm()
            clock.return_value += 600
            state.tick("op")
            refresh.assert_not_called()
            self.assertIsNone(state.delay())

    def test_console_must_be_our_logged_in_unlocked_session(self):
        session = {
            "kCGSSessionUserIDKey": os.getuid(),
            "kCGSSessionOnConsoleKey": True,
            "kCGSessionLoginDoneKey": True,
        }
        with patch.object(broker.subprocess, "check_output") as read:
            for override, allowed in [
                ({}, True),
                ({"CGSSessionScreenIsLocked": True}, False),
                ({"kCGSSessionOnConsoleKey": False}, False),
                ({"kCGSessionLoginDoneKey": False}, False),
                ({"kCGSSessionUserIDKey": os.getuid() + 1}, False),
            ]:
                read.return_value = plistlib.dumps(
                    {"IOConsoleUsers": [session | override]}
                )
                self.assertEqual(broker.console_unlocked(), allowed)
            read.return_value = b"malformed"
            self.assertFalse(broker.console_unlocked())
            read.side_effect = subprocess.TimeoutExpired("ioreg", 2)
            self.assertFalse(broker.console_unlocked())

    def test_refresh_only_authorized_accounts_and_discard_output(self):
        accounts = b'[{"account_uuid":"aa"},{"account_uuid":"bb"}]'
        with (
            patch.object(broker, "console_unlocked", return_value=True),
            patch.dict(
                os.environ,
                OP_SESSION_example="dummy",
                OP_SERVICE_ACCOUNT_TOKEN="dummy",
                OTHER_PRIVATE="dummy",
            ),
            patch.object(
                broker.subprocess,
                "run",
                side_effect=[
                    subprocess.CompletedProcess([], 0, accounts),
                    subprocess.CompletedProcess([], 1),
                    subprocess.CompletedProcess([], 0),
                    subprocess.CompletedProcess([], 0),
                ],
            ) as run,
        ):
            self.assertEqual(broker.renew_sessions("/op"), 1)
            self.assertEqual(
                [c.args[0] for c in run.call_args_list],
                [
                    ["/op", "account", "list", "--format=json"],
                    ["/op", "whoami", "--account", "aa"],
                    ["/op", "whoami", "--account", "bb"],
                    ["/op", "account", "get", "--account", "bb"],
                ],
            )
            for idx, invocation in enumerate(run.call_args_list):
                opts = invocation.kwargs
                self.assertEqual(opts["stdin"], subprocess.DEVNULL)
                self.assertEqual(opts["stderr"], subprocess.DEVNULL)
                self.assertEqual(
                    opts["stdout"], subprocess.DEVNULL if idx else subprocess.PIPE
                )
                self.assertFalse(
                    {"OP_SESSION_example", "OP_SERVICE_ACCOUNT_TOKEN", "OTHER_PRIVATE"}
                    & opts["env"].keys()
                )
                self.assertEqual(opts["env"]["OP_BIOMETRIC_UNLOCK_ENABLED"], "true")
                self.assertLessEqual(opts["timeout"], 5)

    def test_no_refresh_when_locked_expired_or_failing(self):
        accounts = subprocess.CompletedProcess([], 0, b'[{"account_uuid":"aa"}]')
        success = subprocess.CompletedProcess([], 0)
        failure = subprocess.CompletedProcess([], 1)
        for locks, responses in [
            ([False], []),
            ([True, False], [accounts, success]),
            ([True], [accounts, failure]),
            ([True], [failure]),
            ([True], [subprocess.CompletedProcess([], 0, b"unreadable")]),
            ([True, True], [accounts, success, failure]),
            ([True, True], [accounts, success, subprocess.TimeoutExpired("op", 4)]),
        ]:
            with (
                patch.object(broker, "console_unlocked", side_effect=locks),
                patch.object(broker.subprocess, "run", side_effect=responses) as run,
            ):
                self.assertEqual(broker.renew_sessions("/op"), 0)
                self.assertEqual(run.call_count, len(responses))

    def test_non_desktop_credentials_are_unchanged(self):
        for key in (
            "OP_SESSION",
            "OP_SESSION_team",
            "OP_CONNECT_HOST",
            "OP_SERVICE_ACCOUNT_TOKEN",
            "OP_CONFIG_DIR",
            "OP_BIOMETRIC_UNLOCK_ENABLED",
        ):
            self.assertFalse(
                broker.desktop_request({"args": ["read"], "env": {key: "false"}})
            )
        for arg in ("--session", "--session=test", "--config", "--config=/tmp"):
            self.assertFalse(broker.desktop_request({"args": ["read", arg], "env": {}}))


class BrokerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(
            prefix="opb-", dir="/private/tmp" if sys.platform == "darwin" else "/tmp"
        )
        self.root = Path(self.temp.name)
        self.fake = self.root / "real-op"
        self.fake.write_text(FAKE)
        self.fake.chmod(0o700)
        self.env = dict(
            os.environ,
            OP_BROKER_DIR=str(self.root / "broker"),
            OP_BROKER_REAL=str(self.fake),
        )
        self.env.pop("OP_SERVICE_ACCOUNT_TOKEN", None)
        self.env.pop("OP_CONNECT_HOST", None)
        self.env.pop("OP_BROKER_BYPASS", None)

    def call(self, *args, **kwargs):
        return subprocess.run(
            [sys.executable, "-I", WRAPPER, *args],
            env=self.env,
            capture_output=True,
            timeout=15,
            **kwargs,
        )

    def tearDown(self):
        self.call("--broker-stop")
        self.temp.cleanup()

    def test_renewal_arms_only_on_success_and_status_is_passive(self):
        self.env["OP_BROKER_RENEW"] = "1"

        def status():
            return json.loads(self.call("--broker-status").stdout)["renewal"]

        self.assertTrue(status()["enabled"])
        self.call("exit", "3")
        self.call("account", "list")
        self.call("--version")
        self.assertIsNone(status()["next_in_seconds"])
        self.call("exit", "0")
        self.assertIn(status()["next_in_seconds"], range(475, 481))
        self.assertEqual(status()["successful"], 0)

    def test_bytes_stderr_large_input_and_nonzero(self):
        data = bytes(range(256)) * 16384
        r = self.call("echo", input=data)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, data)
        self.assertEqual(r.stderr, b"err\x00\xff")
        self.assertEqual(self.call("exit", "37").returncode, 37)
        self.assertEqual(self.call("signal").returncode, -signal.SIGTERM)

    def test_independent_clients_share_terminal_preserve_env_cwd_argv(self):
        self.env["TEST_VALUE"] = "a\nvalue $()"
        contexts = []
        for _ in range(3):
            r = self.call("context", "space value", "$(false)", "", cwd=self.root)
            self.assertEqual(r.returncode, 0, r.stderr)
            contexts.append(json.loads(r.stdout))
        self.assertEqual(len({x["sid"] for x in contexts}), 1)
        self.assertEqual(len({x["tty"] for x in contexts}), 1)
        self.assertEqual(contexts[0]["cwd"], str(self.root))
        self.assertEqual(contexts[0]["value"], "a\nvalue $()")
        self.assertEqual(contexts[0]["argv"], ["space value", "$(false)", ""])
        self.assertFalse(contexts[0]["stdin_tty"])

    def test_concurrent_startup_and_isolated_streams(self):
        def one(i):
            data = (str(i) + "\x00").encode() * 50000
            r = self.call("echo", input=data)
            self.assertEqual(
                (r.returncode, r.stdout, r.stderr), (0, data, b"err\x00\xff")
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
            list(pool.map(one, range(15)))

    def test_mutation_runs_once_and_json_stdin(self):
        path = self.root / "mutation"
        data = b'{"value":"spaces\\nnull\\u0000"}'
        r = self.call("mutate", str(path), input=data)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(path.read_bytes(), data)

    def test_client_signal_and_disconnect_kill_descendants(self):
        for action in ("signal", "disconnect"):
            path = self.root / action
            p = subprocess.Popen(
                [sys.executable, "-I", WRAPPER, "descendant", str(path)],
                env=self.env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            wait_for(path)
            ids = json.loads(path.read_text())
            p.send_signal(signal.SIGTERM if action == "signal" else signal.SIGKILL)
            p.communicate(timeout=5)
            for _ in range(100):
                if not any(alive(pid) for pid in ids):
                    break
                time.sleep(0.03)
            self.assertFalse(any(alive(pid) for pid in ids))

    def test_cancelled_queued_mutation_never_runs(self):
        path = self.root / "busy"
        p = subprocess.Popen(
            [sys.executable, "-I", WRAPPER, "sleep", str(path)],
            env=self.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        wait_for(path)
        mutation = self.root / "must-not-exist"
        q = subprocess.Popen(
            [sys.executable, "-I", WRAPPER, "mutate", str(mutation)],
            env=self.env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        time.sleep(0.2)
        q.kill()
        q.wait(timeout=5)
        p.terminate()
        p.communicate(timeout=5)
        q.communicate(timeout=5)
        self.call("context")
        self.assertFalse(mutation.exists())

    def test_restart_and_stale_socket(self):
        first = json.loads(self.call("context").stdout)
        status = json.loads(self.call("--broker-status").stdout)
        os.kill(status["pid"], signal.SIGKILL)
        time.sleep(0.1)
        second = json.loads(self.call("context").stdout)
        self.assertNotEqual(first["sid"], second["sid"])

    def test_unsafe_directory_and_socket_rejected(self):
        directory = Path(self.env["OP_BROKER_DIR"])
        directory.mkdir()
        directory.chmod(0o755)
        self.assertEqual(self.call("context").returncode, 125)
        directory.chmod(0o700)
        (directory / "broker.sock").symlink_to(self.fake)
        self.assertEqual(self.call("context").returncode, 125)
        (directory / "broker.sock").unlink()
        (directory / "broker.sock").write_text("do not replace")
        self.assertEqual(self.call("context").returncode, 125)
        self.assertEqual((directory / "broker.sock").read_text(), "do not replace")
        (directory / "broker.sock").unlink()

    def test_malformed_client_does_not_break_broker(self):
        self.call("--broker-status")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
            c.connect(str(Path(self.env["OP_BROKER_DIR"]) / "broker.sock"))
            c.sendall(b"X")
            c.shutdown(socket.SHUT_WR)
            self.assertTrue(c.recv(4096))
        self.assertEqual(self.call("context").returncode, 0)

    def test_nested_wrapper_does_not_deadlock(self):
        r = self.call("run", sys.executable, "-I", WRAPPER, "context")
        self.assertEqual(r.returncode, 0, r.stderr)
        context = json.loads(r.stdout)
        self.assertEqual(context["tty"], json.loads(self.call("context").stdout)["tty"])

    def test_fresh_pty_clients_also_share_terminal(self):
        results = []
        for _ in range(2):
            master, slave = pty.openpty()
            p = subprocess.Popen(
                [sys.executable, "-I", WRAPPER, "context"],
                env=self.env,
                stdin=slave,
                stdout=slave,
                stderr=slave,
            )
            os.close(slave)
            data = b""
            while True:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                data += chunk
            os.close(master)
            p.wait(timeout=5)
            self.assertEqual(p.returncode, 0, data)
            self.assertTrue(data, "PTY client returned no output")
            results.append(json.loads(data))
        self.assertEqual(results[0]["sid"], results[1]["sid"])
        self.assertEqual(results[0]["tty"], results[1]["tty"])
        self.assertTrue(results[0]["stdin_tty"])

    def test_stubborn_descendants_cancel_and_control_stays_responsive(self):
        for action in ("client", "broker"):
            path = self.root / ("stubborn-" + action)
            p = subprocess.Popen(
                [sys.executable, "-I", WRAPPER, "stubborn", str(path)],
                env=self.env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            wait_for(path)
            ids = json.loads(path.read_text())
            start = time.monotonic()
            self.assertEqual(self.call("--broker-status").returncode, 0)
            self.assertLess(time.monotonic() - start, 2)
            if action == "client":
                p.terminate()
            else:
                self.assertEqual(self.call("--broker-stop").returncode, 0)
            p.communicate(timeout=5)
            for _ in range(100):
                if not any(alive(pid) for pid in ids):
                    break
                time.sleep(0.02)
            self.assertFalse(any(alive(pid) for pid in ids))
            time.sleep(0.1)

    def test_op_run_style_child_environment_and_cwd(self):
        self.env["TEST_VALUE"] = "propagated"
        code = 'import os;print(os.environ["TEST_VALUE"]);print(os.getcwd())'
        r = self.call("run", sys.executable, "-c", code, cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.decode().splitlines(), ["propagated", str(self.root)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
