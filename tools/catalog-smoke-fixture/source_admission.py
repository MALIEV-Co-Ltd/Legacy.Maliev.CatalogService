"""Check the exact clean Catalog CI source and its tracked startup harness."""
from pathlib import Path
from subprocess import run
import re
import sys

WORKFLOW = ".github/workflows/catalog-container-build.yml"
CONTROL = ("scripts/tests/test_catalog_smoke_custody.py", "scripts/catalog_owned_process.py")
TOOLS = frozenset("tools/catalog-smoke-fixture/" + name for name in (
    "CatalogSmokeFixture.csproj", "Program.cs", "capture_fixture.sql",
    "drift_observer.py", "fixture_snapshot.py", "run_container_pair.sh",
    "smoke_custody.py",
    "setup_reader.sql", "source_admission.py", "startup_failure_probe.py", "verify_reader.sql",
))
PIN = re.compile(r"[0-9a-f]{40}\Z")

def validate_checkout(repo, head):
    def git(*args):
        return run(["git", *args], cwd=repo, check=True, text=True, capture_output=True).stdout
    if not PIN.fullmatch(head) or git("rev-parse", "HEAD").strip() != head:
        raise ValueError("unexpected exact checkout")
    if git("status", "--porcelain", "--untracked-files=all").strip():
        raise ValueError("working tree is not clean")
    tree = {}
    for record in git("ls-tree", "-r", "-z", head, "--", WORKFLOW, *CONTROL, "tools/catalog-smoke-fixture").split("\0"):
        if record:
            meta, name = record.split("\t",1)
            tree[name] = meta.split()[0]
    if set(tree) != {WORKFLOW, *CONTROL, *TOOLS} or any(mode not in ("100644","100755") for mode in tree.values()):
        raise ValueError("startup harness must contain exactly the expected ordinary tracked files")

if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Require exact candidate commit")
    validate_checkout(Path.cwd(), sys.argv[1])
    print("Exact Catalog checkout and tracked startup harness verified")
