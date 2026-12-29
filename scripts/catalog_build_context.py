"""Single-purpose Linux process boundary for Catalog's real Docker context check."""
import json
import os
from pathlib import Path
import re
import signal
import sys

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
