# Anki Discord Presence

All text fields support `{placeholder}` substitution. Unknown placeholders are
left untouched. An empty `details` / `state` (or one that renders shorter than
two characters) is simply omitted from the Discord presence.

The add-on re-reads its config on every refresh, so edits take effect within
`update_interval_seconds` - no Anki restart needed.

## Placeholders

| Placeholder | Meaning |
| --- | --- |
| `{new}` | Total new-card count across the collection (blue in the deck list) |
| `{learning}` | Total in-learning count across the collection (red in the deck list) |
| `{review}` | Total due-for-review count across the collection (green in the deck list) |
| `{left}` | `{learning}` + `{review}` - cards left today that aren't new |
| `{due}` / `{total_due}` | `{new}` + `{learning}` + `{review}` - everything left today |
| `{done}` / `{reviewed_today}` | Distinct cards answered so far today |
| `{total_cards}` | Number of cards in the collection |
| `{deck}` | Current deck name, e.g. `Japanese::Vocab` (identifying - off by default) |
| `{deck_leaf}` | Last component of the current deck name (identifying) |
| `{collection}` | Current profile name (identifying) |
| `{state}` | Human label for the current screen (Browsing decks / Deck overview / Studying) |

The defaults keep what you are studying private: they show only the current
screen and how many cards are left / done, never a deck or profile name. Add
`{deck}` / `{deck_leaf}` / `{collection}` yourself if you want them.

## Keys

| Key | Description |
| --- | --- |
| `enabled` | Master on/off switch. Also toggled from *Tools -> Discord Rich Presence*. |
| `client_id` | **Required.** Application ID of your Discord app (see the README). |
| `details` | First presence line. |
| `state` | Second presence line. |
| `large_image` | Name of an uploaded art asset, or an image URL. Blank = no image. |
| `large_text` | Tooltip for the large image. |
| `small_image` | Name of an uploaded art asset, or an image URL, shown as a small badge. |
| `small_text` | Tooltip for the small image. |
| `buttons` | Up to two `{ "label": "...", "url": "https://..." }` entries. |
| `show_elapsed_time` | Show an elapsed timer since the profile was opened. |
| `update_interval_seconds` | How often the presence refreshes, in seconds (clamped to a minimum of 5). Applied live. |
| `idle_after_seconds` | Seconds without reviewing or changing screens before you count as idle. `0` disables idle entirely. Applied live. |
| `hide_when_idle` | Clear the presence entirely while idle. |
| `idle_details` | `details` line to use while idle (if not hidden). |
| `idle_state` | `state` line to use while idle (if not hidden). |
| `debug` | Print connection logs to Anki's stderr. |
