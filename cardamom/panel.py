"""The side panel: one card, readable and editable."""

from uuid import uuid4

from gi.repository import Adw, Gio, GLib, GObject, Gtk, Pango

from . import tasks
from .api import Offline, SignedOut
from .board import age
from .editor import Editor
from .richtext import TooComplex, html_to_markdown, same_content
from .richview import RichView
from .widgets import dismantle


class CardPanel(Adw.Bin):
    __gsignals__ = {"close": (GObject.SignalFlags.RUN_FIRST, None, ()),
                    "changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
                    "signed-out": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, client, slug, me, card, columns, images, drafts, launch, toast):
        super().__init__()
        self.number = card["number"]
        self._client = client
        self._slug = slug
        self._me = me
        self._columns = columns
        self._images = images
        self._drafts = drafts  # unsent text, kept by the window: {what: (…)}
        self._launch = launch
        self._toast = toast
        self._card = None
        self._comments = None
        self._updating = False
        self._loading = False
        self._saving = 0
        self._released = False
        self._version = 0  # goes up with every change, to spot out-of-date answers
        self._editing_comment = None
        self._comment_editor = None
        self._editing_step = None
        self._keys = {}

        self._build()
        self._show_card(card)
        self.update_read_only()
        self._restore_drafts()
        self.reload()

    def release(self):
        """Free the panel's memory, once anything it's waiting for has finished."""
        if self._saving or self._loading:
            return GLib.SOURCE_CONTINUE
        self._released = True
        dismantle(self)
        return GLib.SOURCE_REMOVE

    # -- layout -----------------------------------------------------------

    def _build(self):
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        header.set_title_widget(Adw.WindowTitle(title=f"Card #{self.number}"))
        close = Gtk.Button(icon_name="window-close-symbolic", tooltip_text="Close Card (Esc)")
        close.connect("clicked", lambda _b: self.emit("close"))
        header.pack_end(close)
        browser = Gtk.Button(icon_name="adw-external-link-symbolic", tooltip_text="Open in Browser")
        browser.connect("clicked", lambda _b: self._launch(self._card["url"]))
        header.pack_start(browser)
        self._golden = Gtk.ToggleButton(icon_name="starred-symbolic", tooltip_text="Golden Card")
        self._golden.connect("toggled", self._on_golden)
        header.pack_start(self._golden)

        self._banner = Adw.Banner(button_label="Try Again")
        self._banner.connect("button-clicked", lambda _b: self.reload())

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20,
                       margin_top=12, margin_bottom=30, margin_start=18, margin_end=18)
        body.append(self._build_text())
        body.append(self._build_facts())
        body.append(self._build_steps())
        body.append(self._build_comments())

        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(
            child=body, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True))
        view.add_top_bar(header)
        view.add_top_bar(self._banner)
        view.add_css_class("card-panel")
        self.set_child(view)

    def _build_text(self):
        read = _column(12)
        top = Gtk.Box(spacing=8)
        self._title = Gtk.Label(xalign=0, hexpand=True, wrap=True, selectable=True,
                                wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=["title-2"])
        top.append(self._title)
        self._edit = Gtk.Button(icon_name="document-edit-symbolic", valign=Gtk.Align.START,
                                tooltip_text="Edit Title and Description", css_classes=["flat"])
        self._edit.connect("clicked", self._start_editing)
        top.append(self._edit)
        read.append(top)
        self._byline = Gtk.Label(xalign=0, wrap=True, css_classes=["dim-label", "caption"])
        read.append(self._byline)
        self._description = Adw.Bin()
        read.append(self._description)

        write = _column(10)
        self._title_entry = Gtk.Entry(css_classes=["title-4"], placeholder_text="Title")
        self._title_entry.update_property([Gtk.AccessibleProperty.LABEL], ["Card title"])
        self._title_entry.connect("changed", self._on_text_draft)
        write.append(self._title_entry)
        self._editor = self._new_editor("Description", 180)
        self._editor.connect("changed", self._on_text_draft)
        self._editor.connect("submit", self._save_text)
        write.append(self._editor)
        self._chips_note = Gtk.Label(
            xalign=0, wrap=True, css_classes=["dim-label", "caption"],
            label="Text in [[double brackets]] stands for something Markdown can’t show, "
                  "such as a table or image. It’s saved back exactly as it was.")
        write.append(self._chips_note)
        write.append(_actions(("Cancel", self._stop_editing), _suggested("Save", self._save_text)))

        self._text = Gtk.Stack(vhomogeneous=False, hhomogeneous=False)
        self._text.add_named(read, "read")
        self._text.add_named(write, "write")
        return self._text

    def _build_facts(self):
        group = Adw.PreferencesGroup()
        self._place = Adw.ComboRow(title="Column", model=Gtk.StringList.new(
            [title for _id, title, _tone in self._columns]))
        self._place.connect("notify::selected", self._on_place)
        group.add(self._place)

        self._people_row = Adw.ActionRow(title="Assigned to", use_markup=False)
        self._people_box = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER)
        self._people_row.add_suffix(self._people_box)
        self._people_picker = _Picker("Assign people", self._load_people, self._on_person)
        self._people_row.add_suffix(self._people_picker)
        group.add(self._people_row)

        self._tags_row = Adw.ActionRow(title="Tags", use_markup=False)
        self._tags_picker = _Picker("Change tags", self._load_tags, self._on_tag, "Find or add a tag")
        self._tags_row.add_suffix(self._tags_picker)
        group.add(self._tags_row)
        return group

    def _build_steps(self):
        box = _column(6)
        self._steps_title = Gtk.Label(xalign=0, css_classes=["heading"])
        box.append(self._steps_title)
        self._steps = _column(2)
        box.append(self._steps)
        self._step_entry = Gtk.Entry(placeholder_text="Add a step", hexpand=True)
        self._step_entry.update_property([Gtk.AccessibleProperty.LABEL], ["Add a step"])
        self._step_entry.connect("changed", lambda e: self._keep_draft("step", e.get_text()))
        self._step_entry.connect("activate", self._add_step)
        box.append(self._step_entry)
        return box

    def _build_comments(self):
        box = _column(14)
        box.append(Gtk.Label(label="Comments", xalign=0, css_classes=["heading"]))
        self._comment_list = _column(16)
        box.append(self._comment_list)
        self._composer = self._new_editor("New comment", 80)
        self._composer.connect("changed", self._on_comment_draft)
        self._composer.connect("submit", self._add_comment)
        box.append(self._composer)
        self._comment_button = _suggested("Comment", self._add_comment)
        self._comment_button.set_sensitive(False)
        self._comment_actions = _actions(self._comment_button)
        box.append(self._comment_actions)
        return box

    def update_read_only(self):
        """Match the controls to the client's read-only setting."""
        editable = not self._client.read_only
        for widget in (self._golden, self._place):
            widget.set_sensitive(editable)
        for widget in (self._edit, self._people_picker, self._tags_picker, self._step_entry,
                       self._composer, self._comment_actions):
            widget.set_visible(editable)
        # Text being edited stays open. Saving it explains why it can't.
        if self._editing_step is None:
            self._show_steps(self._card.get("steps") or [])
        if self._editing_comment is None and self._comments is not None:
            self._show_comments(self._comments, force=True)

    def update_mentions(self):
        for editor in (self._editor, self._composer, self._comment_editor):
            if editor:
                editor.update_mentions()

    def _new_editor(self, label, height):
        board_id = lambda: self._card["board"]["id"]  # noqa: E731
        return Editor(lambda: self._client.mentionable(self._slug, board_id()),
                      lambda: self._client.mentions,
                      self._images, self._client.server, self._launch, label, height)

    def _rich(self, html):
        return RichView(html, self._images, self._client.server, self._launch)

    # -- loading ----------------------------------------------------------

    def reload(self):
        if self._loading or self._saving or self._released:
            return
        self._loading = True
        version = self._version

        def work():
            return (self._client.card(self._slug, self.number),
                    self._client.comments(self._slug, self.number))

        def done(result):
            self._loading = False
            if version != self._version:
                return self.reload()  # this answer may be from before a change
            self._banner.set_revealed(False)
            card, comments = result
            self._show_card(card)
            if self._editing_comment is None:
                self._show_comments(comments)

        def failed(error):
            self._loading = False
            if isinstance(error, SignedOut):
                return self.emit("signed-out")
            self._banner.set_title("Couldn’t reach Fizzy" if isinstance(error, Offline)
                                   else tasks.explain(error))
            self._banner.set_revealed(True)

        tasks.run(work, done, failed)

    def _change(self, work, done=None, failed=None):
        """Send a change, then show what the server has now."""
        self._saving += 1
        self._version += 1

        def finish():
            self._saving -= 1
            self._version += 1

        def ok(result):
            finish()
            if done:
                done(result)
            self.reload()
            self.emit("changed")

        def bad(error):
            finish()
            if failed:
                failed()
            if isinstance(error, SignedOut):
                return self.emit("signed-out")
            self._toast(tasks.explain(error))
            self._show_card(self._card, force=True)
            self.reload()

        tasks.save(work, ok, bad)

    def _show_card(self, card, force=False):
        old = self._card or {}
        self._card = card
        changed = lambda *names: force or any(  # noqa: E731
            old.get(n) != card.get(n) for n in names)
        self._updating = True
        if changed("title"):
            self._title.set_label(card["title"] or "Untitled")
        if changed("description_html", "image_url"):
            box = _column(10)
            if card.get("image_url"):
                box.append(self._images.picture(card["image_url"], "Card image"))
            if (card.get("description") or "").strip() or "<action-text" in (card.get("description_html") or ""):
                box.append(self._rich(card["description_html"]))
            old_view = self._description.get_child()
            self._description.set_child(box)
            if old_view:
                dismantle(old_view)
        self._byline.set_label(f"Added by {card['creator']['name']} "
                               f"{age(card['created_at']).lower()}" if card.get("creator") else "")
        self._golden.set_active(bool(card.get("golden")))

        place = ("closed" if card.get("closed") else "not_now" if card.get("postponed")
                 else card["column"]["id"] if card.get("column") else "maybe")
        for index, (column_id, _title, tone) in enumerate(self._columns):
            if column_id == place:
                self._place.set_selected(index)
                for name in [n for n in self.get_css_classes() if n.startswith("tone-")]:
                    self.remove_css_class(name)
                self.add_css_class(f"tone-{tone}")

        if changed("assignees"):
            _clear(self._people_box)
            people = card.get("assignees") or []
            for user in people:
                avatar = Adw.Avatar(size=28, text=user["name"], show_initials=True,
                                    tooltip_text=user["name"])
                self._images.load(user.get("avatar_url"), avatar.set_custom_image)
                self._people_box.append(avatar)
            self._people_row.set_subtitle("" if people else "No one yet")
            self._people_picker.refresh({user["id"] for user in people})
        if changed("tags"):
            self._tags_row.set_subtitle(", ".join(card["tags"]) or "None")
            self._tags_picker.refresh(set(card["tags"]))
        if self._editing_step is None and "steps" in card and changed("steps"):
            self._show_steps(card["steps"])
        self._updating = False

    # -- title and description -------------------------------------------

    def _start_editing(self, *_args):
        html = self._card.get("description_html") or ""
        try:
            markdown, embeds = html_to_markdown(html)
        except TooComplex:
            return self._toast("This description is too complex to edit here. Open it in your browser.")
        self._open_text_editor(self._card["title"], markdown, embeds, (self._card["title"], html))
        self._title_entry.grab_focus_without_selecting()

    def _open_text_editor(self, title, markdown, embeds, base):
        self._base = base
        self._updating = True
        self._title_entry.set_text(title)
        self._editor.set_content(markdown, embeds)
        self._updating = False
        self._original = (title, markdown)
        self._chips_note.set_visible(any(not n.startswith("@") for n in embeds.html))
        self._text.set_visible_child_name("write")

    def _on_text_draft(self, *_args):
        if self._updating:
            return
        now = (self._title_entry.get_text(), self._editor.get_markdown())
        self._keep_draft("text", None if now == self._original else (
            *now, self._editor.embeds, self._base, self._original))

    def _stop_editing(self, *_args):
        self._keep_draft("text", None)
        self._text.set_visible_child_name("read")

    def _save_text(self, *_args, overwrite=False, dropped=False, emptied=False):
        title = self._title_entry.get_text().strip()
        if not title:
            self._toast("Give the card a title first.")
            return self._title_entry.grab_focus()
        if (title, self._editor.get_markdown()) == self._original:
            return self._stop_editing()
        if self._editor.is_empty() and self._original[1].strip() and not emptied:
            return self._ask("Remove the Whole Description?",
                             "The description will be empty for everyone. This can’t be undone.",
                             "Remove It", lambda: self._save_text(
                                 overwrite=overwrite, dropped=True, emptied=True))
        missing = self._editor.embeds.missing_from(self._editor.get_markdown())
        if missing and not dropped:
            return self._ask("Remove This Content?", f"The new text no longer includes: {', '.join(missing)}.",
                             "Save Without It",
                             lambda: self._save_text(overwrite=overwrite, dropped=True))

        number, base = self.number, self._base
        fields = {}
        if title != base[0]:
            fields["title"] = title
        if self._editor.get_markdown() != self._original[1]:
            fields["description"] = self._editor.get_html()
        if not fields:
            return self._stop_editing()
        self._text.set_sensitive(False)

        def work():
            if not overwrite:
                now = self._client.card(self._slug, number)
                if ("title" in fields and now["title"] != base[0]) or (
                        "description" in fields
                        and not same_content(now.get("description_html") or "", base[1])):
                    return "conflict"
            return self._client.update_card(self._slug, number, **fields)

        def done(result):
            self._text.set_sensitive(True)
            if result == "conflict":
                return self._ask(
                    "Someone Else Changed This Card",
                    "It was edited on Fizzy after you started. Saving now replaces their "
                    "version. You can check it in your browser first.",
                    "Replace Their Version",
                    lambda: self._save_text(overwrite=True, dropped=True, emptied=True))
            self._stop_editing()

        self._change(work, done, lambda: self._text.set_sensitive(True))

    # -- column, golden, people, tags ------------------------------------

    def _on_place(self, row, _property):
        if self._updating:
            return
        place = self._columns[row.get_selected()][0]
        self._change(lambda: self._client.move_card(self._slug, self.number, place))

    def _on_golden(self, button):
        (button.add_css_class if button.get_active() else button.remove_css_class)("golden")
        if not self._updating:
            golden = button.get_active()
            self._change(lambda: self._client.set_golden(self._slug, self.number, golden))

    def _load_people(self):
        users = self._client.assignable(self._slug, self._card["board"]["id"])
        return [(user["id"], user["name"]) for user in users]

    def _on_person(self, user_id, wanted):
        self._change(lambda: self._client.set_assigned(self._slug, self.number, user_id, wanted))

    def _load_tags(self):
        return [(tag["title"], tag["title"]) for tag in self._client.tags(self._slug)]

    def _on_tag(self, title, wanted):
        self._change(lambda: self._client.set_tagged(self._slug, self.number, title, wanted))

    # -- steps ------------------------------------------------------------

    def _show_steps(self, steps):
        _clear(self._steps)
        done = sum(step["completed"] for step in steps)
        self._steps_title.set_label(f"Steps  {done} of {len(steps)}" if steps else "Steps")
        for step in steps:
            self._steps.append(self._step_row(step))

    def _step_row(self, step):
        row = Gtk.Box(spacing=6, css_classes=["step-row"])
        label = Gtk.Label(label=step["content"], xalign=0, wrap=True,
                          wrap_mode=Pango.WrapMode.WORD_CHAR,
                          css_classes=["dim-label"] if step["completed"] else [])
        check = Gtk.CheckButton(active=step["completed"], child=label, hexpand=True)
        check.connect("toggled", lambda c: self._change(
            lambda done=c.get_active(): self._client.update_step(
                self._slug, self.number, step["id"], completed=done)))
        row.append(check)
        if self._client.read_only:
            check.set_can_target(False)
            check.set_can_focus(False)
            return row
        edit = Gtk.Button(icon_name="document-edit-symbolic", valign=Gtk.Align.CENTER,
                          tooltip_text="Edit Step", css_classes=["flat", "circular"])
        edit.connect("clicked", lambda _b: self._edit_step(row, step))
        row.append(edit)
        return row

    def _edit_step(self, row, step):
        if self._editing_step is not None:
            self._close_step()
            return
        self._editing_step = step["id"]
        _clear(row)
        entry = Gtk.Entry(text=step["content"], hexpand=True)
        entry.update_property([Gtk.AccessibleProperty.LABEL], ["Step"])

        def save(*_args):
            text = entry.get_text().strip()
            self._editing_step = None
            if not text or text == step["content"]:
                return self._close_step()
            self._change(lambda: self._client.rename_step(
                self._slug, self.number, step["id"], step["content"], text),
                failed=self._close_step)

        def delete(*_args):
            self._ask("Delete Step?", f"“{step['content']}” will be deleted for everyone. "
                      "This can’t be undone.", "Delete", confirmed)

        def confirmed():
            self._editing_step = None
            self._change(lambda: self._client.delete_step(self._slug, self.number, step["id"]),
                         failed=self._close_step)

        entry.connect("activate", save)
        row.append(entry)
        for icon, tip, action in (
                ("object-select-symbolic", "Save", save),
                ("process-stop-symbolic", "Cancel", lambda _b: self._close_step()),
                ("user-trash-symbolic", "Delete Step", delete)):
            button = Gtk.Button(icon_name=icon, tooltip_text=tip, css_classes=["flat", "circular"])
            button.connect("clicked", action)
            row.append(button)
        entry.grab_focus()

    def _close_step(self):
        self._editing_step = None
        self._show_steps(self._card.get("steps") or [])

    def _add_step(self, entry):
        text = entry.get_text().strip()
        if not text or not entry.get_sensitive():
            return
        entry.set_sensitive(False)

        def done(_result):
            entry.set_sensitive(True)
            entry.set_text("")
            entry.grab_focus()

        key = self._key("step", text)
        self._change(lambda: self._client.add_step(self._slug, self.number, text, key),
                     done, lambda: entry.set_sensitive(True))

    # -- comments ---------------------------------------------------------

    def _show_comments(self, comments, force=False):
        if comments == self._comments and not force:
            return
        self._comments = comments
        _clear(self._comment_list)
        if not comments:
            self._comment_list.append(Gtk.Label(label="No comments yet", xalign=0,
                                                css_classes=["dim-label"]))
        for comment in comments:
            row = self._comment_row(comment)
            self._comment_list.append(row)
            draft = self._drafts.get(("comment", comment["id"]))
            if draft and self._editing_comment is None and not self._client.read_only:
                self._edit_comment(row, comment, draft)

    def _comment_row(self, comment):
        who = comment["creator"]
        if who.get("role") == "system":
            return Gtk.Label(label=comment["body"]["plain_text"].strip(), xalign=0, wrap=True,
                             css_classes=["dim-label", "caption"])
        row = _column(6)
        top = Gtk.Box(spacing=8)
        avatar = Adw.Avatar(size=28, text=who["name"], show_initials=True)
        self._images.load(who.get("avatar_url"), avatar.set_custom_image)
        top.append(avatar)
        top.append(Gtk.Label(label=who["name"], css_classes=["heading"],
                             ellipsize=Pango.EllipsizeMode.END))
        top.append(Gtk.Label(label=age(comment["created_at"]), xalign=0, hexpand=True,
                             css_classes=["dim-label", "caption"]))
        if who["id"] == self._me and not self._client.read_only:
            menu = Gio.Menu()
            menu.append("Edit", "comment.edit")
            menu.append("Delete…", "comment.delete")
            actions = Gio.SimpleActionGroup()
            for name, callback in (("edit", lambda *_a: self._edit_comment(row, comment)),
                                   ("delete", lambda *_a: self._delete_comment(comment))):
                action = Gio.SimpleAction.new(name, None)
                action.connect("activate", callback)
                actions.add_action(action)
            row.insert_action_group("comment", actions)
            row.let_go = lambda: row.insert_action_group("comment", None)  # for dismantle()
            top.append(Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=menu,
                                      tooltip_text="Comment Options", css_classes=["flat", "circular"]))
        row.append(top)
        body = self._rich(comment["body"]["html"])
        body.set_margin_start(36)
        row.append(body)
        return row

    def _edit_comment(self, row, comment, draft=None):
        if self._editing_comment is not None:
            return self._toast("Finish editing the other comment first.")
        try:
            original, embeds = html_to_markdown(comment["body"]["html"])
        except TooComplex:
            return self._toast("This comment is too complex to edit here. Open it in your browser.")
        self._editing_comment = comment["id"]
        _clear(row)
        editor = self._comment_editor = self._new_editor("Edit comment", 90)
        editor.set_content(*(draft or (original, embeds)))
        name = ("comment", comment["id"])
        editor.connect("changed", lambda e: self._keep_draft(
            name, None if e.get_markdown() == original else (e.get_markdown(), e.embeds)))

        def close(*_args):
            self._keep_draft(name, None)
            self._editing_comment = self._comment_editor = None
            self._show_comments(self._comments, force=True)

        def save(*_args, dropped=False, overwrite=False):
            if editor.is_empty():
                return self._toast("A comment can’t be empty. You can delete it instead.")
            if editor.get_markdown() == original:
                return close()
            missing = editor.embeds.missing_from(editor.get_markdown())
            if missing and not dropped:
                return self._ask("Remove This Content?",
                                 f"The new text no longer includes: {', '.join(missing)}.",
                                 "Save Without It", lambda: save(dropped=True, overwrite=overwrite))
            html = editor.get_html()
            row.set_sensitive(False)

            def work():
                if not overwrite:
                    now = self._client.comment(self._slug, self.number, comment["id"])
                    if not same_content(now["body"]["html"], comment["body"]["html"]):
                        return "conflict"
                return self._client.update_comment(self._slug, self.number, comment["id"], html)

            def done(result):
                row.set_sensitive(True)
                if result != "conflict":
                    return close()
                self._ask("This Comment Has Changed",
                          "You edited it somewhere else after opening it here. "
                          "Saving now replaces that version.", "Replace It",
                          lambda: save(dropped=True, overwrite=True))

            self._change(work, done, lambda: row.set_sensitive(True))

        editor.connect("submit", save)
        row.append(editor)
        row.append(_actions(("Cancel", close), _suggested("Save", save)))
        if draft is None:
            editor.focus()

    def _delete_comment(self, comment):
        self._ask("Delete Comment?", "This can’t be undone.", "Delete", lambda: self._change(
            lambda: self._client.delete_comment(self._slug, self.number, comment["id"])))

    def _on_comment_draft(self, editor):
        self._comment_button.set_sensitive(not editor.is_empty())
        self._keep_draft("new", None if editor.is_empty() else (editor.get_markdown(), editor.embeds))

    def _add_comment(self, *_args):
        if self._composer.is_empty() or not self._comment_button.get_sensitive():
            return
        html = self._composer.get_html()
        key = self._key("comment", html)
        self._comment_button.set_sensitive(False)
        self._composer.set_sensitive(False)

        def done(_result):
            self._composer.set_sensitive(True)
            self._composer.set_content("")

        def failed():
            self._composer.set_sensitive(True)
            self._comment_button.set_sensitive(True)

        self._change(lambda: self._client.add_comment(self._slug, self.number, html, key),
                     done, failed)

    # -- drafts and helpers ----------------------------------------------

    def _keep_draft(self, name, value):
        if value:
            self._drafts[name] = value
        else:
            self._drafts.pop(name, None)

    def _restore_drafts(self):
        if draft := self._drafts.get("text"):
            title, markdown, embeds, base, original = draft
            self._open_text_editor(title, markdown, embeds, base)
            self._original = original
        if draft := self._drafts.get("new"):
            self._composer.set_content(*draft)
        if draft := self._drafts.get("step"):
            self._step_entry.set_text(draft)

    def _key(self, kind, text):
        """The same key for the same text, so a retry can't post it twice."""
        if self._keys.get(kind, (None,))[0] != text:
            self._keys[kind] = (text, str(uuid4()))
        return self._keys[kind][1]

    def _ask(self, heading, body, action, callback):
        if not self.get_root():  # the card was closed before the answer came
            return self._toast(f"Card #{self.number} wasn’t saved. Open it again to finish.")
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("go", action)
        dialog.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response::go", lambda *_a: callback())
        dialog.present(self)


class _Picker(Gtk.MenuButton):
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
        box = _column(6)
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


def _column(spacing):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)


def _clear(box):
    while child := box.get_first_child():
        box.remove(child)
        dismantle(child)


def _suggested(label, callback):
    button = Gtk.Button(label=label, css_classes=["suggested-action"])
    button.connect("clicked", callback)
    return button


def _actions(*items):
    box = Gtk.Box(spacing=8, halign=Gtk.Align.END)
    for item in items:
        if isinstance(item, tuple):
            button = Gtk.Button(label=item[0])
            button.connect("clicked", item[1])
            item = button
        box.append(item)
    return box
