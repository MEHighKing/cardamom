"""A Markdown editor for descriptions and comments."""

import re
from html import escape

from gi.repository import Gdk, GLib, GObject, Gtk

from . import tasks
from .richtext import MENTION, Embeds, markdown_to_html
from .richview import RichView
from .widgets import dismantle

CHIP = re.compile(r"\[\[([^\[\]\n]+)\]\]")


class Editor(Gtk.Box):
    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
                    "submit": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, load_people, can_mention, images, server, launch, label, height=90):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, css_classes=["editor"])
        self.embeds = Embeds()
        self._load_people = load_people
        self._can_mention = can_mention
        self._preview_args = (images, server, launch)
        self._people = None

        self._view = Gtk.TextView(
            wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False, top_margin=10, bottom_margin=10,
            left_margin=12, right_margin=12, height_request=height)
        self._view.update_property([Gtk.AccessibleProperty.LABEL], [label])
        self._buffer = self._view.get_buffer()
        self._buffer.set_enable_undo(True)
        self._chip_tag = self._buffer.create_tag(
            "chip", weight=700, foreground="#12998f", background="#0a8a8126")
        self._buffer.connect("changed", self._on_changed)
        self._buffer.connect_after("insert-text", self._on_insert)
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        self._view.add_controller(keys)
        self._keys = keys

        self._preview = Gtk.Box(margin_top=10, margin_bottom=10, margin_start=12, margin_end=12)
        self._stack = Gtk.Stack(vhomogeneous=False, hhomogeneous=False)
        self._stack.add_named(self._view, "write")
        self._stack.add_named(self._preview, "preview")

        self.append(self._toolbar())
        self.append(self._stack)
        self._make_people_popover()
        self.update_mentions()

    def _toolbar(self):
        bar = Gtk.Box(spacing=2, css_classes=["editor-bar"])
        self._tools = Gtk.Box(spacing=2, hexpand=True)
        for icon, tip, action in (
                ("format-text-bold-symbolic", "Bold (Ctrl+B)", lambda: self._wrap("**")),
                ("format-text-italic-symbolic", "Italic (Ctrl+I)", lambda: self._wrap("*")),
                ("format-text-strikethrough-symbolic", "Strikethrough", lambda: self._wrap("~~")),
                ("insert-link-symbolic", "Link (Ctrl+K)", self._link),
                ("view-list-bullet-symbolic", "Bulleted list", lambda: self._prefix("- "))):
            button = Gtk.Button(icon_name=icon, tooltip_text=tip, css_classes=["flat"],
                                focus_on_click=False)
            button.connect("clicked", lambda _b, action=action: action())
            self._tools.append(button)
        self._mention_button = Gtk.Button(label="@", tooltip_text="Mention someone",
                                          css_classes=["flat"], focus_on_click=False)
        self._mention_button.connect("clicked", lambda _b: self._open_people(typed=False))
        self._tools.append(self._mention_button)
        bar.append(self._tools)
        self._preview_button = Gtk.ToggleButton(label="Preview", css_classes=["flat"])
        self._preview_button.connect("toggled", self._on_preview)
        bar.append(self._preview_button)
        return bar

    def let_go(self):
        """Called by dismantle(). The view would otherwise keep these, and they keep the editor."""
        self._view.remove_controller(self._keys)
        self._view.set_buffer(Gtk.TextBuffer())
        self._list.set_filter_func(None)

    # -- content ----------------------------------------------------------

    def get_markdown(self):
        return self._buffer.get_text(*self._buffer.get_bounds(), True)

    def set_content(self, markdown, embeds=None):
        self.embeds = embeds or Embeds()
        self._buffer.set_text(markdown)
        self._preview_button.set_active(False)

    def get_html(self):
        return markdown_to_html(self.get_markdown().strip(), self.embeds)

    def is_empty(self):
        return not self.get_markdown().strip()

    def focus(self):
        self._view.grab_focus()

    def _on_changed(self, _buffer):
        self._buffer.remove_tag(self._chip_tag, *self._buffer.get_bounds())
        for match in CHIP.finditer(self.get_markdown()):
            if match[1] in self.embeds.html:
                self._buffer.apply_tag(self._chip_tag, self._buffer.get_iter_at_offset(match.start()),
                                       self._buffer.get_iter_at_offset(match.end()))
        self.emit("changed")

    def _on_preview(self, button):
        showing = button.get_active()
        self._tools.set_sensitive(not showing)
        if showing:
            if child := self._preview.get_first_child():
                self._preview.remove(child)
                dismantle(child)
            view = RichView(self._preview_html(), *self._preview_args)
            view.set_hexpand(True)
            self._preview.append(view)
        self._stack.set_visible_child_name("preview" if showing else "write")

    def _preview_html(self):
        # New mentions have no text until the server draws them, so fill in the name.
        html = self.get_html()
        for name, piece in self.embeds.html.items():
            if name.startswith("@"):
                html = html.replace(piece, piece.replace("></", f">{escape(name[1:])}</"))
        return html

    # -- formatting -------------------------------------------------------

    def _selection(self):
        bounds = self._buffer.get_selection_bounds()
        if bounds:
            return bounds
        here = self._buffer.get_iter_at_mark(self._buffer.get_insert())
        return here, here.copy()

    def _replace(self, start, end, text, select):
        """Swap text as one undo step, then select part of what went in."""
        offset = start.get_offset()
        self._buffer.begin_user_action()
        self._buffer.delete(start, end)
        self._buffer.insert(self._buffer.get_iter_at_offset(offset), text)
        self._buffer.end_user_action()
        first, last = select
        self._buffer.select_range(self._buffer.get_iter_at_offset(offset + last),
                                  self._buffer.get_iter_at_offset(offset + first))
        self._view.grab_focus()

    def _wrap(self, mark):
        start, end = self._selection()
        text = self._buffer.get_text(start, end, True)
        size = len(mark)
        if len(text) > 2 * size and text.startswith(mark) and text.endswith(mark):
            inner = text[size:-size]
            return self._replace(start, end, inner, (0, len(inner)))
        self._replace(start, end, f"{mark}{text}{mark}", (size, size + len(text)))

    def _link(self):
        start, end = self._selection()
        text = self._buffer.get_text(start, end, True) or "text"
        at = len(text) + 3
        self._replace(start, end, f"[{text}](https://)", (at, at + 8))

    def _prefix(self, prefix):
        start, end = self._selection()
        start.set_line_offset(0)
        if not end.ends_line():
            end.forward_to_line_end()
        lines = self._buffer.get_text(start, end, True).split("\n")
        text = "\n".join(prefix + line for line in lines)
        self._replace(start, end, text, (len(text), len(text)))

    def _on_key(self, _controller, key, _code, state):
        if not state & Gdk.ModifierType.CONTROL_MASK:
            return False
        action = {Gdk.KEY_b: lambda: self._wrap("**"), Gdk.KEY_i: lambda: self._wrap("*"),
                  Gdk.KEY_k: self._link, Gdk.KEY_Return: lambda: self.emit("submit"),
                  Gdk.KEY_KP_Enter: lambda: self.emit("submit")}.get(Gdk.keyval_to_lower(key))
        if not action:
            return False
        action()
        return True

    # -- mentions ---------------------------------------------------------

    def forget_people(self):
        """The card moved to another board, where other people can be mentioned."""
        self._people = None
        self._list.remove_all()

    def update_mentions(self):
        """Show the @ button only when mentions are turned on."""
        self._mention_button.set_visible(self._can_mention())

    def _make_people_popover(self):
        self._search = Gtk.SearchEntry(placeholder_text="Find someone")
        self._search.connect("search-changed", lambda _e: self._list.invalidate_filter())
        self._search.connect("activate", self._pick_first)
        self._list = Gtk.ListBox(css_classes=["navigation-sidebar"],
                                 selection_mode=Gtk.SelectionMode.NONE)
        self._list.set_filter_func(
            lambda row: self._search.get_text().casefold() in row.person[0].casefold())
        self._list.connect("row-activated", lambda _list, row: self._mention(row.person))
        self._people_status = Gtk.Label(wrap=True, max_width_chars=26, margin_top=8, margin_bottom=8)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(self._search)
        box.append(self._people_status)
        box.append(Gtk.ScrolledWindow(child=self._list, propagate_natural_height=True,
                                      max_content_height=220, min_content_width=220,
                                      hscrollbar_policy=Gtk.PolicyType.NEVER))
        self._popover = Gtk.Popover(child=box, position=Gtk.PositionType.BOTTOM)
        self._popover.set_parent(self._view)
        self._popover.connect("closed", lambda _p: self._view.grab_focus())

    def _on_insert(self, buffer, where, text, _length):
        if text != "@" or not self._can_mention() or not self._view.is_focus():
            return
        before = where.copy()
        before.backward_char()
        if before.starts_line() or not before.backward_char() or before.get_char().isspace():
            GLib.idle_add(lambda: self._open_people(typed=True) and False)

    def _open_people(self, typed):
        self._typed_at = typed
        here = self._buffer.get_iter_at_mark(self._buffer.get_insert())
        spot = self._view.get_iter_location(here)
        x, y = self._view.buffer_to_window_coords(Gtk.TextWindowType.WIDGET, spot.x, spot.y)
        place = Gdk.Rectangle()
        place.x, place.y, place.width, place.height = x, y, 1, spot.height
        self._popover.set_pointing_to(place)
        self._search.set_text("")
        self._popover.popup()
        self._search.grab_focus()
        if self._people is not None:
            return
        self._say("Loading people…")

        def done(people):
            self._people = people
            self._say("")
            for person in people:
                row = Gtk.ListBoxRow(child=Gtk.Label(label=person[0], xalign=0))
                row.person = person
                self._list.append(row)

        tasks.run(self._load_people, done, lambda _error: self._say(
            "Couldn’t load the people you can mention. Open the card in your browser to mention someone."))

    def _say(self, text):
        self._people_status.set_label(text)
        self._people_status.set_visible(bool(text))

    def _pick_first(self, *_args):
        index = 0
        while row := self._list.get_row_at_index(index):
            if row.get_child_visible():
                return self._mention(row.person)
            index += 1

    def _mention(self, person):
        name, sgid = person
        html = (f'<action-text-attachment sgid="{escape(sgid)}" content-type="{MENTION}">'
                "</action-text-attachment>")
        chip = self.embeds.add(html, f"@{name}")
        start, end = self._selection()
        if self._typed_at:
            start.backward_char()
        text = f"[[{chip}]] "
        self._popover.popdown()
        self._replace(start, end, text, (len(text), len(text)))
