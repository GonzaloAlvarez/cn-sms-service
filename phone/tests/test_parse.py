"""Parsers against outputs captured from the real phone (identifiers scrubbed)."""

import pathlib

from cnphone import parse

FIX = pathlib.Path(__file__).parent / "fixtures"


def fx(name):
    return (FIX / (name + ".txt")).read_text()


def test_battery():
    b = parse.battery(fx("termux_battery_status"))
    assert b["level"] == 100
    assert b["plugged"] == "ac" and b["charging_source"] == 1
    assert b["status"] == "full" and b["health"] == "good"
    assert 4.0 < b["voltage_v"] < 4.5
    assert 10 < b["temperature_c"] < 50


def test_battery_unplugged_and_garbage():
    b = parse.battery('{"percentage": 41, "plugged": "UNPLUGGED", "status": "DISCHARGING"}')
    assert b["charging_source"] == 0 and b["level"] == 41 and b["voltage_v"] is None
    assert parse.battery("") is None
    assert parse.battery("Termux:API is not installed") is None
    assert parse.battery("[1, 2]") is None


def test_wifi():
    w = parse.wifi(fx("termux_wifi"))
    assert w["connected"] is True
    assert w["rssi_dbm"] == -42 and w["link_speed_mbps"] == 866 and w["frequency_mhz"] == 5580
    assert w["ip"] == "192.168.1.50"


def test_wifi_disconnected():
    w = parse.wifi('{"supplicant_state": "DISCONNECTED", "ip": "0.0.0.0", "rssi": -127}')
    assert w["connected"] is False and w["ip"] == ""


def test_proc_stat():
    s = parse.proc_stat(fx("proc_stat"))
    assert set(s["cpu"]) == set(parse.CPU_MODES)
    assert s["cpu"]["idle"] > s["cpu"]["user"] > 0
    assert s["btime"] == 1786639466
    assert parse.proc_stat("")["cpu"] == {}


def test_meminfo():
    m = parse.meminfo(fx("proc_meminfo"))
    assert m["total_bytes"] == 7640228 * 1024
    assert 0 < m["available_bytes"] < m["total_bytes"]
    assert parse.meminfo("nothing") is None


def test_net_dev_drops_idle_interfaces():
    n = parse.net_dev(fx("proc_net_dev"))
    assert set(n) == {"wlan0", "tun0"}
    assert n["wlan0"] == (21901046477, 4641728678)
    assert n["tun0"] == (3225445, 91830938)


def test_loadavg():
    assert parse.loadavg(fx("proc_loadavg")) == (4.20, 4.25, 4.27)
    assert parse.loadavg("") is None
    assert parse.loadavg("a b c") is None


def test_exit_info_droidvnc():
    records = parse.exit_info(fx("exitinfo_droidvnc"))
    assert len(records) >= 5
    newest = records[0]
    assert newest["reason"] == "other_kills_by_system"
    assert newest["subreason_code"] == 2011
    assert newest["process"] == "net.christianbeier.droidvnc_ng"
    assert all(a["timestamp"] >= b["timestamp"] for a, b in zip(records, records[1:]))


def test_exit_info_tailscale_shows_the_update_stop():
    records = parse.exit_info(fx("exitinfo_tailscale"))
    assert records, "the capture holds the two Play Store update stops"
    assert records[0]["reason"] == "user_requested"
    assert "installPackageLI" in records[0]["description"]
    assert parse.exit_info("") == []


def test_iface_address():
    text = fx("ifconfig")
    assert parse.iface_address(text, "tun0") == "100.64.0.33"
    assert parse.iface_address(text, "wlan0") == "192.168.1.50"
    assert parse.iface_address(text, "tun1") is None
    without_tun = text.split("tun0:")[0] + "wlan0:" + text.split("wlan0:")[1]
    assert parse.iface_address(without_tun, "tun0") is None


def test_telephony_two_sims_voice_only():
    slots = parse.telephony(fx("telephony"))
    assert len(slots) == 2
    assert all(s["voice"] and not s["data"] for s in slots)
    assert slots[0]["level"] == 4


def test_thermal():
    t = parse.thermal(fx("thermal"))
    # the live HAL list (CPU 26-28 C), not the stale cached one (CPU 47-54 C)
    assert t["cpu_max_c"] == 27.8
    assert t["battery_c"] == 21.7
    assert t["skin_c"] == 22.935
    cached_only = fx("thermal").split("Current temperatures from HAL:")[0]
    assert parse.thermal(cached_only)["cpu_max_c"] == 54.0
    assert parse.thermal("")["cpu_max_c"] is None


def test_ping():
    p = parse.ping(fx("ping"))
    assert p["ok"] and p["loss_pct"] == 0.0 and 100 < p["avg_ms"] < 200
    lost = parse.ping("3 packets transmitted, 0 received, 100% packet loss, time 2051ms")
    assert not lost["ok"] and lost["avg_ms"] is None and lost["loss_pct"] == 100.0
    assert not parse.ping("connect: Network is unreachable")["ok"]


def test_deviceidle():
    exempt = parse.deviceidle(fx("deviceidle"))
    assert {"com.termux", "com.tailscale.ipn", "me.capcom.smsgateway"} <= exempt
    assert "net.christianbeier.droidvnc_ng" not in exempt


def test_versions():
    v = parse.versions(fx("versions"))
    assert v["net.christianbeier.droidvnc_ng"] == "2.22.3"
    assert v["com.tailscale.ipn"].startswith("1.106.5")


def test_sections():
    out = parse.sections("noise\n@@@ a\n1\n2\n@@@ b\n\n@@@ c\nx")
    assert out == {"a": "1\n2", "b": "", "c": "x"}


def test_tailnet_is_found_by_address_whatever_the_interface_is_called():
    text = fx("ifconfig")
    assert parse.has_address(text, "100.64.0.33")
    assert parse.has_address(text.replace("tun0:", "tun1:"), "100.64.0.33"), "Android renames the VPN interface"
    assert not parse.has_address(text, "100.64.0.3"), "a prefix of the address is not the address"
    assert not parse.has_address(text.split("tun0:")[0], "100.64.0.33")
