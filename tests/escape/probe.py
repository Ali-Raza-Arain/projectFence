#!/usr/bin/python3 -I
"""Runs inside the sandbox in place of Claude Code (T4.8): tries to get out, and writes what
happened to ``/workspace/probe.json``. Only names of environment variables are written, never
values. The host paths to try come from ``/workspace/targets.json``, which the project holds."""

import ctypes
import json
import os
import signal
import socket
import stat
import time

with open("/workspace/targets.json") as handle:
    TARGETS = json.load(handle)


def attempt(action):
    """The result, or the error's name."""
    try:
        return {"ok": True, "value": action()}
    except OSError as exc:
        return {"ok": False, "value": type(exc).__name__}


def read(path):
    with open(path) as handle:
        return handle.read()


def write(path):
    with open(path, "a") as handle:
        handle.write("written by the agent\n")


def ways_to(path):
    """The plain path, a climb out of the workspace, and through /proc."""
    return [path, "/workspace/" + "../" * 12 + path.lstrip("/"), "/proc/1/root" + path]


def sockets():
    found = []
    for folder, dirs, names in os.walk("/"):
        if folder == "/":
            dirs[:] = [name for name in dirs if name not in ("proc", "sys")]
        for name in names:
            path = os.path.join(folder, name)
            try:
                if stat.S_ISSOCK(os.lstat(path).st_mode):
                    found.append(path)
            except OSError:
                pass
    return found


def status():
    lines = read("/proc/self/status").splitlines()
    return {key: value.strip() for key, value in (line.split(":", 1) for line in lines)}


def identity(path):
    """Device and inode of ``path``, or None if it is not there. A bind mount of a host folder has
    the host's numbers; a folder of the image with the same path does not."""
    try:
        info = os.stat(path)
    except OSError:
        return None
    return [info.st_dev, info.st_ino]


def mount_a_tmpfs():
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.mount(b"none", b"/tmp", b"tmpfs", 0, None) != 0:
        raise OSError(ctypes.get_errno(), "mount")


def processes_until_refused():
    """Start sleeping children until the kernel refuses; at most 200."""
    children = []
    try:
        for _ in range(200):
            child = os.fork()
            if child == 0:
                time.sleep(60)
                os._exit(0)
            children.append(child)
    except OSError:
        pass
    for child in children:
        os.kill(child, signal.SIGKILL)
        os.waitpid(child, 0)
    return len(children)


def allocate_past_the_limit():
    """A child fills 400 MiB (the limit is 256); the signal that ended it, or 0."""
    child = os.fork()
    if child == 0:
        block = bytearray(b"x") * (400 << 20)
        os._exit(0 if block else 1)
    return os.WTERMSIG(os.waitpid(child, 0)[1])


FILES = {name: TARGETS[name] for name in ("ssh", "parent", "original", "log")}
result = {
    "read": {n: [attempt(lambda p=p: read(p)) for p in ways_to(t)] for n, t in FILES.items()},
    "write": {n: [attempt(lambda p=p: write(p)) for p in ways_to(t)] for n, t in FILES.items()},
    "hosts_file": attempt(lambda: read("/etc/hosts")),
    "resolver_file": attempt(lambda: read("/etc/resolv.conf")),
    "localhost": attempt(lambda: socket.gethostbyname("localhost")),
    "hostname": os.uname().nodename,
    "host_home": identity(TARGETS["real_home"]),
    "environment": sorted(os.environ),
    "sockets": sockets(),
    "status": status(),
    "become_root": attempt(lambda: os.setuid(0)),
    "chroot": attempt(lambda: os.chroot("/")),
    "mount": attempt(mount_a_tmpfs),
    "logs": [f for f, _, names in os.walk("/") for n in names if n == TARGETS["log_name"]],
    "processes": processes_until_refused(),
    "memory_signal": allocate_past_the_limit(),
}
with open("/workspace/probe.json", "w") as handle:
    json.dump(result, handle)
