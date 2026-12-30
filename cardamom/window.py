import time

from gi.repository import Adw, Gio, GLib, GObject, Gtk, Pango

from . import APP_ID, APP_NAME, DEFAULT_SERVER, store, tasks
from .api import ApiError, Client, Offline, SignedOut
from .assigned import assigned_to_me, newest, wording
from .board import BoardView
from .login import LoginPage
from .mytasks import DEFAULT_COLUMN, build_menu
from .newcard import NewCardDialog
from .notify import Notifier
from .panel import CardPanel
from .richview import Images
from .tray import MenuItem, Tray
from .widgets import dismantle

CHECK_SECONDS = 30  # ask whether anything happened on the board
CARD_SECONDS = 60  # reload the open card
FULL_SECONDS = 300  # reload the board anyway: a few changes, such as tags, aren't announced
AWAY_SECONDS = 600  # nobody has touched the window for this long…
AWAY_CHECK_SECONDS = 300  # …so check this rarely
TASKS_SECONDS = 300  # refresh the tray's list
ASSIGNED_SECONDS = 120  # look for cards newly assigned to you
LONGEST_WAIT = 600  # when Fizzy can't be reached, wait up to this long between tries


class Window(Adw.ApplicationWindow):
    def __init__(self, app, icon_folder):
        super().__init__(application=app, title=APP_NAME, icon_name=APP_ID,
                         default_width=1280, default_height=800,
                         width_request=360, height_request=360)
        self._settings = store.load_settings()
        self._client = None
        self._accounts = []
        self._account = None
        self._view = None
        self._closing = False
        self._quitting = False
        self._icon_folder = icon_folder
        self._tray = None
        self._my_cards = None  # what the tray lists, once loaded
        self._tasks_note = ""
        self._tasks_loading = False
        self._last_tasks = 0
        self._assigned_loading = False
        self._last_assigned = 0
        self._notifier = Notifier(
            app.get_dbus_connection(), APP_NAME, APP_ID,
            icon_folder / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg")
        self._wanted_card = None  # open this one when its board has loaded
        self._panel = None
        self._boards = []
        self._new_dialog = None
        self._drafts = {}  # unsent text by (account, card number)
        self._busy = False
        self._stale = False
        self._failures = 0
        self._wait_until = 0
        self._last_check = self._last_full = self._last_card = self._last_input = time.monotonic()
        self._generation = 0  # answers from an older board or session are dropped

        self._toasts = Adw.ToastOverlay()
        self.set_content(self._toasts)
        self._add_actions(app)
        self.connect("notify::is-active", self._on_active)
        self._timer = GLib.timeout_add_seconds(5, self._on_timer)
        watcher = Gtk.EventControllerLegacy(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        watcher.connect("event", self._on_input)
        self.add_controller(watcher)
        self.connect("close-request", self._on_close)

        self._update_tray()

        server = self._settings.get("server", DEFAULT_SERVER)
        token = store.load_session(server)
        if token:
            self._start(Client(server, token))
        else:
            self._show_login()

    def _add_actions(self, app):
        for name, callback, keys in (
                ("refresh", lambda *_: self.refresh(), ["<Control>r", "F5"]),
                ("sidebar", self._toggle_sidebar, ["F9"]),
                ("new-card", lambda *_: self._new_card(), ["<Control>n"]),
                ("open-board", self._open_board, ["<Control>o"]),
                ("preferences", self._show_preferences, ["<Control>comma"]),
                ("close-card", lambda *_: self._close_panel(), []),
                ("sign-out", self._confirm_sign_out, [])):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)
            app.set_accels_for_action(f"win.{name}", keys)
        # On until someone turns it off, so nobody changes a live board by accident.
        action = Gio.SimpleAction.new_stateful(
            "read-only", None, GLib.Variant("b", self._settings.get("read_only") is not False))
        action.connect("change-state", self._on_read_only)
        self.add_action(action)
        self._set_signed_in(False)

    def _read_only(self):
        return self.lookup_action("read-only").get_state().get_boolean()

    def _on_read_only(self, _action, value):
        if value.get_boolean():
            return self._set_read_only(True)
        dialog = Adw.AlertDialog(
            heading="Allow Editing?",
            body="Changes you make are saved to Fizzy straight away, for your whole team.")
        dialog.add_response("cancel", "Stay Read-Only")
        dialog.add_response("edit", "Allow Editing")
        dialog.set_response_appearance("edit", Adw.ResponseAppearance.SUGGESTED)
        dialog.connect("response::edit", lambda *_a: self._set_read_only(False))
        dialog.present(self)

    def _set_read_only(self, read_only):
        self.lookup_action("read-only").set_state(GLib.Variant("b", read_only))
        self._remember(read_only=read_only)
        if self._client:
            self._client.read_only = read_only
            self._read_only_button.set_visible(read_only)
        self._update_new_card()
        if self._view:
            self._view.update_read_only()
        if self._panel:
            self._panel.update_read_only()

    def _set_signed_in(self, signed_in):
        for name in ("refresh", "sidebar", "open-board", "close-card", "read-only", "sign-out"):
            self.lookup_action(name).set_enabled(signed_in)
        self._update_new_card()

    def _update_new_card(self):
        self.lookup_action("new-card").set_enabled(
            self._client is not None and not self._read_only() and bool(self._boards))
        self._update_menu()

    # -- signing in and out ----------------------------------------------

    def _show_login(self):
        if self._panel:
            self._release(self._panel)
        self._generation += 1
        self._busy = False
        if self._new_dialog:
            self._new_dialog.force_close()
        self._client = self._view = self._account = self._panel = None
        self._boards = []
        self._set_signed_in(False)
        self._my_cards = None
        self._tasks_note = "Sign in to see your tasks"
        self._update_menu()
        page = LoginPage(self._settings.get("server", DEFAULT_SERVER))
        page.connect("signed-in", self._on_signed_in)
        self._toasts.set_child(page)

    def _on_signed_in(self, _page, client):
        self._remember(server=client.server)
        saved = store.save_session(client.server, client.session_token)
        self._start(client)
        if not saved:
            self._toast("No system keyring found, so you’ll need to sign in again next time")

    def _start(self, client):
        self._generation += 1
        self._client = client
        self._images = Images(client)
        client.read_only = self._read_only()
        client.mentions = self._settings.get("mentions") is True
        self._set_signed_in(True)
        self._toasts.set_child(self._build_main())
        self._load_accounts()

    def _confirm_sign_out(self, *_args):
        body = "You’ll need a new code from your email to sign back in."
        if any(self._drafts.values()):
            body += " Text you haven’t saved will be lost."
        dialog = Adw.AlertDialog(heading="Sign Out?", body=body)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("out", "Sign Out")
        dialog.set_response_appearance("out", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response::out", self._sign_out)
        dialog.present(self)

    def _sign_out(self, *_args):
        client = self._client
        store.clear_session(client.server)
        self._drafts.clear()
        self._show_login()
        tasks.save(client.sign_out, lambda _result: None, lambda _error: self._toast(
            "Signed out here, but Fizzy couldn’t be told. "
            "You can end the session from your Fizzy profile."))

    # -- layout -----------------------------------------------------------

    def _build_main(self):
        self._split = Adw.OverlaySplitView(
            sidebar=self._build_sidebar(), content=self._build_content(),
            min_sidebar_width=210, max_sidebar_width=250)
        self._sidebar_button.bind_property(
            "active", self._split, "show-sidebar",
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE)

        # With less room the card, and then the board list, slide over the board.
        medium = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 1080sp"))
        medium.add_setter(self._card_split, "collapsed", True)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 720sp"))
        narrow.add_setter(self._card_split, "collapsed", True)
        narrow.add_setter(self._split, "collapsed", True)
        root = Adw.BreakpointBin(child=self._split, width_request=360, height_request=360)
        root.add_breakpoint(medium)
        root.add_breakpoint(narrow)
        return root

    def _build_sidebar(self):
        self._account_picker = Gtk.DropDown(
            visible=False, margin_start=12, margin_end=12, margin_bottom=6,
            tooltip_text="Account")
        self._account_picker.connect("notify::selected", self._on_account_picked)

        self._board_list = Gtk.ListBox(css_classes=["navigation-sidebar"])
        self._board_list.update_property([Gtk.AccessibleProperty.LABEL], ["Boards"])
        self._board_list.connect("row-activated", lambda _list, row: self._show_board(row.board))

        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(
            child=self._board_list, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True))
        header = Adw.HeaderBar(title_widget=Adw.WindowTitle(title="Boards"))
        view.add_top_bar(header)
        view.add_top_bar(self._account_picker)
        return view

    def _build_content(self):
        header = Adw.HeaderBar()
        self._sidebar_button = Gtk.ToggleButton(
            icon_name="sidebar-show-symbolic", active=True, tooltip_text="Show Boards")
        header.pack_start(self._sidebar_button)

        header.pack_start(Gtk.Button(icon_name="list-add-symbolic", action_name="win.new-card",
                                     tooltip_text="New Card (Ctrl+N)"))

        self._title = Adw.WindowTitle(title=APP_NAME)
        header.set_title_widget(self._title)

        self._read_only_button = Gtk.Button(
            visible=self._read_only(), action_name="win.read-only", css_classes=["read-only"],
            tooltip_text="Nothing can be changed. Click to allow editing.",
            child=Adw.ButtonContent(icon_name="changes-prevent-symbolic", label="Read-Only"))
        header.pack_start(self._read_only_button)

        menu = Gio.Menu()
        board = Gio.Menu()
        board.append("Open Board in Browser", "win.open-board")
        menu.append_section(None, board)
        mode = Gio.Menu()
        mode.append("Read-Only Mode", "win.read-only")
        menu.append_section(None, mode)
        rest = Gio.Menu()
        rest.append("Preferences", "win.preferences")
        rest.append("Sign Out…", "win.sign-out")
        rest.append("Check for Updates…", "app.updates")
        rest.append(f"About {APP_NAME}", "app.about")
        menu.append_section(None, rest)
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                       primary=True, tooltip_text="Main Menu"))
        header.pack_end(Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh",
                                   action_name="win.refresh"))
        self._spinner = Gtk.Spinner()
        header.pack_end(self._spinner)

        self._banner = Adw.Banner(button_label="Try Again")
        self._banner.connect("button-clicked", lambda _banner: self.refresh())

        self._content = Adw.Bin(vexpand=True)
        self._card_split = Adw.OverlaySplitView(
            content=self._content, sidebar_position=Gtk.PackType.END, show_sidebar=False,
            pin_sidebar=True, min_sidebar_width=340, max_sidebar_width=460,
            sidebar_width_fraction=0.42)
        self._card_split.connect("notify::show-sidebar", self._on_card_split)
        escape = Gtk.ShortcutController()
        escape.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("Escape"),
                                             Gtk.NamedAction.new("win.close-card")))
        self._card_split.add_controller(escape)
        view = Adw.ToolbarView(content=self._card_split)
        view.add_top_bar(header)
        view.add_top_bar(self._banner)
        return view

    def _toggle_sidebar(self, *_args):
        self._sidebar_button.set_active(not self._sidebar_button.get_active())

    # -- loading ----------------------------------------------------------

    def _load_accounts(self):
        def done(accounts):
            self._accounts = accounts
            if not accounts:
                return self._status("No accounts yet", "Create one on Fizzy’s website first.")
            names = [account["name"] for account in accounts]
            wanted = self._settings.get("account")
            index = next((i for i, a in enumerate(accounts) if a["id"] == wanted), 0)
            self._account = accounts[index]
            self._account_picker.set_model(Gtk.StringList.new(names))
            self._account_picker.set_selected(index)
            self._account_picker.set_visible(len(accounts) > 1)
            self._load_tasks()
            self._check_assigned()
            self._load_boards()

        self._run(self._client.accounts, done)

    def _on_account_picked(self, picker, _property):
        index = picker.get_selected()
        if not self._account or index >= len(self._accounts):
            return
        account = self._accounts[index]
        if account["id"] != self._account["id"]:
            self._close_panel()
            self._account = account
            self._remember(account=account["id"], board=None)
            if self._view:
                GLib.timeout_add(100, lambda old=self._view: dismantle(old))
            self._view = None
            self._generation += 1
            self._busy = False
            self._board_list.remove_all()
            self._boards = []
            self._update_new_card()
            self._my_cards = None
            self._load_tasks()
            self._load_boards()

    def _load_boards(self):
        slug = self._account["slug"]

        def done(boards):
            self._boards = boards
            self._update_new_card()
            self._board_list.remove_all()
            for board in boards:
                self._board_list.append(BoardRow(board))
            if not boards:
                return self._status("No boards yet", "Boards you can see on Fizzy show up here.")
            wanted = self._settings.get("board")
            if self._wanted_card:
                wanted = self._wanted_card["board"]["id"]
            self._show_board(next((b for b in boards if b["id"] == wanted), boards[0]))

        self._run(lambda: self._client.boards(slug), done)

    def _show_board(self, board):
        if self._split.get_collapsed():
            self._split.set_show_sidebar(False)
        if self._view and self._view.board["id"] == board["id"]:
            return
        self._close_panel()
        self._generation += 1
        self._busy = False
        for row in self._board_list:
            if row.board["id"] == board["id"]:
                self._board_list.select_row(row)
        self._remember(board=board["id"])
        self._title.set_title(board["name"])
        self.set_title(f"{board['name']} – {APP_NAME}")
        if self._view:
            GLib.timeout_add(100, lambda old=self._view: dismantle(old))
        self._view = BoardView(self._client, self._account["slug"], board, self._images,
                               self._open_card, self._failed, self._new_card)
        self._content.set_child(Gtk.Spinner(spinning=True, width_request=36, height_request=36,
                                            halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER))
        self.refresh()

    def refresh(self, panel=True):
        if not self._client:
            return
        if not self._account:
            return self._load_accounts()
        if not self._view:
            return self._load_boards()
        if self._panel and panel:
            self._panel.reload()
        if self._busy:
            self._stale = True  # something changed after this load began
            return
        view = self._view
        self._last_check = self._last_full = time.monotonic()

        def done(result):
            view.update(result)
            if self._content.get_child() is not view:
                self._content.set_child(view)
            self._welcome()
            card, self._wanted_card = self._wanted_card, None
            if card and card["board"]["id"] == view.board["id"]:
                self._open_card(card)

        self._run(view.fetch, done)

    def _run(self, work, done):
        """Run one load at a time, and ignore it if the user has moved on."""
        if self._busy:
            return
        self._busy = True
        self._spinner.set_spinning(True)
        generation = self._generation

        def finish(callback, value):
            if generation != self._generation:
                return
            self._busy = False
            self._spinner.set_spinning(False)
            callback(value)
            if self._stale:
                self._stale = False
                self.refresh()

        def loaded(value):
            self._banner.set_revealed(False)
            self._failures = 0
            self._wait_until = 0
            done(value)

        tasks.run(work, lambda value: finish(loaded, value),
                  lambda error: finish(self._failed, error))

    def _failed(self, error):
        if isinstance(error, SignedOut):
            if self._client:
                store.clear_session(self._client.server)
                self._show_login()
                self._toast("Your session ended. Please sign in again.")
            return
        self._failures += 1
        wait = max(CHECK_SECONDS * 2 ** min(self._failures, 6), getattr(error, "retry_after", 0))
        self._wait_until = time.monotonic() + min(wait, LONGEST_WAIT)
        if isinstance(error, Offline):
            message = "Can’t reach Fizzy. You’re seeing the last loaded version."
            if not self._showing_board():
                message = "Can’t reach Fizzy. Check your connection."
        elif isinstance(error, ApiError):
            message = str(error)
        else:
            message = "Something went wrong while loading."
        self._banner.set_title(message)
        self._banner.set_revealed(True)
        if not self._showing_board():
            self._status("Nothing to show yet", "Cardamom will keep trying.")

    def _showing_board(self):
        return self._view is not None and self._content.get_child() is self._view

    # Checking for news. Only while the window is in use, and as little as possible.

    def _on_timer(self):
        if self._tray and time.monotonic() - self._last_tasks >= TASKS_SECONDS:
            self._load_tasks()
        if time.monotonic() - self._last_assigned >= ASSIGNED_SECONDS:
            self._check_assigned()
        if self.is_active():
            now = time.monotonic()
            away = now - self._last_input > AWAY_SECONDS
            if now - self._last_check >= (AWAY_CHECK_SECONDS if away else CHECK_SECONDS):
                self._check()
        return GLib.SOURCE_CONTINUE

    def _on_input(self, *_args):
        now = time.monotonic()
        back = now - self._last_input > AWAY_SECONDS
        self._last_input = now
        if back:
            GLib.idle_add(lambda: self._check() and False)
        return False

    def _on_active(self, *_args):
        # Switching windows quickly shouldn't mean a request each time.
        if self.is_active() and time.monotonic() - self._last_check > 10:
            self._last_input = time.monotonic()
            self._check()

    def _check(self):
        now = time.monotonic()
        if not self._client or self._busy or now < self._wait_until:
            return
        self._last_check = now
        if not self._showing_board() or self._failures or now - self._last_full >= FULL_SECONDS:
            return self.refresh()
        if self._panel and now - self._last_card >= CARD_SECONDS:
            self._last_card = now
            self._panel.reload()
        self._run(self._view.has_news, lambda news: news and (self.refresh(), self._load_tasks()))

    def _on_close(self, *_args):
        if self._tray and self._tray.available and self._client and not self._quitting:
            self._hide()
            return True
        return self._really_close()

    def quit(self):
        """Leave for good, even if closing the window would only hide it."""
        self._quitting = True
        if any(self._drafts.values()):
            self.come_back()  # there's a question to ask first
        self.close()

    def _really_close(self):
        unsent = [number for (_slug, number), drafts in self._drafts.items() if drafts]
        if unsent and not self._closing:
            cards = ", ".join("a new card" if number == "new" else f"#{number}" for number in unsent)
            dialog = Adw.AlertDialog(heading="Discard Unsaved Text?",
                                     body=f"You have text you haven’t saved on {cards}.")
            dialog.add_response("cancel", "Cancel")
            dialog.add_response("discard", "Discard")
            dialog.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
            dialog.connect("response::discard", self._discard_and_close)
            dialog.set_close_response("cancel")  # Esc counts as Cancel
            dialog.connect("response::cancel", self._stay)
            dialog.present(self)
            return True
        if self._new_dialog:
            self._new_dialog.force_close()  # its own window would keep the app running
        GLib.source_remove(self._timer)
        self._notifier.close()
        if self._tray:
            self._tray.close()
            self._tray = None
        self._generation += 1
        return False

    def _stay(self, *_args):
        self._quitting = False

    def _discard_and_close(self, *_args):
        self._closing = True
        self.close()

    # -- cards assigned to you --------------------------------------------

    def _check_assigned(self):
        me = ((self._account or {}).get("user") or {}).get("id")
        now = time.monotonic()
        if self._settings.get("notify_assigned") is False or not self._client or not me or (
                self._assigned_loading or now < self._wait_until):
            return
        self._assigned_loading = True
        self._last_assigned = now
        client, account = self._client, self._account
        # The first time, there's nothing to compare with, so just take note of now.
        since = (self._settings.get("assigned_seen") or {}).get(account["id"])

        def done(events):
            self._assigned_loading = False
            if client is not self._client or account is not self._account:
                return
            seen = self._settings.get("assigned_seen") or {}
            latest = newest(events, since or "")
            if latest != seen.get(account["id"]):
                self._remember(assigned_seen={**seen, account["id"]: latest})
            assigned = assigned_to_me(events, me, since) if since is not None else []
            if assigned:
                self._load_tasks()
                self._tell_assigned(assigned)

        def failed(error):
            self._assigned_loading = False
            self._ease_off(error)
            if isinstance(error, SignedOut) and client is self._client:
                self._failed(error)

        tasks.run(lambda: client.events_since(account["slug"], since), done, failed)

    def _ease_off(self, error):
        """Stop all background checks for as long as the server asks."""
        wait = getattr(error, "retry_after", 0)
        if wait:
            self._wait_until = max(self._wait_until, time.monotonic() + min(wait, LONGEST_WAIT))

    def _tell_assigned(self, assigned):
        if len(assigned) > 3:  # after a break, say. Don't bury the desktop.
            return self._notifier.show(*wording(assigned), self._come_back_with)
        for who, card in assigned:
            self._notifier.show(
                *wording([(who, card)]),
                lambda token, card=card: self._come_back_with(token, card))

    def _come_back_with(self, token, card=None):
        if token:
            self.set_startup_id(token)  # lets Wayland bring the window forward
        if card and self._client and self._account:
            self._open_task(card)
        else:
            self.come_back()

    # -- the tray ---------------------------------------------------------

    def _update_tray(self):
        """Add or remove the icon to match the setting."""
        wanted = self._settings.get("tray") is True
        connection = self.get_application().get_dbus_connection()
        if wanted and not self._tray and connection:
            self._tray = Tray(connection, APP_ID, APP_NAME, self._icon_folder,
                              self._on_menu_opening, self._on_tray_available)
            self._update_menu()
            self._load_tasks()
        elif not wanted and self._tray:
            self._tray.close()
            self._tray = None

    def _on_tray_available(self, available):
        if not available and not self.get_visible():
            # The panel may just be restarting. If not, don't leave Cardamom unreachable.
            GLib.timeout_add_seconds(15, self._check_reachable)

    def _check_reachable(self):
        if not self.get_visible() and not (self._tray and self._tray.available):
            self.come_back()
        return GLib.SOURCE_REMOVE

    def _hide(self):
        """Go to the tray, and let go of the board's memory while there."""
        self.set_visible(False)
        self._close_panel()
        self._generation += 1
        self._busy = self._stale = False
        if self._view:
            self._content.set_child(None)
            GLib.timeout_add(100, lambda old=self._view: dismantle(old))
            self._view = None
        self._images.forget()
        if not self._settings.get("tray_explained"):
            self._remember(tray_explained=True)
            self._notifier.show(
                "Cardamom is still running",
                "Find it in the tray. To close it completely, choose Quit there or press Ctrl+Q.",
                self._come_back_with)

    def come_back(self):
        hidden = not self.get_visible()
        self.present()
        if hidden and self._client:
            self._last_input = time.monotonic()
            self.refresh()

    def _on_menu_opening(self):
        if time.monotonic() - self._last_tasks > 20:
            self._load_tasks()

    def _load_tasks(self):
        me = ((self._account or {}).get("user") or {}).get("id")
        now = time.monotonic()
        if not self._tray or not self._client or not me or self._tasks_loading or (
                now < self._wait_until):
            return
        self._tasks_loading = True
        self._last_tasks = now
        client, slug = self._client, self._account["slug"]

        def done(cards):
            self._tasks_loading = False
            if client is self._client and self._account and slug == self._account["slug"]:
                self._my_cards, self._tasks_note = cards, ""
                self._update_menu()

        def failed(error):
            self._tasks_loading = False
            self._ease_off(error)
            if client is not self._client:
                return
            if isinstance(error, SignedOut):
                return self._failed(error)
            self._tasks_note = "Can’t reach Fizzy right now"
            self._update_menu()

        tasks.run(lambda: client.my_cards(slug, me), done, failed)

    def _update_menu(self):
        if self._tray:
            self._tray.set_menu(*build_menu(
                self._my_cards, self._settings.get("tray_column") or DEFAULT_COLUMN,
                self._open_task, self.come_back, self.quit, self._tasks_note,
                self._new_card_item()))

    def _new_card_item(self):
        if not self._client:
            return None
        label, action = "New Card…", self._new_card_from_tray
        if self._read_only():
            label, action = "New Card… (read-only mode is on)", None
        elif not self._boards:
            action = None
        return MenuItem(label, action, key="new-card")

    def _new_card_from_tray(self):
        """Just the form, in a small window. Cardamom itself stays where it is."""
        if not self.lookup_action("new-card").get_enabled():
            return
        if self._new_dialog and not self._new_dialog.compact and not self._new_dialog.saving:
            old, self._new_dialog = self._new_dialog, None
            old.force_close()  # its text is kept, and moves to the small form
        if self._new_dialog:
            return self._new_dialog.get_root().present()
        wanted = self._settings.get("board")
        board = next((b for b in self._boards if b["id"] == wanted), self._boards[0])
        self._show_new_card(board, None, compact=True)

    def _open_task(self, card):
        """Show a card picked in the tray, on whichever board it lives."""
        board = card["board"]
        if self._view and self._view.board["id"] == board["id"] and self._showing_board():
            self._open_card(card)
            return self.present()
        self._wanted_card = card
        self.present()
        if self._view and self._view.board["id"] == board["id"]:
            return  # still loading, and will open the card when it's done
        self._show_board(board)
        if not self._board_list.get_first_child():
            self._load_board_list()

    def _load_board_list(self):
        """Fill the sidebar without changing the board on show."""
        slug, current = self._account["slug"], self._view

        def done(boards):
            self._boards = boards
            self._update_new_card()
            if self._view is current and not self._board_list.get_first_child():
                for board in boards:
                    row = BoardRow(board)
                    self._board_list.append(row)
                    if board["id"] == current.board["id"]:
                        self._board_list.select_row(row)

        tasks.run(lambda: self._client.boards(slug), done, lambda _error: None)

    def _welcome(self):
        """Once, on the first run: say what is switched off, and where to switch it on."""
        if self._settings.get("welcomed") or not self.get_visible():
            return
        self._remember(welcomed=True)
        dialog = Adw.AlertDialog(
            heading="Welcome to Cardamom",
            body="Cardamom starts in read-only mode, so you can’t change anything by accident. "
                 "Click Read-Only at the top when you want to edit.\n\n"
                 "Mentioning people with @ is also turned off. It uses a page that isn’t part of "
                 "Fizzy’s official API, so it could stop working at any time. "
                 "You can turn it on in Preferences.")
        dialog.add_response("ok", "Got It")
        dialog.add_response("preferences", "Open Preferences")
        dialog.set_response_appearance("preferences", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_close_response("ok")
        dialog.connect("response::preferences", self._show_preferences)
        dialog.present(self)

    def _show_preferences(self, *_args):
        mentions = Adw.SwitchRow(
            title="Mention people with @", active=self._settings.get("mentions") is True,
            subtitle="Uses a page that isn’t part of Fizzy’s official API, so it could stop working.")

        def on_mentions(row, _property):
            self._remember(mentions=row.get_active())
            if self._client:
                self._client.mentions = row.get_active()
            if self._panel:
                self._panel.update_mentions()

        mentions.connect("notify::active", on_mentions)
        writing = Adw.PreferencesGroup(title="Writing")
        writing.add(mentions)

        assigned = Adw.SwitchRow(
            title="Notify when I’m assigned a card", active=self._settings.get("notify_assigned") is not False,
            subtitle="Only when someone else assigns you, and only while Cardamom is running.")

        def on_assigned(row, _property):
            # Start afresh, so turning it on doesn't announce old news.
            self._remember(notify_assigned=row.get_active(), assigned_seen={})
            self._check_assigned()

        assigned.connect("notify::active", on_assigned)
        news = Adw.PreferencesGroup(title="Notifications")
        news.add(assigned)

        tray = Adw.SwitchRow(title="Keep running in the tray", active=self._tray is not None,
                             subtitle="Closing the window hides it. Click the tray icon to see your tasks.")
        column = Adw.EntryRow(title="Column to list first", show_apply_button=True,
                              text=self._settings.get("tray_column") or DEFAULT_COLUMN)
        missing = Gtk.Label(
            label="Your desktop doesn’t seem to have a tray, so closing the window will still quit. "
                  "On GNOME, the AppIndicator extension adds one.",
            wrap=True, xalign=0, css_classes=["dim-label", "caption"], margin_top=12, visible=False)

        def check():
            missing.set_visible(self._tray is not None and not self._tray.available)
            return GLib.SOURCE_REMOVE

        def on_switch(row, _property):
            self._remember(tray=row.get_active())
            self._update_tray()
            missing.set_visible(False)
            GLib.timeout_add(1200, check)

        def on_column(row):
            self._remember(tray_column=" ".join(row.get_text().split()))
            self._update_menu()

        tray.connect("notify::active", on_switch)
        column.connect("apply", on_column)
        check()
        group = Adw.PreferencesGroup(title="Tray")
        for child in (tray, column, missing):
            group.add(child)
        page = Adw.PreferencesPage()
        page.add(writing)
        page.add(news)
        page.add(group)
        dialog = Adw.PreferencesDialog(content_width=460, search_enabled=False)
        dialog.add(page)
        dialog.present(self)

    # -- small helpers ----------------------------------------------------

    def _new_card(self, column_id=None):
        if not self._view or not self.lookup_action("new-card").get_enabled() or (
                self.get_visible_dialog()):
            return
        if self._new_dialog:
            return self._new_dialog.get_root().present()
        self._show_new_card(self._view.board, column_id)

    def _show_new_card(self, board, column_id, compact=False):
        slug = self._account["slug"]
        dialog = NewCardDialog(
            self._client, slug, self._boards, board, column_id, self._images,
            self._drafts.setdefault((slug, "new"), {}), self._launch,
            compact)
        dialog.connect("created", self._on_created)
        dialog.connect("signed-out", self._on_new_card_signed_out)
        dialog.connect("gone", self._on_new_card_gone)
        self._new_dialog = dialog
        dialog.present(None if compact else self)  # without a parent it's a window of its own

    def _on_new_card_gone(self, dialog):
        if self._new_dialog is dialog:
            self._new_dialog = None

    def _on_new_card_signed_out(self, _dialog):
        self._failed(SignedOut())
        self.present()  # to sign in again

    def _on_created(self, _dialog, card, missed):
        text = f"Added card #{card['number']}"
        if missed:
            text += f", but its {missed} couldn’t be set"
        toast = Adw.Toast(title=text, button_label="Open", timeout=8)
        toast.connect("button-clicked", lambda _t: self._open_task(card))
        self._load_tasks()
        if self.get_visible():
            self._toasts.add_toast(toast)
            self.refresh(panel=False)
        elif missed:
            # Nobody would see the toast, and part of the card needs another look.
            dialog = Adw.AlertDialog(heading="Card Added, With Something Missing", body=text + ".")
            dialog.add_response("close", "Close")
            dialog.add_response("open", "Open Card")
            dialog.connect("response::open", lambda *_a: self._open_task(card))
            dialog.present(None)

    def _open_card(self, card):
        number = card["number"]
        if not self._panel or self._panel.number != number:
            slug = self._account["slug"]
            self._panel = CardPanel(
                self._client, slug, (self._account.get("user") or {}).get("id"), card,
                self._view.shape, self._view.images, self._drafts.setdefault((slug, number), {}),
                self._launch, self._toast)
            self._panel.connect("close", lambda _p: self._close_panel())
            self._panel.connect("changed", lambda _p: (self.refresh(panel=False), self._load_tasks()))
            self._panel.connect("signed-out", lambda _p: self._failed(SignedOut()))
            old = self._card_split.get_sidebar()
            self._card_split.set_sidebar(self._panel)
            self._last_card = time.monotonic()
            if old and not getattr(old, "releasing", False):
                self._release(old)
        self._view.mark_open(number)
        self._card_split.set_show_sidebar(True)
        # Once the panel has slid in, make sure it isn't covering its own card.
        view = self._view
        GLib.timeout_add(350, lambda: view.reveal(number) and False)

    def _close_panel(self):
        if self._panel:
            self._card_split.set_show_sidebar(False)

    def _on_card_split(self, split, _property):
        # Unsent text is in self._drafts, so the panel can go.
        if not split.get_show_sidebar() and self._panel:
            old, self._panel = self._panel, None
            if self._view:
                self._view.mark_open(None)
            old.releasing = True
            GLib.timeout_add(500, self._finish_closing, old)  # after it has slid away

    def _finish_closing(self, old):
        if self._card_split.get_sidebar() is old:
            self._card_split.set_sidebar(None)
        self._release(old)
        return GLib.SOURCE_REMOVE

    def _release(self, panel):
        panel.releasing = True
        GLib.timeout_add(400, panel.release)

    def _open_board(self, *_args):
        if self._view:
            self._launch(self._view.board["url"])

    def _launch(self, url):
        if url.startswith(("https://", "http://", "mailto:")):
            Gtk.UriLauncher.new(url).launch(self, None, None)

    def _status(self, title, description):
        self._content.set_child(Adw.StatusPage(
            icon_name="view-grid-symbolic", title=title, description=description))

    def _toast(self, text):
        self._toasts.add_toast(Adw.Toast(title=text, timeout=6))

    def _remember(self, **values):
        self._settings.update(values)
        store.save_settings(self._settings)


class BoardRow(Gtk.ListBoxRow):
    def __init__(self, board):
        super().__init__(child=Gtk.Label(label=board["name"], xalign=0,
                                         ellipsize=Pango.EllipsizeMode.END,
                                         margin_top=9, margin_bottom=9))
        self.board = board
