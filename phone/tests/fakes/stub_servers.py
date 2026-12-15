"""Stand-ins for SMSGate (:8080 /health), droidVNC-NG's web page (:5800 /vnc.html) and Loki (:3100)."""
import http.server, json, sys, threading

pushed = sys.argv[1]


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        ok = self.path in ("/health", "/vnc.html")
        self.send_response(200 if ok else 404); self.send_header("Content-Length", "2"); self.end_headers()
        self.wfile.write(b"ok")

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        with open(pushed, "a") as fh:
            fh.write(json.dumps(json.loads(body)) + "\n")
        self.send_response(204); self.end_headers()

    def log_message(self, *a):
        pass


for port in (8080, 5800, 3100):
    threading.Thread(target=http.server.ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever, daemon=True).start()
threading.Event().wait()
