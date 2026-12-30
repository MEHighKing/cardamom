"""Tests that need GTK. Skipped when there's no display."""

import io
import struct
import sys
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
try:
    import cardamom.app  # noqa: F401
    from gi.repository import Adw, Gtk
    HAVE_DISPLAY = Gtk.init_check()
except (ImportError, ValueError):
    HAVE_DISPLAY = False

if HAVE_DISPLAY:
    Adw.init()
    from cardamom.richview import RichView, picture_size, unpack


def png(width, height, rows=None):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    body = zlib.compress((b"\0" + b"\xff\0\0" * width) * (rows or height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", body) + chunk(b"IEND", b""))


@unittest.skipUnless(HAVE_DISPLAY, "needs a display")
class ViewTest(unittest.TestCase):
    def test_pictures_are_shrunk(self):
        texture = unpack(png(2000, 1000), 1000)
        self.assertEqual((texture.get_width(), texture.get_height()), (1000, 500))
        small = unpack(png(40, 30), 96)
        self.assertEqual((small.get_width(), small.get_height()), (40, 30))

    def test_picture_bomb(self):
        self.assertIsNone(unpack(png(50000, 50000, rows=1), 1000))

    def test_not_a_picture(self):
        self.assertIsNone(unpack(b"<html>nope</html>", 96))

    def test_every_format(self):
        """Header sizes match what the real decoder says."""
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("needs Pillow to make the samples")
        for kind, options in (("PNG", {}), ("GIF", {}), ("JPEG", {}), ("JPEG", {"progressive": True}),
                              ("WEBP", {}), ("WEBP", {"lossless": True}),
                              ("WEBP", {"exif": b"Exif\0\0MM"})):
            file = io.BytesIO()
            Image.new("RGB", (321, 123), "teal").save(file, kind, **options)
            with self.subTest(kind, **{k: str(v) for k, v in options.items()}):
                self.assertEqual(tuple(picture_size(file.getvalue())), (321, 123))

    def test_hostile_text(self):
        opened = []
        view = RichView('<p>&lt;b&gt; &amp; <a href="javascript:x">a</a> <a href="/1/cards/2">b</a></p>'
                        + "<div>" * 3000 + "deep", None, "https://fizzy.example", opened.append)
        self.assertEqual(view.get_first_child().get_text(), "<b> & a b")


if __name__ == "__main__":
    unittest.main()
