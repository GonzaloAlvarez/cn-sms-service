"""Exporter rendering, the Loki spool and the watchdog round, without a phone."""

import json
import pathlib
import re

import pytest

from cnphone import collect, loki, metrics, parse, watchdog

FIX = pathlib.Path(__file__).parent / "fixtures"
NOW = 1797370000.0


def fx(name):
    return (FIX / (name + ".txt")).read_text()


def snapshot(adb=True):
    snap = {
        "now": NOW,
        "battery": parse.battery(fx("termux_battery_status")),
        "wifi": parse.wifi(fx("termux_wifi")),
        "meminfo": parse.meminfo(fx("proc_meminfo")),
        "storage": {"total_bytes": 100 * 2**30, "free_bytes": 64 * 2**30},
        "adb": adb, "fast": None, "slow": None, "static": None, "download": None,
    }
    if adb:
        snap["fast"] = {"stat": fx("proc_stat"), "loadavg": fx("proc_loadavg"), "netdev": fx("proc_net_dev")}
        snap["slow"] = {
            "exit_tailscale": fx("exitinfo_tailscale"), "exit_droidvnc": fx("exitinfo_droidvnc"),
            "exit_smsgate": fx("exitinfo_smsgate"), "exit_termux": "",
            "always_on": "null", "deviceidle": fx("deviceidle"),
            "telephony": fx("telephony"), "thermal": fx("thermal"),
        }
        snap["static"] = {"versions": fx("versions"),
                          "props": "ro.product.model=HD1905\nro.build.version.release=12\n"}
        snap["download"] = (NOW - 60, {"bps": 2500000.0, "ts": NOW - 60})
    return snap


WATCHDOG = {
    "ts": NOW - 5, "mode": "observe", "spool": 3,
    "last": {"vpn_up": True, "ping_ok": True, "ping_ms": 132.0, "internet_up": True, "sshd_ok": True,
             "smsgate_ok": True, "vnc_ok": True, "vnc_seconds": 0.012, "vnc_accessibility": True,
             "adb_armed": True, "tunnel_ok": False, "supervisor_ok": False},
    "targets": {"tailscale": {"down_since": None}, "vnc": {"down_since": NOW - 300}},
    "repairs": {"vnc|vnc_start|observed": 2},
}


def samples(text):
    out = {}
    for line in text.splitlines():
        if line and not line.startswith("#"):
            m = re.match(r"^([a-z_0-9]+)(\{[^}]*\})? (\S+)$", line)
            assert m, "not exposition format: %r" % line
            out[m.group(1) + (m.group(2) or "")] = float(m.group(3))
    return out


def test_full_render_is_valid_and_complete():
    text = collect.build(snapshot(), WATCHDOG, NOW).render()
    s = samples(text)
    assert s["phone_battery_level_percent"] == 100
    assert s["phone_battery_plugged"] == 1
    assert s['phone_wifi_info{ip="192.168.1.50"}'] == 1
    assert s["phone_exporter_adb_data"] == 1
    assert s['phone_cpu_seconds_total{mode="idle"}'] > 1e6
    assert s["phone_boot_time_seconds"] == 1786639466
    assert s['phone_network_receive_bytes_total{iface="wlan0"}'] == 21901046477
    assert s["phone_tailscale_always_on"] == 0
    assert s['phone_battery_exempt{app="droidvnc"}'] == 0 and s['phone_battery_exempt{app="tailscale"}'] == 1
    assert s['phone_cell_voice_in_service{slot="0"}'] == 1 and s['phone_cell_data_in_service{slot="1"}'] == 0
    assert s['phone_temperature_celsius{sensor="cpu"}'] == 27.8
    assert s['phone_app_info{app="droidvnc",version="2.22.3"}'] == 1
    assert s['phone_service_up{service="tunnel"}'] == 0 and s['phone_service_up{service="vnc"}'] == 1
    assert s['phone_service_up{service="supervisor"}'] == 0
    assert s["phone_tailnet_ping_seconds"] == 0.132
    assert s['phone_watchdog_target_down_seconds{target="vnc"}'] == 300
    assert s['phone_watchdog_target_down_seconds{target="tailscale"}'] == 0
    assert s['phone_watchdog_repairs_total{action="vnc_start",result="observed",target="vnc"}'] == 2
    assert s["phone_watchdog_enforcing"] == 0
    assert s["phone_internet_download_bytes_per_second"] == 2500000.0
    # every HELP/TYPE pair is declared once and every sample belongs to a declared metric
    declared = re.findall(r"^# TYPE (\S+) ", text, re.M)
    assert len(declared) == len(set(declared))
    assert {k.split("{")[0] for k in s} <= set(metrics.NAMES)


def test_render_without_adb_keeps_what_termux_can_read():
    s = samples(collect.build(snapshot(adb=False), WATCHDOG, NOW).render())
    assert s["phone_exporter_adb_data"] == 0
    assert s["phone_battery_level_percent"] == 100 and s["phone_wifi_connected"] == 1
    assert s["phone_memory_total_bytes"] > 0 and s["phone_storage_free_bytes"] > 0
    assert not any(k.startswith(("phone_cpu_seconds_total", "phone_app_", "phone_cell_")) for k in s)


def test_render_with_nothing_at_all():
    empty = {"now": NOW, "battery": None, "wifi": None, "meminfo": None, "storage": None,
             "adb": False, "fast": None, "slow": None, "static": None, "download": None}
    s = samples(collect.build(empty, None, NOW).render())
    assert s == {"phone_exporter_last_collect_timestamp_seconds": NOW, "phone_exporter_adb_data": 0}


def test_undeclared_metric_is_refused():
    with pytest.raises(KeyError):
        metrics.Registry().add("phone_made_up", 1)


def test_label_escaping():
    reg = metrics.Registry()
    reg.add("phone_wifi_info", 1, ip='a"b\\c')
    assert 'ip="a\\"b\\\\c"' in reg.render()


# ---- Loki spool ---------------------------------------------------------------------------

def ev(ts, level="info", detail="x"):
    return {"ts": ts, "level": level, "target": "tailscale", "event": "down", "detail": detail}


def test_spool_flush_keeps_original_timestamps_and_order(tmp_path):
    path = tmp_path / "spool"
    for i in range(3):
        loki.spool(ev(1000 + i, "warn" if i == 1 else "info"), path)
    sent = []
    waiting, outcome = loki.flush(path, send=lambda body: sent.append(body) or 204)
    assert (waiting, outcome) == (0, "sent")
    streams = {s["stream"]["level"]: s for s in sent[0]["streams"]}
    assert [v[0] for v in streams["info"]["values"]] == ["1000000000000", "1002000000000"]
    assert streams["warn"]["stream"] == {"host": "oneplus-7t", "stack": "cn-phone",
                                         "job": "phone-watchdog", "level": "warn"}
    assert json.loads(streams["warn"]["values"][0][1])["ts"] == 1001


def test_spool_survives_an_outage_and_a_server_error(tmp_path):
    path = tmp_path / "spool"
    loki.spool(ev(1), path)
    assert loki.flush(path, send=lambda body: None) == (1, "kept")
    assert loki.flush(path, send=lambda body: 503) == (1, "kept")
    assert loki.flush(path, send=lambda body: 204) == (0, "sent")
    assert loki.flush(path, send=lambda body: 204) == (0, "empty")


def test_rejected_batch_is_dropped_so_it_cannot_block_the_queue(tmp_path):
    path = tmp_path / "spool"
    for i in range(loki.BATCH + 5):
        loki.spool(ev(i), path)
    assert loki.flush(path, send=lambda body: 400) == (5, "dropped-rejected")
    assert loki.flush(path, send=lambda body: 204) == (0, "sent")


def test_unreadable_lines_do_not_stick(tmp_path):
    path = tmp_path / "spool"
    path.write_text("not json\n{}\n")
    assert loki.flush(path, send=lambda body: 204) == (0, "dropped-unreadable")


def test_spool_is_capped(tmp_path):
    path = tmp_path / "spool"
    path.write_text("".join(json.dumps(ev(i)) + "\n" for i in range(loki.MAX_SPOOL + 50)))
    waiting, _ = loki.flush(path, send=lambda body: None)
    assert waiting == loki.MAX_SPOOL


# ---- watchdog round ------------------------------------------------------------------------

def looker(**overrides):
    def look(last, now):
        obs = {"vpn_up": True, "smsgate_ok": True, "adb_armed": True, "vnc_ok": True, "vnc_accessibility": True,
               "supervisor_ok": True}
        obs.update(overrides)
        return obs, dict(last, **obs)
    return look


def test_observe_mode_runs_nothing():
    ran, report = [], {}
    for now in (0, 60, 120, 180, 240, 300):
        events = watchdog.step(report, now, "observe", do=lambda *a: ran.append(a) or (True, "x"),
                               look=looker(vpn_up=False))
    assert ran == []
    assert report["repairs"] == {"tailscale|broadcast_connect|observed": 1,
                                 "tailscale|activity_connect|observed": 1}
    assert events[0]["event"] == "would-repair" and "nothing was run" in events[0]["detail"]


def test_enforce_mode_runs_the_due_repair_and_counts_the_result():
    ran, report = [], {}
    outcomes = iter([(True, "adb"), (False, "adb")])
    for now in (0, 60, 120, 180, 240, 300):
        watchdog.step(report, now, "enforce", do=lambda name, armed: ran.append((name, armed)) or next(outcomes),
                      look=looker(vpn_up=False))
    assert ran == [("broadcast_connect", True), ("activity_connect", True)]
    assert report["repairs"] == {"tailscale|broadcast_connect|ok": 1, "tailscale|activity_connect|failed": 1}
    assert report["mode"] == "enforce" and report["ts"] == 300


def test_lost_supervision_asks_the_termux_app_and_only_in_enforce_mode(monkeypatch):
    ran, report = [], {}
    for now in (0, 60, 120):
        watchdog.step(report, now, "observe", do=lambda *a: ran.append(a) or (True, "x"),
                      look=looker(supervisor_ok=False))
    assert ran == [] and report["repairs"] == {"supervisor|supervise|observed": 1}
    calls = []
    monkeypatch.setattr(watchdog, "run", lambda argv, timeout=0: calls.append(argv) or (0, ""))
    assert watchdog.execute("supervise", False) == (True, "local"), "works without adb"
    assert calls == [["phone-supervise", "request"]]


def test_metric_is_absent_until_the_watchdog_has_looked():
    old = dict(WATCHDOG, last={k: v for k, v in WATCHDOG["last"].items() if k != "supervisor_ok"})
    s = samples(collect.build(snapshot(), old, NOW).render())
    assert 'phone_service_up{service="supervisor"}' not in s and 'phone_service_up{service="vnc"}' in s


def test_report_round_trips_through_json():
    report = {}
    watchdog.step(report, 0, "observe", look=looker(vpn_up=False))
    report = json.loads(json.dumps(report))
    events = watchdog.step(report, 120, "observe", look=looker(vpn_up=False))
    assert [e["event"] for e in events] == ["would-repair"]


def test_no_repair_command_is_destructive():
    denied = ("force-stop", "svc wifi", "svc data", "reboot", "pm clear", "pm uninstall", "kill", "rm ",
              "settings put global", "wipe", "factory", "disable")
    for name, (kind, command) in watchdog.REPAIRS.items():
        assert kind in ("am", "adb", "local")
        for word in denied:
            assert word not in command, "%s contains %r" % (name, word)
    assert set(watchdog.REPAIRS) == {a for p in __import__("cnphone.decide").decide.POLICY.values()
                                     for a in p["ladder"]}


def test_execute_picks_adb_when_armed_and_termux_otherwise(monkeypatch):
    calls = []
    monkeypatch.setattr(watchdog, "adb_shell", lambda script, timeout=0: calls.append(("adb", script)) or (0, ""))
    monkeypatch.setattr(watchdog, "run", lambda argv, timeout=0: calls.append(("run", argv)) or (0, ""))
    assert watchdog.execute("broadcast_connect", True) == (True, "adb")
    assert watchdog.execute("broadcast_connect", False) == (True, "termux")
    assert watchdog.execute("vnc_enable_accessibility", False) == (False, "adb-not-armed")
    assert watchdog.execute("vnc_start", False) == (True, "local")
    assert calls[0][1].startswith("am broadcast -n com.tailscale.ipn/.IPNReceiver")
    assert calls[1] == ("run", ["am", "broadcast", "-n", "com.tailscale.ipn/.IPNReceiver",
                                "-a", "com.tailscale.ipn.CONNECT_VPN"])
    assert calls[2] == ("run", ["phone-vnc", "start"])
