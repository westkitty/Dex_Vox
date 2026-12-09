"""Execute the Dock launcher against a localhost health fixture, not the real Dock.

Only the hard-coded host program paths are redirected to executables inside a
disposable app. A Bash EXIT trap waits for any child before checking the trace
(launch.sh normally backgrounds Brave). Bash, curl, Python, HTTP, Resources,
and launcher conditions are real; no actual Brave, SSH, or AppleScript can run.
"""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest


LAUNCHER = Path(__file__).resolve().parents[1] / "macbook_client/dock/launch.sh"
BUILD = "36bcd25694ab4dd698eb920b517b7166d6544646"
HEALTH = {"app": "Dex Vox", "protocol": 1, "build": BUILD, "synthetic": False}
BRAVE = "Applications/Brave Browser.app/Contents/MacOS/Brave Browser"


@contextmanager
def health_service(*responses):
    """Return successive health responses, repeating the final response if needed."""
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            status, body = responses[min(len(requests), len(responses)) - 1]
            if isinstance(body, dict):
                body = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as service:
        thread = Thread(target=service.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            yield service.server_port, requests
        finally:
            service.shutdown()
            thread.join(timeout=2)


@unittest.skipUnless(Path("/bin/bash").is_file(), "Dock launcher requires Bash")
class DockLauncherTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="dex-vox-dock-fixture-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.events = self.root / "events"
        contents = self.root / "Dex Vox.app/Contents"
        self.resources = contents / "Resources"
        self.resources.mkdir(parents=True)
        self.launch = contents / "MacOS/DexVox"
        self.launch.parent.mkdir()
        self.user_brave = self.home / BRAVE
        self.system_brave = self.root / "system" / BRAVE
        self.stubs = self.root / "boundaries"
        self.stubs.mkdir()

        shell = LAUNCHER.read_text(encoding="utf-8")
        # Tripwires are intentional: a path/entry point change must be reviewed
        # before running a test that might otherwise reach the actual host.
        for expected, replacement in {
            '"/' + BRAVE + '"': '"' + str(self.system_brave) + '"',
            "/usr/bin/osascript": '"' + str(self.stubs / "osascript") + '"',
            "/usr/bin/ssh": '"' + str(self.stubs / "ssh") + '"',
        }.items():
            self.assertEqual(shell.count(expected), 1, expected)
            shell = shell.replace(expected, replacement)
        # Keep the command-path substitutions scoped to precisely the known
        # launcher boundary names. Other launch tools are not fixture inputs.
        self.assertNotIn("/usr/bin/ssh", shell)
        self.assertNotIn("/usr/bin/osascript", shell)
        self.assertNotIn('"/' + BRAVE + '"', shell)
        self.executable(self.launch, shell)
        self.executable(self.user_brave, '#!/bin/bash\nprintf "brave|%s\\n" "$*" >>"$DEX_FIXTURE_EVENTS"\n')
        self.executable(self.stubs / "osascript",
                        '#!/bin/bash\ncat >/dev/null\nprintf "alert|%s\\n" "$2" >>"$DEX_FIXTURE_EVENTS"\n')
        self.executable(self.stubs / "ssh",
                        '#!/bin/bash\nprintf "ssh|%s\\n" "$*" >>"$DEX_FIXTURE_EVENTS"\n'
                        'exit "$DEX_FIXTURE_SSH_EXIT"\n')
        self.bash_env = self.root / "await-launch-children"
        self.bash_env.write_text("trap 'wait || :' EXIT\n")
        self.write_resource("server-build", BUILD)
        self.write_resource("ssh-host", "")

    @staticmethod
    def executable(path, contents):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8")
        path.chmod(0o700)

    def write_resource(self, name, value):
        (self.resources / name).write_text(f"{value}\n", encoding="utf-8")

    def launch_once(self, *flags, ssh_exit=1):
        self.events.unlink(missing_ok=True)
        result = subprocess.run(
            [str(self.launch), *flags],
            env={"HOME": str(self.home), "LANG": "C", "BASH_ENV": str(self.bash_env),
                 "DEX_FIXTURE_EVENTS": str(self.events), "DEX_FIXTURE_SSH_EXIT": str(ssh_exit)},
            check=False, capture_output=True, text=True, timeout=12,
        )
        events = self.events.read_text(encoding="utf-8").splitlines() if self.events.exists() else []
        return result, events

    def assert_rejected(self, flags, code, message):
        run, events = self.launch_once(*flags)
        self.assertEqual(run.returncode, code, run)
        self.assertEqual(run.stdout, "")
        if flags:
            self.assertIn(message, run.stderr)
            self.assertEqual(events, [])
        else:
            self.assertEqual(len(events), 1, events)
            self.assertTrue(events[0].startswith("alert|"), events)
            self.assertIn(message, events[0])

    def test_correct_health_opens_app_only_in_normal_mode(self):
        with health_service((200, HEALTH)) as (port, requests):
            self.write_resource("port", port)
            run, events = self.launch_once("--check")
            self.assertEqual(run.returncode, 0, run)
            self.assertEqual(run.stdout.strip(), f"Verified Dex Vox {BUILD} at http://127.0.0.1:{port}/")
            self.assertEqual(events, [])
            run, events = self.launch_once()
            self.assertEqual(run.returncode, 0, run)
            self.assertEqual(events, [f"brave|--app=http://127.0.0.1:{port}/"])
            self.assertEqual(requests, ["/api/health", "/api/health"])

    def test_mismatched_health_cannot_open_app_or_try_saved_host(self):
        self.write_resource("ssh-host", "fixture.invalid")
        for variant in (
            {**HEALTH, "build": "4" * 40}, {**HEALTH, "protocol": True},
            {**HEALTH, "protocol": 2}, {**HEALTH, "synthetic": True},
            {**HEALTH, "app": "Other app"}, b"not health JSON",
        ):
            for flags in ((), ("--check",)):
                with self.subTest(variant=variant, flags=flags), health_service((200, variant)) as (port, requests):
                    self.write_resource("port", port)
                    self.assert_rejected(flags, 2, "builds don’t match")
                    self.assertEqual(requests, ["/api/health"])

    def test_missing_brave_and_invalid_release_identity_stop_before_http(self):
        with health_service((200, HEALTH)) as (port, requests):
            self.write_resource("port", port)
            self.user_brave.unlink()
            for flags in ((), ("--check",)):
                with self.subTest(reason="missing Brave", flags=flags):
                    self.assert_rejected(flags, 1, "Brave Browser is not installed")
            self.executable(self.system_brave, '#!/bin/bash\nexit 0\n')
            self.write_resource("server-build", "not-a-release")
            self.assert_rejected((), 1, "no valid release identity")
            self.assert_rejected(("--check",), 1, "no valid release identity")
            (self.resources / "server-build").write_bytes(BUILD.encode()+b"\x00\n")
            for flags in ((), ("--check",)):
                with self.subTest(reason="binary release identity", flags=flags):
                    self.assert_rejected(flags, 1, "no valid release identity")
            self.assertEqual(requests, [])

    def test_missing_host_resource_or_no_saved_host_never_launches(self):
        with socket.socket() as refused:
            refused.bind(("127.0.0.1", 0))  # reserve port without accepting connections
            self.write_resource("port", refused.getsockname()[1])
            for flags in ((), ("--check",)):
                with self.subTest(flags=flags):
                    self.assert_rejected(flags, 1, "local Dex Vox service is not running")
    def test_missing_resources_self_diagnose_before_network_or_app(self):
        with health_service((200, HEALTH)) as (port, requests):
            self.write_resource("port", port)
            for name, diagnostic in (
                ("server-build", "no valid release identity"),
                ("port", "no valid service port"),
                ("ssh-host", "missing its saved connection settings"),
            ):
                resource = self.resources / name
                saved = resource.read_bytes()
                resource.unlink()
                for flags in ((), ("--check",)):
                    with self.subTest(resource=name, flags=flags):
                        self.assert_rejected(flags, 1, diagnostic)
                resource.write_bytes(saved)
            self.resources.rename(self.resources.with_name("MissingResources"))
            for flags in ((), ("--check",)):
                with self.subTest(reason="missing Resources directory", flags=flags):
                    self.assert_rejected(flags, 1, "missing its settings folder")
            self.assertEqual(requests, [])

    def test_inert_http_peer_times_out_without_opening_app(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(7)
            self.write_resource("port", listener.getsockname()[1])
            connected = Event()
            release = Event()

            def hold_open():
                try:
                    peer, _ = listener.accept()
                except OSError:
                    return
                with peer:
                    connected.set()
                    release.wait(7)

            peer = Thread(target=hold_open)
            peer.start()
            try:
                self.assert_rejected(("--check",), 1, "local Dex Vox service is not running")
                self.assertTrue(connected.is_set(), "the launcher never reached the silent listener")
            finally:
                release.set()
                peer.join(timeout=8)

    def test_invalid_port_cannot_launch(self):
        with health_service((200, HEALTH)) as (port, requests):
            self.write_resource("ssh-host", "valid-alias")
            for invalid in ("not-a-port", 0, 65536, f"{port}/", f"{port}\n{port}"):
                self.write_resource("port", invalid)
                for flags in ((), ("--check",)):
                    with self.subTest(invalid=invalid, flags=flags):
                        self.assert_rejected(flags, 1, "no valid service port")
            self.write_resource("port", port)
            self.write_resource("ssh-host", "invalid metadata with spaces")
            for flags in ((), ("--check",)):
                with self.subTest(reason="malformed saved host", flags=flags):
                    self.assert_rejected(flags, 1, "no valid saved connection alias")
            self.assertEqual(requests, [])

    def test_saved_forward_requires_verified_health_before_success(self):
        self.write_resource("ssh-host", "fixture.invalid")
        for second, ssh_exit, code, diagnostic, attempts in (
            ((200, HEALTH), 0, 0, "Verified Dex Vox", 2),
            ((200, HEALTH), 1, 0, "Verified Dex Vox", 3),
            ((503, b"offline"), 0, 1, "host answered", 2),
            ((503, b"offline"), 1, 1, "saved SSH connection", 2),
            ((200, {**HEALTH, "build": "4" * 40}), 0, 2, "builds don’t match", 2),
        ):
            with self.subTest(second=second, ssh_exit=ssh_exit), health_service(
                (503, b"offline"), second,
            ) as (port, requests):
                self.write_resource("port", port)
                run, events = self.launch_once("--check", ssh_exit=ssh_exit)
                self.assertEqual(run.returncode, code, run)
                self.assertIn(diagnostic, run.stdout if code == 0 else run.stderr)
                self.assertEqual(len(events), 1, events)
                self.assertTrue(events[0].startswith("ssh|"), events)
                self.assertIn("BatchMode=yes", events[0])
                self.assertIn("StrictHostKeyChecking=yes", events[0])
                self.assertIn(f"127.0.0.1:{port}:127.0.0.1:{port} fixture.invalid", events[0])
                self.assertEqual(requests, ["/api/health"] * attempts)
