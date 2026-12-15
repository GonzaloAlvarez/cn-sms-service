"""Prometheus text rendering. METRICS is the single declared list of what the phone exports;
the dashboard builder checks its expressions against it."""

METRICS = (
    ("phone_info", "gauge", "Static facts about the device (always 1)."),
    ("phone_app_info", "gauge", "Installed version of each app that matters (always 1)."),
    ("phone_boot_time_seconds", "gauge", "Unix time the phone booted."),
    ("phone_exporter_adb_data", "gauge", "1 when the values that need adb are fresh, 0 when adb is not armed."),
    ("phone_exporter_last_collect_timestamp_seconds", "gauge", "Unix time of the exporter's last collection."),
    ("phone_battery_level_percent", "gauge", "Battery level."),
    ("phone_battery_temperature_celsius", "gauge", "Battery temperature."),
    ("phone_battery_voltage_volts", "gauge", "Battery voltage."),
    ("phone_battery_plugged", "gauge", "1 when on a charger, 0 when on battery."),
    ("phone_battery_state_info", "gauge", "Charging status, health and power source as labels (always 1)."),
    ("phone_cpu_seconds_total", "counter", "CPU time by mode, all cores (from /proc/stat, needs adb)."),
    ("phone_load1", "gauge", "1-minute load average (needs adb)."),
    ("phone_load5", "gauge", "5-minute load average (needs adb)."),
    ("phone_load15", "gauge", "15-minute load average (needs adb)."),
    ("phone_memory_total_bytes", "gauge", "Total memory."),
    ("phone_memory_available_bytes", "gauge", "Available memory."),
    ("phone_storage_total_bytes", "gauge", "Size of the data partition."),
    ("phone_storage_free_bytes", "gauge", "Free space on the data partition."),
    ("phone_temperature_celsius", "gauge", "Hottest CPU core, hottest GPU and skin temperature (needs adb)."),
    ("phone_wifi_connected", "gauge", "1 when associated to Wi-Fi with an address."),
    ("phone_wifi_rssi_dbm", "gauge", "Wi-Fi signal strength."),
    ("phone_wifi_link_speed_mbps", "gauge", "Negotiated Wi-Fi link speed."),
    ("phone_wifi_frequency_mhz", "gauge", "Wi-Fi channel frequency."),
    ("phone_wifi_info", "gauge", "LAN address as a label (always 1)."),
    ("phone_network_receive_bytes_total", "counter", "Bytes received per interface (needs adb)."),
    ("phone_network_transmit_bytes_total", "counter", "Bytes sent per interface (needs adb)."),
    ("phone_cell_voice_in_service", "gauge", "1 when the SIM is registered for voice and SMS (needs adb)."),
    ("phone_cell_data_in_service", "gauge", "1 when the SIM is registered for mobile data (needs adb)."),
    ("phone_cell_signal_level", "gauge", "Signal bars 0-4 per SIM (needs adb)."),
    ("phone_internet_up", "gauge", "1 when the public internet answers (HTTPS to the VPS)."),
    ("phone_internet_download_bytes_per_second", "gauge", "Result of the last periodic download test."),
    ("phone_internet_download_timestamp_seconds", "gauge", "Unix time of the last download test."),
    ("phone_tailnet_vpn_up", "gauge", "1 when the Tailscale interface exists with the tailnet address."),
    ("phone_tailnet_ping_success", "gauge", "1 when the VPS answers a ping over the tailnet."),
    ("phone_tailnet_ping_seconds", "gauge", "Round-trip time to the VPS over the tailnet."),
    ("phone_tailscale_always_on", "gauge", "1 when Android's Always-on VPN is set to Tailscale (needs adb)."),
    ("phone_battery_exempt", "gauge", "1 when the app is exempt from battery optimisation (needs adb)."),
    ("phone_service_up", "gauge", "Health of each local service as the watchdog last saw it."),
    ("phone_vnc_http_seconds", "gauge", "Time droidVNC-NG's web server took to serve its page."),
    ("phone_app_last_exit_timestamp_seconds", "gauge", "Unix time an app's process last ended, with Android's reason (needs adb)."),
    ("phone_app_exits_24h", "gauge", "Process exits Android recorded for the app in the last 24 hours (needs adb)."),
    ("phone_watchdog_enforcing", "gauge", "1 when the watchdog may repair, 0 when it only observes."),
    ("phone_watchdog_last_run_timestamp_seconds", "gauge", "Unix time of the watchdog's last round."),
    ("phone_watchdog_target_down_seconds", "gauge", "How long the watchdog has seen a target down (0 when healthy)."),
    ("phone_watchdog_repairs_total", "counter", "Repairs attempted by the watchdog, by result."),
    ("phone_watchdog_loki_spool_lines", "gauge", "Watchdog events waiting to be delivered to Loki."),
)

NAMES = tuple(name for name, _type, _help in METRICS)


def _escape(value):
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


class Registry:
    """Collects samples; renders them grouped by metric in declaration order."""

    def __init__(self):
        self._samples = {}

    def add(self, name, value, **labels):
        if value is None:
            return
        if name not in NAMES:
            raise KeyError("undeclared metric: %s" % name)
        if isinstance(value, bool):
            value = int(value)
        self._samples.setdefault(name, []).append((labels, value))

    def render(self):
        lines = []
        for name, kind, text in METRICS:
            samples = self._samples.get(name)
            if not samples:
                continue
            lines.append("# HELP %s %s" % (name, text))
            lines.append("# TYPE %s %s" % (name, kind))
            for labels, value in samples:
                label_text = ",".join('%s="%s"' % (k, _escape(v)) for k, v in sorted(labels.items()))
                number = repr(float(value)) if isinstance(value, float) else str(value)
                lines.append("%s%s %s" % (name, "{%s}" % label_text if label_text else "", number))
        return "\n".join(lines) + "\n"
