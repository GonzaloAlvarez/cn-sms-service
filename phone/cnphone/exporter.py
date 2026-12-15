"""Prometheus exporter: collects every EXPORTER_INTERVAL seconds and serves the cached text.

It listens on the tailnet address only. When the Tailscale interface is gone it
stops listening and keeps collecting into ~/.local/state/cn-phone/metrics.prom,
then binds again when the address returns.
"""

import http.server
import threading
import time

from . import collect, config, parse
from .run import download_speed, run

_text = {"body": b""}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 (http.server API)
        if self.path == "/metrics":
            self._send(200, _text["body"], "text/plain; version=0.0.4; charset=utf-8")
        elif self.path == "/healthz":
            self._send(200, b"ok\n", "text/plain")
        else:
            self._send(404, b"not found\n", "text/plain")

    def _send(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # scrapes are not worth a log line each
        pass


def tailnet_address_present():
    return parse.iface_address(run(["ifconfig"], timeout=10)[1], config.TAILNET_IFACE) == config.TAILNET_IP


def start_server():
    try:
        server = http.server.ThreadingHTTPServer((config.TAILNET_IP, config.EXPORTER_PORT), Handler)
    except OSError:
        return None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print("listening on %s:%d" % (config.TAILNET_IP, config.EXPORTER_PORT), flush=True)
    return server


def stop_server(server):
    server.shutdown()
    server.server_close()
    print("tailnet address gone: stopped listening", flush=True)


def maybe_download(cache, snap, now):
    """Start the periodic download test in the background when it is due, on Wi-Fi only."""
    if not config.switch("download-test", True) or cache.get("download_running"):
        return
    last = cache.get("download")
    if last and now - last[1]["ts"] < config.DOWNLOAD_INTERVAL:
        return
    if not (snap.get("wifi") or {}).get("connected"):
        return

    def work():
        try:
            bps = download_speed(config.DOWNLOAD_URL)
            if bps:
                stamp = time.time()
                cache["download"] = (stamp, {"bps": bps, "ts": stamp})
        finally:
            cache["download_running"] = False

    cache["download_running"] = True
    threading.Thread(target=work, daemon=True).start()


def main():
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    cache, server = {}, None
    while True:
        started = time.time()
        present = tailnet_address_present()
        if server and not present:
            stop_server(server)
            server = None
        elif not server and present:
            server = start_server()
        snap = collect.gather(cache, started)
        maybe_download(cache, snap, started)
        body = collect.build(snap, collect.load_watchdog(), time.time()).render()
        _text["body"] = body.encode()
        collect.write_atomic(config.METRICS_FILE, body)
        time.sleep(max(5, config.EXPORTER_INTERVAL - (time.time() - started)))


if __name__ == "__main__":
    main()
