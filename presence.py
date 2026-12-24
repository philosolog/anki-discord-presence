"""Wires Anki's hooks to a Discord rich-presence updater."""

import contextlib
import sys
import threading
import time

from aqt import gui_hooks, mw
from aqt.qt import QAction, QTimer
from aqt.utils import tooltip

from . import stats
from .discord_ipc import DiscordIPC

ADDON = __name__.split(".")[0]

_MAX_LEN = 128
_MAX_INTERVAL = 24 * 60 * 60  # seconds; QTimer overflows at about 24 days


class _SafeDict(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def _render(template, ctx):
    if template is None:
        return ""
    try:
        return str(template).format_map(_SafeDict(ctx)).strip()
    except Exception:
        return str(template)


class RichPresence:
    def __init__(self):
        self._cfg = {}
        self._ipc = None
        self._timer = None
        self._action = None
        self._enabled = True
        self._profile_open = False
        # What Discord should show: (client_id, activity), or None to disconnect.
        # Set on the main thread, applied by at most one background worker.
        self._wanted = None
        self._changed = False
        self._working = False
        self._lock = threading.Lock()
        self._start = int(time.time())
        self._last_active = time.time()
        self._state = ""

    # -- lifecycle --------------------------------------------------------

    def setup(self):
        self._cfg = mw.addonManager.getConfig(ADDON) or {}
        self._enabled = bool(self._cfg.get("enabled", True))
        mw.addonManager.setConfigUpdatedAction(ADDON, self._on_config_updated)

        self._timer = QTimer(mw)
        self._timer.timeout.connect(self._tick)

        self._action = QAction("Discord Rich Presence", mw)
        self._action.setCheckable(True)
        self._action.setChecked(self._enabled)
        self._action.triggered.connect(self._on_menu_toggle)
        mw.form.menuTools.addAction(self._action)

        gui_hooks.profile_did_open.append(self._on_profile_open)
        gui_hooks.profile_will_close.append(self._on_profile_close)
        gui_hooks.state_did_change.append(self._on_state_change)
        gui_hooks.reviewer_did_show_question.append(lambda *_: self._touch())

    def _on_profile_open(self):
        self._profile_open = True
        self._start = int(time.time())
        self._touch()
        if self._enabled:
            self._timer.start(self._interval_ms())
            self._tick()

    def _on_profile_close(self):
        # The collection stays loaded a while longer, e.g. for the closing sync.
        self._profile_open = False
        self._timer.stop()
        self._publish(None)

    def _on_state_change(self, new_state, _old_state):
        self._state = new_state
        self._touch()
        self._tick()

    def _on_config_updated(self, new_cfg):
        self._apply_cfg(new_cfg or {})
        self._tick()

    # -- enable / disable toggle -----------------------------------------

    def _on_menu_toggle(self, checked):
        self._set_enabled(checked, persist=True)
        tooltip("Discord Rich Presence " + ("on" if checked else "off"))

    def _set_enabled(self, enabled, persist):
        enabled = bool(enabled)
        if self._action is not None:
            self._action.setChecked(enabled)
        if persist:
            # The config may have been edited since the last tick.
            self._cfg = mw.addonManager.getConfig(ADDON) or self._cfg
            self._cfg["enabled"] = enabled
            mw.addonManager.writeConfig(ADDON, self._cfg)
        if enabled == self._enabled:
            return
        self._enabled = enabled
        if enabled:
            self._start = int(time.time())
            self._touch()
            if mw.col is not None:
                self._timer.start(self._interval_ms())
                self._tick()
        else:
            self._timer.stop()
            self._publish(None)

    # -- helpers --------------------------------------------------------

    def _interval_ms(self):
        try:
            seconds = int(self._cfg.get("update_interval_seconds", 15))
        except (TypeError, ValueError, OverflowError):
            seconds = 15
        return min(max(5, seconds), _MAX_INTERVAL) * 1000

    def _client_id(self):
        # An ID pasted without quotes is a valid JSON number.
        return str(self._cfg.get("client_id") or "").strip()

    def _touch(self):
        self._last_active = time.time()

    def _log(self, *args):
        if self._cfg.get("debug"):
            print("[anki-rich-presence]", *args, file=sys.stderr)

    def _apply_cfg(self, new_cfg):
        """Adopt a fresh config dict, reacting to the values that matter."""
        old_interval = self._interval_ms()
        self._cfg = new_cfg

        if self._timer is not None and self._interval_ms() != old_interval:
            self._timer.setInterval(self._interval_ms())
        self._set_enabled(new_cfg.get("enabled", True), persist=False)

    # -- update loop --------------------------------------------------------

    def _tick(self):
        # While Anki shows a progress dialog, a long operation (sync, import...)
        # may hold the collection, and reading stats would freeze the UI.
        if not self._enabled or not self._profile_open:
            return
        if mw.col is None or mw.progress.busy():
            return
        # Re-read config every tick so plain file edits also take effect.
        self._apply_cfg(mw.addonManager.getConfig(ADDON) or self._cfg)
        if not self._enabled:
            return
        client_id = self._client_id()
        if client_id:
            self._publish((client_id, self._build()))
        elif self._wanted is not None:
            self._publish(None)

    def _build(self):
        ctx = stats.context(self._state)
        cfg = self._cfg
        try:
            idle_after = int(cfg.get("idle_after_seconds", 300))
        except (TypeError, ValueError, OverflowError):
            idle_after = 300
        idle = idle_after > 0 and (time.time() - self._last_active) > idle_after
        if idle and cfg.get("hide_when_idle"):
            return None

        details_tpl = cfg.get("idle_details" if idle else "details", "")
        state_tpl = cfg.get("idle_state" if idle else "state", "")

        activity = {}
        details = _render(details_tpl, ctx)[:_MAX_LEN]
        state = _render(state_tpl, ctx)[:_MAX_LEN]
        if len(details) >= 2:
            activity["details"] = details
        if len(state) >= 2:
            activity["state"] = state

        assets = {}
        if cfg.get("large_image"):
            assets["large_image"] = cfg["large_image"]
            if cfg.get("large_text"):
                assets["large_text"] = _render(cfg["large_text"], ctx)[:_MAX_LEN]
        if cfg.get("small_image"):
            assets["small_image"] = cfg["small_image"]
            if cfg.get("small_text"):
                assets["small_text"] = _render(cfg["small_text"], ctx)[:_MAX_LEN]
        if assets:
            activity["assets"] = assets

        if cfg.get("show_elapsed_time", True) and not idle:
            activity["timestamps"] = {"start": self._start}

        buttons = []
        entries = cfg.get("buttons")
        for btn in entries if isinstance(entries, list) else []:
            if not isinstance(btn, dict):
                continue
            label, url = btn.get("label"), btn.get("url")
            if label and url:
                buttons.append({"label": str(label)[:32], "url": str(url)})
        if buttons:
            activity["buttons"] = buttons[:2]

        return activity or None

    def _publish(self, wanted):
        with self._lock:
            self._wanted = wanted
            self._changed = True
            if self._working:
                return  # the running worker will pick it up
            self._working = True
        try:
            # Stay off the queue Anki runs its collection operations on.
            mw.taskman.run_in_background(self._work, uses_collection=False)
        except TypeError:  # older Anki
            mw.taskman.run_in_background(self._work)

    # -- socket side (runs on a background thread) -----------------------

    def _work(self):
        while True:
            with self._lock:
                if not self._changed:
                    self._working = False
                    return
                self._changed = False
                wanted = self._wanted
            # An error must not end the loop with _working still set.
            with contextlib.suppress(Exception):
                if wanted is None:
                    self._clear_and_disconnect()
                else:
                    self._send(*wanted)

    def _send(self, client_id, activity):
        try:
            if self._ipc is not None and self._ipc.client_id != client_id:
                self._disconnect()
            if self._ipc is None:
                ipc = DiscordIPC(client_id)
                ipc.connect()
                self._ipc = ipc
                self._log("connected")
            error = self._ipc.set_activity(activity)
            if error:
                self._log("Discord rejected the activity:", error)
        except Exception as e:
            self._disconnect()
            self._log("send failed:", e)

    def _clear_and_disconnect(self):
        if self._ipc is not None:
            with contextlib.suppress(Exception):
                self._ipc.clear_activity()
        self._disconnect()

    def _disconnect(self):
        if self._ipc is not None:
            with contextlib.suppress(Exception):
                self._ipc.close()
            self._ipc = None
