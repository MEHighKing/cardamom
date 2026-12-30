from datetime import datetime, timezone

from gi.repository import Adw, Gtk, Pango

from . import tasks
from .colors import color_key
from .widgets import dismantle

COLUMN_WIDTH = 300


class Column(Gtk.Box):
    def __init__(self, column_id, title, tone, load, images, on_open, on_error, on_add=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                         width_request=COLUMN_WIDTH, hexpand=False,
                         css_classes=[f"tone-{tone}"])
        self.column_id = column_id
        self.load = load
        self._images = images
        self._on_open = on_open
        self._on_error = on_error
        self._first_page = None
        self._cards = []
        self._next_url = None
        self._open_number = None

        header = Gtk.Box(spacing=8, css_classes=["column-header"],
                         margin_start=4, margin_end=4)
        header.append(Gtk.Label(label=title, xalign=0, hexpand=True,
                                ellipsize=Pango.EllipsizeMode.END, tooltip_text=title))
        self._count = Gtk.Label(css_classes=["column-count"])
        header.append(self._count)
        self._add_button = None
        if on_add:
            self._add_button = Gtk.Button(
                icon_name="list-add-symbolic", tooltip_text=f"New Card in {title}",
                css_classes=["flat", "circular", "column-add"], valign=Gtk.Align.CENTER)
            self._add_button.connect("clicked", lambda _b: on_add(column_id))
            header.append(self._add_button)
        self.append(header)

        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE,
                                 css_classes=["card-list"])
        self._list.update_property([Gtk.AccessibleProperty.LABEL], [title])
        self._list.connect("row-activated", lambda _list, row: on_open(row.card))
        self._empty = Gtk.Label(label="No cards", css_classes=["dim-label"],
                                margin_top=18, visible=False)
        self._more = Gtk.Button(label="Load More", halign=Gtk.Align.CENTER,
                                css_classes=["pill"], visible=False,
                                margin_top=4, margin_bottom=12)
        self._more.connect("clicked", self._load_more)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=2)
        for child in (self._list, self._empty, self._more):
            body.append(child)
        self.append(Gtk.ScrolledWindow(child=body, vexpand=True, propagate_natural_width=False,
                                       hscrollbar_policy=Gtk.PolicyType.NEVER))

    def set_editable(self, editable):
        if self._add_button:
            self._add_button.set_visible(editable)

    def show_page(self, page):
        # An unchanged column keeps its scroll position and any extra pages.
        if self._first_page is not None and page.items == self._first_page:
            return
        self._first_page = page.items
        self._cards = []
        self._list.remove_all()
        self._add(page)

    def _add(self, page):
        # A card that moved while paging can come back twice.
        known = {card["id"] for card in self._cards}
        for card in page.items:
            if card["id"] not in known:
                self._cards.append(card)
                self._list.append(CardRow(card, self._images))
        self.mark_open(self._open_number)
        self._next_url = page.next_url
        self._more.set_visible(bool(page.next_url))
        self._empty.set_visible(not self._cards)
        self._count.set_label(f"{len(self._cards)}{'+' if page.next_url else ''}")

    def has_card(self, number):
        return any(card["number"] == number for card in self._cards)

    def mark_open(self, number):
        """Outline the card shown in the side panel."""
        self._open_number = number
        for row in self._list:
            (row.add_css_class if row.card["number"] == number else row.remove_css_class)("open")

    def _load_more(self, *_args):
        url, first_page = self._next_url, self._first_page
        self._more.set_sensitive(False)

        def done(page):
            self._more.set_sensitive(True)
            if self._first_page is first_page:
                self._add(page)

        def failed(error):
            self._more.set_sensitive(True)
            self._on_error(error)

        tasks.run(lambda: self.load(url), done, failed)


class CardRow(Gtk.ListBoxRow):
    def __init__(self, card, images):
        super().__init__()
        self.card = card
        self.update_property([Gtk.AccessibleProperty.LABEL],
                             [f"Card {card['number']}, {card['title']}"])

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7, css_classes=["card"])
        box.append(self._top_line(card))
        box.append(Gtk.Label(label=card["title"], xalign=0, wrap=True, lines=4,
                             wrap_mode=Pango.WrapMode.WORD_CHAR,
                             ellipsize=Pango.EllipsizeMode.END, css_classes=["card-title"]))
        excerpt = " ".join((card.get("description") or "").split())
        if excerpt:
            box.append(Gtk.Label(label=excerpt[:240], xalign=0, wrap=True, lines=2,
                                 wrap_mode=Pango.WrapMode.WORD_CHAR,
                                 ellipsize=Pango.EllipsizeMode.END,
                                 css_classes=["card-excerpt"]))
        if card.get("tags"):
            box.append(self._chips(card["tags"]))
        box.append(self._bottom_line(card, images))
        self.set_child(box)

    def _top_line(self, card):
        line = Gtk.Box(spacing=6)
        line.append(Gtk.Label(label=f"#{card['number']}", xalign=0, hexpand=True,
                              css_classes=["card-number"]))
        if card.get("has_attachments"):
            line.append(Gtk.Image(icon_name="mail-attachment-symbolic", pixel_size=14,
                                  tooltip_text="Has attachments", css_classes=["dim-label"]))
        if card.get("golden"):
            line.append(Gtk.Image(icon_name="starred-symbolic", pixel_size=16,
                                  tooltip_text="Golden card", css_classes=["golden"]))
        return line

    def _chips(self, tags):
        line = Gtk.Box(spacing=5)
        for tag in tags[:3]:
            line.append(Gtk.Label(label=tag, ellipsize=Pango.EllipsizeMode.END,
                                  max_width_chars=14, css_classes=["chip"]))
        if len(tags) > 3:
            line.append(Gtk.Label(label=f"+{len(tags) - 3}", css_classes=["chip"],
                                  tooltip_text=", ".join(tags[3:])))
        return line

    def _bottom_line(self, card, images):
        line = Gtk.Box(spacing=4, margin_top=3)
        line.append(Gtk.Label(label=age(card.get("last_active_at")), xalign=0, hexpand=True,
                              css_classes=["card-age"]))
        for user in (card.get("assignees") or [])[:4]:
            avatar = Adw.Avatar(size=26, text=user["name"], show_initials=True,
                                tooltip_text=f"Assigned to {user['name']}")
            images.load(user.get("avatar_url"), avatar.set_custom_image)
            line.append(avatar)
        return line


def age(stamp, now=None):
    """"2026-12-30T04:00:00Z" -> "3 hours ago"."""
    if not stamp:
        return ""
    try:
        then = datetime.fromisoformat(stamp)
    except ValueError:
        return ""
    seconds = ((now or datetime.now(timezone.utc)) - then).total_seconds()
    if seconds < 60:
        return "Just now"
    for size, name in ((86400 * 365, "year"), (86400 * 30, "month"), (86400 * 7, "week"),
                       (86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            count = int(seconds // size)
            return f"{count} {name}{'s' if count != 1 else ''} ago"


class BoardView(Gtk.ScrolledWindow):
    """One board: Fizzy's built-in columns around the board's own."""

    def __init__(self, client, slug, board, images, on_open, on_error, on_add):
        super().__init__(vscrollbar_policy=Gtk.PolicyType.NEVER, hexpand=True, vexpand=True)
        self.board = board
        self._client = client
        self._slug = slug
        self.images = images
        self._on_open = on_open
        self._on_error = on_error
        self._on_add = on_add
        self._row = Gtk.Box(spacing=14, css_classes=["board"])
        self._activity = None
        self.shape = []  # (column ID, title, tone), left to right
        self._open_number = None
        self._columns = []
        self.set_child(self._row)

    def fetch(self):
        """Called off the main thread. Returns the columns and their first pages."""
        board_id = self.board["id"]
        # Asked first, so anything that happens during the load counts as new.
        activity = self._client.latest_activity(self._slug, board_id)
        columns = self._client.columns(self._slug, board_id)

        def load(column_id):
            if column_id in ("maybe", "not_now", "closed"):
                return self._client.indexed_cards(self._slug, board_id, column_id)
            return self._client.column_cards(self._slug, board_id, column_id)

        ids = ["maybe", *(column["id"] for column in columns), "not_now", "closed"]
        pages = tasks.together([lambda column_id=column_id: load(column_id) for column_id in ids])
        return columns, dict(zip(ids, pages)), activity

    def has_news(self):
        """Called off the main thread. One small request instead of a whole board."""
        return self._client.latest_activity(self._slug, self.board["id"]) != self._activity

    def update(self, result):
        columns, pages, self._activity = result
        shape = [("not_now", "Not Now", "1"), ("maybe", "Maybe?", "default")]
        shape += [(c["id"], c["name"], color_key(c["color"])) for c in columns]
        shape += [("closed", "Done", "done")]
        if shape != self.shape:
            self._rebuild(shape)
        for column in self._columns:
            column.show_page(pages[column.column_id])

    def _rebuild(self, shape):
        self.shape = shape
        for column in self._columns:
            self._row.remove(column)
            dismantle(column)
        self._columns = [
            Column(column_id, title, tone, self._client.next_cards, self.images,
                   self._on_open, self._on_error,
                   None if column_id in ("not_now", "closed") else self._on_add)
            for column_id, title, tone in shape
        ]
        for column in self._columns:
            self._row.append(column)
        self.update_read_only()
        self.mark_open(self._open_number)

    def update_read_only(self):
        for column in self._columns:
            column.set_editable(not self._client.read_only)

    def mark_open(self, number):
        self._open_number = number
        for column in self._columns:
            column.mark_open(number)

    def reveal(self, number):
        """Scroll sideways until the column holding a card is in view."""
        for column in self._columns:
            if column.has_card(number):
                _found, bounds = column.compute_bounds(self._row)
                left, right = bounds.get_x() - 18, bounds.get_x() + bounds.get_width() + 18
                self.get_hadjustment().clamp_page(left, right)
