"""Single-purpose Linux process boundary for Catalog's real Docker context check."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from catalog_owned_process import execute


def operation(arguments):
    if arguments == ["context", "show"]:
        return "show"
    if (len(arguments) == 3 and arguments[:2] == ["context", "inspect"]
            and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", arguments[2])):
        return "inspect"
    if len(arguments) == 9:
        folder = Path(arguments[-1]).parent
        source, dest = folder / "input", folder / "output"
        manifest = source / "Dockerfile"
        expected = ["build", "--network=none", "--no-cache", "--progress=quiet",
                    "--output", f"type=local,dest={dest}", "--file", str(manifest), str(source)]
        if (arguments == expected and folder.parent == ROOT / "TestResults/catalog-context"
                and re.fullmatch("[0-9a-f]{32}", folder.name) and source.resolve(strict=True) == source
                and not dest.exists() and not dest.is_symlink()
                and not manifest.is_symlink() and manifest.read_bytes() == b"FROM scratch\nCOPY . /context/\n"
                and not (source / ".dockerignore").is_symlink()
                and (source / ".dockerignore").read_bytes() == (ROOT / ".dockerignore").read_bytes()):
            return "build"
    raise ValueError("Unexpected context operation")


def remove_buildx_state(state, fd):
    def check_directory():
        if not os.path.samestat(os.fstat(fd), state.lstat()):
            raise RuntimeError("Buildx directory changed")

    # Use the held directory for every entry. Never follow a replacement.
    check_directory()
    with os.scandir(fd) as entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                shutil.rmtree(entry.name, dir_fd=fd)
            else:
                os.unlink(entry.name, dir_fd=fd)
    check_directory()
    state.rmdir()
    try:
        state.lstat()
    except FileNotFoundError:
        return
    raise RuntimeError("Buildx directory still present")


@contextmanager
def buildx_state(receipt):
    """Keep Buildx client files out of the ambient Docker config. No daemon cache is managed here."""
    if receipt["operation"] != "build":
        yield
        return
    if not shutil.rmtree.avoids_symlink_attacks:
        raise RuntimeError("Descriptor-based cleanup unavailable")

    # A sibling, outside both the COPY input and the test's recursive cleanup.
    state = Path(tempfile.mkdtemp(prefix="catalog-buildx-", dir=ROOT / "TestResults"))
    fd = os.open(state, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        original = os.fstat(fd)
        if original.st_uid != os.geteuid() or original.st_mode & 0o077 or os.listdir(fd):
            raise RuntimeError("Unexpected Buildx directory")
        os.environ["BUILDX_CONFIG"] = str(state)
        try:
            yield
        finally:
            del os.environ["BUILDX_CONFIG"]
            if "launcher" in receipt and not receipt["exitConfirmed"]:
                raise RuntimeError("Unsettled Buildx command")
            remove_buildx_state(state, fd)
    finally:
        os.close(fd)


def supervise(parent, nonce, *arguments):
    if not re.fullmatch("[0-9a-f]{32}", nonce) or parent != str(os.getppid()) or os.getppid() == 1:
        raise ValueError("Invalid test invocation")
    rejected = False

    def cancel(_signal, _frame):
        # Do not interrupt Popen before its PID has been retained.
        nonlocal rejected
        rejected = True

    def cancelled():
        return rejected or parent != str(os.getppid())

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, cancel)

    folder = ROOT / "runner-results"
    if os.environ.get("VSTestResultsDirectory") != str(folder):
        folder = ROOT / "TestResults"
    if folder.resolve() != folder:
        raise ValueError("Unexpected results directory")
    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / ("catalog-context-process-" + nonce + ".json")
    receipt = {"operation": operation(list(arguments)), "success": False, "exitConfirmed": False}
    # A cancelled or unresolved command must leave a failed or incomplete proof.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as log:
        try:
            if (any(os.environ.get(key) for key in ("BUILDX_BUILDER", "BUILDKIT_HOST", "BUILDX_CONFIG"))
                    or os.environ.get("DOCKER_BUILDKIT", "1") != "1"
                    or os.environ.get("DOCKER_HOST", "") not in ("", "unix:///run/docker.sock",
                                                                 "unix:///var/run/docker.sock")):
                raise ValueError("External or non-BuildKit context refused")
            os.environ["DOCKER_BUILDKIT"] = "1"
            with buildx_state(receipt):
                # Reserve four seconds for pidfd cleanup inside the existing 60-second limit.
                status, stdout, _ = execute(["docker", *arguments], 53, receipt,
                                             limit=16384, cancelled=cancelled)
            if status or cancelled():
                raise RuntimeError("Context command failed")
            receipt["success"] = True
        finally:
            json.dump(receipt, log, separators=(",", ":"))
    sys.stdout.buffer.write(stdout)


if __name__ == "__main__":
    try:
        supervise(*sys.argv[1:])
    except Exception as error:
        # Never copy Docker diagnostics, context configuration or environment values.
        print("Catalog context command failed (" + type(error).__name__ + ")", file=sys.stderr)
        raise SystemExit(1)
