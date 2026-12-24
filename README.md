# Anki Discord Presence

Minimal Discord rich presence for Anki. No third-party dependencies - a ~130
line Discord IPC client and a small hook layer.

Every visible line is a template you control with `{placeholder}` fields, the
same idea as the various VS Code Discord RPC extensions.

## What it shows by default

The defaults are privacy-preserving: they never reveal which deck or profile you
are studying, only the current screen, elapsed session time, and aggregate card counts. The optional deck and profile placeholders reveal those names to Discord if you enable them.

```
Studying
32 new  ·  158 left  ·  74 done
```

- `{state}` - current screen: Studying / Browsing decks / Deck overview
- `{new}` - new cards (blue)
- `{left}` - `{learning}` + `{review}`, i.e. everything due today that isn't new
- `{done}` - distinct cards answered so far today
- `{due}` - `{new}` + `{left}`, the full pile left today

Want the deck name in there? Add `{deck}` or `{deck_leaf}` to `details` /
`state` yourself. See [config.md](config.md) for the full placeholder list.

## Setup

1. **Create a Discord application** at <https://discord.com/developers/applications>
   → *New Application*.
2. Copy the **Application ID** from the *General Information* page.
3. (Optional) For the large icon: upload an image as the **App Icon** on that
   same page and leave `large_image` blank, or upload one under
   *Rich Presence → Art Assets*, name it e.g. `anki`, and set `large_image` to
   that name. Newly uploaded asset names can take a few minutes to work.
4. In Anki: *Tools → Add-ons → Anki Discord Presence → Config*, paste the ID into
   `client_id`, and tweak the templates to taste.

The distributed configuration intentionally leaves `client_id` blank. Until you enter your own Discord application ID, the add-on will not send presence updates. You do not need to provide a Discord client secret or token. Discord and Anki both need to be running on the same machine.

## Install

**Download:** Get the latest [release package](https://github.com/philosolog/anki-discord-presence/releases) and install it using **Tools → Add-ons → Install from file**. Restart Anki, then follow the setup instructions above.

**From source (development):** symlink or copy this folder into your Anki
add-ons directory as `anki_rich_presence`:

- Windows: `%APPDATA%\Anki2\addons21\anki_rich_presence`
- macOS: `~/Library/Application Support/Anki2/addons21/anki_rich_presence`
- Linux: `~/.local/share/Anki2/addons21/anki_rich_presence`

**Packaged:** run `python build.py` (or `uv run build.py`) and install the
resulting `dist/anki_rich_presence.ankiaddon` via
*Tools → Add-ons → Install from file*.

The build is pure standard library - it just zips the add-on files - so it
needs no dependencies and no build backend. `pyproject.toml` exists only so
`uv sync` can pull `aqt` / `pyqt6` into a local `.venv` for editor
autocomplete and type-checking against Anki's API.

The tests need neither Anki nor Discord:
`python -m unittest discover -s tests`.

## How it works

- A `QTimer` refreshes the presence every `update_interval_seconds` and on every
  screen change / shown question. The config is re-read on every refresh, so
  edits to `config.json` apply without restarting Anki.
- Collection stats are read on Anki's main thread; the socket write happens on a
  background thread so the UI never blocks.
- If Discord isn't running the add-on stays quiet and reconnects on its own once
  Discord is up. Same the other way: quitting Discord just makes the next tick
  retry.
- *Tools → Discord Rich Presence* is a checkable on/off switch. Turning it off
  clears your presence and drops the connection; turning it on reconnects. The
  choice is saved (`enabled` in the config).
- After `idle_after_seconds` with no reviewing or navigation you're marked idle
  (swap to `idle_*` text, or hide entirely with `hide_when_idle`).

## License

MIT
