"""Wires Anki's hooks to a Discord rich-presence updater."""

import contextlib
import sys
import time

from aqt import gui_hooks, mw
from aqt.qt import QAction, QTimer
from aqt.utils import tooltip

from . import stats
from .discord_ipc import DiscordIPC

ADDON = __name__.split(".")[0]

_MAX_LEN = 128


class _SafeDict(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def _render(template, ctx):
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
        self._busy = False
        self._enabled = True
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
        self._start = int(time.time())
        self._touch()
        if self._enabled:
            self._timer.start(self._interval_ms())
            self._tick()

    def _on_profile_close(self):
        self._timer.stop()
        mw.taskman.run_in_background(self._clear_and_disconnect)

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
            mw.taskman.run_in_background(self._clear_and_disconnect)

    # -- helpers --------------------------------------------------------

    def _interval_ms(self):
        try:
            seconds = int(self._cfg.get("update_interval_seconds", 15))
        except (TypeError, ValueError):
            seconds = 15
        return max(5, seconds) * 1000

    def _touch(self):
        self._last_active = time.time()

    def _log(self, *args):
        if self._cfg.get("debug"):
            print("[anki-rich-presence]", *args, file=sys.stderr)

    def _apply_cfg(self, new_cfg):
        """Adopt a fresh config dict, reacting to the values that matter."""
        old_id = (self._cfg.get("client_id") or "").strip()
        old_interval = self._interval_ms()
        self._cfg = new_cfg

        if (new_cfg.get("client_id") or "").strip() != old_id:
            mw.taskman.run_in_background(self._disconnect)
        if self._timer is not None and self._interval_ms() != old_interval:
            self._timer.setInterval(self._interval_ms())
        self._set_enabled(new_cfg.get("enabled", True), persist=False)

    # -- update loop --------------------------------------------------------

    def _tick(self):
        if not self._enabled or mw.col is None:
            return
        # Re-read config every tick so plain file edits also take effect.
        self._apply_cfg(mw.addonManager.getConfig(ADDON) or self._cfg)
        if not self._enabled or not (self._cfg.get("client_id") or "").strip():
            return
        job = self._build()
        mw.taskman.run_in_background(lambda: self._send(job))

    def _build(self):
        ctx = stats.context(self._state)
        cfg = self._cfg
        try:
            idle_after = int(cfg.get("idle_after_seconds", 300))
        except (TypeError, ValueError):
            idle_after = 300
        idle = idle_after > 0 and (time.time() - self._last_active) > idle_after
        if idle and cfg.get("hide_when_idle"):
            return ("clear", None)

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
        for btn in cfg.get("buttons") or []:
            label, url = btn.get("label"), btn.get("url")
            if label and url:
                buttons.append({"label": str(label)[:32], "url": str(url)})
        if buttons:
            activity["buttons"] = buttons[:2]

        return ("set", activity or None)

    # -- socket side (runs on a background thread) -----------------------

    def _send(self, job):
        if self._busy:
            return
        self._busy = True
        action, activity = job
        try:
            if self._ipc is None:
                ipc = DiscordIPC((self._cfg.get("client_id") or "").strip())
                ipc.connect()
                self._ipc = ipc
                self._log("connected")
            if action == "clear":
                self._ipc.clear_activity()
            else:
                self._ipc.set_activity(activity)
        except Exception as e:
            self._log("send failed:", e)
            self._disconnect()
        finally:
            self._busy = False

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
