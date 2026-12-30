"""The form for adding a card."""

from uuid import uuid4

from gi.repository import Adw, GLib, GObject, Gtk

from . import tasks
from .api import SignedOut
from .editor import Editor
from .picker import Picker
from .widgets import dismantle

FIRST_COLUMN = ("maybe", "Maybe?")


class NewCardDialog(Adw.Dialog):
    __gsignals__ = {"created": (GObject.SignalFlags.RUN_FIRST, None, (object, str)),
                    "signed-out": (GObject.SignalFlags.RUN_FIRST, None, ()),
                    "gone": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, client, slug, boards, board, column_id, images, drafts, launch,
                 compact=False):
        """`compact` is the smaller one the tray opens, in a window of its own."""
        super().__init__(title="New Card", follows_content_size=False,
                         content_width=420 if compact else 560,
                         content_height=500 if compact else 640)
        self._client = client
        self._slug = slug
        self._boards = boards
        self._drafts = drafts  # kept by the window, so closing the form loses nothing
        self._board = board
        self._columns = [FIRST_COLUMN]
        self._people = {}  # chosen: {ID: name}
        self._names = {}  # everyone on the board
        self._tags = set()
        self._key = (None, None)
        self._loads = 0
        self._saving = False
        self._quiet = True

        self.compact = compact
        self._build(images, launch)
        draft = drafts.get("new")
        if draft:
            title, markdown, embeds, board, column_id, self._people, self._tags, self._key = draft
            self._people, self._tags = dict(self._people), set(self._tags)
            self._board = next((b for b in boards if b["id"] == board["id"]), self._board)
            self._title.set_text(title)
            self._editor.set_content(markdown, embeds)
        self._clear.set_visible(bool(draft))
        self._board_row.set_selected(
            next((i for i, b in enumerate(boards) if b["id"] == self._board["id"]), 0))
        self._quiet = False
        self._wanted_column = column_id or FIRST_COLUMN[0]
        self._show_choices()
        self._load_board()
        self._update()
        self._shown = False
        self._watch = self.connect("notify::root", self._on_root)
        self.set_focus(self._title)

    def _build(self, images, launch):
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        close = Gtk.Button(label="Close", tooltip_text="Close and keep what you’ve written")
        close.connect("clicked", lambda _b: self.close())
        header.pack_start(close)
        self._add = Gtk.Button(label="Add Card", css_classes=["suggested-action"])
        self._add.connect("clicked", self._create)
        header.pack_end(self._add)
        self._clear = Gtk.Button(icon_name="edit-clear-all-symbolic", tooltip_text="Clear the Form")
        self._clear.connect("clicked", self._start_over)
        header.pack_end(self._clear)

        self._banner = Adw.Banner(button_label="Dismiss")
        self._banner.connect("button-clicked", lambda b: b.set_revealed(False))

        self._title = Gtk.Entry(placeholder_text="Title", css_classes=["title-4"])
        self._title.update_property([Gtk.AccessibleProperty.LABEL], ["Card title"])
        self._title.connect("changed", self._on_edit)
        self._title.connect("activate", lambda _e: self._editor.focus())
        self._editor = Editor(
            lambda: self._client.mentionable(self._slug, self._board["id"]),
            lambda: self._client.mentions, images, self._client.server, launch, "Description",
            90 if self.compact else 150)
        self._editor.connect("changed", self._on_edit)
        self._editor.connect("submit", self._create)

        group = Adw.PreferencesGroup()
        self._board_row = Adw.ComboRow(
            title="Board", model=Gtk.StringList.new([board["name"] for board in self._boards]))
        self._board_row.connect("notify::selected", self._on_board)
        group.add(self._board_row)
        self._column_row = Adw.ComboRow(title="Column")
        self._column_row.connect("notify::selected", self._on_column)
        group.add(self._column_row)
        self._people_row = Adw.ActionRow(title="Assigned to", use_markup=False)
        self._people_picker = Picker("Assign people", self._load_people, self._on_person)
        self._people_row.add_suffix(self._people_picker)
        group.add(self._people_row)
        self._tags_row = Adw.ActionRow(title="Tags", use_markup=False)
        self._tags_picker = Picker("Choose tags", self._load_tags, self._on_tag, "Find or add a tag")
        self._tags_row.add_suffix(self._tags_picker)
        group.add(self._tags_row)

        self._form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_top=12,
                             margin_bottom=24, margin_start=18, margin_end=18)
        for child in (self._title, self._editor, group):
            self._form.append(child)
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(
            child=self._form, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True))
        view.add_top_bar(header)
        view.add_top_bar(self._banner)
        self.set_child(view)

    # -- board, column, people and tags ----------------------------------

    def _on_board(self, row, _property):
        if not self._quiet:
            self._board = self._boards[row.get_selected()]
            self._wanted_column = FIRST_COLUMN[0]
            self._editor.forget_people()
            self._load_board()
            self._on_edit()

    def _load_board(self):
        """Get the board's columns, and drop anyone chosen who isn't on it."""
        self._loads += 1
        load, board_id = self._loads, self._board["id"]
        self._columns = [FIRST_COLUMN]
        self._show_columns()

        def work():
            return tasks.together([lambda: self._client.columns(self._slug, board_id),
                                   lambda: self._client.assignable(self._slug, board_id)])

        def done(result):
            if load != self._loads:
                return  # another board was picked meanwhile
            columns, people = result
            self._columns = [FIRST_COLUMN] + [(c["id"], c["name"]) for c in columns]
            self._names = {user["id"]: user["name"] for user in people}
            self._people = {key: name for key, name in self._people.items() if key in self._names}
            self._show_columns()
            self._show_choices()
            self._loaded = True
            self._update()

        def failed(error):
            if load == self._loads:
                self._say(error)

        self._loaded = False
        self._update()
        tasks.run(work, done, failed)

    def _show_columns(self):
        self._quiet = True
        self._column_row.set_model(Gtk.StringList.new([name for _id, name in self._columns]))
        self._column_row.set_selected(next(
            (i for i, (key, _name) in enumerate(self._columns) if key == self._wanted_column), 0))
        self._quiet = False

    def _on_column(self, row, _property):
        if not self._quiet and row.get_selected() < len(self._columns):
            self._wanted_column = self._columns[row.get_selected()][0]
            self._on_edit()

    def _load_people(self):
        users = self._client.assignable(self._slug, self._board["id"])
        return [(user["id"], user["name"]) for user in users]

    def _on_person(self, user_id, chosen):
        if chosen:
            self._people[user_id] = self._names.get(user_id, "Someone")
        else:
            self._people.pop(user_id, None)
        self._show_choices()
        self._on_edit()

    def _load_tags(self):
        titles = {tag["title"] for tag in self._client.tags(self._slug)} | self._tags
        return [(title, title) for title in sorted(titles, key=str.casefold)]

    def _on_tag(self, title, chosen):
        (self._tags.add if chosen else self._tags.discard)(title)
        self._show_choices()
        self._on_edit()

    def _show_choices(self):
        self._people_row.set_subtitle(", ".join(self._people.values()) or "No one yet")
        self._people_picker.refresh(set(self._people))
        self._tags_row.set_subtitle(", ".join(sorted(self._tags, key=str.casefold)) or "None")
        self._tags_picker.refresh(set(self._tags))

    # -- saving -----------------------------------------------------------

    def _on_edit(self, *_args):
        if self._quiet:
            return
        self._keep_draft()
        self._update()

    def _keep_draft(self):
        if self._title.get_text().strip() or not self._editor.is_empty():
            self._drafts["new"] = (
                self._title.get_text(), self._editor.get_markdown(), self._editor.embeds,
                self._board, self._wanted_column, dict(self._people), set(self._tags),
                self._key)
        else:
            self._drafts.pop("new", None)
        self._clear.set_visible("new" in self._drafts)

    def _update(self):
        self._add.set_sensitive(bool(
            self._title.get_text().strip() and self._loaded and not self._saving))

    @property
    def saving(self):
        return self._saving

    def _start_over(self, *_args):
        self._people, self._tags = {}, set()
        self._title.set_text("")
        self._editor.set_content("")
        self._show_choices()
        self._drafts.pop("new", None)
        self._clear.set_visible(False)
        self._title.grab_focus()

    def _create(self, *_args):
        if not self._add.get_sensitive():
            return
        title, html = self._title.get_text().strip(), self._editor.get_html()
        board_id, column = self._board["id"], self._wanted_column
        people, tags = dict(self._people), sorted(self._tags)
        # The same key for the same card, so trying again can't add it twice.
        content = (title, html, board_id)
        if self._key[0] != content:
            self._key = (content, str(uuid4()))
        key = self._key[1]
        self._keep_draft()  # with its key, in case the form is closed before trying again
        self._saving = True
        self.set_can_close(False)
        self._form.set_sensitive(False)
        self._banner.set_revealed(False)
        self._add.set_label("Adding…")
        self._update()

        def work():
            card = self._client.create_card(self._slug, board_id, title, html, key)
            number, missed = card["number"], []
            steps = [("tags", self._client.set_tagged, tag) for tag in tags]
            steps += [("people", self._client.set_assigned, person) for person in people]
            for what, change, value in steps:
                try:
                    change(self._slug, number, value, True)
                except Exception:
                    missed.append(what)
            if column != FIRST_COLUMN[0]:
                try:
                    self._client.move_card(self._slug, number, column)
                except Exception:
                    missed.append("column")
            return card, " and ".join(dict.fromkeys(missed))

        def finish():
            self._saving = False
            self.set_can_close(True)
            self._form.set_sensitive(True)
            self._add.set_label("Add Card")
            self._update()

        def done(result):
            self._drafts.pop("new", None)
            finish()
            self.emit("created", *result)
            self.force_close()

        def failed(error):
            finish()
            if isinstance(error, SignedOut):
                self.emit("signed-out")
                return self.force_close()
            self._say(error)

        tasks.save(work, done, failed)

    def _say(self, error):
        self._banner.set_title(GLib.markup_escape_text(tasks.explain(error)))
        self._banner.set_revealed(True)

    def _on_root(self, *_args):
        # "closed" isn't sent when the form has a window of its own, so watch for it leaving.
        if self.get_root():
            self._shown = True
        elif self._shown:
            self._shown = False
            self.emit("gone")
            self._release()

    def _release(self):
        def release():
            if self._saving:
                return GLib.SOURCE_CONTINUE  # its answer still needs somewhere to go
            # The form and its fields refer to each other, which would keep them all
            # in memory for good, so let go of everything.
            self.disconnect(self._watch)
            dismantle(self._form)
            self.set_child(None)
            self.__dict__.clear()
            self._loads = None  # an answer still on its way is ignored
            return GLib.SOURCE_REMOVE

        GLib.timeout_add(500, release)
