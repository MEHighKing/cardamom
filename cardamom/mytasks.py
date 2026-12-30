"""The tray menu's contents: cards assigned to you."""

from .tray import MenuItem

DEFAULT_COLUMN = "Working"
LONGEST = 12  # lines per group


def split(cards, column):
    """(cards in the chosen column, the others). A column matches on part of its name."""
    wanted = " ".join(column.split()).casefold()
    chosen, others = [], []
    for card in cards:
        name = ((card.get("column") or {}).get("name") or "").casefold()
        (chosen if wanted and wanted in name else others).append(card)
    return chosen, others


def build_menu(cards, column, open_card, open_window, quit_app, note="", new_card=None):
    """Return (menu items, tooltip). `cards` is None until they've been loaded.

    `new_card` is a menu item, or None while signed out.
    """
    items = []
    if cards is None:
        summary = note or "Loading your tasks…"
        items.append(MenuItem(summary))
    else:
        chosen, others = split(cards, column)
        count = f"{len(chosen)} task{'' if len(chosen) == 1 else 's'} in {column}"
        summary = count if chosen else f"No tasks in {column}"
        items.append(MenuItem(summary, key="heading"))
        items += _lines(chosen, open_card, with_column=False)
        if others:
            items.append(MenuItem(f"Also assigned to you ({len(others)})", key="others",
                                  children=_lines(others, open_card, with_column=True)))
        if note:
            items.append(MenuItem(note, key="note"))
    items.append(MenuItem())
    if new_card:
        items.append(new_card)
    items += [MenuItem("Open Cardamom", open_window), MenuItem("Quit", quit_app)]
    return items, summary


def _lines(cards, open_card, with_column):
    lines = []
    for card in cards[:LONGEST]:
        title = " ".join((card["title"] or "Untitled").split())
        if len(title) > 56:
            title = title[:55].rstrip() + "…"
        place = card["board"]["name"]
        if with_column:
            place += f", {(card.get('column') or {}).get('name') or 'Maybe?'}"
        lines.append(MenuItem(f"{title}  ·  {place}", lambda card=card: open_card(card),
                              key=("card", card["id"], with_column)))
    if len(cards) > LONGEST:
        lines.append(MenuItem(f"{len(cards) - LONGEST} more", key=("more", with_column)))
    return lines
