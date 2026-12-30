import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]
from mock_server import serve  # noqa: E402

from cardamom.api import ApiError, Client, Offline, SignedOut, normalise_server  # noqa: E402
from cardamom.colors import color_key, palette_css  # noqa: E402


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = serve(0)
        cls.address = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def client(self):
        client = Client(self.address)
        client.submit_code(client.request_code("a@example.com"), "ABC123")
        return client

    def test_wrong_code(self):
        client = Client(self.address)
        with self.assertRaises(ApiError):
            client.submit_code(client.request_code("a@example.com"), "NOPE")
        self.assertIsNone(client.session_token)

    def test_reads_boards_and_pages(self):
        client = self.client()
        slug = client.accounts()[0]["slug"]
        self.assertEqual(client.boards(slug)[0]["name"], "Editorial")
        self.assertEqual(len(client.columns(slug, "b1")), 4)
        first = client.indexed_cards(slug, "b1", "closed")
        second = client.next_cards(first.next_url)
        self.assertEqual((len(first.items), len(second.items)), (8, 4))
        self.assertIsNone(second.next_url)

    def test_unchanged_answer_is_reused(self):
        client = self.client()
        first = client.indexed_cards("/1", "b1", "maybe")
        self.assertIs(client.indexed_cards("/1", "b1", "maybe"), first)

    def test_ended_session(self):
        with self.assertRaises(SignedOut):
            Client(self.address, "stale").accounts()

    def test_unreachable(self):
        with self.assertRaises(Offline):
            Client("http://127.0.0.1:1", "x").accounts()

    def test_session_is_not_sent_to_other_hosts(self):
        client = Client("https://fizzy.example", "secret")
        client._opener = mock.Mock()
        client._opener.open.side_effect = OSError
        for url, sent in (("https://fizzy.example/a", True), ("https://evil.example/a", False),
                          ("http://fizzy.example/a", False)):
            with self.assertRaises(Offline):
                client._open("GET", url, cookie=("session_token", "secret"))
            self.assertEqual(client._opener.open.call_args[0][0].has_header("Cookie"), sent, url)

    def test_next_page_on_another_host_is_ignored(self):
        client = Client("https://fizzy.example")
        self.assertIsNone(client._next_url('<https://evil.example/x>; rel="next"'))


class ChangesTest(unittest.TestCase):
    def setUp(self):
        self.server = serve(0)
        self.data = self.server.data
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.client = Client(f"http://127.0.0.1:{self.server.server_port}")
        self.client.submit_code(self.client.request_code("a@example.com"), "ABC123")
        self.client.read_only = False

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_moving_everywhere(self):
        for place in ("e", "closed", "maybe", "not_now", "closed", "w", "maybe"):
            self.client.move_card("/1", 46, place)
            self.assertEqual(self.data["cards"][46]["place"], place)

    def test_toggles_dont_undo_a_teammate(self):
        maya = self.data["people"][0]["id"]
        self.client.set_assigned("/1", 46, maya, True)  # already assigned
        self.client.set_tagged("/1", 46, "#GNOME", True)  # already tagged
        self.assertEqual(self.data["log"], [])
        self.client.set_assigned("/1", 46, maya, False)
        self.client.set_tagged("/1", 46, "#new idea", True)
        self.assertEqual(self.data["cards"][46]["assignees"], [])
        self.assertIn("new idea", self.data["cards"][46]["tags"])

    def test_people_we_cannot_see_are_not_toggled(self):
        self.data["cards"][46]["has_more_assignees"] = True
        with self.assertRaises(ApiError):
            self.client.set_assigned("/1", 46, "Noor Aziz", True)
        self.assertEqual(self.data["log"], [])

    def test_assignable_people_are_on_the_board(self):
        self.assertEqual(len(self.client.assignable("/1", "b1")), 3)

    def test_mentions_are_off_until_turned_on(self):
        with self.assertRaises(ApiError):
            self.client.mentionable("/1", "b1")

    def test_mentionable(self):
        self.client.mentions = True
        self.assertEqual(self.client.mentionable("/1", "b1")[0], ("Maya Iyer", "sgid-Maya Iyer"))

    def test_read_only_blocks_every_change(self):
        self.assertTrue(Client("https://fizzy.example").read_only, "should start read-only")
        self.client.read_only = True
        c = self.client
        for change in (
                lambda: c.create_card("/1", "b1", "x", "", "k"),
                lambda: c.update_card("/1", 46, title="x"), lambda: c.move_card("/1", 46, "closed"),
                lambda: c.move_card("/1", 46, "maybe"), lambda: c.move_card("/1", 46, "e"),
                lambda: c.move_card("/1", 46, "not_now"), lambda: c.move_card("/1", 36, "e"),
                lambda: c.set_golden("/1", 46, False), lambda: c.set_golden("/1", 46, True),
                lambda: c.set_assigned("/1", 46, "Leo Hart", True),
                lambda: c.set_tagged("/1", 46, "new", True), lambda: c.add_step("/1", 46, "x", "k"),
                lambda: c.update_step("/1", 46, "s1", completed=False),
                lambda: c.rename_step("/1", 46, "s1", "Pick the ten settings", "x"),
                lambda: c.delete_step("/1", 46, "s1"), lambda: c.add_comment("/1", 46, "x", "k"),
                lambda: c.update_comment("/1", 46, "m2", "x"), lambda: c.delete_comment("/1", 46, "m2")):
            with self.assertRaises(ApiError):
                change()
        self.assertEqual(self.data["log"], [])

    def test_new_card(self):
        card = self.client.create_card("/1", "b2", "Hello", "<p>There</p>", "k")
        self.assertEqual((card["title"], card["description"], card["board"]["id"]), ("Hello", "There", "b2"))
        again = self.client.create_card("/1", "b2", "Hello", "<p>There</p>", "k")
        self.assertEqual(again["number"], card["number"], "a retry must not add it twice")

    def test_renaming_a_step_someone_else_changed(self):
        with self.assertRaises(ApiError):
            self.client.rename_step("/1", 46, "s1", "Older wording", "Mine")
        self.assertEqual(self.data["log"], [])
        self.client.rename_step("/1", 46, "s1", "Pick the ten settings", "Mine")
        self.assertEqual(self.data["cards"][46]["steps"][0]["content"], "Mine")

    def test_steps_and_comments(self):
        self.client.add_step("/1", 46, "Proofread", "k1")
        self.client.update_step("/1", 46, "s2", completed=True)
        self.client.delete_step("/1", 46, "s1")
        self.assertEqual([(s["content"], s["completed"]) for s in self.client.card("/1", 46)["steps"]],
                         [("Take light and dark screenshots", True), ("Proofread", False)])
        self.client.add_comment("/1", 46, "<p>Hi</p>", "k2")
        self.client.update_comment("/1", 46, "m2", "<p>Changed</p>")
        self.client.delete_comment("/1", 46, "m1")
        self.assertEqual([c["body"]["plain_text"] for c in self.client.comments("/1", 46)][1:],
                         ["Changed", "Hi"])


class LimitsTest(unittest.TestCase):
    """What happens when the other end misbehaves."""

    def serve(self, reply):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                reply(self)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return Client(f"http://127.0.0.1:{server.server_port}", "x")

    def test_endless_answer(self):
        sent = []

        def reply(handler):
            handler.send_response(200)
            handler.send_header("Content-Type", "image/png")
            handler.end_headers()
            try:
                for _ in range(300):
                    handler.wfile.write(b"x" * 1_000_000)
                    sent.append(1)
            except OSError:
                pass

        with self.assertRaises(ApiError):
            self.serve(reply).image("/a")
        self.assertLess(len(sent), 40)

    def test_asked_to_wait(self):
        def reply(handler):
            handler.send_response(429)
            handler.send_header("Retry-After", "120")
            handler.send_header("Content-Length", "0")
            handler.end_headers()

        with self.assertRaises(ApiError) as caught:
            self.serve(reply).accounts()
        self.assertEqual(caught.exception.retry_after, 120)

    def test_old_answers_are_forgotten(self):
        def reply(handler):
            handler.send_response(200)
            handler.send_header("ETag", '"x"')
            handler.send_header("Content-Length", "2")
            handler.end_headers()
            handler.wfile.write(b"[]")

        client = self.serve(reply)
        for number in range(120):
            client.card("/1", number)
        self.assertEqual(len(client._etags), 80)


class HelpersTest(unittest.TestCase):
    def test_plain_http_only_nearby(self):
        for good in ("http://localhost:3006", "http://192.168.1.5", "http://nas.local", "http://nas", "http://[::1]:80"):
            self.assertEqual(normalise_server(good), good)
        for bad in ("http://app.fizzy.do", "http://8.8.8.8", "http://fizzy.example.com"):
            with self.assertRaises(ValueError):
                normalise_server(bad)

    def test_server_address(self):
        self.assertEqual(normalise_server(" fizzy.example.com/ "), "https://fizzy.example.com")
        for bad in ("", "ftp://x", "https://user@host"):
            with self.assertRaises(ValueError):
                normalise_server(bad)

    def test_colors(self):
        self.assertEqual(color_key("var(--color-card-4)"), "4")
        self.assertEqual(color_key({"name": "Lime", "value": "var(--color-card-4)"}), "4")
        self.assertEqual(color_key("red; }"), "default")
        for dark in (False, True):
            for key in ("default", "1", "8", "done"):
                self.assertIn(f".tone-{key} .card ", palette_css(dark))


if __name__ == "__main__":
    unittest.main()
