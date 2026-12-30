"""Check an unpacked AppImage from the inside, without opening Cardamom.

Run it with the bundled Python, set up the way AppRun does it.
"""

import os
import subprocess
import sys

import start  # noqa: F401  (borrows the environment, then puts it back)
from gi.repository import Adw, Gdk, GdkPixbuf, Gtk, Secret  # noqa: F401
from cardamom.api import Client, Offline

BUNDLE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(start.__file__))))
problems = []

inherited = subprocess.run(["env"], capture_output=True, text=True).stdout
if f"{BUNDLE}/lib" in inherited or f"{BUNDLE}/share" in inherited:
    problems.append("other programs would inherit the bundle's settings")

formats = {item.get_name() for item in GdkPixbuf.Pixbuf.get_formats()}
if missing := {"png", "jpeg", "gif", "webp", "svg"} - formats:
    problems.append(f"can't read {missing}")

Adw.init()
icons = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
for name in ("document-edit-symbolic", "open-menu-symbolic", "starred-symbolic", "adw-external-link-symbolic"):
    if not icons.has_icon(name):
        problems.append(f"no icon {name}")

try:
    GdkPixbuf.Pixbuf.new_from_file(
        f"{BUNDLE}/share/cardamom/data/icons/hicolor/scalable/apps/io.github.MEHighKing.Cardamom.svg")
except Exception as error:
    problems.append(f"can't draw the app's icon: {error}")

try:
    Client("https://github.com", "x").accounts()
except Offline as error:
    problems.append(f"no HTTPS: {error}")
except Exception:
    pass  # an answer, which is all this needs

with open("/proc/self/maps") as maps:
    loaded = {line.split()[-1] for line in maps if ".so" in line}
for name in ("libgtk-4", "libadwaita", "libssl", "libcrypto", "libglib-2.0", "libsecret", "libvulkan"):
    if stray := [path for path in loaded if f"/{name}" in path and not path.startswith(BUNDLE)]:
        problems.append(f"{name} came from the system: {stray[0]}")

print("GTK", f"{Gtk.get_major_version()}.{Gtk.get_minor_version()}", "Python", sys.version.split()[0])
sys.exit("\n".join(problems) if problems else 0)
