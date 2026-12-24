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
import time
import uuid

_OP_HANDSHAKE = 0
_OP_FRAME = 1
_OP_CLOSE = 2
_OP_PING = 3
_OP_PONG = 4

_TIMEOUT = 5  # seconds to wait for Discord to answer
_MAX_FRAME = 1024 * 1024  # far above any reply we expect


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
        try:
            self._handshake()
        except Exception:
            self.close()
            raise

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
                s.settimeout(_TIMEOUT)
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
        error = self._error(self._read_reply())
        if error:
            raise DiscordIPCError(error)

    @staticmethod
    def _error(reply):
        """Return the message of an ERROR reply, or None if it isn't one."""
        if reply.get("evt") != "ERROR":
            return None
        detail = reply.get("data")
        msg = detail.get("message") if isinstance(detail, dict) else None
        return msg or "rejected without a reason"

    # -- activity -----------------------------------------------------------

    def set_activity(self, activity):
        """Returns Discord's error message if it rejected the activity."""
        return self._frame(
            {"cmd": "SET_ACTIVITY", "args": {"pid": os.getpid(), "activity": activity}}
        )

    def clear_activity(self):
        self.set_activity(None)

    def _frame(self, payload):
        payload["nonce"] = str(uuid.uuid4())
        self._write(_OP_FRAME, payload)
        return self._error(self._read_reply())

    # -- framing ----------------------------------------------------------

    def _write(self, op, payload):
        data = json.dumps(payload).encode("utf-8")
        buf = struct.pack("<II", op, len(data)) + data
        if self._sock is not None:
            self._sock.sendall(buf)
        else:
            self._pipe.write(buf)
            self._pipe.flush()

    def _read_reply(self):
        """Return the next reply, dealing with control frames along the way."""
        deadline = time.monotonic() + _TIMEOUT
        while True:
            op, data = self._read(deadline)
            if op == _OP_PING:
                self._write(_OP_PONG, data)
                continue
            if not isinstance(data, dict):
                raise DiscordIPCError("unexpected reply from Discord")
            if op == _OP_CLOSE:
                msg = data.get("message") or "no reason given"
                raise DiscordIPCError(f"Discord closed the connection: {msg}")
            return data

    def _read(self, deadline):
        op, length = struct.unpack("<II", self._recv_exact(8, deadline))
        if length > _MAX_FRAME:
            raise DiscordIPCError(f"oversized frame from Discord ({length} bytes)")
        return op, json.loads(self._recv_exact(length, deadline).decode("utf-8"))

    def _recv_exact(self, n, deadline):
        out = b""
        while len(out) < n:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DiscordIPCError("timed out waiting for Discord")
            if self._sock is not None:
                self._sock.settimeout(remaining)
                chunk = self._sock.recv(n - len(out))
                self._sock.settimeout(_TIMEOUT)
            else:
                # A blocking pipe read can't be interrupted, not even by
                # closing the pipe, so only read what has already arrived.
                available = self._pipe_available()
                if not available:
                    time.sleep(0.01)
                    continue
                chunk = self._pipe.read(min(available, n - len(out)))
            if not chunk:
                raise DiscordIPCError("Discord closed the connection")
            out += chunk
        return out

    def _pipe_available(self):
        import _winapi
        import msvcrt

        return _winapi.PeekNamedPipe(msvcrt.get_osfhandle(self._pipe.fileno()), 0)[0]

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
