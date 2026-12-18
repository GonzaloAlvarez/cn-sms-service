"""The watchdog loop: observe, decide, repair (when allowed), record.

Mode comes from ~/.config/cn-phone/mode. In `observe` (the default) it logs what
it would do and runs nothing that changes the phone. In `enforce` it runs the
repairs that cnphone.decide says are due.

State, the last observations and the repair counters live in
~/.local/state/cn-phone/watchdog.json; the exporter publishes them. Events go to
events.log and, through a spool, to the VPS Loki.
"""

import json
import time

from . import config, loki, parse
from .collect import write_atomic
from .decide import decide, new_state
from .run import adb_armed, adb_shell, http_check, reachable, run, ssh_banner

TS = config.APPS["tailscale"]
ACCESSIBILITY_INTERVAL = 300
INTERNET_INTERVAL = 120
EVENTS_MAX_BYTES = 1_000_000

# Every command the watchdog may run to change something. The test suite checks
# this table against a denylist, so a destructive command cannot slip in.
REPAIRS = {
    "broadcast_connect": ("am", "broadcast -n %s/.IPNReceiver -a %s.CONNECT_VPN" % (TS, TS)),
    "activity_connect": ("am", "start -n %s/.AutomationActivity -a %s.CONNECT_VPN" % (TS, TS)),
    "vnc_start": ("local", "phone-vnc start"),
    "vnc_enable_accessibility": ("adb", (
        'cur=$(settings get secure enabled_accessibility_services); '
        'case "$cur" in *{svc}*) ;; null|"") settings put secure enabled_accessibility_services {svc} ;; '
        '*) settings put secure enabled_accessibility_services "$cur:{svc}" ;; esac; '
        'settings put secure accessibility_enabled 1'
    ).format(svc=config.VNC_INPUT_SERVICE)),
    "smsgate_start": ("adb", "monkey -p %s -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1; "
                             "sleep 3; input keyevent KEYCODE_HOME" % config.APPS["smsgate"]),
    "adb_rearm": ("local", "phone-adb-rearm"),
    # The Termux app starts the tree as one of its own tasks; this process, which
    # the old tree left behind, is stopped by it and comes back supervised.
    "supervise": ("local", "%s request" % config.SUPERVISE),
}


def execute(action, armed):
    """Run one repair. Returns (ok, how)."""
    kind, command = REPAIRS[action]
    if kind == "am":  # shell (adb) may start services and activities freely; Termux's own uid may not always
        if armed:
            rc, _ = adb_shell("am " + command, timeout=30)
            return rc == 0, "adb"
        rc, _ = run(["am"] + command.split(), timeout=30)
        return rc == 0, "termux"
    if kind == "adb":
        if not armed:
            return False, "adb-not-armed"
        rc, _ = adb_shell(command, timeout=40)
        return rc == 0, "adb"
    rc, _ = run(command.split(), timeout=90)
    return rc == 0, "local"


def observe(last, now):
    """One round of checks. Returns (obs for decide(), `last` updated with sticky values)."""
    last = dict(last)
    last["vpn_up"] = parse.has_address(run(["ifconfig"], timeout=10)[1], config.TAILNET_IP)
    if last["vpn_up"]:
        result = parse.ping(run(["ping", "-c", "2", "-W", "3", config.VPS_TAILNET_IP], timeout=12)[1])
        last["ping_ok"], last["ping_ms"] = result["ok"], result["avg_ms"]
    else:
        last["ping_ok"], last["ping_ms"] = False, None
    if now - last.get("internet_checked", 0) >= INTERNET_INTERVAL:
        last["internet_up"], last["internet_checked"] = reachable(config.INTERNET_URL), now
    last["sshd_ok"] = ssh_banner(config.SSHD_PORT)
    last["smsgate_ok"] = http_check(config.SMSGATE_HEALTH_URL, timeout=8)[0]
    last["adb_armed"] = adb_armed()
    rc, out = run(["sv", "status", config.TUNNEL_SERVICE], timeout=10)
    last["tunnel_ok"] = rc == 0 and out.startswith("run:")
    last["supervisor_ok"] = run([config.SUPERVISE, "status"], timeout=20)[0] == 0

    obs = {"vpn_up": last["vpn_up"], "smsgate_ok": last["smsgate_ok"], "adb_armed": last["adb_armed"],
           "supervisor_ok": last["supervisor_ok"], "vnc_ok": None, "vnc_accessibility": None}
    if now - last.get("vnc_checked", 0) >= config.VNC_CHECK_INTERVAL:
        ok, seconds, _status = http_check(config.VNC_URL, timeout=20)
        last["vnc_ok"], last["vnc_seconds"], last["vnc_checked"] = ok, seconds, now
        obs["vnc_ok"] = ok
    if last["adb_armed"] and now - last.get("accessibility_checked", 0) >= ACCESSIBILITY_INTERVAL:
        rc, out = adb_shell("settings get secure enabled_accessibility_services", timeout=20)
        if rc == 0:
            last["vnc_accessibility"] = config.VNC_INPUT_SERVICE in out
            last["accessibility_checked"] = now
            obs["vnc_accessibility"] = last["vnc_accessibility"]
    return obs, last


def record(event):
    """Append to the local log (bounded) and to the Loki spool."""
    line = json.dumps(event, sort_keys=True)
    try:
        if config.EVENTS_LOG.exists() and config.EVENTS_LOG.stat().st_size > EVENTS_MAX_BYTES:
            kept = config.EVENTS_LOG.read_text().splitlines()
            write_atomic(config.EVENTS_LOG, "\n".join(kept[len(kept) // 2:]) + "\n")
        with open(str(config.EVENTS_LOG), "a") as handle:
            handle.write(line + "\n")
        loki.spool(event)
    except OSError:
        pass
    print(line, flush=True)


def event(now, level, target, kind, detail, **extra):
    data = {"ts": round(now, 3), "level": level, "target": target, "event": kind, "detail": detail}
    data.update(extra)
    return data


def step(report, now, mode, do=execute, look=observe):
    """One watchdog round on `report` (the persisted dict). Returns the events it produced."""
    state = {"targets": report.setdefault("targets", {})}
    obs, report["last"] = look(report.get("last", {}), now)
    actions, transitions = decide(obs, state, now)
    events = []
    for t in transitions:
        level = {"down": "warn", "blocked": "warn"}.get(t.kind, "info")
        events.append(event(now, level, t.target, t.kind, t.detail))
    repairs = report.setdefault("repairs", {})
    for action in actions:
        if mode == "enforce":
            ok, how = do(action.name, obs["adb_armed"])
            result = "ok" if ok else "failed"
            events.append(event(now, "info" if ok else "warn", action.target, "repair",
                                "%s via %s: %s" % (action.name, how, result), action=action.name, result=result))
        else:
            result = "observed"
            events.append(event(now, "info", action.target, "would-repair",
                                "%s (observe-only mode, nothing was run)" % action.name,
                                action=action.name, result=result))
        key = "%s|%s|%s" % (action.target, action.name, result)
        repairs[key] = repairs.get(key, 0) + 1
    report["ts"], report["mode"] = now, mode
    return events


def load():
    try:
        report = json.loads(config.WATCHDOG_FILE.read_text())
        return report if isinstance(report, dict) else {}
    except (OSError, ValueError):
        return {}


def main():
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    report = load()
    report.setdefault("targets", new_state()["targets"])
    record(event(time.time(), "info", "watchdog", "start", "mode=%s interval=%ds" % (config.mode(), config.WATCHDOG_INTERVAL)))
    while True:
        started = time.time()
        mode = config.mode()
        if report.get("mode") not in (None, mode):
            record(event(started, "info", "watchdog", "mode", "now %s" % mode))
        for item in step(report, started, mode):
            record(item)
        if report["last"].get("vpn_up"):
            waiting, _outcome = loki.flush()
        else:
            waiting = len(loki._lines(config.LOKI_SPOOL))
        report["spool"] = waiting
        write_atomic(config.WATCHDOG_FILE, json.dumps(report, sort_keys=True))
        time.sleep(max(5, config.WATCHDOG_INTERVAL - (time.time() - started)))


if __name__ == "__main__":
    main()
