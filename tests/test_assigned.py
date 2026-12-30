import sys
import threading
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]
from mock_server import happen, serve  # noqa: E402

from cardamom.api import Client  # noqa: E402
from cardamom.assigned import assigned_to_me, newest, wording  # noqa: E402

MAYA, LEO, NOOR = 0, 1, 2  # you are Maya


class AssignedTest(unittest.TestCase):
    def setUp(self):
        self.server = serve(0)
        self.data = self.server.data
        self.me = self.data["people"][MAYA]["id"]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.client = Client(f"http://127.0.0.1:{self.server.server_port}")
        self.client.submit_code(self.client.request_code("a@example.com"), "ABC123")
        happen(self.data, "card_title_changed", LEO, 46)
        self.since = newest(self.client.events_since("/1", None))

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def give(self, number, *people):
        self.data["cards"][number]["assignees"] = [self.data["people"][i] for i in people]

    def found(self):
        events = self.client.events_since("/1", self.since)
        return [(who, card["number"]) for who, card in assigned_to_me(events, self.me, self.since)]

    def test_someone_assigns_me(self):
        self.give(48, MAYA)
        happen(self.data, "card_assigned", LEO, 48, [MAYA])
        happen(self.data, "comment_created", LEO, 48)
        self.assertEqual(self.found(), [("Leo Hart", 48)])

    def test_not_for_other_things(self):
        self.give(48, MAYA, NOOR)
        happen(self.data, "card_assigned", MAYA, 48, [MAYA])  # by myself
        happen(self.data, "card_assigned", LEO, 48, [NOOR])  # someone else
        for action in ("card_triaged", "card_title_changed", "card_reopened", "card_unassigned"):
            happen(self.data, action, LEO, 48)
        self.assertEqual(self.found(), [])

    def test_taken_back_or_finished(self):
        self.give(48)
        happen(self.data, "card_assigned", LEO, 48, [MAYA])
        self.give(47, MAYA)
        self.data["cards"][47]["place"] = "closed"
        happen(self.data, "card_assigned", LEO, 47, [MAYA])
        self.assertEqual(self.found(), [])

    def test_created_with_me_on_it(self):
        self.give(48, MAYA)
        happen(self.data, "card_published", LEO, 48)
        happen(self.data, "card_assigned", LEO, 48, [MAYA])
        self.assertEqual(self.found(), [("Leo Hart", 48)], "once, not twice")

    def test_only_once(self):
        self.give(48, MAYA)
        happen(self.data, "card_assigned", LEO, 48, [MAYA])
        self.since = newest(self.client.events_since("/1", self.since), self.since)
        self.assertEqual(self.found(), [])

    def test_found_behind_a_busy_day(self):
        self.give(48, MAYA)
        happen(self.data, "card_assigned", LEO, 48, [MAYA])
        for _ in range(17):
            happen(self.data, "card_triaged", NOOR, 46)
        self.assertEqual(self.found(), [("Leo Hart", 48)])

    def test_wording(self):
        card = {"title": "Fix it", "board": {"name": "Website"}}
        self.assertEqual(wording([("Leo", card)]), ("Leo assigned you a card", "Fix it\nWebsite"))
        title, body = wording([("Leo", card)] * 6)
        self.assertEqual(title, "Leo assigned you 6 cards")
        self.assertTrue(body.endswith("and 2 more"))
        self.assertEqual(wording([("Leo", card), ("Noor", card)])[0], "Your team assigned you 2 cards")


if __name__ == "__main__":
    unittest.main()
