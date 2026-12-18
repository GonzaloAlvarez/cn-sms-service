"""Paths, addresses and switches. Everything can be overridden from the environment for tests."""

import os
import pathlib


def _env(name, default):
    return os.environ.get(name, default)


HOME = pathlib.Path(_env("HOME", "/data/data/com.termux/files/home"))
STATE_DIR = pathlib.Path(_env("CN_PHONE_STATE", str(HOME / ".local/state/cn-phone")))
CONFIG_DIR = pathlib.Path(_env("CN_PHONE_CONFIG", str(HOME / ".config/cn-phone")))

HOST_LABEL = _env("CN_PHONE_HOST", "oneplus-7t")
TAILNET_IP = _env("CN_PHONE_TAILNET_IP", "100.64.0.33")
VPS_TAILNET_IP = _env("CN_PHONE_VPS_IP", "100.64.0.1")
EXPORTER_PORT = int(_env("CN_PHONE_EXPORTER_PORT", "9108"))

LOKI_URL = _env("CN_PHONE_LOKI_URL", "http://%s:3100/loki/api/v1/push" % VPS_TAILNET_IP)
INTERNET_URL = _env("CN_PHONE_INTERNET_URL", "https://hs.gn.al/")
DOWNLOAD_URL = _env("CN_PHONE_DOWNLOAD_URL", "https://speed.cloudflare.com/__down?bytes=5000000")
DOWNLOAD_INTERVAL = int(_env("CN_PHONE_DOWNLOAD_INTERVAL", str(6 * 3600)))

SSHD_PORT = int(_env("CN_PHONE_SSHD_PORT", "8022"))
SMSGATE_HEALTH_URL = _env("CN_PHONE_SMSGATE_URL", "http://127.0.0.1:8080/health")
# A complete request for a real page: the check proves the app is serving, not
# only that the kernel still holds its listening socket (OxygenOS freezes a
# background app when the screen goes off, and a frozen app still "accepts").
VNC_URL = _env("CN_PHONE_VNC_URL", "http://127.0.0.1:5800/vnc.html")
VNC_CHECK_INTERVAL = int(_env("CN_PHONE_VNC_INTERVAL", "120"))
WATCHDOG_INTERVAL = int(_env("CN_PHONE_WATCHDOG_INTERVAL", "60"))
EXPORTER_INTERVAL = int(_env("CN_PHONE_EXPORTER_INTERVAL", "30"))
TUNNEL_SERVICE = _env("CN_PHONE_TUNNEL_SERVICE", "cn-phone-tunnel")
SUPERVISE = _env("CN_PHONE_SUPERVISE", "phone-supervise")

APPS = {
    "tailscale": "com.tailscale.ipn",
    "droidvnc": "net.christianbeier.droidvnc_ng",
    "smsgate": "me.capcom.smsgateway",
    "termux": "com.termux",
}
VNC_INPUT_SERVICE = "net.christianbeier.droidvnc_ng/net.christianbeier.droidvnc_ng.InputService"

WATCHDOG_FILE = STATE_DIR / "watchdog.json"
EVENTS_LOG = STATE_DIR / "events.log"
LOKI_SPOOL = STATE_DIR / "loki.spool"
METRICS_FILE = STATE_DIR / "metrics.prom"


def mode():
    """`enforce` only when ~/.config/cn-phone/mode says so; anything else observes."""
    try:
        return "enforce" if (CONFIG_DIR / "mode").read_text().strip() == "enforce" else "observe"
    except OSError:
        return "observe"


def switch(name, default=True):
    """A file ~/.config/cn-phone/<name> holding 0/1 turns an optional feature off/on."""
    try:
        return (CONFIG_DIR / name).read_text().strip() not in ("0", "off", "false", "no")
    except OSError:
        return default
