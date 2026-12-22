#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Package the add-on into dist/anki_rich_presence.ankiaddon.

Pure standard library. Run any of:

    python build.py
    uv run build.py
"""

import pathlib
import zipfile

ROOT = pathlib.Path(__file__).parent
OUT = ROOT / "dist" / "anki_rich_presence.ankiaddon"
FILES = [
    "__init__.py",
    "presence.py",
    "discord_ipc.py",
    "stats.py",
    "config.json",
    "config.md",
    "manifest.json",
    "LICENSE",
]

OUT.parent.mkdir(exist_ok=True)
with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
    for name in FILES:
        z.write(ROOT / name, name)
print("wrote", OUT)
