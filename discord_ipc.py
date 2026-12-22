"""Tiny Discord IPC (rich presence) client - no third-party dependencies.

Implements just enough of the Discord IPC protocol to perform a handshake and
send `SET_ACTIVITY` frames over the local named pipe / unix socket that the
Discord desktop client exposes.
"""

import json
import os
import socket
import struct
import sys
import uuid

_OP_HANDSHAKE = 0
_OP_FRAME = 1


class DiscordIPCError(Exception):
    pass


class DiscordIPC:
    def __init__(self, client_id):
        self.client_id = str(client_id)
        self._sock = None  # unix socket
        self._pipe = None  # windows named pipe file object

    # -- connection -----------------------------------------------------------

    def connect(self):
        if sys.platform == "win32":
            self._connect_windows()
        else:
            self._connect_unix()
        self._handshake()

    def _connect_windows(self):
        last = None
        for i in range(10):
            path = rf"\\?\pipe\discord-ipc-{i}"
            try:
                # long-lived handle; closed in close(), not a context manager
                self._pipe = open(path, "r+b", buffering=0)  # noqa: SIM115
                return
            except OSError as e:
                last = e
        raise DiscordIPCError(f"could not connect to Discord ({last})")

    def _connect_unix(self):
        base = (
            os.environ.get("XDG_RUNTIME_DIR")
            or os.environ.get("TMPDIR")
            or os.environ.get("TMP")
            or os.environ.get("TEMP")
            or "/tmp"
        )
        subdirs = (
            "",
            "app/com.discordapp.Discord/",
            "snap.discord/",
            "app/com.discordapp.DiscordCanary/",
        )
        last = None
        for sub in subdirs:
            for i in range(10):
                path = os.path.join(base, sub, f"discord-ipc-{i}")
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    s.connect(path)
                    self._sock = s
                    return
                except OSError as e:
                    last = e
                    s.close()
        raise DiscordIPCError(f"could not connect to Discord ({last})")

    def _handshake(self):
        self._write(_OP_HANDSHAKE, {"v": 1, "client_id": self.client_id})
        _op, data = self._read()
        if data.get("evt") == "ERROR":
            msg = data.get("data", {}).get("message", "handshake rejected")
            raise DiscordIPCError(msg)

    # -- activity -----------------------------------------------------------

    def set_activity(self, activity):
        self._frame(
            {"cmd": "SET_ACTIVITY", "args": {"pid": os.getpid(), "activity": activity}}
        )

    def clear_activity(self):
        self.set_activity(None)

    def _frame(self, payload):
        payload["nonce"] = str(uuid.uuid4())
        self._write(_OP_FRAME, payload)
        self._read()

    # -- framing ----------------------------------------------------------

    def _write(self, op, payload):
        data = json.dumps(payload).encode("utf-8")
        buf = struct.pack("<II", op, len(data)) + data
        if self._sock is not None:
            self._sock.sendall(buf)
        else:
            self._pipe.write(buf)
            self._pipe.flush()

    def _read(self):
        header = self._recv_exact(8)
        _op, length = struct.unpack("<II", header)
        return _op, json.loads(self._recv_exact(length).decode("utf-8"))

    def _recv_exact(self, n):
        out = b""
        while len(out) < n:
            if self._sock is not None:
                chunk = self._sock.recv(n - len(out))
            else:
                chunk = self._pipe.read(n - len(out))
            if not chunk:
                raise DiscordIPCError("Discord closed the connection")
            out += chunk
        return out

    # -- teardown ----------------------------------------------------------

    def close(self):
        try:
            if self._sock is not None:
                self._sock.close()
            if self._pipe is not None:
                self._pipe.close()
        except OSError:
            pass
        self._sock = self._pipe = None
