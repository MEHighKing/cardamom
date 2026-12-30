"""Start Cardamom from inside its AppImage.

The bundled libraries are pointed at the bundled files through environment
variables. Programs that Cardamom opens, such as your browser, would inherit them
and could break, so each is put back as soon as it has been read.
"""

import functools
import os
import ssl
import sys

BUNDLE = os.environ.pop("CARDAMOM_BUNDLE")
for name in ("PYTHONHOME", "PYTHONNOUSERSITE", "PYTHONSAFEPATH", "PYTHONDONTWRITEBYTECODE"):
    os.environ.pop(name, None)

before = {}


def borrow(name, value):
    before[name] = os.environ.get(name)
    os.environ[name] = value


def use_certificates():
    """The bundled Python looks for certificates where Ubuntu keeps them."""
    for path in (os.environ.get("SSL_CERT_FILE"),
                 "/etc/ssl/certs/ca-certificates.crt",  # Debian, Ubuntu, Arch
                 "/etc/pki/tls/certs/ca-bundle.crt",  # Fedora
                 "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",
                 "/etc/ssl/ca-bundle.pem",  # openSUSE
                 "/etc/ssl/cert.pem",
                 f"{BUNDLE}/share/cardamom/certificates.crt"):
        if path and os.path.exists(path):
            ssl._create_default_https_context = functools.partial(
                ssl.create_default_context, cafile=path)
            return


use_certificates()
borrow("XDG_DATA_DIRS", f"{BUNDLE}/share:" + (
    os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"))
borrow("GI_TYPELIB_PATH", f"{BUNDLE}/lib/girepository-1.0")
borrow("GDK_PIXBUF_MODULE_FILE", f"{BUNDLE}/lib/loaders.cache")
borrow("GSETTINGS_SCHEMA_DIR", f"{BUNDLE}/share/glib-2.0/schemas")
borrow("GIO_MODULE_DIR", f"{BUNDLE}/lib/no-modules")  # the system's may not fit this GLib
borrow("GTK_PATH", f"{BUNDLE}/lib/no-modules")

sys.path[:0] = [f"{BUNDLE}/share/cardamom", f"{BUNDLE}/lib/bindings"]
from cardamom.app import main  # noqa: E402
from gi.repository import GdkPixbuf, Gio, GLib, Gtk  # noqa: E402

# Make each of them read its variable now.
GLib.get_system_data_dirs()
GdkPixbuf.Pixbuf.get_formats()
Gio.Vfs.get_default()
Gio.content_type_guess("a.svg", None)
Gio.SettingsSchemaSource.get_default()
Gtk.init_check()
for name, value in before.items():
    if value is None:
        os.environ.pop(name)
    else:
        os.environ[name] = value

if __name__ == "__main__":
    sys.exit(main())
