"""Regression tests. Standard library only: Anki and Discord are both faked.

Run with: python -m unittest discover -s tests
"""

import importlib
import json
import pathlib
import socket
import struct
import sys
import threading
import time
import types
import unittest
import uuid
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
PKG = "anki_rich_presence"


class FakeTimer:
    def __init__(self, *_):
        self.timeout = mock.Mock()
        self.interval = None

    def start(self, ms):
        self.setInterval(ms)

    def setInterval(self, ms):
        if not -(2**31) <= ms < 2**31:
            raise OverflowError("argument 1 overflowed")  # same as PyQt
        self.interval = ms

    def stop(self):
        self.interval = None


def load_addon():
    """Import the add-on against a stub `aqt`, without running its setup()."""
    mw = mock.MagicMock()
    mw.progress.busy.return_value = 0
    aqt = types.ModuleType("aqt")
    aqt.mw, aqt.gui_hooks = mw, mock.MagicMock()
    qt = types.ModuleType("aqt.qt")
    qt.QAction, qt.QTimer = mock.MagicMock(), FakeTimer
    utils = types.ModuleType("aqt.utils")
    utils.tooltip = lambda *_: None
    pkg = types.ModuleType(PKG)
    pkg.__path__ = [str(ROOT)]
    for name in [n for n in sys.modules if n.split(".")[0] == PKG]:
        del sys.modules[name]
    sys.modules.update({"aqt": aqt, "aqt.qt": qt, "aqt.utils": utils, PKG: pkg})
    return importlib.import_module(PKG + ".presence"), mw


presence, mw = load_addon()
discord_ipc = sys.modules[PKG + ".discord_ipc"]
stats = presence.stats


def frame(op, payload):
    data = json.dumps(payload).encode()
    return struct.pack("<II", op, len(data)) + data


READY = frame(1, {"cmd": "DISPATCH", "evt": "READY", "data": {"v": 1}})
OK = frame(1, {"cmd": "SET_ACTIVITY", "evt": None, "data": {}})


# -- IPC client ---------------------------------------------------------------


class SocketIPCTest(unittest.TestCase):
    """Runs the client over a local socket pair (the macOS / Linux code path)."""

    def setUp(self):
        self.ipc = discord_ipc.DiscordIPC("1")
        self.ipc._sock, self.server = socket.socketpair()
        self.server.settimeout(5)
        self.addCleanup(self.server.close)
        self.addCleanup(self.ipc.close)

    def send(self, data):
        self.server.sendall(data)

    def recv(self, n):
        out = b""
        while len(out) < n:
            out += self.server.recv(n - len(out))
        return out

    def recv_frame(self):
        op, length = struct.unpack("<II", self.recv(8))
        return op, json.loads(self.recv(length))

    def call(self, fn, *args):
        """Run a client call on a daemon thread, so a hang fails the test."""
        result = []

        def run():
            try:
                result.append(fn(*args))
            except Exception as e:
                result.append(e)

        t = threading.Thread(target=run, daemon=True)
        t.start()
        t.join(5)
        self.assertFalse(t.is_alive(), "IPC call hung")
        return result[0]

    def test_reply_split_into_small_chunks(self):
        def trickle():
            for i in range(len(READY)):
                self.send(READY[i : i + 1])
                time.sleep(0.001)

        t = threading.Thread(target=trickle)
        t.start()
        self.assertIsNone(self.call(self.ipc._handshake))
        t.join()

    def test_silent_discord_times_out(self):
        with mock.patch.object(discord_ipc, "_TIMEOUT", 0.2, create=True):
            result = self.call(self.ipc.set_activity, None)
        self.assertIsInstance(result, (OSError, discord_ipc.DiscordIPCError))

    def test_close_frame_rejects_handshake(self):
        self.send(frame(2, {"code": 4000, "message": "Invalid Client ID"}))
        result = self.call(self.ipc._handshake)
        self.assertIsInstance(result, discord_ipc.DiscordIPCError)
        self.assertIn("Invalid Client ID", str(result))

    def test_ping_is_answered(self):
        self.send(frame(3, {"n": 7}) + OK)
        self.assertIsNone(self.call(self.ipc.set_activity, None))
        self.assertEqual(self.recv_frame()[0], 1)
        self.assertEqual(self.recv_frame(), (4, {"n": 7}))

    def test_activity_error_is_returned(self):
        self.send(frame(1, {"evt": "ERROR", "data": {"message": "bad url"}}))
        self.assertEqual(self.call(self.ipc.set_activity, {}), "bad url")

    def test_oversized_frame_is_refused(self):
        self.send(struct.pack("<II", 1, 0xFFFFFFFF))
        result = self.call(self.ipc.set_activity, None)
        self.assertIsInstance(result, discord_ipc.DiscordIPCError)

    def test_non_object_reply_is_refused(self):
        self.send(frame(1, ["odd"]))
        result = self.call(self.ipc._handshake)
        self.assertIsInstance(result, discord_ipc.DiscordIPCError)


@unittest.skipUnless(sys.platform == "win32", "Windows named pipes")
class PipeIPCTest(SocketIPCTest):
    """The same tests over a real Windows named pipe with a private name."""

    def setUp(self):
        import _winapi

        self.winapi = _winapi
        path = rf"\\.\pipe\anki-presence-test-{uuid.uuid4()}"
        self.handle = _winapi.CreateNamedPipe(path, 3, 0, 1, 65536, 65536, 0, 0)
        self.addCleanup(_winapi.CloseHandle, self.handle)
        self.ipc = discord_ipc.DiscordIPC("1")
        self.ipc._pipe = open(path, "r+b", buffering=0)  # noqa: SIM115
        self.addCleanup(self.ipc.close)

    def send(self, data):
        self.winapi.WriteFile(self.handle, data)

    def recv(self, n):
        out = b""
        while len(out) < n:
            out += self.winapi.ReadFile(self.handle, n - len(out))[0]
        return out


# -- presence -----------------------------------------------------------------


class FakeIPC:
    """Records what Discord would be showing."""

    live = []
    gate = None  # when set, connect() waits for it

    def __init__(self, client_id):
        self.client_id, self.activity = client_id, None

    def connect(self):
        if FakeIPC.gate:
            FakeIPC.gate.wait(5)
        FakeIPC.live.append(self)

    def set_activity(self, activity):
        self.activity = activity

    def clear_activity(self):
        self.activity = None

    def close(self):
        if self in FakeIPC.live:
            FakeIPC.live.remove(self)


class PresenceTest(unittest.TestCase):
    def setUp(self):
        FakeIPC.live, FakeIPC.gate = [], None
        self.cfg = json.loads((ROOT / "config.json").read_text("utf-8"))
        self.cfg["client_id"] = "123"
        self.threads, self.kwargs = [], []
        mw.reset_mock()
        mw.addonManager.getConfig.side_effect = lambda _: dict(self.cfg)
        mw.taskman.run_in_background.side_effect = self.run_in_background
        mw.progress.busy.return_value = 0
        for p in (
            mock.patch.object(presence, "DiscordIPC", FakeIPC),
            mock.patch.object(stats, "context", lambda _s="": {"deck_leaf": "A"}),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.rp = presence.RichPresence()
        self.rp.setup()

    def run_in_background(self, task, on_done=None, args=None, uses_collection=True):
        self.kwargs.append(uses_collection)
        t = threading.Thread(target=task, daemon=True)
        self.threads.append(t)
        t.start()

    def settle(self):
        for t in self.threads:
            t.join(5)
            self.assertFalse(t.is_alive())

    def open(self):
        self.rp._on_profile_open()
        self.settle()

    def activity(self, **cfg):
        self.cfg.update(cfg)
        self.open()
        self.assertEqual(len(FakeIPC.live), 1)
        return FakeIPC.live[0].activity

    def test_ipc_does_not_occupy_the_collection_queue(self):
        self.open()
        self.assertEqual(set(self.kwargs), {False})

    def test_older_anki_without_uses_collection(self):
        def old(task, on_done=None, args=None):
            self.run_in_background(task)

        mw.taskman.run_in_background.side_effect = old
        self.open()
        self.assertEqual(len(FakeIPC.live), 1)

    def test_disabling_while_connecting_leaves_no_presence(self):
        FakeIPC.gate = threading.Event()
        self.rp._on_profile_open()
        self.rp._set_enabled(False, persist=False)
        time.sleep(0.05)
        FakeIPC.gate.set()
        self.settle()
        self.assertEqual(FakeIPC.live, [])

    def test_worker_survives_a_failing_log(self):
        self.cfg["debug"] = True
        with (
            mock.patch.object(FakeIPC, "connect", side_effect=OSError),
            mock.patch.object(self.rp, "_log", side_effect=OSError),
        ):
            self.open()
        self.rp._tick()
        self.settle()
        self.assertEqual(len(FakeIPC.live), 1)

    def test_profile_close_disconnects(self):
        self.open()
        self.rp._on_profile_close()
        self.settle()
        self.assertEqual(FakeIPC.live, [])

    def test_screen_change_while_profile_closes(self):
        # The collection stays loaded after profile_will_close, during sync.
        self.open()
        self.rp._on_profile_close()
        self.rp._on_state_change("deckBrowser", "review")
        self.settle()
        self.assertEqual(FakeIPC.live, [])

    def test_rejected_activity_is_logged(self):
        with (
            mock.patch.object(FakeIPC, "set_activity", return_value="bad url"),
            mock.patch.object(self.rp, "_log") as log,
        ):
            self.open()
        log.assert_called_with("Discord rejected the activity:", "bad url")
        self.assertEqual(len(FakeIPC.live), 1)

    def test_reopened_profile_reconnects(self):
        self.open()
        self.rp._on_profile_close()
        self.open()
        self.assertEqual(len(FakeIPC.live), 1)
        self.assertIsNotNone(FakeIPC.live[0].activity)

    def test_changed_client_id_reconnects(self):
        self.open()
        self.cfg["client_id"] = "456"
        self.rp._tick()
        self.settle()
        self.rp._tick()
        self.settle()
        self.assertEqual([i.client_id for i in FakeIPC.live], ["456"])

    def test_blank_client_id_disconnects(self):
        self.open()
        self.cfg["client_id"] = ""
        self.rp._tick()
        self.settle()
        self.assertEqual(FakeIPC.live, [])

    def test_no_collection_reads_while_anki_is_busy(self):
        mw.progress.busy.return_value = 1
        with mock.patch.object(stats, "context") as context:
            self.rp._on_profile_open()
        context.assert_not_called()

    def test_numeric_client_id(self):
        self.activity(client_id=123456789012345678)
        self.assertEqual(FakeIPC.live[0].client_id, "123456789012345678")

    def test_out_of_range_numbers(self):
        for value in (3_000_000, float("inf"), -1, None, "x"):
            with self.subTest(value=value):
                self.activity(update_interval_seconds=value, idle_after_seconds=value)

    def test_malformed_buttons(self):
        good = {"label": "Site", "url": "https://example.com"}
        self.assertEqual(self.activity(buttons=["x", None, good])["buttons"], [good])
        for value in (good, 5):
            with self.subTest(value=value):
                self.assertNotIn("buttons", self.activity(buttons=value))

    def test_null_template_is_blank(self):
        activity = self.activity(details=None, state="hello")
        self.assertNotIn("details", activity)

    def test_menu_toggle_keeps_config_edited_while_disabled(self):
        self.cfg["enabled"] = False
        self.rp._apply_cfg(dict(self.cfg))
        self.cfg["details"] = "edited"
        self.rp._on_menu_toggle(True)
        written = mw.addonManager.writeConfig.call_args[0][1]
        self.assertEqual(written["details"], "edited")
        self.assertTrue(written["enabled"])


class StatsTest(unittest.TestCase):
    def test_done_ignores_manual_reschedules(self):
        import sqlite3

        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("create table revlog (id integer, cid integer, ease integer)")
        # one answered card (twice), two rescheduled ones, one from yesterday
        db.executemany(
            "insert into revlog values (?, ?, ?)",
            [(1000, 1, 1), (1001, 1, 3), (1002, 2, 0), (1003, 3, 0), (-1, 4, 3)],
        )
        col = mock.Mock()
        col.sched.day_cutoff = 86400
        col.db.scalar = lambda sql, *a: db.execute(sql, a).fetchone()[0]
        with mock.patch.object(mw, "col", col):
            self.assertEqual(stats._done_today(), 1)


if __name__ == "__main__":
    unittest.main()
