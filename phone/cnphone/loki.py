"""Ship watchdog events to the VPS Loki, surviving the outages they describe.

Events are appended to a spool file first. A flush sends the oldest batch with
the original timestamps and removes it only once Loki has it. Loki refuses
entries older than its limit with a 400; such a batch is dropped, because
keeping it would block everything behind it forever.
"""

import json
import urllib.error
import urllib.request

from . import config

BATCH = 200
MAX_SPOOL = 5000


def spool(event, path=None):
    path = path or config.LOKI_SPOOL
    with open(str(path), "a") as handle:
        handle.write(json.dumps(event, sort_keys=True) + "\n")


def _lines(path):
    try:
        with open(str(path)) as handle:
            return [line for line in handle.read().splitlines() if line.strip()]
    except OSError:
        return []


def _write(path, lines):
    with open(str(path), "w") as handle:
        handle.write("".join(line + "\n" for line in lines))


def payload(lines):
    """Group spooled events into Loki streams by level."""
    streams = {}
    for line in lines:
        try:
            event = json.loads(line)
            stamp = str(int(float(event["ts"]) * 1e9))
        except (ValueError, KeyError, TypeError):
            continue
        level = str(event.get("level", "info"))
        streams.setdefault(level, []).append([stamp, line])
    return {"streams": [
        {"stream": {"host": config.HOST_LABEL, "stack": "cn-phone", "job": "phone-watchdog", "level": level},
         "values": sorted(values)}
        for level, values in sorted(streams.items())
    ]}


def post(body, url=None, timeout=15):
    """Return the HTTP status, or None when Loki could not be reached."""
    request = urllib.request.Request(url or config.LOKI_URL, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            return resp.status
    except urllib.error.HTTPError as err:
        return err.code
    except (OSError, ValueError):
        return None


def flush(path=None, send=post):
    """Send one batch. Returns (lines still waiting, outcome)."""
    path = path or config.LOKI_SPOOL
    lines = _lines(path)
    if len(lines) > MAX_SPOOL:
        lines = lines[-MAX_SPOOL:]
        _write(path, lines)
    if not lines:
        return 0, "empty"
    batch = lines[:BATCH]
    body = payload(batch)
    if not body["streams"]:
        _write(path, lines[len(batch):])
        return len(lines) - len(batch), "dropped-unreadable"
    status = send(body)
    if status is not None and 200 <= status < 300:
        _write(path, lines[len(batch):])
        return len(lines) - len(batch), "sent"
    if status == 400:
        _write(path, lines[len(batch):])
        return len(lines) - len(batch), "dropped-rejected"
    return len(lines), "kept"
