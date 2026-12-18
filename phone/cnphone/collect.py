"""Gather what the exporter publishes and turn it into samples.

`gather()` runs commands; `build()` is pure and is what the tests exercise.

Two kinds of source:
  * what the Termux user can read by itself (Termux:API, /proc/meminfo, statvfs),
    which keeps working after a reboot;
  * what needs adb to the phone's own adbd (CPU, traffic, app exits, settings,
    SIM state, temperatures), fetched in a few bundled `adb shell` calls and
    cached, because each call costs a round trip through adbd.

Local services (sshd, SMSGate, VNC, the tunnel) are checked by the watchdog
only; the exporter republishes its last results instead of probing again.
"""

import json
import os
import time

from . import config, parse
from .metrics import Registry
from .run import adb_armed, adb_shell, run

FAST_TTL, SLOW_TTL, STATIC_TTL = 60, 300, 3600

FAST_SCRIPT = (
    'echo "@@@ stat"; head -1 /proc/stat; grep "^btime" /proc/stat; '
    'echo "@@@ loadavg"; cat /proc/loadavg; '
    'echo "@@@ netdev"; cat /proc/net/dev'
)


def slow_script():
    parts = []
    for key, package in config.APPS.items():
        parts.append('echo "@@@ exit_%s"; dumpsys activity exit-info %s | head -400' % (key, package))
    parts.append('echo "@@@ always_on"; settings get secure always_on_vpn_app')
    parts.append('echo "@@@ deviceidle"; dumpsys deviceidle whitelist')
    parts.append('echo "@@@ telephony"; dumpsys telephony.registry | grep -a -E "mServiceState=|mSignalStrength="')
    parts.append('echo "@@@ thermal"; dumpsys thermalservice | head -80')
    return "; ".join(parts)


def static_script():
    parts = ['echo "@@@ versions"']
    for package in list(config.APPS.values()) + ["com.termux.api", "com.termux.boot"]:
        parts.append('echo "%s $(dumpsys package %s | grep -a -m1 versionName | tr -d " ")"' % (package, package))
    parts.append('echo "@@@ props"')
    for prop in ("ro.product.model", "ro.build.version.release", "ro.build.display.id",
                 "ro.build.version.security_patch"):
        parts.append('echo "%s=$(getprop %s)"' % (prop, prop))
    return "; ".join(parts)


def _cached(cache, key, ttl, now, fetch):
    entry = cache.get(key)
    if entry and now - entry[0] < ttl:
        return entry[1]
    value = fetch()
    if value is not None:
        cache[key] = (now, value)
        return value
    return entry[1] if entry and now - entry[0] < ttl * 3 else None


def _bundle(script, timeout=40):
    rc, out = adb_shell(script, timeout=timeout)
    return parse.sections(out) if rc == 0 and "@@@" in out else None


def _read(path):
    try:
        with open(path) as handle:
            return handle.read()
    except OSError:
        return ""


def gather(cache, now):
    """One round of collection. `cache` is a dict the caller keeps between rounds."""
    snap = {"now": now}
    snap["battery"] = parse.battery(run(["termux-battery-status"], timeout=15)[1])
    snap["wifi"] = parse.wifi(run(["termux-wifi-connectioninfo"], timeout=15)[1])
    snap["meminfo"] = parse.meminfo(_read("/proc/meminfo"))
    try:
        vfs = os.statvfs(str(config.HOME))
        snap["storage"] = {"total_bytes": vfs.f_frsize * vfs.f_blocks, "free_bytes": vfs.f_frsize * vfs.f_bavail}
    except OSError:
        snap["storage"] = None

    armed = adb_armed()
    snap["adb"] = armed
    snap["fast"] = snap["slow"] = None
    if armed:
        snap["fast"] = _cached(cache, "fast", FAST_TTL, now, lambda: _bundle(FAST_SCRIPT, timeout=20))
        snap["slow"] = _cached(cache, "slow", SLOW_TTL, now, lambda: _bundle(slow_script(), timeout=60))
        _cached(cache, "static", STATIC_TTL, now, lambda: _bundle(static_script(), timeout=40))
    static = cache.get("static")
    snap["static"] = static[1] if static else None  # versions outlive adb: they change rarely
    snap["download"] = cache.get("download")
    return snap


def _props(text):
    out = {}
    for line in (text or "").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            out[key.strip()] = value.strip()
    return out


def build(snap, watchdog, now):
    """Turn a snapshot plus the watchdog's last report into a Registry."""
    reg = Registry()
    reg.add("phone_exporter_last_collect_timestamp_seconds", int(snap["now"]))

    battery = snap.get("battery")
    if battery:
        reg.add("phone_battery_level_percent", battery["level"])
        reg.add("phone_battery_temperature_celsius", battery["temperature_c"])
        reg.add("phone_battery_voltage_volts", battery["voltage_v"])
        reg.add("phone_battery_plugged", battery["charging_source"])
        reg.add("phone_battery_state_info", 1, status=battery["status"], health=battery["health"],
                source=battery["plugged"])

    wifi = snap.get("wifi")
    if wifi:
        reg.add("phone_wifi_connected", wifi["connected"])
        if wifi["connected"]:
            reg.add("phone_wifi_rssi_dbm", wifi["rssi_dbm"])
            reg.add("phone_wifi_link_speed_mbps", wifi["link_speed_mbps"])
            reg.add("phone_wifi_frequency_mhz", wifi["frequency_mhz"])
            reg.add("phone_wifi_info", 1, ip=wifi["ip"])

    mem = snap.get("meminfo")
    if mem:
        reg.add("phone_memory_total_bytes", mem["total_bytes"])
        reg.add("phone_memory_available_bytes", mem["available_bytes"])
    storage = snap.get("storage")
    if storage:
        reg.add("phone_storage_total_bytes", storage["total_bytes"])
        reg.add("phone_storage_free_bytes", storage["free_bytes"])

    fast, slow = snap.get("fast"), snap.get("slow")
    reg.add("phone_exporter_adb_data", bool(snap.get("adb") and fast))
    if fast:
        stat = parse.proc_stat(fast.get("stat", ""))
        for mode, seconds in stat["cpu"].items():
            reg.add("phone_cpu_seconds_total", round(seconds, 2), mode=mode)
        reg.add("phone_boot_time_seconds", stat["btime"])
        load = parse.loadavg(fast.get("loadavg", ""))
        if load:
            reg.add("phone_load1", load[0])
            reg.add("phone_load5", load[1])
            reg.add("phone_load15", load[2])
        for iface, (rx, tx) in sorted(parse.net_dev(fast.get("netdev", "")).items()):
            reg.add("phone_network_receive_bytes_total", rx, iface=iface)
            reg.add("phone_network_transmit_bytes_total", tx, iface=iface)
    if slow:
        for key, package in config.APPS.items():
            records = parse.exit_info(slow.get("exit_%s" % key, ""))
            reg.add("phone_app_exits_24h", sum(1 for r in records if now - r["timestamp"] < 86400), app=key)
            if records:
                reg.add("phone_app_last_exit_timestamp_seconds", int(records[0]["timestamp"]), app=key,
                        reason=records[0].get("reason", "unknown"))
        reg.add("phone_tailscale_always_on", slow.get("always_on", "").strip() == config.APPS["tailscale"])
        exempt = parse.deviceidle(slow.get("deviceidle", ""))
        if exempt:
            for key, package in config.APPS.items():
                reg.add("phone_battery_exempt", package in exempt, app=key)
        for slot, sim in enumerate(parse.telephony(slow.get("telephony", ""))):
            reg.add("phone_cell_voice_in_service", sim["voice"], slot=slot)
            reg.add("phone_cell_data_in_service", sim["data"], slot=slot)
            reg.add("phone_cell_signal_level", sim["level"], slot=slot)
        temps = parse.thermal(slow.get("thermal", ""))
        reg.add("phone_temperature_celsius", temps["cpu_max_c"], sensor="cpu")
        reg.add("phone_temperature_celsius", temps["gpu_max_c"], sensor="gpu")
        reg.add("phone_temperature_celsius", temps["skin_c"], sensor="skin")

    static = snap.get("static")
    if static:
        props = _props(static.get("props"))
        reg.add("phone_info", 1, model=props.get("ro.product.model", ""),
                android=props.get("ro.build.version.release", ""),
                build=props.get("ro.build.display.id", ""),
                security_patch=props.get("ro.build.version.security_patch", ""))
        names = dict((package, key) for key, package in config.APPS.items())
        names.update({"com.termux.api": "termux_api", "com.termux.boot": "termux_boot"})
        for package, version in sorted(parse.versions(static.get("versions", "")).items()):
            reg.add("phone_app_info", 1, app=names.get(package, package), version=version)

    download = snap.get("download")
    if download:
        reg.add("phone_internet_download_bytes_per_second", round(download[1]["bps"], 1))
        reg.add("phone_internet_download_timestamp_seconds", int(download[1]["ts"]))

    if watchdog:
        last = watchdog.get("last", {})
        reg.add("phone_watchdog_last_run_timestamp_seconds", int(watchdog.get("ts", 0)))
        reg.add("phone_watchdog_enforcing", watchdog.get("mode") == "enforce")
        reg.add("phone_watchdog_loki_spool_lines", watchdog.get("spool"))
        reg.add("phone_internet_up", last.get("internet_up"))
        reg.add("phone_tailnet_vpn_up", last.get("vpn_up"))
        reg.add("phone_tailnet_ping_success", last.get("ping_ok"))
        if last.get("ping_ok") and last.get("ping_ms") is not None:
            reg.add("phone_tailnet_ping_seconds", round(last["ping_ms"] / 1000.0, 4))
        for service, key in (("sshd", "sshd_ok"), ("smsgate", "smsgate_ok"), ("vnc", "vnc_ok"),
                             ("vnc_input", "vnc_accessibility"), ("adb", "adb_armed"), ("tunnel", "tunnel_ok"),
                             ("supervisor", "supervisor_ok")):
            reg.add("phone_service_up", last.get(key), service=service)
        if last.get("vnc_ok") and last.get("vnc_seconds") is not None:
            reg.add("phone_vnc_http_seconds", round(last["vnc_seconds"], 4))
        for target, state in sorted(watchdog.get("targets", {}).items()):
            since = state.get("down_since")
            reg.add("phone_watchdog_target_down_seconds", int(now - since) if since else 0, target=target)
        for key, count in sorted(watchdog.get("repairs", {}).items()):
            target, action, result = key.split("|")
            reg.add("phone_watchdog_repairs_total", count, target=target, action=action, result=result)
    return reg


def load_watchdog():
    try:
        return json.loads(config.WATCHDOG_FILE.read_text())
    except (OSError, ValueError):
        return None


def write_atomic(path, text):
    tmp = "%s.tmp.%d" % (path, os.getpid())
    with open(tmp, "w") as handle:
        handle.write(text)
    os.replace(tmp, str(path))


if __name__ == "__main__":  # one-shot, for a look at the phone: python -m cnphone.collect
    stamp = time.time()
    print(build(gather({}, stamp), load_watchdog(), stamp).render(), end="")
