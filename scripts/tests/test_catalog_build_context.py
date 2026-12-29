"""Exercise the Catalog Docker command boundary using only isolated local fixtures."""
from pathlib import Path
import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(sys.platform == "linux", "Linux command supervisor")
class ContextProcessTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.command = self.root / "scripts/catalog_build_context.py"
        for path in ("scripts/catalog_build_context.py", "scripts/catalog_owned_process.py"):
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            (self.root / path).write_bytes((ROOT / path).read_bytes())
        self.directory = self.root / "runner-results"
        self.proof = self.directory / ("catalog-context-process-" + "a" * 32 + ".json")
        self.cli = self.root / "docker"

    def run_fixture(self, code, *args, **environment):
        self.cli.write_text(f"#!{sys.executable}\nimport os, signal, sys\n{code}\n")
        self.cli.chmod(0o700)
        return subprocess.run(
            [sys.executable, "-I", "-B", "-S", self.command, str(os.getpid()), "a" * 32, *args],
            env={"PATH": str(self.root), "VSTestResultsDirectory": str(self.directory), **environment},
            capture_output=True, text=True, timeout=12)

    def test_abandoned_plugin_refuses_a_successful_context_command(self):
        process = self.run_fixture("""
if not os.fork():
    signal.alarm(5)
    for fd in (1, 2):
        os.dup2(os.open(os.devnull, os.O_WRONLY), fd)
    signal.pause()
print("synthetic")
""", "context", "show")
        self.assertNotEqual(0, process.returncode)
        self.assertEqual("", process.stdout)
        row = json.loads(self.proof.read_text())
        self.assertTrue(row["exitConfirmed"])
        self.assertFalse(row["success"])
        self.assertEqual(0, row["launcher"]["exit"])
        child, = row["adopted"]
        self.assertGreater(child["startTicks"], 0)
        self.assertEqual(["SIGTERM"], child["signals"])
        self.assertLess(child["exit"], 0)

    def assert_group_settled(self, layout):
        process = self.run_fixture("""
launcher = os.getpid()
read, write = os.pipe()
for i in range(9):
    pid = os.fork()
    if pid:
        if os.environ["LAYOUT"] == "nested" or i == 8:
            break
    else:
        signal.alarm(8)
        if i == 0 or os.environ["LAYOUT"] == "siblings":
            os.close(read)
            os.close(1)
            os.close(2)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        os.write(write, f"{os.getpid()} ".encode())
        if os.environ["LAYOUT"] == "siblings":
            break
os.close(write)
if os.getpid() != launcher:
    signal.pause()
    os._exit(1)
with os.fdopen(read) as ready, open(sys.argv[0] + ".pids", "w") as record:
    record.write(ready.read())
print("synthetic")
""", "context", "show", LAYOUT=layout)
        self.assertNotEqual(0, process.returncode)
        self.assertEqual("", process.stdout)
        expected = set(map(int, self.cli.with_suffix(".pids").read_text().split()))
        self.assertEqual(9, len(expected))
        row = json.loads(self.proof.read_text())
        self.assertFalse(row["success"])
        self.assertEqual(0, row["launcher"]["exit"])
        self.assertTrue(row["exitConfirmed"])
        self.assertEqual(9, len(row["adopted"]))
        self.assertEqual(expected, {child["pid"] for child in row["adopted"]})
        for child in row["adopted"]:
            self.assertGreater(child["startTicks"], 0)
            self.assertEqual(["SIGTERM", "SIGKILL"], child["signals"])
            self.assertEqual(-signal.SIGKILL, child["exit"])

    def test_shutdown_grace_is_shared_by_abandoned_siblings(self):
        self.assert_group_settled("siblings")

    def test_shutdown_grace_is_shared_by_newly_adopted_generations(self):
        self.assert_group_settled("nested")

    def test_cancellation_retains_exact_command_exit_and_redacts_output(self):
        process = self.run_fixture("""
print("synthetic", flush=True)
signal.alarm(5)
os.kill(os.getppid(), signal.SIGTERM)
signal.pause()
""", "context", "show")
        self.assertNotEqual(0, process.returncode)
        self.assertNotIn("synthetic", process.stdout + process.stderr + self.proof.read_text())
        row = json.loads(self.proof.read_text())
        self.assertTrue(row["exitConfirmed"])
        self.assertFalse(row["success"])
        self.assertEqual(["SIGTERM"], row["launcher"]["signals"])
        self.assertLess(row["launcher"]["exit"], 0)

    def test_context_export_keeps_the_real_build_arguments_and_refuses_replacement(self):
        folder = self.root / "TestResults/catalog-context" / ("b" * 32)
        source = folder / "input"
        source.mkdir(parents=True)
        (source / "Dockerfile").write_bytes(b"FROM scratch\nCOPY . /context/\n")
        for directory in (source, self.root):
            (directory / ".dockerignore").write_bytes(b"**/obj\n")
        args = ["build", "--network=none", "--no-cache", "--progress=quiet", "--output",
                f"type=local,dest={folder / 'output'}", "--file", str(source / "Dockerfile"), str(source)]
        process = self.run_fixture("import json; print(json.dumps(sys.argv[1:]))", *args)
        self.assertEqual(0, process.returncode)
        self.assertEqual(args, json.loads(process.stdout))
        self.assertTrue(json.loads(self.proof.read_text())["success"])
        self.assertEqual(0o600, self.proof.stat().st_mode & 0o777)
        original = self.proof.read_bytes()
        retry = self.run_fixture("print('unexpected')", *args)
        self.assertNotEqual(0, retry.returncode)
        self.assertEqual(original, self.proof.read_bytes())
        self.assertEqual("", retry.stdout)

    def test_external_builder_is_refused_before_command(self):
        result = self.run_fixture("print('unexpected')", "context", "show", BUILDX_BUILDER="foreign")
        self.assertNotEqual(0, result.returncode)
        self.assertEqual("", result.stdout)
        row = json.loads(self.proof.read_text())
        self.assertNotIn("launcher", row)
        self.assertFalse(row["success"])


if __name__ == "__main__":
    unittest.main()
