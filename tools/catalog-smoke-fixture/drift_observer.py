"""Sample the runner-local drift container until exit; fail closed on ambiguous state."""
import argparse
import ipaddress
import json
import socket
import subprocess
import time

PORT = 8080

def observe_drift(inspection, connect, sleeper, clock, expected_image, bound=45):
    """Require one exact observed container and inspect its terminal exit code."""
    deadline = clock() + bound
    cid = None
    sampled = False
    while clock() < deadline:
        obj = inspection()
        identity = obj.get("Id")
        if not isinstance(identity, str) or len(identity) != 64 or any(c not in "0123456789abcdef" for c in identity):
            return "invalid_container_id"
        if cid is not None and cid != identity:
            return "container_changed"
        cid = identity
        if obj.get("Image") != expected_image:
            return "wrong_image"
        cfg = obj.get("Config", {})
        if cfg.get("Entrypoint") != ["dotnet", "Legacy.Maliev.CatalogService.Api.dll"] or cfg.get("Cmd") not in (None, []):
            return "command_overridden"
        if not str(cfg.get("User", "")).isdecimal() or int(cfg["User"]) <= 0:
            return "root_or_unproven_user"
        state = obj.get("State", {})
        if state.get("Status") == "exited":
            if state.get("OOMKilled") is not False or state.get("Error") != "":
                return "runtime_failed"
            code = state.get("ExitCode")
            if type(code) is not int or code != 1:
                return "wrong_exit"
            return "sampled_no_listener_exit_1" if sampled else "exited_before_sampling"
        if state.get("Status") != "running":
            return "unexpected_state"
        endpoints = list(obj.get("NetworkSettings", {}).get("Networks", {}).values())
        if len(endpoints) != 1:
            return "unexpected_network_count"
        try:
            addr = ipaddress.IPv4Address(endpoints[0].get("IPAddress", ""))
        except ipaddress.AddressValueError:
            return "unexpected_address"
        if not addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_unspecified:
            return "unexpected_address"
        if connect(str(addr), PORT):
            return "listener_observed"
        sampled = True
        sleeper(.08)
    return "deadline"

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("container")
    parser.add_argument("image")
    args = parser.parse_args()

    def inspect():
        data = subprocess.run(["docker", "inspect", "--type=container", args.container],
                              text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              check=True, timeout=4)
        return json.loads(data.stdout)[0]

    def connect(addr, port):
        try:
            with socket.create_connection((addr, port), .08):
                return True
        except (ConnectionRefusedError, TimeoutError):
            return False

    result = observe_drift(inspect, connect, time.sleep, time.monotonic, args.image)
    if result != "sampled_no_listener_exit_1":
        raise SystemExit("Drift process gate failed: " + result)

if __name__ == "__main__":
    main()
