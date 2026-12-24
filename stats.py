"""Collection stats used to fill in `{placeholder}` template fields."""

from aqt import mw

_STATE_LABELS = {
    "deckBrowser": "Browsing decks",
    "overview": "Deck overview",
    "review": "Studying",
}


def _colour_counts():
    """Return (new, learning, review) totalled across the whole collection.

    These are the same blue / red / green numbers Anki shows in the deck list,
    i.e. capped by each deck's daily limits.
    """
    try:
        root = mw.col.sched.deck_due_tree()
        new = learn = review = 0
        for child in root.children:
            new += child.new_count
            learn += child.learn_count
            review += child.review_count
        return new, learn, review
    except Exception:
        pass
    try:  # very old Anki
        new = learn = review = 0
        for node in mw.col.sched.deckDueTree():
            review += node[2]
            learn += node[3]
            new += node[4]
        return new, learn, review
    except Exception:
        return 0, 0, 0


def _done_today():
    """Distinct cards answered so far today (matches Anki's "done today").

    Manual and automatic reschedules are logged with ease 0; they aren't answers.
    """
    try:
        cutoff_ms = (mw.col.sched.day_cutoff - 86400) * 1000
        return (
            mw.col.db.scalar(
                "select count(distinct cid) from revlog where id >= ? and ease > 0",
                cutoff_ms,
            )
            or 0
        )
    except Exception:
        return 0


def _card_count():
    for name in ("card_count", "cardCount"):
        fn = getattr(mw.col, name, None)
        if fn:
            try:
                return fn()
            except Exception:
                return 0
    return 0


def context(state=""):
    if mw.col is None:
        return {}
    new, learn, review = _colour_counts()
    done = _done_today()
    try:
        deck = mw.col.decks.current()["name"]
    except Exception:
        deck = ""
    try:
        collection = mw.pm.name or ""
    except Exception:
        collection = ""
    return {
        "new": new,
        "learning": learn,
        "review": review,
        "left": learn + review,
        "due": new + learn + review,
        "total_due": new + learn + review,
        "done": done,
        "reviewed_today": done,
        "total_cards": _card_count(),
        "deck": deck,
        "deck_leaf": deck.split("::")[-1] if deck else "",
        "collection": collection,
        "state": _STATE_LABELS.get(state, state or ""),
    }
