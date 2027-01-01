"""The card panel, against the pretend server. Skipped when there's no display."""

import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]
from mock_server import serve  # noqa: E402

try:
    import cardamom.app  # noqa: F401
    from gi.repository import Adw, GLib, Gtk
    HAVE_DISPLAY = Gtk.init_check()
except (ImportError, ValueError):
    HAVE_DISPLAY = False

if HAVE_DISPLAY:
    Adw.init()
    from cardamom.api import Client
    from cardamom.panel import CardPanel


@unittest.skipUnless(HAVE_DISPLAY, "needs a display")
class PanelTest(unittest.TestCase):
    def setUp(self):
        self.server = serve(0)
        self.data = self.server.data
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.client = Client(f"http://127.0.0.1:{self.server.server_port}")
        self.client.submit_code(self.client.request_code("a@example.com"), "ABC123")
        self.client.read_only = False
        self.said = []
        self.panel = CardPanel(self.client, "/1", self.data["people"][0], self.client.card("/1", 43),
                               [], mock.Mock(), {}, None, self.said.append)
        self.settle()

    def tearDown(self):
        self.settle()
        self.server.shutdown()
        self.server.server_close()

    def settle(self):
        end = time.monotonic() + 10
        while (self.panel._saving or self.panel._loading) and time.monotonic() < end:
            GLib.MainContext.default().iteration(False)
            time.sleep(.002)
        self.assertFalse(self.panel._saving or self.panel._loading)

    def add_step(self, text):
        self.panel._step_entry.set_text(text)
        self.panel._add_step(self.panel._step_entry)
        self.settle()

    def add_comment(self, text):
        self.panel._composer.set_content(text)
        self.panel._comment_button.set_sensitive(True)
        self.panel._add_comment()
        self.settle()

    def test_same_step_twice(self):
        self.add_step("Proofread")
        self.add_step("Proofread")
        self.assertEqual([s["content"] for s in self.data["cards"][43]["steps"]], ["Proofread"] * 2)

    def test_same_comment_twice(self):
        self.add_comment("Done")
        self.add_comment("Done")
        self.assertEqual(len(self.data["comments"][43]), 2)

    def test_same_comment_after_deleting_it(self):
        self.add_comment("Done")
        self.data["comments"][43].clear()
        self.add_comment("Done")
        self.assertEqual((len(self.data["comments"][43]), self.said), (1, []))

    def test_trying_again_keeps_the_key(self):
        key = self.panel._key("comment", "<p>Done</p>")
        self.assertEqual(self.panel._key("comment", "<p>Done</p>"), key)


if __name__ == "__main__":
    unittest.main()
