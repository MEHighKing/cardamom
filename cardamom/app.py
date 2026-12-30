import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import APP_ID, APP_NAME, VERSION, tasks, updates  # noqa: E402
from .api import Offline  # noqa: E402
from .colors import palette_css  # noqa: E402
from .window import Window  # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)
        for name, callback, keys in (("quit", self._quit, ["<Control>q"]),
                                     ("updates", self._check_for_updates, []),
                                     ("about", self._about, [])):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)
            self.set_accels_for_action(f"app.{name}", keys)

    def do_startup(self):
        Adw.Application.do_startup(self)
        tasks.keep_cleanup_here()
        display = Gdk.Display.get_default()
        Gtk.IconTheme.get_for_display(display).add_search_path(str(DATA / "icons"))

        style = Gtk.CssProvider()
        style.load_from_path(str(DATA / "style.css"))
        self._palette = Gtk.CssProvider()
        for provider in (style, self._palette):
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.get_style_manager().connect("notify::dark", self._apply_palette)
        self._apply_palette()

    def _apply_palette(self, *_args):
        dark = self.get_style_manager().get_dark()
        self._palette.load_from_data(palette_css(dark), -1)
        for window in self.get_windows():
            self._mark_dark(window, dark)

    @staticmethod
    def _mark_dark(window, dark):
        (window.add_css_class if dark else window.remove_css_class)("dark")

    def do_activate(self):
        # A window hidden in the tray still counts: opening Cardamom again brings it back.
        window = next((w for w in self.get_windows() if isinstance(w, Window)), None)
        if window:
            return window.come_back()
        window = Window(self, DATA / "icons")
        self._mark_dark(window, self.get_style_manager().get_dark())
        window.present()

    def do_shutdown(self):
        tasks.shutdown()
        Adw.Application.do_shutdown(self)

    def _quit(self, *_args):
        for window in self.get_windows():
            if isinstance(window, Window):
                window.quit()

    def _check_for_updates(self, *_args):
        window = self.get_active_window()
        if not window or window.get_visible_dialog():
            return
        dialog = Adw.AlertDialog(heading="Checking for Updates…", body=f"You have {APP_NAME} {VERSION}.")
        dialog.add_response("close", "Close")
        dialog.set_close_response("close")

        def done(version):
            if not version:
                dialog.set_heading("You’re Up to Date")
                dialog.set_body(f"{APP_NAME} {VERSION} is the latest version.")
                return
            dialog.set_heading("Update Available")
            dialog.set_body(f"{APP_NAME} {version} is out. You have {VERSION}.\n\n"
                            "Download opens its page on GitHub. After installing it, quit "
                            f"{APP_NAME} and open it again.")
            dialog.add_response("download", "Download")
            dialog.set_response_appearance("download", Adw.ResponseAppearance.SUGGESTED)
            dialog.set_default_response("download")

        def failed(error):
            dialog.set_heading("Couldn’t Check for Updates")
            dialog.set_body("GitHub can’t be reached. Check your connection and try again."
                            if isinstance(error, Offline) else tasks.explain(error))

        dialog.connect("response::download", lambda *_a: Gtk.UriLauncher.new(
            updates.RELEASES).launch(window, None, None))
        dialog.present(window)
        tasks.run(updates.newer_version, done, failed)

    def _about(self, *_args):
        Adw.AboutDialog(
            application_name=APP_NAME, application_icon=APP_ID, version=VERSION,
            developer_name="MeHighKing", license_type=Gtk.License.GPL_3_0,
            copyright="© 2026 MeHighKing",
            website="https://github.com/MEHighKing/cardamom",
            comments="An unofficial desktop app for Fizzy boards.\n\n"
                     "Cardamom is an independent project. It isn’t made, endorsed or "
                     "supported by 37signals. Fizzy is their product and name.",
        ).present(self.get_active_window())


def main():
    GLib.set_application_name(APP_NAME)
    return Application().run(sys.argv)
