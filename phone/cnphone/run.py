"""Running commands and small network checks, always bounded by a timeout.

stdin is closed on every command: `adb shell` otherwise reads whatever its
parent has on stdin, which is how a script fed over ssh loses its own tail.
"""

import socket
import subprocess
import time
import urllib.error
import urllib.request


def run(argv, timeout=20):
    """Return (exit code, stdout). 124 = timed out, 127 = command missing."""
    try:
        proc = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, ""
    except OSError:
        return 127, ""
    return proc.returncode, proc.stdout.decode("utf-8", "replace")


def adb_shell(script, timeout=25):
    return run(["phone-adb", "shell", script], timeout=timeout)


def adb_armed():
    """True when adbd listens on 5555 (a property Termux may read) and answers us."""
    rc, out = run(["getprop", "service.adb.tcp.port"], timeout=5)
    if rc != 0 or out.strip() != "5555":
        return False
    rc, out = run(["phone-adb", "get-state"], timeout=12)
    return rc == 0 and out.strip() == "device"


def http_check(url, timeout=10, ok=(200,)):
    """One complete GET. Returns (ok, seconds, status or None)."""
    started = time.monotonic()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            resp.read()
            status = resp.status
    except urllib.error.HTTPError as err:
        status = err.code
    except (OSError, ValueError):
        return False, time.monotonic() - started, None
    return status in ok, time.monotonic() - started, status


def reachable(url, timeout=10):
    """Any HTTP answer at all proves the internet path (404 from the VPS is fine)."""
    _ok, _seconds, status = http_check(url, timeout=timeout)
    return status is not None


def ssh_banner(port, timeout=5):
    """sshd answers with its banner and tolerates the client leaving after it."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            return sock.recv(16).startswith(b"SSH-")
    except OSError:
        return False


def download_speed(url, timeout=60):
    """Bytes per second of one download, or None when it failed."""
    started = time.monotonic()
    total = 0
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
    except (OSError, ValueError):
        return None
    elapsed = time.monotonic() - started
    return total / elapsed if total and elapsed > 0 else None
