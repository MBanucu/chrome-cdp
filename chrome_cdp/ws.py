"""A WebSocket client, because the DevTools Protocol speaks nothing else.

Chrome's remote debugging port is HTTP for discovery (`/json/list`,
`/json/version`) and WebSocket for everything after that. The HTTP half is
`urllib`; this file is the WebSocket half, written against RFC 6455 with the
standard library only so the tool installs anywhere `adb` exists, including
Termux on the phone itself.

Only what a CDP client needs is implemented: masked client text frames, and
reassembly of whatever the server sends (Chrome will answer a screenshot in a
single frame of several megabytes, so the 64-bit length path matters), plus
pings, which Chrome sends on an idle socket.
"""

import base64
import os
import socket
import struct

__all__ = ["WebSocket", "WebSocketError"]


class WebSocketError(RuntimeError):
    """The socket closed, or the upgrade was refused."""


class WebSocket:
    """One ws:// connection. `recv` returns whole text messages."""

    def __init__(self, url, timeout=20.0):
        if not url.startswith("ws://"):
            raise WebSocketError(f"only ws:// is supported, got {url!r}")
        hostport, _, path = url[len("ws://"):].partition("/")
        host, _, port = hostport.partition(":")
        port = int(port or 80)
        self.timeout = timeout
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        self._buf = b""
        key = base64.b64encode(os.urandom(16)).decode()
        request = (
            f"GET /{path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(request.encode())
        head = self._read_until(b"\r\n\r\n")
        status = head.split(b"\r\n", 1)[0]
        if b" 101 " not in status:
            # Chrome answers a bad target id with a 500 and a JSON body.
            raise WebSocketError(
                f"websocket upgrade refused: {status.decode('utf-8', 'replace')}")

    # -- raw socket ---------------------------------------------------------

    def _read_until(self, marker):
        while marker not in self._buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise WebSocketError("connection closed during handshake")
            self._buf += chunk
        head, _, self._buf = self._buf.partition(marker)
        return head

    def _recv_exact(self, count):
        while len(self._buf) < count:
            chunk = self.sock.recv(262144)
            if not chunk:
                raise WebSocketError("chrome closed the connection")
            self._buf += chunk
        data, self._buf = self._buf[:count], self._buf[count:]
        return data

    # -- frames -------------------------------------------------------------

    def _send_frame(self, opcode, payload):
        length = len(payload)
        header = bytearray([0x80 | opcode])  # FIN set, no fragmentation
        if length < 126:
            header.append(0x80 | length)
        elif length < 1 << 16:
            header.append(0x80 | 126)
            header += struct.pack(">H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", length)
        mask = os.urandom(4)
        header += mask
        masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def send(self, text):
        self._send_frame(0x1, text.encode("utf-8"))

    def recv(self):
        """The next text message, pings and pongs handled invisibly."""
        chunks = []
        while True:
            first, second = self._recv_exact(2)
            opcode = first & 0x0F
            fin = bool(first & 0x80)
            length = second & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if second & 0x80 else None
            data = self._recv_exact(length)
            if mask:
                data = bytes(byte ^ mask[i % 4] for i, byte in enumerate(data))
            if opcode == 0x8:
                raise WebSocketError("chrome closed the websocket")
            if opcode == 0x9:
                self._send_frame(0xA, data)
                continue
            if opcode == 0xA:
                continue
            chunks.append(data)
            if fin:
                return b"".join(chunks).decode("utf-8", "replace")

    def close(self):
        try:
            self._send_frame(0x8, b"")
        except OSError:
            pass
        finally:
            try:
                self.sock.close()
            except OSError:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
