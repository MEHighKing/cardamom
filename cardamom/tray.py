"""A tray icon with a menu, using the StatusNotifierItem and DBusMenu protocols.

GTK 4 has no tray support, so this speaks to the desktop directly over D-Bus.
KDE Plasma and most other desktops understand it. GNOME needs an extension.
"""

import os
import struct

from gi.repository import GdkPixbuf, Gio, GLib

WATCHER = "org.kde.StatusNotifierWatcher"
ITEM_PATH = "/StatusNotifierItem"
MENU_PATH = "/MenuBar"

INTERFACES = Gio.DBusNodeInfo.new_for_xml("""
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
    <method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
    <method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
    <method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
    <signal name="NewTitle"/>
    <signal name="NewToolTip"/>
  </interface>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/>
      <arg type="u" direction="out"/><arg type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg type="ai" direction="in"/><arg type="as" direction="in"/>
      <arg type="a(ia{sv})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg type="i" direction="in"/><arg type="s" direction="in"/>
      <arg type="v" direction="in"/><arg type="u" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg type="a(isvu)" direction="in"/><arg type="ai" direction="out"/>
    </method>
    <method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
    <method name="AboutToShowGroup">
      <arg type="ai" direction="in"/><arg type="ai" direction="out"/><arg type="ai" direction="out"/>
    </method>
    <signal name="LayoutUpdated"><arg type="u"/><arg type="i"/></signal>
  </interface>
</node>""")


class MenuItem:
    """One line of the menu. No label means a separator."""

    def __init__(self, label="", action=None, children=(), key=None):
        self.label = label
        self.action = action
        self.children = list(children)
        self.key = key or label

    def properties(self):
        if not self.label:
            return {"type": GLib.Variant("s", "separator")}
        # An underscore marks a shortcut letter, so a real one is doubled.
        # "enabled" is always sent: GNOME and KDE keep a line's old state without it,
        # so a line that was greyed out once would stay that way.
        found = {"label": GLib.Variant("s", self.label.replace("_", "__")),
                 "enabled": GLib.Variant("b", bool(self.children or self.action))}
        if self.children:
            found["children-display"] = GLib.Variant("s", "submenu")
        return found


class Tray:
    def __init__(self, connection, app_id, title, icon_folder, on_open, on_available):
        """`on_open` runs when the menu is about to show. `on_available(bool)` says
        whether the desktop has a tray to show the icon in."""
        self._connection = connection
        self._app_id = app_id
        self._title = title
        self._icon_folder = str(icon_folder)
        self._on_open = on_open
        self._on_available = on_available
        self._summary = ""
        self._ids = {}  # key: ID, so a line keeps its ID when the menu is rebuilt
        self._items = {0: MenuItem()}
        self._revision = 1
        self._pixmaps = _pixmaps(icon_folder, app_id)
        self.available = False

        self._objects = [
            connection.register_object(path, info, self._on_call, self._on_get, None)
            for path, info in ((ITEM_PATH, INTERFACES.interfaces[0]),
                               (MENU_PATH, INTERFACES.interfaces[1]))]
        self._watch = Gio.bus_watch_name_on_connection(
            connection, WATCHER, Gio.BusNameWatcherFlags.NONE,
            self._on_watcher, lambda *_args: self._set_available(False))

    def close(self):
        Gio.bus_unwatch_name(self._watch)
        for registration in self._objects:
            self._connection.unregister_object(registration)
        self._objects = []
        self.available = False

    def set_menu(self, items, summary):
        """Replace the menu. `summary` is the tooltip's second line."""
        self._items = {0: MenuItem(children=items)}
        separators = 0

        def number(item):
            nonlocal separators
            for child in item.children:
                key = child.key
                if not child.label:
                    separators += 1
                    key = ("separator", separators)
                child.id = self._ids.setdefault(key, len(self._ids) + 1)
                self._items[child.id] = child
                number(child)

        number(self._items[0])
        self._revision += 1
        self._emit(MENU_PATH, "com.canonical.dbusmenu", "LayoutUpdated",
                   GLib.Variant("(ui)", (self._revision, 0)))
        if summary != self._summary:
            self._summary = summary
            self._emit(ITEM_PATH, "org.kde.StatusNotifierItem", "NewToolTip")

    def _emit(self, path, interface, signal, value=None):
        try:
            self._connection.emit_signal(None, path, interface, signal, value)
        except GLib.Error:
            pass

    # -- finding the tray -------------------------------------------------

    def _on_watcher(self, connection, _name, _owner):
        def registered(connection, result):
            try:
                connection.call_finish(result)
            except GLib.Error:
                return self._set_available(False)
            self._ask_for_host()

        connection.call(WATCHER, "/StatusNotifierWatcher", WATCHER, "RegisterStatusNotifierItem",
                        GLib.Variant("(s)", (connection.get_unique_name(),)), None,
                        Gio.DBusCallFlags.NONE, 5000, None, registered)

    def _ask_for_host(self):
        """A watcher with nothing displaying its icons is no use."""
        def answered(connection, result):
            try:
                hosted = connection.call_finish(result).unpack()[0]
            except GLib.Error:
                hosted = True  # some trays leave this out, but did accept the icon
            self._set_available(bool(hosted))

        self._connection.call(
            WATCHER, "/StatusNotifierWatcher", "org.freedesktop.DBus.Properties", "Get",
            GLib.Variant("(ss)", (WATCHER, "IsStatusNotifierHostRegistered")), None,
            Gio.DBusCallFlags.NONE, 5000, None, answered)

    def _set_available(self, available):
        if self._objects:
            self.available = available
            self._on_available(available)

    # -- answering the desktop --------------------------------------------

    def _on_get(self, _connection, _sender, _path, _interface, name):
        return {
            "Category": lambda: GLib.Variant("s", "ApplicationStatus"),
            "Id": lambda: GLib.Variant("s", self._app_id),
            "Title": lambda: GLib.Variant("s", self._title),
            "Status": lambda: GLib.Variant(
                "s", "normal" if _interface.endswith("dbusmenu") else "Active"),
            "IconName": lambda: GLib.Variant("s", self._app_id),
            "IconThemePath": lambda: GLib.Variant("as", [self._icon_folder]) if (
                _interface.endswith("dbusmenu")) else GLib.Variant("s", self._icon_folder),
            "IconPixmap": lambda: GLib.Variant("a(iiay)", self._pixmaps),
            "ToolTip": lambda: GLib.Variant(
                "(sa(iiay)ss)", (self._app_id, [], self._title, GLib.markup_escape_text(self._summary))),
            "ItemIsMenu": lambda: GLib.Variant("b", True),
            "Menu": lambda: GLib.Variant("o", MENU_PATH),
            "Version": lambda: GLib.Variant("u", 3),
            "TextDirection": lambda: GLib.Variant("s", "ltr"),
        }[name]()

    def _on_call(self, _connection, _sender, _path, _interface, method, arguments, invocation):
        values = arguments.unpack()
        answer = None
        if method == "GetLayout":
            item = self._items.get(values[0])
            if not item:
                return invocation.return_dbus_error(
                    "org.freedesktop.DBus.Error.InvalidArgs", "No such menu item")
            answer = GLib.Variant.new_tuple(
                GLib.Variant("u", self._revision), self._layout(values[0], item, values[1]))
        elif method == "GetGroupProperties":
            wanted = values[0] or list(self._items)
            answer = GLib.Variant("(a(ia{sv}))", ([
                (number, self._items[number].properties() if number else {})
                for number in wanted if number in self._items],))
        elif method == "GetProperty":
            item = self._items.get(values[0])
            value = item.properties().get(values[1]) if item else None
            if not value:
                return invocation.return_dbus_error(
                    "org.freedesktop.DBus.Error.InvalidArgs", "No such property")
            answer = GLib.Variant("(v)", (value,))
        elif method == "Event":
            self._happened(values[0], values[1])
        elif method == "EventGroup":
            for number, event, _data, _time in values[0]:
                self._happened(number, event)
            answer = GLib.Variant("(ai)", ([],))
        elif method == "AboutToShow":
            self._on_open()
            answer = GLib.Variant("(b)", (False,))
        elif method == "AboutToShowGroup":
            self._on_open()
            answer = GLib.Variant("(aiai)", ([], []))
        invocation.return_value(answer)

    def _layout(self, number, item, depth):
        children = [] if depth == 0 else [
            GLib.Variant("v", self._layout(child.id, child, depth - 1)) for child in item.children]
        properties = item.properties() if number else {
            "children-display": GLib.Variant("s", "submenu")}
        return GLib.Variant("(ia{sv}av)", (number, properties, [c.get_variant() for c in children]))

    def _happened(self, number, event):
        item = self._items.get(number)
        if event == "opened" and number == 0:
            self._on_open()
        if event == "clicked" and item and item.action:
            GLib.idle_add(lambda: item.action() and False)


def _pixmaps(folder, app_id):
    """The icon as plain pixels, for desktops that can't read our icon folder."""
    path = os.path.join(folder, "hicolor", "scalable", "apps", f"{app_id}.svg")
    found = []
    for size in (22, 48):
        try:
            image = GdkPixbuf.Pixbuf.new_from_file_at_size(path, size, size).add_alpha(False, 0, 0, 0)
        except GLib.Error:
            return []
        pixels, stride = image.get_pixels(), image.get_rowstride()
        data = bytearray()
        for y in range(image.get_height()):
            for x in range(image.get_width()):
                red, green, blue, alpha = pixels[y * stride + x * 4:y * stride + x * 4 + 4]
                data += struct.pack("4B", alpha, red, green, blue)
        found.append((image.get_width(), image.get_height(), bytes(data)))
    return found
