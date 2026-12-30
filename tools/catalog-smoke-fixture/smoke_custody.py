"""Lifecycle of the existing read-only Catalog startup proof on a disposable runner."""
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import stat
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from catalog_owned_process import execute

cancellations = 0
LABEL = "com.maliev.catalog.startup"
POSTGRES = "postgres:18.1-bookworm"
CASES = ("healthy", "drift")
KINDS = {"image": "image", "runtime": "container", "postgres": "image"}
for case in CASES:
    KINDS[case] = "network"
    for suffix in ("db", "seed", "api"):
        KINDS[case + "-" + suffix] = "container"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def identity(kind, value):
    prefix = "sha256:" if kind == "image" else ""
    return isinstance(value, str) and re.fullmatch(prefix + "[a-f0-9]{64}", value)


def directory_id(folder):
    stat = folder.lstat()
    require(folder.is_dir() and not folder.is_symlink() and not folder.is_mount()
            and stat.st_uid == os.getuid(), "Foreign directory")
    return [stat.st_dev, stat.st_ino]


def save(path, value):
    pending = path.with_suffix("." + secrets.token_hex(12) + ".pending")
    with pending.open("x") as output:
        json.dump(value, output)
        output.flush()
        os.fsync(output.fileno())
    os.replace(pending, path)


def launcher_chain():
    # In the paired startup script an inner Bash can outlive the workflow shell.
    # Observe only our direct parent's link to its caller, never a process group.
    parent = os.getppid()
    fields = Path(f"/proc/{parent}/stat").read_bytes().rsplit(b") ", 1)[1].split()
    return parent, int(fields[1])


def caller_start(pid):
    fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b") ", 1)[1].split()
    require(fields[0] not in (b"Z", b"X", b"x"), "Workflow launcher exited")
    return int(fields[19])


def init_caller():
    # The workflow captures init in a command substitution. Bash may keep
    # one intermediate shell sharing our pipe writer until init returns.
    parent, caller = launcher_chain()
    output = os.fstat(1)
    # A namespace's PID 1 has no caller to select, even with piped output.
    if (caller > 0 and stat.S_ISFIFO(output.st_mode) and
            os.path.samestat(output, os.stat(f"/proc/{parent}/fd/1"))):
        parent = caller
    return [parent, caller_start(parent)]


def caller_alive(record):
    pid, start = record["caller"]
    require(type(pid) is int and pid > 0 and type(start) is int, "Invalid workflow launcher")
    return caller_start(pid) == start


class Proof:
    def __init__(self, folder, record, persist, *, launcher=None):
        self.folder = folder
        self.record = record
        self.persist = persist
        self.launcher = launcher
        self.deadline = None
        self.prior_cancellations = 0

    def cancelled(self):
        # Only acquisition and startup depend on their original parent. Cleanup
        # remains responsible for every independent role after an interruption.
        return (cancellations != self.prior_cancellations or
                (self.launcher is not None and
                 (launcher_chain() != self.launcher or not caller_alive(self.record))))

    def docker(self, *args, missing=False, timeout=20):
        if self.deadline is not None:
            timeout = min(timeout, self.deadline - time.monotonic())
            require(timeout > 0, "Recovery time exhausted")
        receipt = {}
        self.record["commands"].append(receipt)
        try:
            building = args[0] == "build"
            code, output, diagnostic = execute(
                ["docker", *args], timeout, receipt, discard=args[0] == "pull",
                limit=8 * 1024 * 1024 if building else 65536,
                cancelled=self.cancelled)
        except Exception as failure:
            if building:
                print(f"Catalog image build interrupted ({type(failure).__name__})", file=sys.stderr)
            raise
        finally:
            self.persist()
        if building:
            # Retain only actual base-image digest lines for the existing CI proof.
            for line in (output + b"\n" + diagnostic).splitlines():
                if re.fullmatch(rb"#[0-9]+ (?:\[[a-z]+ +[0-9]+/[0-9]+\] FROM |resolve )"
                                rb"mcr\.microsoft\.com/dotnet/(?:aspnet|sdk):11\.0@sha256:[a-f0-9]{64}"
                                rb"(?: (?:[0-9.]+s )?done)?", line):
                    print(line.decode("ascii"), file=sys.stderr)
            if code == 0:
                return ""
            print(f"Catalog image build failed (Docker exit {code})", file=sys.stderr)
        if code == 0:
            return output.decode("ascii").strip()
        if missing and code == 1 and output.strip() in (b"", b"[]"):
            kind, _, *rest = args
            target = rest[-1]
            known = {f"Error response from daemon: No such {kind}: {target}",
                     f"Error: No such {kind}: {target}", f"Error: No such object: {target}"}
            if kind == "network":
                known.add(f"Error response from daemon: network {target} not found")
            if diagnostic.decode("ascii").strip() in known:
                return None
        raise RuntimeError("Docker command refused")

    def name(self, role):
        if role == "image":
            return "catalog-ab:" + self.record["invocation"]["SOURCE_HEAD"] + "-" + self.folder.name
        if role == "postgres":
            return POSTGRES
        return self.folder.name + "-" + role

    def inspect(self, role, by_id=None):
        kind = KINDS[role]
        template = "{{.Id}}"
        if role != "postgres":
            labels = ".Labels" if kind == "network" else ".Config.Labels"
            template += ' {{index ' + labels + ' "' + LABEL + '"}}'
        row = self.docker(kind, "inspect", "--format", template, by_id or self.name(role), missing=True)
        if row is None:
            return None
        fields = row.split()
        labels = [] if role == "postgres" else [self.folder.name]
        require(fields and fields[1:] == labels and identity(kind, fields[0]), "Unowned resource")
        return fields[0]

    def retained(self, role):
        if role == "postgres":
            value = self.record["postgres"]
            require(identity("image", value) and self.inspect(role) == value, "Postgres image changed")
            return value
        entry = self.record["entries"][role]
        value = entry["identity"]
        require(entry["settled"] is True and not entry.get("absent") and identity(KINDS[role], value)
                and self.inspect(role) == value, "Owned identity changed")
        return value

    def check_container(self, role):
        container = self.retained(role)
        fields = ("Image", "HostConfig.NetworkMode", "HostConfig.Privileged", "HostConfig.Binds",
                  "HostConfig.PortBindings", "HostConfig.PublishAllPorts", "HostConfig.Tmpfs", "Mounts")
        template = "\n".join("{{json ." + key + "}}" for key in fields)
        raw = self.docker("container", "inspect", "--format", template, container)
        image, network, privileged, binds, ports, publish, tmpfs, mounts = map(json.loads, raw.splitlines())
        case, _, suffix = role.partition("-")
        expected_network = "none" if role == "runtime" else self.retained(case)
        require(network == expected_network and not ports and not binds and publish is False
                and privileged is False, "Container boundary changed")
        require(image == self.retained("postgres" if suffix == "db" else "image"), "Image changed")
        if suffix == "seed":
            bind, = mounts
            fixture = self.folder / "fixture"
            require(not tmpfs and bind["Type"] == "bind" and bind["Source"] == str(fixture)
                    and directory_id(fixture) == self.record["directories"]["fixture"]
                    and bind["Destination"] == "/fixture" and bind["RW"] is False, "Foreign fixture mount")
        elif suffix == "db":
            target = "/var/lib/postgresql"
            require(tmpfs == {target: "nodev,nosuid,size=512m"} and
                    all(m["Type"] == "tmpfs" and m["Destination"] == target for m in mounts or []),
                    "Unexpected database volume")
        else:
            require(not tmpfs and not mounts, "Unexpected mount")
        return container

    def start(self, role):
        # Inspect before starting even the short-lived runtime and seeding helpers.
        current = self.check_container(role)
        transient = role == "runtime" or role.endswith("-seed")
        entry = self.record["entries"][role]
        require("starting" not in entry, "Repeated container start")
        entry["starting"] = True
        self.persist()
        if transient:
            output = self.docker("start", "--attach", current, timeout=90)
        else:
            self.docker("start", current)
        entry["starting"] = False
        self.persist()
        if transient:
            require(self.docker("wait", current) == "0", "Container execution failed")
            self.release(role)
            return output
        return current

    def acquire(self, role, args):
        if role == "postgres":
            # Refresh the shared tag even on a warm runner. Record one pull attempt
            # outside the owned entries so cleanup can never remove this image.
            require("postgres" not in self.record, "Repeated Postgres pull")
            self.record["postgres"] = None
            self.persist()
            self.docker("pull", POSTGRES, timeout=90)
            current = self.inspect(role)
            require(current, "Missing Postgres image")
            self.record["postgres"] = current
            self.persist()
            return current

        kind = KINDS[role]
        require(role not in self.record["entries"] and self.inspect(role) is None,
                "Preserve existing resource")
        label = ["--label", LABEL + "=" + self.folder.name]
        if role == "image":
            command = ["build", "--pull", "--progress=plain", *label, "--file", "Legacy.Maliev.CatalogService.Api/Dockerfile",
                       "--tag", self.name(role), "."]
        elif kind == "network":
            command = ["network", "create", "--internal", *label, self.name(role)]
        else:
            case, _, suffix = role.partition("-")
            if case in CASES:
                index = args.index("--network") + 1
                require(args[index] == self.retained(case), "Network identity changed")
            image = self.retained("postgres" if suffix == "db" else "image")
            require(args.count(image) == 1, "Unexpected image")
            command = ["create", "--pull=never", "--name", self.name(role), *label, *args]
        entry = self.record["entries"][role] = {"settled": False}
        self.persist()
        output = self.docker(*command, timeout=480 if role == "image" else 90)
        current = self.inspect(role)
        require(current and (kind == "image" or output == current), "Identity mismatch")
        entry.update(identity=current, settled=True)
        self.persist()
        if kind == "container" and not role.endswith("-api"):
            return self.start(role)
        return current

    def release(self, role):
        require(role != "postgres", "Shared image")
        kind = KINDS[role]
        entry = self.record["entries"][role]
        require(entry["settled"] is True and not entry.get("starting") and not entry.get("removing"),
                "Unsettled daemon intent")
        expected = entry["identity"]
        require(identity(kind, expected), "Invalid identity")
        current = self.inspect(role)
        if current is not None:
            require(not entry.get("absent") and expected == current, "Preserve replaced resource")
            options = {"image": ["--no-prune"], "network": [], "container": ["--force"]}
            require(self.inspect(role, expected) == expected, "Object identity changed")
            entry["removing"] = True
            self.persist()
            self.docker(kind, "rm", *options[kind], expected)
            entry["removing"] = False
            self.persist()
            require(self.inspect(role) is None, "Removal unconfirmed")
        require(self.inspect(role, expected) is None, "Renamed resource")
        entry["absent"] = True
        self.persist()

    def cleanup(self, *, final=False, started=None):
        self.deadline = (time.monotonic() if started is None else started) + 70
        errors = []
        for role in reversed(self.record["entries"]):
            # A signal interrupts the current release. Give the next role its
            # own checks within the same deadline, keeping the failed exit.
            self.prior_cancellations = cancellations
            try:
                self.release(role)
            except Exception:
                errors.append(role)
        # The final Actions step rechecks the daemon independently of the shell trap.
        # Keep the isolated CLI state until that last inspection.
        directories = ["private", "fixture"]
        if final:
            directories.extend(("client", "buildx"))
        for name in directories:
            try:
                folder = self.folder / name
                if name == "fixture":
                    require(not any(k.endswith("-seed") for k in errors), "Unsettled fixture mount")
                if folder.exists() or folder.is_symlink():
                    require(shutil.rmtree.avoids_symlink_attacks
                            and directory_id(folder) == self.record["directories"][name], "Directory changed")
                    shutil.rmtree(folder)
            except Exception:
                errors.append(name)
        if not all(row.get("exitConfirmed") for row in self.record["commands"]):
            errors.append("process")
        self.record["unresolved"] = errors
        self.persist()
        require(not errors, "Recovery incomplete")


def main(action, *args):
    launcher = None if action in ("init", "cleanup") else launcher_chain()
    os.umask(0o077)
    keys = ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "SOURCE_HEAD", "DEFAULTS_REF", "CONTRACTS_REF")
    invocation = {k: os.environ[k] for k in keys}
    require(all(re.fullmatch("[1-9][0-9]{0,19}" if i < 2 else "[0-9a-f]{40}", invocation[k])
                for i, k in enumerate(keys)), "Invalid invocation")
    nonce = secrets.token_hex(16) if action == "init" else os.environ["CATALOG_PROOF_NONCE"]
    require(re.fullmatch("[a-f0-9]{32}", nonce), "Invalid identifier")
    folder = Path(os.environ["RUNNER_TEMP"]) / ("catalog-smoke-" + nonce)
    require(folder.is_absolute() and folder == folder.resolve(), "Invalid proof directory")
    for key in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH",
                "BUILDKIT_HOST", "BUILDX_BUILDER"):
        require(not os.environ.get(key), "External Docker context refused")
    path = folder / "receipt.json"
    if action == "init":
        caller = init_caller()
        folder.mkdir(mode=0o700)
        directories = {}
        for key in ("fixture", "private", "client", "buildx"):
            directory = folder / key
            directory.mkdir(mode=0o700)
            directories[key] = directory_id(directory)
        save(path, {"nonce": nonce, "invocation": invocation, "folder": directory_id(folder),
                    "directories": directories, "caller": caller, "entries": {}, "commands": [],
                    "scope": "local startup resources only"})
        print(nonce)
        return
    require(not path.is_symlink() and folder.stat().st_mode & 0o077 == 0, "Invalid proof ownership")
    lock = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW)
    # This dedicated action process retains the lock until exit.
    # The one final pass can race an orphan settling its current child.
    # Allow one cancellation poll and the supervisor's four-second settlement.
    # Never read the journal until the kernel grants the exclusive lock.
    started = time.monotonic() if action == "cleanup" and args == ("--final",) else None
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if started is None or (left := started + 5 - time.monotonic()) <= 0:
                raise
            time.sleep(min(0.05, left))
    # A descheduled waiter can wake after the cutoff, even if the lock is now free.
    if started is not None and time.monotonic() >= started + 5:
        raise BlockingIOError("Final recovery lock timeout")
    record = json.loads(path.read_bytes())
    require(record["nonce"] == nonce and record["invocation"] == invocation
            and record["folder"] == directory_id(folder), "Receipt identity mismatch")
    if launcher is not None:
        require(caller_alive(record), "Workflow launcher changed")
    for key in (("client", "buildx") if action == "cleanup" else record["directories"]):
        require(directory_id(folder / key) == record["directories"][key], "Working directory changed")
    os.environ.update(DOCKER_CONFIG=str(folder / "client"), BUILDX_CONFIG=str(folder / "buildx"))
    proof = Proof(folder, record, lambda: save(path, record), launcher=launcher)
    if action == "cleanup":
        require(args in ((), ("--final",)), "Unknown cleanup scope")
        try:
            proof.cleanup(final=bool(args), started=started)
        finally:
            print("Catalog startup cleanup", json.dumps({"owner": folder.name, "source": invocation["SOURCE_HEAD"],
                              "final": bool(args),
                              "scope": record["scope"],
                              "processCount": len(record["commands"]),
                              "absent": [k for k, row in record["entries"].items() if row.get("absent")],
                              "unresolved": record.get("unresolved", ["interrupted"])}))
    elif action == "start":
        role, = args
        require(role in ("healthy-api", "drift-api"), "Unexpected API")
        print(proof.start(role))
    else:
        print(proof.acquire(action, list(args)))


def cancel(_number, _frame):
    # Leave process settlement and journal updates to the interrupted command.
    global cancellations
    cancellations += 1


if __name__ == "__main__":
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, cancel)
    try:
        main(*sys.argv[1:])
        if cancellations:
            sys.exit(1)
    except (Exception, KeyboardInterrupt) as failure:
        # Never expose a fixture process's environment, arguments or diagnostic payload.
        print("Catalog resource operation failed (" + type(failure).__name__ + ")", file=sys.stderr)
        sys.exit(1)
