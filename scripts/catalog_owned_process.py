"""Run one bounded command in a dedicated, single-threaded Linux helper."""
from contextlib import ExitStack
import ctypes
import os
from pathlib import Path
import selectors
import signal
import subprocess
import time

# Each helper runs in its own process. A subreaper inherits abandoned direct
# children of its workload without inspecting or signalling unrelated trees.
PR_SET_CHILD_SUBREAPER = 36
CHILDREN = Path("/proc/thread-self/children")


def children():
    try:
        ended = os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:
        return []
    if ended is not None:
        return [ended.si_pid]
    if CHILDREN.exists():
        direct = [int(value) for value in CHILDREN.read_text().split()]
    else:
        # Linux builds without CONFIG_CHECKPOINT_RESTORE omit /proc/.../children.
        # Ask only for immediate child PIDs, without names, arguments or environments.
        with subprocess.Popen(["/usr/bin/ps", "--ppid", str(os.getpid()), "-o", "pid="],
                              env={"LANG": "C"}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as query:
            try:
                rows, _ = query.communicate(timeout=0.5)
            except BaseException:
                query.kill()
                query.wait(timeout=0.5)
                raise
            if query.returncode:
                raise RuntimeError("Direct child observation failed")
            direct = [int(value) for value in rows.split() if int(value) != query.pid]
    if not direct:
        raise RuntimeError("Direct child identity unresolved")
    return direct


def remaining(deadline):
    budget = deadline - time.monotonic()
    if budget <= 0:
        raise TimeoutError("Command deadline reached")
    return budget


def identify_child(pid):
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()
    if int(fields[1]) != os.getpid():
        raise RuntimeError("Command is not a direct child")
    return int(fields[19])


def terminate_batch(rows, grace, deadline):
    # No child is reaped while we bind its identity and signal via pidfd.
    # Give all siblings a chance to stop before waiting for any one of them.
    with ExitStack() as fds, selectors.DefaultSelector() as live:
        for row in rows:
            remaining(deadline)
            pid = row["pid"]
            fd = os.pidfd_open(pid)
            fds.callback(os.close, fd)
            start = identify_child(pid)
            if row.setdefault("startTicks", start) != start:
                raise RuntimeError("Owned process identity changed")
            live.register(fd, selectors.EVENT_READ, row)

        for sig in (signal.SIGTERM, signal.SIGKILL):
            for key, _ in live.select(0):
                live.unregister(key.fd)
            for key in list(live.get_map().values()):
                remaining(deadline)
                try:
                    signal.pidfd_send_signal(key.fd, sig)
                except ProcessLookupError:
                    live.unregister(key.fd)
                else:
                    key.data["signals"].append(sig.name)

            # All generations share one TERM grace. For a late adoption allow
            # one short exit observation before escalation, within the deadline.
            until = deadline
            if sig == signal.SIGTERM:
                until = min(deadline, max(grace, time.monotonic() + 0.01))
            while live.get_map() and (wait := until - time.monotonic()) > 0:
                for key, _ in live.select(wait):
                    live.unregister(key.fd)
            if not live.get_map():
                return
        raise TimeoutError("Owned process exit unconfirmed")


def settle(process, log):
    start = time.monotonic()
    grace, deadline = start + 0.5, start + 4
    if process is not None:
        if process.poll() is None:
            terminate_batch([log["launcher"]], grace, deadline)
        log["launcher"]["exit"] = process.wait(timeout=remaining(deadline))
    # Only this dedicated helper's adopted children. No recursive tree kill,
    # process-group signalling, name matching or polling of external processes.
    while pending := children():
        batch = [{"pid": pid, "signals": []} for pid in pending]
        log["adopted"].extend(batch)
        terminate_batch(batch, grace, deadline)
        for row in batch:
            pid = row["pid"]
            # A pidfd can report exit before waitpid exposes the terminal
            # status to this parent, especially under an attached tracer.
            while True:
                child, status = os.waitpid(pid, os.WNOHANG)
                if child == pid:
                    break
                time.sleep(min(0.01, remaining(deadline)))
            row["exit"] = os.waitstatus_to_exitcode(status)
    log["exitConfirmed"] = True


def execute(command, timeout, log, discard=False, *, limit=65536, cancelled=None):
    if children() or not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
        raise RuntimeError("A dedicated Linux process helper is required")
    if ctypes.CDLL(None, use_errno=True).prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0):
        raise RuntimeError("Cannot retain child process ownership")
    deadline = time.monotonic() + timeout

    def budget():
        if cancelled is None:
            return remaining(deadline)
        if cancelled():
            raise InterruptedError("Command cancelled")
        return min(0.2, remaining(deadline))

    log.update(launcher={"signals": []}, adopted=[], exitConfirmed=False)
    process = None
    outputs = [bytearray(), bytearray()]
    pipes = subprocess.DEVNULL if discard else subprocess.PIPE
    try:
        budget()
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=pipes, stderr=pipes)
        log["launcher"]["pid"] = process.pid
        log["launcher"]["startTicks"] = identify_child(process.pid)
        if not discard:
            with selectors.DefaultSelector() as reader:
                for i, pipe in enumerate((process.stdout, process.stderr)):
                    reader.register(pipe, selectors.EVENT_READ, i)
                while reader.get_map():
                    for key, _ in reader.select(budget()):
                        block = os.read(key.fd, 4096)
                        if not block:
                            reader.unregister(key.fileobj)
                            continue
                        output = outputs[key.data]
                        if len(output) + len(block) > limit:
                            raise ValueError("Command output exceeded budget")
                        output.extend(block)
        while True:
            try:
                code = process.wait(timeout=budget())
                break
            except subprocess.TimeoutExpired:
                if cancelled is None:
                    raise
        if cancelled is not None and cancelled():
            raise InterruptedError("Command cancelled")
    finally:
        try:
            settle(process, log)
        finally:
            if process is not None and not discard:
                process.stdout.close()
                process.stderr.close()
    if log["adopted"]:
        raise RuntimeError("Process left abandoned children")
    return code, bytes(outputs[0]), bytes(outputs[1])
