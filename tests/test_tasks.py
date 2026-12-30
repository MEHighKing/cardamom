import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from cardamom.mytasks import build_menu, split  # noqa: E402
from cardamom.tray import MenuItem  # noqa: E402


def card(number, column, title="Card", board="Editorial"):
    return {"id": f"c{number}", "title": title, "board": {"id": "b", "name": board},
            **({"column": {"name": column}} if column else {})}


class TasksTest(unittest.TestCase):
    def menu(self, cards, column="Working", note=""):
        self.opened = []
        return build_menu(cards, column, self.opened.append, None, None, note)

    def test_column_match(self):
        cards = [card(1, "Working"), card(2, "working on it"), card(3, "Done soon"), card(4, None)]
        chosen, others = split(cards, " working ")
        self.assertEqual([c["id"] for c in chosen], ["c1", "c2"])
        self.assertEqual([c["id"] for c in others], ["c3", "c4"])
        self.assertEqual(split(cards, "")[0], [])

    def test_greyed_out_line_comes_back(self):
        # GNOME's and KDE's panels only apply the properties they're sent, on top of the old ones.
        shown = dict(MenuItem("New Card…", None, key="new-card").properties())
        self.assertFalse(shown["enabled"].unpack())
        shown.update(MenuItem("New Card…", print, key="new-card").properties())
        self.assertTrue(shown["enabled"].unpack())

    def test_menu(self):
        items, summary = self.menu([card(1, "Working", "One\nline"), card(2, "Editing")])
        self.assertEqual(summary, "1 task in Working")
        self.assertEqual([i.label for i in items],
                         ["1 task in Working", "One line  ·  Editorial", "Also assigned to you (1)",
                          "", "Open Cardamom", "Quit"])
        full, _tip = build_menu([], "Working", None, None, None, new_card=MenuItem("New Card…"))
        self.assertEqual([i.label for i in full[-3:]], ["New Card…", "Open Cardamom", "Quit"])
        self.assertEqual(items[2].children[0].label, "Card  ·  Editorial, Editing")
        items[1].action()
        self.assertEqual(self.opened[0]["id"], "c1")

    def test_states(self):
        self.assertEqual(self.menu(None)[1], "Loading your tasks…")
        self.assertEqual(self.menu(None, note="Sign in to see your tasks")[1], "Sign in to see your tasks")
        self.assertEqual(self.menu([])[1], "No tasks in Working")

    def test_long_lists(self):
        items, _ = self.menu([card(n, "Working", "x" * 200) for n in range(40)])
        self.assertEqual(items[13].label, "28 more")
        self.assertLess(len(items[1].label), 80)


if __name__ == "__main__":
    unittest.main()
