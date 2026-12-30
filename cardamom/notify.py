"""Desktop notifications that open something when clicked.

This talks to the notification service directly. GTK's own way shows nothing on
GNOME unless the app has been installed, which `./run` doesn't need.
"""

from gi.repository import Gio, GLib

SERVICE = "org.freedesktop.Notifications"
PATH = "/org/freedesktop/Notifications"


class Notifier:
    def __init__(self, connection, app_name, app_id, icon):
        self._connection = connection
        self._app_name = app_name
        self._app_id = app_id
        self._icon = str(icon)
        self._clicks = {}  # notification ID: what to do
        self._tokens = {}
        self._signals = [connection.signal_subscribe(
            SERVICE, SERVICE, signal, PATH, None, Gio.DBusSignalFlags.NONE, handler)
            for signal, handler in (("ActivationToken", self._on_token),
                                    ("ActionInvoked", self._on_click),
                                    ("NotificationClosed", self._on_closed))]

    def close(self):
        for signal in self._signals:
            self._connection.signal_unsubscribe(signal)
        self._signals = []

    def show(self, title, body, on_click):
        """on_click(token) gets a token that lets the window come to the front, or None."""
        def shown(connection, result):
            try:
                self._clicks[connection.call_finish(result).unpack()[0]] = on_click
            except GLib.Error:
                pass  # this desktop has no notifications

        self._connection.call(
            SERVICE, PATH, SERVICE, "Notify",
            GLib.Variant("(susssasa{sv}i)", (
                self._app_name, 0, self._icon, title, GLib.markup_escape_text(body),
                ["default", "Open"], {"desktop-entry": GLib.Variant("s", self._app_id)}, -1)),
            None, Gio.DBusCallFlags.NONE, 5000, None, shown)

    def _on_token(self, _connection, _sender, _path, _interface, _signal, values):
        number, token = values.unpack()
        if number in self._clicks:
            self._tokens[number] = token

    def _on_click(self, _connection, _sender, _path, _interface, _signal, values):
        number, action = values.unpack()
        if action == "default" and number in self._clicks:
            self._clicks.pop(number)(self._tokens.pop(number, None))

    def _on_closed(self, _connection, _sender, _path, _interface, _signal, values):
        number = values.unpack()[0]

        def forget():
            self._clicks.pop(number, None)
            self._tokens.pop(number, None)
            return GLib.SOURCE_REMOVE

        GLib.timeout_add(1000, forget)  # some desktops say "closed" just before "clicked"
