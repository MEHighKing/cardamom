from gi.repository import Adw, GObject, Gtk

from . import APP_ID, APP_NAME, DEFAULT_SERVER, tasks
from .api import ApiError, Client, Offline, normalise_server


class LoginPage(Adw.Bin):
    """Email address first, then the code Fizzy sends."""

    __gsignals__ = {"signed-in": (GObject.SignalFlags.RUN_FIRST, None, (object,))}

    def __init__(self, server):
        super().__init__()
        self._client = None
        self._pending = None

        self._stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, vhomogeneous=False)
        self._stack.add_named(self._email_step(server), "email")
        self._stack.add_named(self._code_step(), "code")

        clamp = Adw.Clamp(maximum_size=400, child=self._stack, valign=Gtk.Align.CENTER,
                          margin_top=24, margin_bottom=48, margin_start=18, margin_end=18)
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(
            child=clamp, hscrollbar_policy=Gtk.PolicyType.NEVER))
        view.add_top_bar(Adw.HeaderBar(show_title=False))
        self.set_child(view)

    def _email_step(self, server):
        box = _step()
        box.append(Gtk.Image(icon_name=APP_ID, pixel_size=112))
        box.append(_heading(APP_NAME, "An unofficial desktop app for Fizzy boards"))

        group = Adw.PreferencesGroup()
        self._email = Adw.EntryRow(title="Email address",
                                   input_purpose=Gtk.InputPurpose.EMAIL)
        self._email.connect("entry-activated", self._send_email)
        group.add(self._email)

        custom = server != DEFAULT_SERVER
        self._server_row = Adw.ExpanderRow(
            title="Self-hosted server", show_enable_switch=True,
            enable_expansion=custom, expanded=custom)
        self._server = Adw.EntryRow(title="Server address", text=server if custom else "",
                                    input_purpose=Gtk.InputPurpose.URL)
        self._server.connect("entry-activated", self._send_email)
        self._server_row.add_row(self._server)
        group.add(self._server_row)
        box.append(group)

        self._email_error = _error_label()
        box.append(self._email_error)
        self._email_button = _pill("Email Me a Code", self._send_email)
        box.append(self._email_button)
        return box

    def _code_step(self):
        box = _step()
        box.append(Gtk.Image(icon_name="mail-unread-symbolic", pixel_size=72,
                             css_classes=["accent"]))
        self._code_heading = _heading("Check your email", "")
        box.append(self._code_heading)

        self._code = Gtk.Entry(max_length=12, xalign=0.5, css_classes=["code-entry"],
                               placeholder_text="ABC123")
        self._code.update_property([Gtk.AccessibleProperty.LABEL], ["Sign-in code"])
        self._code.connect("activate", self._send_code)
        box.append(self._code)

        self._code_error = _error_label()
        box.append(self._code_error)
        self._code_button = _pill("Sign In", self._send_code)
        box.append(self._code_button)
        back = Gtk.Button(label="Use a Different Email", halign=Gtk.Align.CENTER,
                          css_classes=["flat"])
        back.connect("clicked", self._go_back)
        box.append(back)
        return box

    def _go_back(self, *_args):
        self._stack.set_visible_child_name("email")
        self._email.grab_focus()

    def _send_email(self, *_args):
        email = self._email.get_text().strip()
        if not self._email_button.get_sensitive():
            return
        if "@" not in email:
            return _show(self._email_error, "Enter the email address you use for Fizzy.")
        try:
            server = DEFAULT_SERVER
            if self._server_row.get_enable_expansion():
                server = normalise_server(self._server.get_text())
        except ValueError as error:
            return _show(self._email_error, str(error))

        _show(self._email_error, "")
        self._email_button.set_sensitive(False)
        self._client = Client(server)

        def done(pending):
            self._email_button.set_sensitive(True)
            self._pending = pending
            self._code.set_text("")
            _show(self._code_error, "")
            self._code_heading.get_last_child().set_label(
                f"Enter the code Fizzy sent to {email}")
            self._stack.set_visible_child_name("code")
            self._code.grab_focus()

        def failed(error):
            self._email_button.set_sensitive(True)
            _show(self._email_error, _explain(error))

        tasks.run(lambda: self._client.request_code(email), done, failed)

    def _send_code(self, *_args):
        code = self._code.get_text().strip()
        if not code or not self._code_button.get_sensitive():
            return
        _show(self._code_error, "")
        self._code_button.set_sensitive(False)

        def done(_token):
            self._code_button.set_sensitive(True)
            self.emit("signed-in", self._client)

        def failed(error):
            self._code_button.set_sensitive(True)
            _show(self._code_error, _explain(error))
            self._code.grab_focus()

        tasks.run(lambda: self._client.submit_code(self._pending, code), done, failed)


def _step():
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                   valign=Gtk.Align.CENTER)


def _heading(title, subtitle):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    box.append(Gtk.Label(label=title, css_classes=["title-1"]))
    box.append(Gtk.Label(label=subtitle, wrap=True, justify=Gtk.Justification.CENTER))
    return box


def _pill(label, callback):
    button = Gtk.Button(label=label, halign=Gtk.Align.CENTER,
                        css_classes=["pill", "suggested-action"])
    button.connect("clicked", callback)
    return button


def _error_label():
    return Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, visible=False,
                     css_classes=["error"])


def _show(label, text):
    label.set_label(text)
    label.set_visible(bool(text))


def _explain(error):
    if isinstance(error, Offline):
        return "Couldn’t reach the server. Check your connection and the address."
    if isinstance(error, ApiError):
        return str(error)
    return "Something went wrong. Please try again."
