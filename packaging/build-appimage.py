#!/usr/bin/env python3
"""Build dist/Cardamom-VERSION-x86_64.AppImage, with Python, GTK and libadwaita inside.

Run it with the system Python on Ubuntu 24.04. The result needs a distribution at
least that new, because it uses the C library of the machine it runs on.
Needs: patchelf, squashfs-tools, and the packages the tests need.
"""

import hashlib
import os
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import cardamom  # noqa: E402

# The small program at the front of every AppImage, which mounts and starts the rest.
RUNTIME = "https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64"
RUNTIME_SHA256 = "2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d"

LIBS = Path("/usr/lib/x86_64-linux-gnu")
LOADERS = LIBS / "gdk-pixbuf-2.0/2.10.0/loaders"
TYPELIBS = """Adw-1 GLib-2.0 GModule-2.0 GObject-2.0 Gdk-4.0 GdkPixbuf-2.0 Gio-2.0 Graphene-1.0 Gsk-4.0
              Gtk-4.0 HarfBuzz-0.0 Pango-1.0 PangoCairo-1.0 Secret-1 cairo-1.0 freetype2-2.0""".split()
LOADED_LATER = "libgtk-4.so.1 libadwaita-1.so.0 libsecret-1.so.0 libpangocairo-1.0.so.0".split()

# Mostly tied to the machine's own drivers, display server or C library, so never bundled.
# From https://github.com/AppImage/pkg2appimage/blob/master/excludelist, less a few
# that a minimal system may lack.
FROM_HOST = re.compile(
    r"ld-linux|lib(anl|c|dl|m|mvec|nss_\w+|pthread|resolv|rt|util|stdc\+\+|gcc_s|GL|EGL|GLdispatch|GLX"
    r"|OpenGL|drm|glapi|gbm|xcb|xcb-dri[23]|X11|X11-xcb|wayland-client|fontconfig|freetype|harfbuzz"
    r"|expat|ICE|SM|uuid|z)\.so")
UNUSED_PYTHON = "test idlelib tkinter turtledemo ensurepip lib2to3 pydoc_data __pycache__ dist-packages".split()


def run(*command, **options):
    return subprocess.run(command, check=True, text=True, capture_output=True, **options).stdout


def needed_by(path):
    """Every library a file loads, directly or not: {name: path}."""
    found = {}
    for line in run("ldd", str(path)).splitlines():
        if "not found" in line:
            sys.exit(f"{path} needs something that isn't installed: {line.strip()}")
        if match := re.match(r"\s*(\S+) => (/\S+)", line):
            found[match[1]] = Path(match[2])
    return found


def build(app):
    version = "python" + sysconfig.get_python_version()
    usr, lib = app / "usr", app / "usr/lib"
    python_home = lib / version
    for folder in (usr / "bin", lib / "girepository-1.0", usr / "share/icons"):
        folder.mkdir(parents=True)

    # Python and PyGObject
    shutil.copy2(f"/usr/bin/{version}", usr / "bin/python3")
    shutil.copytree(sysconfig.get_path("stdlib"), python_home, symlinks=False,
                    ignore=shutil.ignore_patterns(*UNUSED_PYTHON, "config-*", "sitecustomize.py"))
    shutil.copytree("/usr/lib/python3/dist-packages/gi", lib / "bindings/gi",
                    ignore=shutil.ignore_patterns("__pycache__", "_gi_cairo*"))

    # Cardamom
    share = usr / "share/cardamom"
    shutil.copytree(ROOT / "cardamom", share / "cardamom", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "data/icons", share / "data/icons")
    shutil.copy2(ROOT / "data/style.css", share / "data")
    shutil.copy2(ROOT / "packaging/appimage/start.py", share)

    # Libraries
    binaries = [usr / "bin/python3", *python_home.rglob("*.so"),
                *(lib / "bindings").rglob("*.so")]
    originals = [LIBS / name for name in LOADED_LATER] + sorted(LOADERS.glob("*.so"))
    sources = {}
    for path in binaries + originals:
        sources.update(needed_by(path))
    sources.update({path.name: path for path in originals})
    for name, path in sources.items():
        if not FROM_HOST.match(name):
            shutil.copy2(path, lib / name, follow_symlinks=True)
    for name in TYPELIBS:
        shutil.copy2(LIBS / f"girepository-1.0/{name}.typelib", lib / "girepository-1.0")

    # Libraries find each other next to themselves. An environment variable would do
    # it too, but would then break the browser that Cardamom opens links in.
    for path in [*binaries, *lib.glob("*.so*")]:
        path.chmod(0o755)
        run("patchelf", "--force-rpath", "--set-rpath",
            "$ORIGIN/" + os.path.relpath(lib, path.parent), str(path))

    # Picture loaders, listed by name alone so they're found beside the libraries
    listing = run(str(LIBS / "gdk-pixbuf-2.0/gdk-pixbuf-query-loaders"))
    (lib / "loaders.cache").write_text(listing.replace(f"{LOADERS}/", ""))

    # GTK's settings and symbolic icons
    schemas = usr / "share/glib-2.0/schemas"
    schemas.mkdir(parents=True)
    for path in Path("/usr/share/glib-2.0/schemas").glob("org.gtk.gtk4.*.xml"):
        shutil.copy2(path, schemas)
    run(shutil.which("glib-compile-schemas") or str(LIBS / "glib-2.0/glib-compile-schemas"), str(schemas))
    icons = Path("/usr/share/icons")
    for folder in ("symbolic", "scalable"):
        if (icons / "Adwaita" / folder).exists():
            shutil.copytree(icons / "Adwaita" / folder, usr / "share/icons/Adwaita" / folder)
    shutil.copy2(icons / "Adwaita/index.theme", usr / "share/icons/Adwaita")
    shutil.copytree(ROOT / "data/icons/hicolor", usr / "share/icons/hicolor")
    shutil.copy2(icons / "hicolor/index.theme", usr / "share/icons/hicolor")

    # File types, without which pictures and icons aren't recognised
    (usr / "share/mime").mkdir()
    shutil.copy2("/usr/share/mime/mime.cache", usr / "share/mime")

    # Certificates, for a distribution that keeps its own somewhere unexpected
    shutil.copy2("/etc/ssl/certs/ca-certificates.crt", usr / "share/cardamom/certificates.crt")

    # The licences of everything bundled
    bundled = [str(path) for path in sources.values() if not FROM_HOST.match(path.name)]
    owners = {"adwaita-icon-theme", "shared-mime-info", "python3-gi", "ca-certificates", "lib" + version + "-stdlib"}
    for path in bundled:
        for name in {path, os.path.realpath(path), os.path.realpath(path).replace("/usr/lib", "/lib", 1)}:
            result = subprocess.run(["dpkg", "-S", name], text=True, capture_output=True)
            owners.update(line.split(":")[0] for line in result.stdout.splitlines())
    for owner in owners:
        notice = Path("/usr/share/doc", owner, "copyright")
        if notice.exists():
            target = usr / "share/doc" / owner
            target.mkdir(parents=True, exist_ok=True)
            shutil.copy2(notice, target)
    (usr / "share/doc/cardamom").mkdir(parents=True)
    shutil.copy2(ROOT / "COPYING", usr / "share/doc/cardamom")

    # What makes it an AppImage
    name = cardamom.APP_ID
    (usr / "share/applications").mkdir()
    (usr / "share/metainfo").mkdir()
    shutil.copy2(ROOT / f"data/{name}.desktop", usr / "share/applications")
    shutil.copy2(ROOT / f"data/{name}.metainfo.xml", usr / "share/metainfo")
    shutil.copy2(ROOT / f"data/{name}.desktop", app)
    shutil.copy2(ROOT / f"data/icons/hicolor/scalable/apps/{name}.svg", app)
    (app / ".DirIcon").symlink_to(f"{name}.svg")
    shutil.copy2(ROOT / "packaging/appimage/AppRun", app)
    (app / "AppRun").chmod(0o755)
    run(str(usr / "bin/python3"), "-m", "compileall", "-q", "--invalidation-mode", "unchecked-hash",
        str(python_home), str(lib / "bindings"), str(share), env={"PYTHONHOME": str(usr)})


def main():
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    target = dist / f"Cardamom-{cardamom.VERSION}-x86_64.AppImage"
    with urllib.request.urlopen(RUNTIME) as reply:
        runtime = reply.read()
    if hashlib.sha256(runtime).hexdigest() != RUNTIME_SHA256:
        sys.exit("The AppImage runtime isn't the file it should be.")
    with tempfile.TemporaryDirectory() as folder:
        app = Path(folder) / "Cardamom.AppDir"
        build(app)
        image = Path(folder) / "image"
        run("mksquashfs", str(app), str(image), "-root-owned", "-noappend", "-comp", "zstd",
            "-Xcompression-level", "19", "-b", "1M", "-mkfs-time", "0", "-quiet")
        target.write_bytes(runtime + image.read_bytes())
    target.chmod(0o755)
    print(f"{target.relative_to(ROOT)}  {target.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
