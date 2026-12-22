"""Anki Rich Presence - minimal, customisable Discord rich presence for Anki."""

from .presence import RichPresence

_presence = RichPresence()
_presence.setup()
