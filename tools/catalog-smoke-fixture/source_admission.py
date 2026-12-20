"""Admit only test-harness changes over the pinned Catalog #137 source."""
from pathlib import Path
from subprocess import run
import re
import sys

BASE = "4d0f91b8d7a3aa150deb0f4d396569251378c5ae"
WORKFLOW = ".github/workflows/catalog-container-build.yml"
TOOLS = frozenset("tools/catalog-smoke-fixture/" + name for name in (
    "CatalogSmokeFixture.csproj", "Program.cs", "capture_fixture.sql",
    "drift_observer.py", "fixture_snapshot.py", "run_container_pair.sh",
    "setup_reader.sql", "source_admission.py", "startup_failure_probe.py", "verify_reader.sql",
))
PIN = re.compile(r"[0-9a-f]{40}\Z")

def validate_delta(changes, tree):
    if changes != {WORKFLOW: "M", **dict.fromkeys(TOOLS, "A")}:
        raise ValueError("unexpected validation changes")
    if set(tree) != {WORKFLOW, *TOOLS} or any(mode not in ("100644","100755") for mode in tree.values()):
        raise ValueError("validation files must be ordinary tracked files")

def validate_checkout(repo, base, head):
    def git(*args):
        return run(["git", *args], cwd=repo, check=True, text=True, capture_output=True).stdout
    if not PIN.fullmatch(base) or not PIN.fullmatch(head) or git("rev-parse", "HEAD").strip() != head:
        raise ValueError("unexpected exact checkout")
    parent = git("show", "-s", "--format=%P", head).strip()
    for exact in ("02218c68b9b684b58ee6c41db559ba1264560e35", "b940fce66888bb67edb64821586beb0cd9fe9bfa"):
        if parent == exact:
            parent = git("show", "-s", "--format=%P", exact).strip()
    if parent != base:
        raise ValueError("validation history is not the exact Catalog draft lineage")
    if git("status", "--porcelain", "--untracked-files=no").strip():
        raise ValueError("tracked working tree is not clean")
    raw = git("diff", "--name-status", "--no-renames", "-z", base, head).split("\0")
    if raw[-1] != "" or len(raw)%2 != 1:
        raise ValueError("unexpected git delta")
    changes = dict((raw[j+1],raw[j]) for j in range(0,len(raw)-1,2))
    tree = {}
    for record in git("ls-tree", "-r", "-z", head, "--", *sorted({WORKFLOW,*TOOLS})).split("\0"):
        if record:
            meta, name = record.split("\t",1)
            tree[name] = meta.split()[0]
    validate_delta(changes, tree)

if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Require exact candidate commit")
    validate_checkout(Path.cwd(), BASE, sys.argv[1])
    print("Catalog image source unchanged; isolated startup harness admitted")
