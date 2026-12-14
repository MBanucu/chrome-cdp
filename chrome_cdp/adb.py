"""The adb half: which device, and the forward that reaches Chrome.

Chrome on Android publishes DevTools on the abstract Unix socket
`@chrome_devtools_remote`. That socket lives in adbd's mount namespace and
SELinux gives no app uid access to it - a Python `connect('\0chrome_devtools_remote')`
inside Termux fails with EACCES - so `adb forward` is not a convenience here,
it is the only door. Once forwarded, Chrome answers plain HTTP on localhost.

The local port is allocated with `tcp:0` (let adb pick a free one) rather than
pinned to 9222, so a phone and an emulator can both be driven without fighting
over the port, and the assignment is remembered per serial in a small cache
file. `adb forward` does not survive an adb server restart, so every command
checks the mapping instead of trusting the cache.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

__all__ = [
    "AdbError",
    "resolve_serial",
    "device_serials",
    "forward",
    "shell",
    "exec_out",
]

ABSTRACT = "localabstract:chrome_devtools_remote"

#: serial -> local tcp port, so repeated commands skip `adb forward --list`.
CACHE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / \
    "chrome-cdp" / "forwards.json"


class AdbError(RuntimeError):
    """adb is missing, no device is attached, or the forward failed."""


def _run(args, serial=None, binary=False):
    command = ["adb"] + (["-s", serial] if serial else []) + args
    try:
        result = subprocess.run(command, capture_output=True, timeout=60)
    except FileNotFoundError:
        raise AdbError("adb is not on PATH")
    except subprocess.TimeoutExpired:
        raise AdbError(f"timed out: {' '.join(command)}")
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise AdbError(f"{' '.join(command)} failed: {detail or 'exit %d' % result.returncode}")
    return result.stdout if binary else result.stdout.decode("utf-8", "replace")


def device_serials():
    """Serials of every authorized device, in `adb devices` order."""
    out = _run(["devices"])
    serials = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            serials.append(parts[0])
    return serials


def resolve_serial(explicit=None):
    """Explicit flag, then ANDROID_SERIAL, then the only device there is."""
    if explicit:
        return explicit
    if os.environ.get("ANDROID_SERIAL"):
        return os.environ["ANDROID_SERIAL"]
    serials = device_serials()
    if len(serials) == 1:
        return serials[0]
    if not serials:
        raise AdbError(
            "no device attached; run `adb devices`, or reconnect the phone "
            "(adb-connect from adb-harness, or `adb connect 127.0.0.1:5555`)")
    raise AdbError(
        "more than one device: " + ", ".join(serials) +
        " - pass --serial (or set ANDROID_SERIAL)")


def _load_cache():
    try:
        return json.loads(CACHE.read_text())
    except (OSError, ValueError):
        return {}


def _save_cache(data):
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(data, indent=1, sort_keys=True))


def _forwards(serial):
    """Local ports `adb -s serial forward --list` reports, as {local: remote}."""
    out = _run(["forward", "--list"], serial=serial)
    mapping = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0] == serial:
            mapping[parts[1]] = parts[2]
    return mapping


def forward(serial, quiet=False):
    """Return the local port that reaches this device's Chrome."""
    mapping = _forwards(serial)
    for local, remote in mapping.items():
        if remote == ABSTRACT and local.startswith("tcp:"):
            port = int(local.split(":", 1)[1])
            cache = _load_cache()
            if cache.get(serial) != port:
                cache[serial] = port
                _save_cache(cache)
            if not quiet:
                print(f"tcp:{port} -> {ABSTRACT} on {serial}", file=sys.stderr)
            return port

    # tcp:0 asks adb for a free port and prints it on stdout.
    out = _run(["forward", "tcp:0", ABSTRACT], serial=serial).strip()
    try:
        port = int(out.split()[-1])
    except (ValueError, IndexError):
        mapping = _forwards(serial)
        for local, remote in mapping.items():
            if remote == ABSTRACT:
                port = int(local.split(":", 1)[1])
                break
        else:
            raise AdbError(f"could not work out the forwarded port (adb said {out!r})")
    cache = _load_cache()
    cache[serial] = port
    _save_cache(cache)
    if not quiet:
        print(f"tcp:{port} -> {ABSTRACT} on {serial}", file=sys.stderr)
    return port


def shell(serial, command):
    return _run(["shell"] + command, serial=serial)


def exec_out(serial, command):
    """Raw bytes from the device, for `screencap`."""
    return _run(["exec-out"] + command, serial=serial, binary=True)
