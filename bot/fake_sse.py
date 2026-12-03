#!/usr/bin/env python3
"""Local fake of the tracker SSE /api/mempool/stream, fed from a recorder pending JSONL.
python3 fake_sse.py records/<tag>_pending.jsonl --port 8765 [--with-fields] [--speed 1] [--batch]
--with-fields adds from/input/gas/nonce (the proposed tracker change). --batch sends {txs:[...]} per event."""
import sys, os, json, time, argparse, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from consumer import to_tracker_shape


def make_server(path, port=0, with_fields=False, speed=0.0, batch=False, limit=None):
    rows = [json.loads(l) for l in open(path) if l.strip().endswith("}")][:limit]

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if not self.path.startswith("/api/mempool/stream"):
                self.send_response(404); self.end_headers(); return
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("cache-control", "no-cache")
            self.end_headers()
            t0 = w0 = None
            try:
                self.wfile.write(b": hello\n\n")
                for i in range(0, len(rows), 5 if batch else 1):
                    chunk = rows[i:i + (5 if batch else 1)]
                    if speed:
                        t = chunk[0]["t"]
                        if t0 is None:
                            t0, w0 = t, time.time()
                        dt = (t - t0) / speed - (time.time() - w0)
                        if dt > 0:
                            time.sleep(dt)
                    objs = [to_tracker_shape(r, with_fields) for r in chunk if "h" in r]
                    payload = {"txs": objs} if batch else objs[0]
                    self.wfile.write(b"event: tx\ndata: " + json.dumps(payload).encode() + b"\n\n")
                self.wfile.write(b"event: end\ndata: {}\n\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("path"); ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--with-fields", action="store_true"); ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--batch", action="store_true")
    a = ap.parse_args()
    s = make_server(a.path, a.port, a.with_fields, a.speed, a.batch)
    print(f"fake SSE on http://127.0.0.1:{s.server_address[1]}/api/mempool/stream")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        s.shutdown()
