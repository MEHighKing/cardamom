"""Widgets, and anything else callbacks refer to, must only be freed on the main thread."""

import gc
import sys
import threading
import time
import unittest
import weakref
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from gi.repository import GLib  # noqa: E402

from cardamom import tasks  # noqa: E402


class Thing:
    def __init__(self, freed_on):
        self.me = self  # only the garbage collector can free this
        weakref.finalize(self, lambda: freed_on.append(threading.current_thread()))

    def work(self):
        return [{"n": [n]} for n in range(3000)]  # enough to wake the collector

    def parts(self):
        return tasks.together([self.work, self.work])

    def broken(self):
        raise ValueError

    def done(self, _value):
        pass


class ThreadsTest(unittest.TestCase):
    def test_freed_on_the_main_thread(self):
        freed_on, main = [], GLib.MainContext.default()
        gc.collect()
        tasks.keep_cleanup_here()
        self.addCleanup(gc.enable)
        for number in range(300):
            thing = Thing(freed_on)
            tasks.run((thing.work, thing.parts, thing.broken)[number % 3], thing.done, thing.done)
            del thing
            if number % 20 == 0:
                gc.collect()
            main.iteration(False)
        end = time.monotonic() + 30
        while tasks._jobs and time.monotonic() < end:
            main.iteration(False)
        time.sleep(.2)
        gc.collect()
        self.assertEqual(len(freed_on), 300)
        self.assertEqual({thread.name for thread in freed_on}, {"MainThread"})


if __name__ == "__main__":
    unittest.main()
