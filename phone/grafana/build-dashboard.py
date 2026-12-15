#!/usr/bin/env python3
"""Build the Grafana dashboard `phone` for the VPS Grafana (grafana.lab.gn.al).

    phone/grafana/build-dashboard.py [path to the cn-root-docker checkout]

Writes tailnet/grafana/provisioning/dashboards/phone.json there (default: the
sibling checkout). Grafana rescans that directory every 30 s, so a `git pull`
on the VPS is the whole deployment. UI edits are overwritten by the next build.

The panel helpers follow cn-gitlab/grafana/build-dashboards.py. Before writing,
every phone_* and tailnet_* metric used in an expression is checked against
what the two exporters declare, so a renamed metric fails here and not as an
empty panel.
"""

import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from cnphone.metrics import NAMES as PHONE_METRICS  # noqa: E402

PROM = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}
N = 'node="oneplus-7t"'

GREEN = [{"color": "green", "value": None}]
BLUE = [{"color": "blue", "value": None}]
BAD0 = [{"color": "red", "value": None}, {"color": "green", "value": 1}]
WARN0 = [{"color": "orange", "value": None}, {"color": "green", "value": 1}]


def vmap(**pairs):
    return [{"type": "value", "options": {k: {"text": t, "color": c} for k, (t, c) in pairs.items()}}]


UPDOWN = vmap(**{"0": ("DOWN", "red"), "1": ("UP", "green")})
YESNO = vmap(**{"0": ("no", "orange"), "1": ("yes", "green")})


def older_than(warn, crit):
    return [{"color": "green", "value": None}, {"color": "orange", "value": warn}, {"color": "red", "value": crit}]


def less_than(crit, warn):
    return [{"color": "red", "value": None}, {"color": "orange", "value": crit}, {"color": "green", "value": warn}]


def q(expr, legend=None, ref="A", instant=False):
    t = {"datasource": PROM, "expr": expr, "refId": ref}
    if legend:
        t["legendFormat"] = legend
    if instant:
        t["instant"] = True
    return t


def row(pid, title, y):
    return {"id": pid, "type": "row", "title": title, "collapsed": False,
            "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": []}


def stat(pid, title, targets, x, y, w=3, h=4, unit=None, thresholds=None, decimals=None, mappings=None,
         color_mode="background", text_mode="auto", desc=None):
    fc = {"unit": unit} if unit else {}
    if decimals is not None:
        fc["decimals"] = decimals
    fc["thresholds"] = {"mode": "absolute", "steps": thresholds or GREEN}
    if mappings:
        fc["mappings"] = mappings
    panel = {"id": pid, "type": "stat", "title": title, "datasource": PROM, "targets": targets,
             "gridPos": {"x": x, "y": y, "w": w, "h": h},
             "fieldConfig": {"defaults": fc, "overrides": []},
             "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                         "colorMode": color_mode, "graphMode": "none", "textMode": text_mode, "orientation": "auto"}}
    if desc:
        panel["description"] = desc
    return panel


def ts(pid, title, targets, x, y, w=12, h=7, unit=None, min_=None, max_=None, decimals=None, desc=None):
    fc = {"custom": {"lineWidth": 1, "fillOpacity": 10, "showPoints": "never", "spanNulls": False}}
    if unit:
        fc["unit"] = unit
    if decimals is not None:
        fc["decimals"] = decimals
    if min_ is not None:
        fc["min"] = min_
    if max_ is not None:
        fc["max"] = max_
    panel = {"id": pid, "type": "timeseries", "title": title, "datasource": PROM, "targets": targets,
             "gridPos": {"x": x, "y": y, "w": w, "h": h},
             "fieldConfig": {"defaults": fc, "overrides": []},
             "options": {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
                         "tooltip": {"mode": "multi", "sort": "desc"}}}
    if desc:
        panel["description"] = desc
    return panel


def timeline(pid, title, targets, x, y, w=24, h=7, mappings=UPDOWN, desc=None):
    """State timeline for 0/1 series (after cn-root-docker's devices.json)."""
    panel = {"id": pid, "type": "state-timeline", "title": title, "datasource": PROM, "targets": targets,
             "gridPos": {"x": x, "y": y, "w": w, "h": h},
             "fieldConfig": {"defaults": {"custom": {"fillOpacity": 80, "lineWidth": 0},
                                          "color": {"mode": "thresholds"},
                                          "thresholds": {"mode": "absolute", "steps": BAD0},
                                          "mappings": mappings}, "overrides": []},
             "options": {"showValue": "never", "rowHeight": 0.8, "mergeValues": True,
                         "legend": {"displayMode": "list", "placement": "bottom", "showLegend": False},
                         "tooltip": {"mode": "single"}}}
    if desc:
        panel["description"] = desc
    return panel


def logs(pid, title, expr, x, y, w=24, h=10, desc=None):
    panel = {"id": pid, "type": "logs", "title": title, "datasource": LOKI,
             "targets": [{"datasource": LOKI, "expr": expr, "refId": "A"}],
             "gridPos": {"x": x, "y": y, "w": w, "h": h},
             "options": {"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending",
                         "dedupStrategy": "none", "enableLogDetails": True, "prettifyLogMessage": False}}
    if desc:
        panel["description"] = desc
    return panel


def up(service):
    return 'phone_service_up{service="%s"}' % service


def phone():
    p, i = [], iter(range(1, 200))
    nid = lambda: next(i)  # noqa: E731

    # ---- At a glance ----------------------------------------------------------------
    p.append(row(nid(), "At a glance", 0))
    p += [
        stat(nid(), "Tailnet (VPS → phone)", [q("tailnet_peer_ping_success{%s}" % N)], 0, 1,
             thresholds=BAD0, mappings=UPDOWN, desc="tailscale ping from the VPS node, every 30 s."),
        stat(nid(), "SMS heartbeat", [q("time() - sms_archive_phone_last_seen_timestamp_seconds")], 3, 1,
             unit="s", thresholds=older_than(1800, 7200), desc="Age of the last webhook the SMS archive got from the phone."),
        stat(nid(), "SMSGate", [q(up("smsgate"))], 6, 1, thresholds=BAD0, mappings=UPDOWN),
        stat(nid(), "VNC", [q(up("vnc"))], 9, 1, thresholds=BAD0, mappings=UPDOWN,
             desc="droidVNC-NG's web client page, requested by the watchdog every 2 minutes."),
        stat(nid(), "sshd", [q(up("sshd"))], 12, 1, thresholds=BAD0, mappings=UPDOWN),
        stat(nid(), "Second door", [q(up("tunnel"))], 15, 1, thresholds=BAD0, mappings=UPDOWN,
             desc="The outbound ssh tunnel to the VPS (port 28022 on its loopback)."),
        stat(nid(), "adb armed", [q(up("adb"))], 18, 1, thresholds=WARN0, mappings=YESNO,
             desc="adb to the phone's own adbd. Lost at reboot until Wireless debugging is switched on again."),
        stat(nid(), "Battery", [q("phone_battery_level_percent")], 21, 1, unit="percent", thresholds=less_than(30, 50)),

        stat(nid(), "On charger", [q("phone_battery_plugged")], 0, 5, thresholds=BAD0, mappings=YESNO),
        stat(nid(), "Uptime", [q("time() - phone_boot_time_seconds")], 3, 5, unit="s", thresholds=BLUE,
             color_mode="value"),
        stat(nid(), "Always-on VPN", [q("phone_tailscale_always_on")], 6, 5, thresholds=BAD0, mappings=YESNO,
             desc="Android restarts Tailscale's VPN after an update or a reboot only when this is set."),
        stat(nid(), "Watchdog", [q("phone_watchdog_enforcing")], 9, 5, thresholds=WARN0,
             mappings=vmap(**{"0": ("observing", "orange"), "1": ("repairing", "green")})),
        stat(nid(), "Watchdog last ran", [q("time() - phone_watchdog_last_run_timestamp_seconds")], 12, 5,
             unit="s", thresholds=older_than(180, 600)),
        stat(nid(), "Exporter scrape", [q('up{job="phone"}')], 15, 5, thresholds=BAD0, mappings=UPDOWN),
        stat(nid(), "VNC app killed (24 h)", [q('phone_app_exits_24h{app="droidvnc"}')], 18, 5,
             thresholds=older_than(1, 5), desc="Process exits Android recorded for droidVNC-NG in the last 24 hours."),
        stat(nid(), "Public address", [q("tailnet_peer_endpoint_info{%s}" % N, "{{endpoint}}", instant=True)], 21, 5,
             thresholds=BLUE, text_mode="name", color_mode="value",
             desc="The phone's public endpoint as the VPS sees it. Empty while the session is relayed or idle."),
    ]

    # ---- Tailnet -----------------------------------------------------------------------
    p.append(row(nid(), "Tailnet", 9))
    p += [
        timeline(nid(), "Tailnet state", [
            q("tailnet_node_online{%s}" % N, "Headscale: online"),
            q("tailnet_peer_ping_success{%s}" % N, "VPS can ping the phone", "B"),
            q("phone_tailnet_vpn_up", "phone: VPN interface up", "C"),
            q("phone_tailnet_ping_success", "phone can ping the VPS", "D"),
            q("tailnet_peer_ping_direct{%s}" % N, "direct path (not relayed)", "E"),
        ], 0, 10, h=8),
        ts(nid(), "Round trip over the tailnet", [
            q("tailnet_peer_ping_seconds{%s}" % N, "VPS → phone"),
            q("phone_tailnet_ping_seconds", "phone → VPS", "B"),
        ], 0, 18, unit="s", min_=0),
        ts(nid(), "Tailnet traffic with the VPS node", [
            q("rate(tailnet_peer_receive_bytes_total{%s}[5m])" % N, "from the phone"),
            q("rate(tailnet_peer_transmit_bytes_total{%s}[5m])" % N, "to the phone", "B"),
        ], 12, 18, unit="Bps", min_=0),
        stat(nid(), "Last handshake", [q("time() - tailnet_peer_last_handshake_timestamp_seconds{%s}" % N)], 0, 25,
             w=4, unit="s", thresholds=older_than(300, 1800)),
        stat(nid(), "Headscale last saw it", [q("time() - tailnet_node_last_seen_timestamp_seconds{%s}" % N)], 4, 25,
             w=4, unit="s", thresholds=older_than(600, 3600),
             desc="Headscale updates this when the node's connection to it changes, not continuously."),
        stat(nid(), "Home relay", [q("tailnet_peer_relay_info{%s}" % N, "{{relay}}", instant=True)], 8, 25, w=4,
             thresholds=BLUE, text_mode="name", color_mode="value"),
        stat(nid(), "Tailscale version", [q('phone_app_info{app="tailscale"}', "{{version}}", instant=True)], 12, 25,
             w=6, thresholds=BLUE, text_mode="name", color_mode="value"),
        stat(nid(), "Tailscale app last stopped", [
            q('time() - max(phone_app_last_exit_timestamp_seconds{app="tailscale"})')], 18, 25, w=6, unit="s",
             thresholds=BLUE, color_mode="value",
             desc="When Android last ended the Tailscale process (a Play Store update shows as user_requested)."),
    ]

    # ---- System ------------------------------------------------------------------------
    p.append(row(nid(), "System", 29))
    p += [
        ts(nid(), "CPU in use", [q(
            '100 * (1 - sum(rate(phone_cpu_seconds_total{mode="idle"}[5m])) / sum(rate(phone_cpu_seconds_total[5m])))',
            "all cores")], 0, 30, unit="percent", min_=0, max_=100),
        ts(nid(), "Load", [q("phone_load1", "1 min"), q("phone_load5", "5 min", "B"), q("phone_load15", "15 min", "C")],
           12, 30, min_=0),
        ts(nid(), "Memory", [q("phone_memory_available_bytes", "available"), q("phone_memory_total_bytes", "total", "B")],
           0, 37, w=8, unit="bytes", min_=0),
        ts(nid(), "Free storage", [q("phone_storage_free_bytes", "free on /data")], 8, 37, w=8, unit="bytes", min_=0),
        ts(nid(), "Temperatures", [
            q("phone_temperature_celsius", "{{sensor}}"),
            q("phone_battery_temperature_celsius", "battery", "B"),
        ], 16, 37, w=8, unit="celsius"),
        ts(nid(), "Battery level", [q("phone_battery_level_percent", "level")], 0, 44, unit="percent", min_=0, max_=100),
        timeline(nid(), "Power", [q("phone_battery_plugged", "on charger")], 12, 44, w=12, h=7,
                 mappings=vmap(**{"0": ("battery", "red"), "1": ("charger", "green")})),
    ]

    # ---- Network -----------------------------------------------------------------------
    p.append(row(nid(), "Network", 51))
    p += [
        ts(nid(), "Wi-Fi signal", [q("phone_wifi_rssi_dbm", "RSSI")], 0, 52, w=8, unit="dBm"),
        ts(nid(), "Wi-Fi link speed", [q("phone_wifi_link_speed_mbps", "negotiated")], 8, 52, w=8, unit="Mbits", min_=0),
        ts(nid(), "Download test", [q("phone_internet_download_bytes_per_second * 8", "5 MB download")], 16, 52, w=8,
           unit="bps", min_=0, desc="One 5 MB download every 6 hours, on Wi-Fi only."),
        ts(nid(), "Traffic by interface", [
            q("rate(phone_network_receive_bytes_total[5m])", "{{iface}} in"),
            q("rate(phone_network_transmit_bytes_total[5m])", "{{iface}} out", "B"),
        ], 0, 59, unit="Bps", min_=0),
        timeline(nid(), "Connectivity", [
            q("phone_wifi_connected", "Wi-Fi associated"),
            q("phone_internet_up", "internet reachable", "B"),
            q("phone_cell_voice_in_service", "SIM {{slot}}: voice and SMS", "C"),
            q("phone_cell_data_in_service", "SIM {{slot}}: mobile data", "D"),
        ], 12, 59, w=12, h=7),
        stat(nid(), "LAN address", [q("phone_wifi_info", "{{ip}}", instant=True)], 0, 66, w=6, thresholds=BLUE,
             text_mode="name", color_mode="value"),
        stat(nid(), "Wi-Fi band", [q("phone_wifi_frequency_mhz")], 6, 66, w=6, unit="MHz", thresholds=BLUE,
             color_mode="value", decimals=0),
        stat(nid(), "SIM signal (bars)", [q("phone_cell_signal_level", "SIM {{slot}}")], 12, 66, w=6,
             thresholds=less_than(1, 2), color_mode="value"),
        stat(nid(), "Internet", [q("phone_internet_up")], 18, 66, w=6, thresholds=BAD0, mappings=UPDOWN),
    ]

    # ---- VNC and remote access ---------------------------------------------------------
    p.append(row(nid(), "VNC and remote access", 70))
    p += [
        timeline(nid(), "Services on the phone", [q("phone_service_up", "{{service}}")], 0, 71, h=8,
                 desc="As the watchdog last saw them: sshd, SMSGate, the VNC web page, VNC's input service, adb, the tunnel."),
        ts(nid(), "VNC web page response time", [q("phone_vnc_http_seconds", "GET /vnc.html")], 0, 79, w=8, unit="s", min_=0),
        ts(nid(), "App processes ended (24 h window)", [q("phone_app_exits_24h", "{{app}}")], 8, 79, w=8, min_=0,
           desc="Exits Android recorded per app. droidVNC-NG being killed by the system shows here."),
        ts(nid(), "Watchdog repairs per hour", [
            q("sum by (target, action, result) (increase(phone_watchdog_repairs_total[1h]))",
              "{{target}}: {{action}} ({{result}})")], 16, 79, w=8, min_=0),
        timeline(nid(), "Exempt from battery optimisation", [q("phone_battery_exempt", "{{app}}")], 0, 86, w=12, h=6,
                 mappings=YESNO),
        timeline(nid(), "Watchdog sees a target down", [q("phone_watchdog_target_down_seconds > bool 0", "{{target}}")],
                 12, 86, w=12, h=6, mappings=vmap(**{"0": ("ok", "green"), "1": ("down", "red")})),
    ]
    p[-1]["fieldConfig"]["defaults"]["thresholds"]["steps"] = [{"color": "green", "value": None},
                                                               {"color": "red", "value": 1}]

    # ---- SMS gateway -------------------------------------------------------------------
    p.append(row(nid(), "SMS gateway", 92))
    p += [
        stat(nid(), "Messages archived", [q("sms_archive_messages_total")], 0, 93, w=6, thresholds=BLUE, color_mode="value"),
        stat(nid(), "Last message", [q("time() - sms_archive_last_message_timestamp_seconds")], 6, 93, w=6, unit="s",
             thresholds=BLUE, color_mode="value"),
        stat(nid(), "SMSGate last started", [q("time() - sms_archive_last_app_started_timestamp_seconds")], 12, 93,
             w=6, unit="s", thresholds=BLUE, color_mode="value"),
        stat(nid(), "SMSGate version", [q('phone_app_info{app="smsgate"}', "{{version}}", instant=True)], 18, 93, w=6,
             thresholds=BLUE, text_mode="name", color_mode="value"),
        ts(nid(), "Heartbeat age", [q("time() - sms_archive_phone_last_seen_timestamp_seconds", "since the last webhook")],
           0, 97, w=24, h=6, unit="s", min_=0),
    ]

    # ---- Events ------------------------------------------------------------------------
    p.append(row(nid(), "Events", 103))
    p += [
        logs(nid(), "Watchdog events (from the phone)", '{stack="cn-phone"}', 0, 104,
             desc="What the watchdog saw and did. Events written while the phone was off the tailnet arrive "
                  "afterwards with their original time."),
        logs(nid(), "Second door: tunnel logins on the VPS", '{job="host-journal"} |= "phonetunnel"', 0, 114, h=8),
    ]

    return {
        "uid": "phone", "title": "Phone (OnePlus 7T, SMS gateway)",
        "description": "The SMS phone: tailnet, system, network, VNC and remote access, SMS gateway. "
                       "Provisioned from cn-sms-service/phone/grafana/build-dashboard.py; UI edits are overwritten.",
        "tags": ["cn-phone", "cn-sms-service"], "timezone": "browser", "schemaVersion": 39, "version": 1,
        "refresh": "30s", "time": {"from": "now-24h", "to": "now"}, "graphTooltip": 1, "editable": True,
        "templating": {"list": []}, "annotations": {"list": []},
        "links": [{"title": "SMS archive", "url": "https://sms.lab.gn.al", "type": "link", "targetBlank": True}],
        "panels": p,
    }


def vps_metrics(root):
    """Metric names the VPS-side exporter declares (its # HELP lines)."""
    script = root / "tailnet" / "tailnet-peer-exporter" / "exporter.sh"
    return set(re.findall(r"^# HELP (tailnet_\w+) ", script.read_text(), re.M))


def check(dash, root):
    declared = set(PHONE_METRICS) | vps_metrics(root)
    used = set()
    for panel in dash["panels"]:
        for target in panel.get("targets", []):
            used |= set(re.findall(r"\b((?:phone|tailnet)_[a-z0-9_]+)\b", target.get("expr", "")))
    unknown = sorted(used - declared)
    if unknown:
        sys.exit("metrics used but not declared by an exporter: %s" % ", ".join(unknown))
    ids = [panel["id"] for panel in dash["panels"]]
    assert len(ids) == len(set(ids)), "duplicate panel ids"
    return len(used)


def main():
    root = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent.parent.parent / "cn-root-docker"
    out = root / "tailnet" / "grafana" / "provisioning" / "dashboards" / "phone.json"
    if not out.parent.is_dir():
        sys.exit("not a cn-root-docker checkout: %s" % root)
    dash = phone()
    used = check(dash, root)
    out.write_text(json.dumps(dash, indent=2, sort_keys=False) + "\n")
    print("wrote %s (%d panels, %d exporter metrics used)" % (out, len(dash["panels"]), used))


if __name__ == "__main__":
    main()
