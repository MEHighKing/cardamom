from gi.repository import Gtk

from . import tasks


class Picker(Gtk.MenuButton):
    """A button that opens a searchable checklist."""

    def __init__(self, tip, load, on_toggle, new_hint=None):
        super().__init__(icon_name="document-edit-symbolic", tooltip_text=tip,
                         valign=Gtk.Align.CENTER, css_classes=["flat"])
        self._load = load
        self._on_toggle = on_toggle
        self._can_add = bool(new_hint)
        self._chosen = set()
        self._checks = {}
        self._quiet = False

        self._search = Gtk.SearchEntry(placeholder_text=new_hint or "Find someone")
        self._search.connect("search-changed", lambda _e: self._list.invalidate_filter())
        self._search.connect("activate", self._on_enter)
        self._status = Gtk.Label(label="Loading…", wrap=True, max_width_chars=24)
        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE,
                                 css_classes=["navigation-sidebar"])
        self._list.set_filter_func(
            lambda row: self._search.get_text().strip().lstrip("#").casefold() in row.title.casefold())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for child in (self._search, self._status, Gtk.ScrolledWindow(
                child=self._list, propagate_natural_height=True, max_content_height=260,
                min_content_width=230, hscrollbar_policy=Gtk.PolicyType.NEVER)):
            box.append(child)
        popover = Gtk.Popover(child=box)
        popover.connect("show", self._on_show)
        self.set_popover(popover)

    def refresh(self, chosen):
        self._chosen = chosen
        self._quiet = True
        for value, check in self._checks.items():
            check.set_active(value in chosen)
        self._quiet = False

    def _on_show(self, _popover):
        self._search.set_text("")
        self._search.grab_focus()

        def done(items):
            self._status.set_visible(False)
            self._list.remove_all()
            self._checks = {}
            for value, title in items[:500]:
                check = Gtk.CheckButton(label=title, active=value in self._chosen)
                check.connect("toggled", self._toggled, value)
                row = Gtk.ListBoxRow(child=check, activatable=False)
                row.title = title
                self._checks[value] = check
                self._list.append(row)

        def failed(error):
            self._status.set_label(tasks.explain(error))
            self._status.set_visible(True)

        tasks.run(self._load, done, failed)

    def _toggled(self, check, value):
        if not self._quiet:
            self._on_toggle(value, check.get_active())

    def _on_enter(self, *_args):
        text = self._search.get_text().strip().lstrip("#").strip()
        if not text:
            return
        shown = [v for v, c in self._checks.items() if text.casefold() in c.get_label().casefold()]
        exact = [v for v in shown if self._checks[v].get_label().casefold() == text.casefold()]
        if exact or (len(shown) == 1 and not self._can_add):
            check = self._checks[(exact or shown)[0]]
            check.set_active(not check.get_active())
        elif self._can_add:
            self._on_toggle(text, True)
            self.popdown()
