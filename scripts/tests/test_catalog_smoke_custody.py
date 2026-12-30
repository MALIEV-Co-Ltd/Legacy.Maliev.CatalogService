"""Offline resource behavior of the existing Catalog startup proof."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/catalog-container-build.yml"


def startup_script():
    # Exercise the production shell stanza directly with a closed executable inventory.
    marker = "      - name: Build actual Dockerfile and inspect .NET runtime without publication"
    stanza = WORKFLOW.read_text().split(marker)[1].split("      - name:", 1)[0]
    return "\n".join(s[10:] for s in stanza.split("        run: |\n", 1)[1].splitlines())


class StartupOwnershipTests(unittest.TestCase):
    def test_failed_build_does_not_remove_a_tag_the_job_never_acquired(self):
        with tempfile.TemporaryDirectory() as temp:
            private = Path(temp)
            (private / "python3").symlink_to(sys.executable)
            for name, command in {
                "git": 'print("a" * 40)',
                "docker": """
from pathlib import Path
import sys
args = sys.argv[1:]
with (Path(__file__).parent / "calls").open("a") as events:
    events.write(json.dumps(args) + "\\n")
if args[0] == "build":
    print("withheld diagnostic", file=sys.stderr)
    sys.exit(17)
if "inspect" in args:
    print("Error response from daemon: No such image: " + args[-1], file=sys.stderr)
    sys.exit(1)
""",
            }.items():
                executable = private / name
                executable.write_text(f"#!{sys.executable}\nimport json\n{command}\n")
                executable.chmod(0o700)
            result = subprocess.run(
                ["/bin/bash", "-c", startup_script()], cwd=ROOT, capture_output=True, timeout=20,
                env={"PATH": temp, "RUNNER_TEMP": temp, "SOURCE_HEAD": "a" * 40,
                     "DEFAULTS_REF": "a" * 40, "CONTRACTS_REF": "a" * 40,
                     "GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1"},
            )
            calls = [json.loads(row) for row in (private / "calls").read_text().splitlines()]
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(1, sum(args[0] == "build" for args in calls), result.stderr)
            self.assertFalse([args for args in calls if "rm" in args or "prune" in args])
            self.assertIn(b"Catalog image build failed (Docker exit 17)", result.stderr)
            self.assertNotIn(b"withheld diagnostic", result.stdout + result.stderr)

    def build(self, *, interrupt=False):
        with tempfile.TemporaryDirectory() as temp:
            private = Path(temp)
            for name in ("bash", "basename", "chmod", "dirname", "grep", "mktemp", "timeout"):
                (private / name).symlink_to("/usr/bin/" + name)
            (private / "python3").symlink_to(sys.executable)
            for name, command in {
                "git": 'print("a" * 40)',
                "rm": """
for path in (Path(s) for s in args if not s.startswith("-")):
    if not path.resolve().is_relative_to(root) or path.resolve() == root:
        raise ValueError("Boundary violation")
""",
                "dotnet": """
if args[0] == "--version":
    print("11.0.101")
else:
    directory = Path(args[args.index("--output") + 1])
    if not directory.resolve().is_relative_to(root):
        raise ValueError("Outside fixture")
    directory.mkdir(exist_ok=True)
    assembly = directory / "CatalogSmokeFixture.dll"
    assembly.touch()
    localized = directory / "th"
    localized.mkdir()
    (root / "publication").write_text(json.dumps([
        path.stat().st_mode & 0o777 for path in (directory, assembly, localized)]))
""",
                "docker": """
with (root / "calls").open("a") as events:
    events.write(json.dumps(args) + "\\n")
stamp = root / "owner"
identity = "sha256:" + "b" * 64
instance = root / "runtime"
if args[0] == "build":
    label = args[args.index("--label")+1].split("=")[1] if "--label" in args else "unowned"
    stamp.write_text(label)
    if os.environ.get("INTERRUPT") == "yes":
        # Signal only the specific isolated parent shell, after the fake image exists.
        shell = int(os.environ["SHELL_UNDER_TEST"])
        if os.getsid(shell) != shell or os.getsid(0) != shell:
            raise RuntimeError("Unexpected workflow process")
        os.kill(shell, signal.SIGTERM)
elif args[0] == "pull":
    sys.exit(18)
elif args[0] == "create":
    instance.touch()
    print("c" * 64)
elif args[0] == "start":
    print("Microsoft.AspNetCore.App 11.0.1 [synthetic]")
elif args[0] == "wait":
    print("0")
elif args[:2] == ["container", "rm"]:
    instance.unlink()
elif args[:2] == ["image", "rm"]:
    stamp.unlink()
elif "inspect" in args:
    if not stamp.exists() or "postgres" in args[-1] or (args[0] == "container" and not instance.exists()):
        print("Error response from daemon: No such " + args[0] + ": " + args[-1], file=sys.stderr)
        sys.exit(1)
    template = args[args.index("--format") + 1]
    if args[0] == "container":
        if "HostConfig" in template:
            for item in [identity, "none", False, None, None, False, None, []]:
                print(json.dumps(item))
        else:
            print("c" * 64, stamp.read_text())
    elif "Entrypoint" in template:
        print('["dotnet","Legacy.Maliev.CatalogService.Api.dll"]')
    elif "Config.Cmd" in template:
        print("null")
    elif "Labels" in template:
        print(identity, stamp.read_text())
    elif "Config.User" in template:
        print(1654)
    else:
        print(identity)
elif args[0] == "run":
    if "--list-runtimes" not in args:
        raise ValueError("Unexpected startup")
    print("Microsoft.AspNetCore.App 11.0.1 [synthetic]")
""",
            }.items():
                executable = private / name
                executable.write_text(
                    f"#!{sys.executable}\nfrom pathlib import Path\nimport json, os, signal, sys\n"
                    "root=Path(__file__).parent\nargs=sys.argv[1:]\n" + command + "\n")
                executable.chmod(0o700)
            result = subprocess.run(
                ["/bin/bash", "-c", "export SHELL_UNDER_TEST=$$\n" + startup_script()],
                cwd=ROOT, capture_output=True, timeout=20, start_new_session=True,
                env={"PATH": temp, "TMPDIR": temp, "RUNNER_TEMP": temp, "CI": "true",
                     "INTERRUPT": "yes" if interrupt else "no",
                     "GITHUB_EVENT_NAME": "pull_request", "SOURCE_HEAD": "a" * 40,
                     "DEFAULTS_REF": "a" * 40, "CONTRACTS_REF": "a" * 40,
                     "GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1"},
            )
            calls = [json.loads(row) for row in (private / "calls").read_text().splitlines()]
            publication = private / "publication"
            return result, calls, json.loads(publication.read_text()) if publication.exists() else None

    def assert_owned_image_removed(self, calls):
        self.assertEqual([["image", "rm", "--no-prune", "sha256:" + "b" * 64]],
                         [args for args in calls if args[:2] == ["image", "rm"]])

    def test_failed_postgres_pull_preserves_uncreated_healthy_and_drift_cases(self):
        result, calls, _ = self.build()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(1, sum(args[0] == "pull" for args in calls), result.stderr)
        self.assertEqual([["container", "rm", "--force", "c" * 64]],
                         [args for args in calls if "rm" in args and args[0] != "image"])
        self.assert_owned_image_removed(calls)

    def test_published_fixture_is_readable_by_the_non_root_image_user(self):
        result, _, permissions = self.build()
        self.assertEqual([0o755, 0o644, 0o755], permissions, result.stderr)

    def test_termination_after_build_releases_only_the_owned_image(self):
        result, calls, _ = self.build(interrupt=True)
        self.assertEqual(143, result.returncode, result.stderr)
        self.assertFalse([a for a in calls if a[0] in ("pull", "create") or "prune" in a])
        self.assertFalse([a for a in calls if "rm" in a and a[0] != "image"])
        self.assert_owned_image_removed(calls)

    def test_cleanup_signal_does_not_block_an_independent_owned_network(self):
        for action in ("inspect", "rm"):
            for final in (False, True):
                with self.subTest(action=action, final=final), tempfile.TemporaryDirectory() as temp:
                    root = Path(temp)
                    client = root / "docker"
                    client.write_text(f"#!{sys.executable}\n" + """
from pathlib import Path
import os, signal, sys
root = Path(__file__).parent
owner = "catalog-smoke-" + os.environ["CATALOG_PROOF_NONCE"]
kind, action, *args = sys.argv[1:]
if kind != "network":
    raise ValueError("Unexpected command")
(role, identity), = [(role, code * 64) for role, code in (("healthy", "a"), ("drift", "b"))
                     if args[-1] in (owner + "-" + role, code * 64)]
marker = root / role
if role == "drift" and action == os.environ.get("INTERRUPT"):
    # Signal only this test's dedicated cleanup manager.
    parent = os.getppid()
    if parent <= 1 or os.getsid(0) != parent:
        raise ValueError("Unexpected parent")
    signal.alarm(5)
    os.kill(parent, signal.SIGTERM)
    signal.pause()
elif action == "create":
    marker.touch(exist_ok=False)
    print(identity)
elif action == "inspect":
    if not marker.exists():
        print("Error response from daemon: No such network: " + args[-1], file=sys.stderr)
        sys.exit(1)
    print(identity, owner)
elif action == "rm" and args == [identity]:
    marker.unlink()
else:
    raise ValueError("Unexpected operation")
""")
                    client.chmod(0o700)
                    env = {"PATH": temp, "RUNNER_TEMP": temp, "GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1",
                           "SOURCE_HEAD": "a" * 40, "DEFAULTS_REF": "a" * 40, "CONTRACTS_REF": "a" * 40}

                    def manage(*args, check=True):
                        return subprocess.run([sys.executable, "-I", "-B", str(TOOL / "smoke_custody.py"), *args],
                                              env=env, capture_output=True, text=True, check=check, timeout=12,
                                              start_new_session=True)

                    nonce = env["CATALOG_PROOF_NONCE"] = manage("init").stdout.strip()
                    manage("healthy")
                    manage("drift")
                    env["INTERRUPT"] = action
                    result = manage("cleanup", *(["--final"] if final else []), check=False)
                    self.assertEqual(1, result.returncode)
                    record = json.loads((root / ("catalog-smoke-" + nonce) / "receipt.json").read_bytes())
                    self.assertTrue(all(c["exitConfirmed"] for c in record["commands"]))
                    self.assertEqual([["SIGTERM"]], [c["launcher"]["signals"] for c in record["commands"]
                                                    if c["launcher"]["signals"]])
                    self.assertEqual(action == "rm", record["entries"]["drift"].get("removing", False))
                    self.assertTrue((root / "drift").exists())
                    self.assertEqual(["drift"], record["unresolved"])
                    self.assertFalse((root / "healthy").exists())
                    self.assertTrue(record["entries"]["healthy"]["absent"])

    def test_finished_workflow_refuses_the_next_pull_but_allows_final_cleanup(self):
        manage, = [line for line in startup_script().splitlines() if line.startswith("manage()")]
        for substitution in ("$(manage init)", "$(manage init; :)"):
            with self.subTest(substitution=substitution), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                (root / "python3").symlink_to(sys.executable)
                client = root / "docker"
                client.write_text(f"#!{sys.executable}\n" + """
from pathlib import Path
import os, sys
root = Path(__file__).parent
marker = root / "healthy"
owner = "catalog-smoke-" + os.environ["CATALOG_PROOF_NONCE"]
kind, operation, *args = sys.argv[1:]
identity = "a" * 64
if kind == "pull":
    (root / "pulled").touch()
    sys.exit(17)
if kind != "network" or args[-1] not in (owner + "-healthy", identity):
    raise ValueError("Unexpected operation")
if operation == "create":
    marker.touch(exist_ok=False)
    print(identity)
elif operation == "inspect":
    if not marker.exists():
        print("Error response from daemon: No such network: " + args[-1], file=sys.stderr)
        sys.exit(1)
    print(identity, owner)
elif operation == "rm" and args == [identity]:
    marker.unlink()
else:
    raise ValueError("Unexpected operation")
""")
                client.chmod(0o700)
                env = {"PATH": temp, "RUNNER_TEMP": temp, "GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1",
                       "SOURCE_HEAD": "a" * 40, "DEFAULTS_REF": "b" * 40, "CONTRACTS_REF": "c" * 40}

                def run(script, *, check=True):
                    return subprocess.run(["/bin/bash", "-e", "-c", manage + "\n" + script],
                                          cwd=ROOT, env=env, capture_output=True, text=True, check=check, timeout=12)

                # A trailing builtin keeps the substitution shell alive until init returns.
                setup = f'CATALOG_PROOF_NONCE="{substitution}"\nexport CATALOG_PROOF_NONCE\n'
                nonce = env["CATALOG_PROOF_NONCE"] = run(
                    setup + 'net="$(manage healthy)"\nprintf %s "$CATALOG_PROOF_NONCE"').stdout
                receipt = root / ("catalog-smoke-" + nonce) / "receipt.json"
                before = receipt.read_bytes()
                self.assertTrue((root / "healthy").exists())
                late = run('pg_image="$(manage postgres)"', check=False)
                self.assertNotEqual(0, late.returncode)
                self.assertFalse((root / "pulled").exists())
                self.assertEqual(before, receipt.read_bytes())
                run("manage cleanup --final")
                self.assertFalse((root / "healthy").exists())
                self.assertEqual([], json.loads(receipt.read_bytes())["unresolved"])

    def test_launcher_exit_during_create_preserves_uncertainty_and_allows_final_recovery(self):
        for mode in ("direct", "nested"):
            with self.subTest(mode=mode):
                self.check_launcher_exit(mode)

    def check_launcher_exit(self, mode):
        # The outer test process does not adopt children. Only the private monitor does.
        monitor = """
import ctypes, json, os, subprocess, sys, time
from pathlib import Path
if ctypes.CDLL(None).prctl(36, 1, 0, 0, 0):
    raise RuntimeError("Cannot adopt the test manager")
root = Path(os.environ["RUNNER_TEMP"])
command = [sys.executable, "-I", "-B", sys.argv[1]]
launcher = os.fork()
if not launcher:
    child = [*command, "drift"]
    if sys.argv[2] == "nested":
        child = ["/bin/bash", "-e", "-c", 'net="$("$@")"', "pair", *child]
    proc = subprocess.Popen(child, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    (root / "pid").write_text(str(proc.pid))
    until = time.monotonic() + 5
    while not (root / "drift").exists():
        if time.monotonic() >= until:
            os._exit(2)
        time.sleep(0.01)
    os._exit(37)
status = os.waitstatus_to_exitcode(os.waitpid(launcher, 0)[1])
manager = int((root / "pid").read_text())
try:
    final = subprocess.run([*command, "cleanup", "--final"], capture_output=True, timeout=10)
finally:
    (root / "release").touch()
    outcome = os.waitstatus_to_exitcode(os.waitpid(manager, 0)[1])
print(json.dumps([status, outcome, final.returncode]))
"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            client = root / "docker"
            client.write_text(f"#!{sys.executable}\n" + """
import os, signal, sys, time
from pathlib import Path
root = Path(__file__).parent
owner = "catalog-smoke-" + os.environ["CATALOG_PROOF_NONCE"]
kind, operation, *args = sys.argv[1:]
if kind != "network":
    raise ValueError("Unexpected command")
(role, identity), = [(r, c * 64) for r, c in (("healthy", "a"), ("drift", "b"))
                     if args[-1] in (owner + "-" + r, c * 64)]
marker = root / role
if operation == "create":
    if role == "drift":
        # Keep the lock held through the start of the independent final pass.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.alarm(8)
    marker.touch(exist_ok=False)
    while role == "drift" and not (root / "release").exists():
        time.sleep(0.01)
    print(identity)
elif operation == "inspect":
    if not marker.exists():
        print("Error response from daemon: No such network: " + args[-1], file=sys.stderr)
        sys.exit(1)
    print(identity, owner)
elif operation == "rm" and args == [identity]:
    marker.unlink()
else:
    raise ValueError("Unexpected command")
""")
            client.chmod(0o700)
            env = {"PATH": temp, "RUNNER_TEMP": temp, "GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1",
                   "SOURCE_HEAD": "a" * 40, "DEFAULTS_REF": "b" * 40, "CONTRACTS_REF": "c" * 40}
            program = str(TOOL / "smoke_custody.py")

            def run(*args):
                return subprocess.run([sys.executable, "-I", "-B", *args], env=env, check=True,
                                      timeout=22, capture_output=True, text=True, start_new_session=True).stdout

            nonce = env["CATALOG_PROOF_NONCE"] = run(program, "init").strip()
            run(program, "healthy")
            self.assertEqual([37, 1, 1], json.loads(run("-c", monitor, program, mode)))
            record = json.loads((root / ("catalog-smoke-" + nonce) / "receipt.json").read_bytes())
            self.assertTrue(all(c["exitConfirmed"] for c in record["commands"]))
            interrupted, = [c["launcher"] for c in record["commands"] if c["launcher"]["signals"]]
            self.assertEqual(["SIGTERM", "SIGKILL"], interrupted["signals"])
            self.assertLess(interrupted["exit"], 0)
            self.assertEqual({"settled": False}, record["entries"]["drift"])
            self.assertEqual(["drift"], record["unresolved"])
            self.assertTrue((root / "drift").exists())
            self.assertTrue(record["entries"]["healthy"]["absent"])
            self.assertFalse((root / "healthy").exists())

    def test_final_lock_wait_cannot_restart_recovery_or_admit_a_late_waiter(self):
        # Use a real held directory lock and a local clock in a private action process.
        monitor = """
import fcntl, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import smoke_custody as custody
lock = os.open(sys.argv[2], os.O_DIRECTORY)
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

class Clock:
    now = 0

    def monotonic(self):
        return self.now

    def sleep(self, delay):
        self.now = int(sys.argv[3])
        fcntl.flock(lock, fcntl.LOCK_UN)

def inspect(command, timeout, receipt, **kwargs):
    # The first inspection consumes all remaining recovery time.
    receipt["exitConfirmed"] = True
    custody.time.now = 70
    return 1, b"", b"Error response from daemon: No such network: " + command[-1].encode()

custody.time = Clock()
custody.execute = inspect
custody.main("cleanup", "--final")
"""
        for wait in (4, 6):
            with self.subTest(wait=wait), tempfile.TemporaryDirectory() as temp:
                env = {"PATH": temp, "RUNNER_TEMP": temp, "GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1",
                       "SOURCE_HEAD": "a" * 40, "DEFAULTS_REF": "b" * 40, "CONTRACTS_REF": "c" * 40}
                command = [sys.executable, "-I", "-B"]
                nonce = env["CATALOG_PROOF_NONCE"] = subprocess.check_output(
                    [*command, TOOL / "smoke_custody.py", "init"], env=env, text=True, timeout=5).strip()
                folder = Path(temp) / ("catalog-smoke-" + nonce)
                receipt = folder / "receipt.json"
                initial = json.loads(receipt.read_bytes())
                initial["entries"]["healthy"] = {"identity": "a" * 64, "settled": True}
                receipt.write_text(json.dumps(initial))
                result = subprocess.run([*command, "-c", monitor, TOOL, folder, str(wait)],
                                        env=env, capture_output=True, timeout=5)
                self.assertEqual(1, result.returncode, result.stderr)
                record = json.loads(receipt.read_bytes())
                if wait == 4:
                    self.assertEqual([{"exitConfirmed": True}], record["commands"])
                    self.assertEqual(["healthy"], record["unresolved"])
                else:
                    self.assertIn(b"BlockingIOError", result.stderr)
                    self.assertEqual(initial, record)
                    self.assertTrue((folder / "private").is_dir())


TOOL = ROOT / "tools/catalog-smoke-fixture"
sys.path.insert(0, str(TOOL))


class ProcessTests(unittest.TestCase):
    def observe(self, code, *, timeout=3, discard=False):
        # Keep subreaper ownership local to a dedicated helper, including in tests.
        helper = """
import json, sys
sys.path.insert(0, sys.argv[1])
import catalog_owned_process as owned_process
log = {}
try:
    status, out, err = owned_process.execute(
        [sys.executable, "-I", "-c", sys.argv[2]], float(sys.argv[3]), log, bool(int(sys.argv[4])))
    log.update(status=status, output=out.decode(), error=err.decode())
except Exception as error:
    log.update(cause=type(error).__name__)
log["pending"] = owned_process.children()
print(json.dumps(log))
"""
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", helper, str(ROOT / "scripts"), code, str(timeout), str(int(discard))],
            check=True, capture_output=True, text=True, timeout=12, env={"LANG": "C.UTF-8"})
        row = json.loads(result.stdout)
        self.assertTrue(row["exitConfirmed"])
        self.assertEqual([], row["pending"])
        return row

    def test_normal_exit_and_separate_streams(self):
        row = self.observe('import sys; print("out"); print("err", file=sys.stderr); sys.exit(5)')
        self.assertEqual((5, "out\n", "err\n"), (row["status"], row["output"], row["error"]))
        self.assertEqual([], row["adopted"])
        self.assertGreater(row["launcher"]["startTicks"], 0)

    def test_command_timeout_retains_exit_proof(self):
        row = self.observe("import signal; signal.alarm(6); signal.pause()", timeout=0.3)
        self.assertEqual("TimeoutError", row["cause"])
        self.assertEqual(["SIGTERM"], row["launcher"]["signals"])
        self.assertLess(row["launcher"]["exit"], 0)
        self.assertGreater(row["launcher"]["startTicks"], 0)

    def test_output_limit_does_not_leak_diagnostics(self):
        row = self.observe("print('withheld' * 10000)")
        self.assertEqual("ValueError", row["cause"])
        self.assertNotIn("withheld", json.dumps(row))

    def test_abandoned_helper_is_reaped_and_a_clean_launcher_is_rejected(self):
        row = self.observe("import signal, os\nif not os.fork(): signal.alarm(6); signal.pause()", discard=True)
        self.assertEqual("RuntimeError", row["cause"])
        self.assertEqual(0, row["launcher"]["exit"])
        adopted, = row["adopted"]
        self.assertNotEqual(row["launcher"]["pid"], adopted["pid"])
        self.assertEqual(["SIGTERM"], adopted["signals"])
        self.assertLess(adopted["exit"], 0)


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        import smoke_custody as custody
        self.custody = custody
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        root = Path(self.directory)
        self.record = {"invocation": {"SOURCE_HEAD": "e" * 40}, "directories": {}, "commands": [], "entries": {}}
        for name in ("fixture", "private"):
            (root / name).mkdir()
            self.record["directories"][name] = custody.directory_id(root / name)
        self.proof = custody.Proof(root, self.record, lambda: None)
        self.proof.docker = self.command
        self.calls = []
        self.rows = {}
        self.sticky = None
        self.pull_failure = False
        self.boundary = ["sha256:" + "c" * 64, "a" * 64, False, None, None, False, None, []]

    def own(self, role, digest):
        if role == "postgres":
            self.record["postgres"] = digest
        else:
            self.record["entries"][role] = {"identity": digest, "settled": True}
        self.rows[self.proof.name(role)] = [digest, self.proof.folder.name]

    def command(self, *args, **kwargs):
        self.calls.append(args)
        if args == ("pull", self.custody.POSTGRES):
            if self.pull_failure:
                raise RuntimeError("Pull failed")
            self.rows[args[1]] = [self.boundary[0], ""]
            return ""
        if args[1] == "inspect":
            if "HostConfig" in args[-2]:
                return "\n".join(json.dumps(value) for value in self.boundary)
            for name, row in self.rows.items():
                if args[-1] in (name, row[0]):
                    return row[0] if name == self.custody.POSTGRES else " ".join(row)
            return None
        if args[1] == "rm":
            name, = [n for n, row in self.rows.items() if args[-1] in (n, row[0])]
            if self.sticky != name:
                del self.rows[name]
            return ""
        raise AssertionError("Unexpected invocation")

    def test_failed_removal_does_not_hide_other_cleanup_and_recheck_is_idempotent(self):
        self.own("healthy", "a" * 64)
        self.own("drift", "b" * 64)
        self.sticky = self.proof.name("drift")
        with self.assertRaises(ValueError):
            self.proof.cleanup()
        self.assertEqual(["drift"], self.record["unresolved"])
        self.assertEqual([self.sticky], list(self.rows))
        self.sticky = None
        self.proof.cleanup()
        self.proof.cleanup()
        self.assertFalse(self.record["unresolved"])
        self.assertFalse(self.rows)
        self.assertEqual(["b" * 64, "a" * 64, "b" * 64],
                         [cmd[-1] for cmd in self.calls if cmd[1] == "rm"])

    def test_replaced_container_or_network_is_preserved(self):
        self.own("healthy", "a" * 64)
        self.own("healthy-api", "b" * 64)
        self.rows[self.proof.name("healthy")][0] = "d" * 64
        self.rows[self.proof.name("healthy-api")][1] = "other"
        with self.assertRaises(ValueError):
            self.proof.cleanup()
        self.assertEqual(["healthy-api", "healthy"], self.record["unresolved"])
        self.assertFalse(any(cmd[1] == "rm" for cmd in self.calls))

    def test_preloaded_postgres_uses_the_pulled_identity_without_owning_the_image(self):
        tag = self.custody.POSTGRES
        self.rows[tag] = ["sha256:" + "d" * 64, ""]
        self.assertEqual(self.boundary[0], self.proof.acquire("postgres", []))
        self.assertEqual(self.boundary[0], self.proof.retained("postgres"))
        with self.assertRaises(ValueError):
            self.proof.acquire("postgres", [])
        self.assertEqual(1, self.calls.count(("pull", tag)))
        self.assertNotIn("postgres", self.record["entries"])
        self.rows[tag][0] = "sha256:" + "e" * 64
        with self.assertRaises(ValueError):
            self.proof.retained("postgres")
        self.proof.cleanup()
        self.assertEqual("sha256:" + "e" * 64, self.rows[tag][0])
        self.assertFalse(any("rm" in args for args in self.calls))

    def test_failed_postgres_pull_does_not_adopt_a_cached_image(self):
        tag = self.custody.POSTGRES
        cached = "sha256:" + "d" * 64
        self.rows[tag] = [cached, ""]
        self.pull_failure = True
        with self.assertRaisesRegex(RuntimeError, "Pull failed"):
            self.proof.acquire("postgres", [])
        with self.assertRaises(ValueError):
            self.proof.acquire("postgres", [])
        with self.assertRaises(ValueError):
            self.proof.retained("postgres")
        self.proof.cleanup()
        self.assertEqual(1, self.calls.count(("pull", tag)))
        self.assertFalse(self.record["entries"])
        self.assertEqual(cached, self.rows[tag][0])
        self.assertFalse(any("rm" in args for args in self.calls))

    def test_existing_invocation_names_still_block_creation_and_removal(self):
        for role, digest in (("image", self.boundary[0]), ("healthy", "a" * 64), ("healthy-db", "b" * 64)):
            self.rows[self.proof.name(role)] = [digest, self.proof.folder.name]
            with self.assertRaisesRegex(ValueError, "Preserve existing resource"):
                self.proof.acquire(role, [])
        self.proof.cleanup()
        self.assertFalse(self.record["entries"])
        self.assertEqual(3, len(self.rows))
        self.assertTrue(all(args[1] == "inspect" for args in self.calls))

    def test_a_shared_postgres_image_never_grants_removal_rights(self):
        self.own("postgres", self.boundary[0])
        self.proof.cleanup()
        self.assertEqual(self.boundary[0], self.proof.retained("postgres"))
        self.assertFalse(any("rm" in args for args in self.calls))

    def test_replacement_directory_is_preserved(self):
        source = self.proof.folder / "private"
        source.rename(self.proof.folder / "prior")
        source.mkdir()
        marker = source / "foreign"
        marker.touch()
        with self.assertRaises(ValueError):
            self.proof.cleanup()
        self.assertTrue(marker.is_file())
        self.assertEqual(["private"], self.record["unresolved"])

    def test_unsettled_start_and_an_unobserved_create_never_authorize_removal(self):
        self.own("healthy-db", "b" * 64)
        self.record["entries"]["healthy-db"]["starting"] = True
        self.record["entries"]["image"] = {"settled": False}
        with self.assertRaises(ValueError):
            self.proof.cleanup()
        self.assertEqual(["image", "healthy-db"], self.record["unresolved"])
        self.assertFalse(self.calls)

    def test_cancelled_removal_cannot_be_settled_by_absence_alone(self):
        self.record["entries"]["healthy"] = {"identity": "d" * 64, "settled": True, "removing": True}
        with self.assertRaises(ValueError):
            self.proof.cleanup()
        self.assertEqual(["healthy"], self.record["unresolved"])
        self.assertFalse(self.calls)

    def test_unconfirmed_process_prevents_custody_claim(self):
        self.record["commands"].append({"exitConfirmed": False})
        with self.assertRaises(ValueError):
            self.proof.cleanup()
        self.assertIn("process", self.record["unresolved"])

    def test_database_requires_exact_tmpfs_and_image(self):
        self.own("postgres", self.boundary[0])
        self.own("healthy", self.boundary[1])
        self.own("healthy-db", "b" * 64)
        with self.assertRaises(ValueError):
            self.proof.check_container("healthy-db")
        self.boundary[6] = {"/var/lib/postgresql": "nodev,nosuid,size=512m"}
        self.assertEqual("b" * 64, self.proof.check_container("healthy-db"))
        self.boundary[7] = [{"Type": "volume", "Destination": "/var/lib/postgresql"}]
        with self.assertRaises(ValueError):
            self.proof.check_container("healthy-db")

    def test_fixture_requires_an_exact_read_only_bind(self):
        self.own("image", self.boundary[0])
        self.own("healthy", self.boundary[1])
        self.own("healthy-seed", "b" * 64)
        bind = {"Type": "bind", "Source": str(self.proof.folder / "fixture"),
                "Destination": "/fixture", "RW": False}
        self.boundary[7] = [bind]
        self.assertEqual("b" * 64, self.proof.check_container("healthy-seed"))
        for name, value in [("Type", "volume"), ("Source", "/other"), ("Destination", "/other"), ("RW", True)]:
            self.boundary[7] = [dict(bind, **{name: value})]
            with self.subTest(field=name), self.assertRaises(ValueError):
                self.proof.check_container("healthy-seed")
        self.boundary[7] = [bind]
        folder = self.proof.folder / "fixture"
        folder.rename(folder.with_suffix(".prior"))
        folder.mkdir()
        with self.assertRaises(ValueError):
            self.proof.check_container("healthy-seed")

    def test_unexpected_privilege_port_publication_or_network_blocks_api(self):
        self.own("image", self.boundary[0])
        self.own("drift", self.boundary[1])
        self.own("drift-api", "b" * 64)
        self.assertEqual("b" * 64, self.proof.check_container("drift-api"))
        for key, violation in [(0, "another"), (1, "public"), (2, True), (3, ["invalid"]),
                               (4, {"published": True}), (5, True), (7, ["unexpected"])]:
            prior = self.boundary[key]
            self.boundary[key] = violation
            with self.subTest(index=key), self.assertRaises(ValueError):
                self.proof.start("drift-api")
            self.boundary[key] = prior
        self.assertFalse(any(cmd[0] == "start" for cmd in self.calls))
