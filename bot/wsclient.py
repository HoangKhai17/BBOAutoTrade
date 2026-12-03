"""Minimal stdlib WebSocket client (RFC 6455, text frames, client masking, ping/pong). No pip deps."""
import os, ssl, socket, base64, struct, json, hashlib
from urllib.parse import urlparse


class WSClosed(Exception):
    pass


class WS:
    def __init__(self, url, timeout=10):
        u = urlparse(url)
        self.url = url
        port = u.port or (443 if u.scheme == "wss" else 80)
        raw = socket.create_connection((u.hostname, port), timeout=timeout)
        if u.scheme == "wss":
            ctx = ssl.create_default_context()
            raw = ctx.wrap_socket(raw, server_hostname=u.hostname)
        self.sock = raw
        key = base64.b64encode(os.urandom(16)).decode()
        path = (u.path or "/") + (("?" + u.query) if u.query else "")
        req = (f"GET {path} HTTP/1.1\r\nHost: {u.hostname}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nUser-Agent: Mozilla/5.0\r\n"
               f"Origin: https://{u.hostname}\r\n\r\n")
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            ch = self.sock.recv(4096)
            if not ch:
                raise WSClosed("handshake eof")
            buf += ch
            if len(buf) > 65536:
                raise WSClosed("handshake too large")
        head, self._rest = buf.split(b"\r\n\r\n", 1)
        status = head.split(b"\r\n", 1)[0]
        if b" 101 " not in status + b" ":
            raise WSClosed("handshake failed: " + status.decode(errors="replace"))
        acc = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
        if acc not in head:
            raise WSClosed("bad accept key")
        self._frag = b""

    def settimeout(self, t):
        self.sock.settimeout(t)

    def _send_frame(self, op, payload):
        hdr = bytes([0x80 | op])
        n = len(payload)
        if n < 126:
            hdr += bytes([0x80 | n])
        elif n < 65536:
            hdr += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            hdr += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(hdr + mask + body)

    def send(self, obj):
        self._send_frame(0x1, json.dumps(obj).encode())

    def ping(self):
        self._send_frame(0x9, b"r1")

    def _parse(self):
        """Try to parse one complete frame from self._rest. Returns (fin, op, data) or None (need more bytes)."""
        b = self._rest
        if len(b) < 2:
            return None
        b1, b2 = b[0], b[1]
        n = b2 & 0x7F
        i = 2
        if n == 126:
            if len(b) < 4:
                return None
            n = struct.unpack(">H", b[2:4])[0]
            i = 4
        elif n == 127:
            if len(b) < 10:
                return None
            n = struct.unpack(">Q", b[2:10])[0]
            i = 10
        m = None
        if b2 & 0x80:
            if len(b) < i + 4:
                return None
            m = b[i:i + 4]
            i += 4
        if len(b) < i + n:
            return None
        data = b[i:i + n]
        if m:
            data = bytes(x ^ m[k % 4] for k, x in enumerate(data))
        self._rest = b[i + n:]
        return b1 & 0x80, b1 & 0x0F, data

    def recv(self):
        """Return next text message (str). Handles ping/pong/close. Raises socket.timeout if no full frame
        arrives within the socket timeout; partial frames stay buffered (safe to call again)."""
        while True:
            fr = self._parse()
            if fr is None:
                ch = self.sock.recv(65536)
                if not ch:
                    raise WSClosed("eof")
                self._rest += ch
                continue
            fin, op, data = fr
            if op == 0x8:
                raise WSClosed("server close " + data[2:].decode(errors="replace")[:100])
            if op == 0x9:
                self._send_frame(0xA, data)
                continue
            if op == 0xA:
                continue
            self._frag += data
            if fin:
                msg, self._frag = self._frag, b""
                return msg.decode("utf-8", "replace")

    def close(self):
        try:
            self._send_frame(0x8, struct.pack(">H", 1000))
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass
