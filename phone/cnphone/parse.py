"""Pure parsers for the command outputs the phone gives us.

Every function takes text and returns plain data. A parser never raises on
unexpected input: it returns None, an empty container or partial data, because
a missing value must not take the exporter or the watchdog down.
"""

import json
import re
import time

USER_HZ = 100  # Linux reports /proc/stat CPU time in 1/100 s on Android/arm64
CPU_MODES = ("user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal")


def _json(text):
    try:
        value = json.loads(text)
    except (ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def battery(text):
    """termux-battery-status JSON."""
    data = _json(text)
    if not data:
        return None
    plugged = str(data.get("plugged", "")).upper()
    return {
        "level": data.get("percentage", data.get("level")),
        "temperature_c": data.get("temperature"),
        "voltage_v": (data["voltage"] / 1000.0) if isinstance(data.get("voltage"), (int, float)) else None,
        "current_ua": data.get("current"),
        "plugged": plugged.replace("PLUGGED_", "").lower() or "unknown",
        "charging_source": 0 if plugged in ("", "UNPLUGGED") else 1,
        "status": str(data.get("status", "")).lower() or "unknown",
        "health": str(data.get("health", "")).lower() or "unknown",
    }


def wifi(text):
    """termux-wifi-connectioninfo JSON."""
    data = _json(text)
    if not data:
        return None
    ip = data.get("ip") or ""
    connected = data.get("supplicant_state") == "COMPLETED" and ip not in ("", "0.0.0.0")
    return {
        "connected": connected,
        "rssi_dbm": data.get("rssi"),
        "link_speed_mbps": data.get("link_speed_mbps"),
        "frequency_mhz": data.get("frequency_mhz"),
        "ip": ip if connected else "",
    }


def proc_stat(text):
    """First `cpu` line and `btime` of /proc/stat."""
    out = {"cpu": {}, "btime": None}
    for line in text.splitlines():
        fields = line.split()
        if not fields:
            continue
        if fields[0] == "cpu":
            for mode, value in zip(CPU_MODES, fields[1:]):
                try:
                    out["cpu"][mode] = int(value) / USER_HZ
                except ValueError:
                    pass
        elif fields[0] == "btime" and len(fields) > 1 and fields[1].isdigit():
            out["btime"] = int(fields[1])
    return out


def meminfo(text):
    values = {}
    for line in text.splitlines():
        m = re.match(r"(\w+):\s+(\d+)\s*kB", line)
        if m:
            values[m.group(1)] = int(m.group(2)) * 1024
    if "MemTotal" not in values:
        return None
    return {"total_bytes": values["MemTotal"], "available_bytes": values.get("MemAvailable")}


def net_dev(text, keep=("wlan", "tun", "rmnet_data")):
    """Byte counters per interface from /proc/net/dev; idle interfaces are dropped."""
    out = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        name, rest = line.split(":", 1)
        name = name.strip()
        fields = rest.split()
        if len(fields) < 9 or not name.startswith(keep):
            continue
        try:
            rx, tx = int(fields[0]), int(fields[8])
        except ValueError:
            continue
        if rx or tx:
            out[name] = (rx, tx)
    return out


def loadavg(text):
    fields = text.split()
    try:
        return tuple(float(x) for x in fields[:3]) if len(fields) >= 3 else None
    except ValueError:
        return None


def exit_info(text):
    """`dumpsys activity exit-info <package>`: newest first, one dict per record."""
    records = []
    current = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("ApplicationExitInfo #"):
            current = {}
            records.append(current)
            continue
        if current is None or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key == "timestamp":
            try:
                current["timestamp"] = time.mktime(time.strptime(value[:19], "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                pass
        elif key in ("reason", "subreason"):
            m = re.match(r"\d+ \((.*)\)$", value)
            current[key] = (m.group(1) if m else value).strip().lower().replace(" ", "_")
            if key == "subreason":
                code = re.match(r"(\d+)", value)
                current["subreason_code"] = int(code.group(1)) if code else None
        elif key in ("description", "process"):
            current[key] = value
    return [r for r in records if "timestamp" in r]


def iface_address(ifconfig_text, iface="tun0"):
    """IPv4 address of an interface in `ifconfig` output, or None."""
    block = re.search(r"^%s:.*?(?=^\S|\Z)" % re.escape(iface), ifconfig_text, re.M | re.S)
    if not block:
        return None
    m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", block.group(0))
    return m.group(1) if m else None


def has_address(ifconfig_text, address):
    """True when any interface in `ifconfig` output holds this IPv4 address.

    The tailnet is recognised by its address, never by interface name: Android
    names the VPN interface afresh on every start (tun0, then tun1, ...).
    """
    return re.search(r"inet %s(\s|$)" % re.escape(address), ifconfig_text, re.M) is not None


def telephony(text):
    """One dict per SIM slot from the mServiceState / mSignalStrength lines."""
    slots = []
    for line in text.splitlines():
        if "mServiceState=" in line:
            voice = re.search(r"mVoiceRegState=(\d+)", line)
            data = re.search(r"mDataRegState=(\d+)", line)
            slots.append({
                "voice": bool(voice) and voice.group(1) == "0",
                "data": bool(data) and data.group(1) == "0",
                "level": None,
            })
        elif "mSignalStrength=" in line and slots and slots[-1]["level"] is None:
            levels = [int(x) for x in re.findall(r"\bm?[Ll]evel=(\d+)", line)]
            slots[-1]["level"] = max(levels) if levels else None
    return slots


def thermal(text):
    """Temperatures from `dumpsys thermalservice`: hottest CPU, GPU, battery, skin.

    The dump holds a stale "Cached temperatures" list before the live
    "Current temperatures from HAL" one; only the live list is used when present.
    """
    marker = "Current temperatures from HAL:"
    if marker in text:
        text = text.split(marker, 1)[1]
    temps = {}
    for value, name in re.findall(r"Temperature\{mValue=([-\d.]+), mType=\d+, mName=([^,}]+)", text):
        try:
            temps[name] = float(value)
        except ValueError:
            pass
    cpus = [v for k, v in temps.items() if k.upper().startswith("CPU")]
    gpus = [v for k, v in temps.items() if k.upper().startswith("GPU")]
    return {
        "cpu_max_c": max(cpus) if cpus else None,
        "gpu_max_c": max(gpus) if gpus else None,
        "battery_c": temps.get("battery"),
        "skin_c": temps.get("skin"),
    }


def ping(text):
    loss = re.search(r"([\d.]+)% packet loss", text)
    rtt = re.search(r"= [\d.]+/([\d.]+)/", text)
    received = re.search(r"(\d+) received", text)
    ok = bool(received) and int(received.group(1)) > 0
    return {
        "ok": ok,
        "avg_ms": float(rtt.group(1)) if (rtt and ok) else None,
        "loss_pct": float(loss.group(1)) if loss else 100.0,
    }


def deviceidle(text):
    """Packages on the battery-optimisation exemption list (`dumpsys deviceidle whitelist`)."""
    out = set()
    for line in text.splitlines():
        parts = line.strip().split(",")
        if len(parts) >= 2 and parts[0] in ("user", "system", "system-excidle"):
            out.add(parts[1])
    return out


def versions(text):
    """Lines of `<package> versionName=<version>`."""
    out = {}
    for line in text.splitlines():
        m = re.match(r"(\S+)\s+versionName=(\S+)", line.strip())
        if m:
            out[m.group(1)] = m.group(2)
    return out


def sections(text, marker="@@@ "):
    """Split a bundle of outputs printed as `@@@ name` + body into a dict."""
    out, name, body = {}, None, []
    for line in text.splitlines():
        if line.startswith(marker):
            if name is not None:
                out[name] = "\n".join(body)
            name, body = line[len(marker):].strip(), []
        elif name is not None:
            body.append(line)
    if name is not None:
        out[name] = "\n".join(body)
    return out
