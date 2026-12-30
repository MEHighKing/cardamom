"""Run slow work off the main thread, then hand the result back to GTK.

Loading runs on several threads and is simply abandoned when Cardamom quits.
Saving runs on one thread, so changes reach Fizzy in the order they were made,
and quitting waits for it.
"""

import functools
import gc
import itertools
import queue
import threading

from gi.repository import GLib

from .api import ApiError, Offline

QUIT_WAIT_SECONDS = 30


class _Workers:
    def __init__(self, count, name):
        self._jobs = queue.SimpleQueue()
        self._count = count
        self._name = name
        self._threads = []

    def add(self, job):
        if not self._threads:
            for number in range(self._count):
                thread = threading.Thread(target=self._work, name=f"{self._name}-{number}", daemon=True)
                self._threads.append(thread)
                thread.start()
        self._jobs.put(job)

    def _work(self):
        while True:
            self._jobs.get()()

    def finish(self, timeout):
        """Wait for everything already added. False if time ran out."""
        if not self._threads:
            return True
        done = threading.Event()
        self._jobs.put(done.set)  # only sound with one thread
        return done.wait(timeout)


_loads = _Workers(5, "load")
_parts = _Workers(4, "part")
_saves = _Workers(1, "save")


# Work and its callbacks usually refer to widgets, and GTK breaks if a widget is
# freed on another thread. So the main thread owns them here, and a worker lets
# go of its own reference before the main thread can drop the last one.
_jobs = {}
_numbers = itertools.count()


def run(work, done, failed):
    """Load something. Call from the main thread."""
    _start(_loads, work, done, failed)


def save(work, done, failed):
    """Change something. Call from the main thread."""
    _start(_saves, work, done, failed)


def _start(workers, work, done, failed):
    number = next(_numbers)
    _jobs[number] = (work, done, failed)
    workers.add(functools.partial(_attempt, number))


def _attempt(number):
    work = _jobs[number][0]
    try:
        outcome = (work(), None)
    except Exception as error:  # reported to the user by `failed`
        outcome = (None, error)
    del work
    GLib.idle_add(_finish, number, outcome)


def _finish(number, outcome):
    _work, done, failed = _jobs.pop(number)
    result, error = outcome
    if error is None:
        done(result)
    else:
        failed(error)
    return GLib.SOURCE_REMOVE


def together(works):
    """Do several loads at once and return their results in order. Not for the main thread."""
    answers = queue.SimpleQueue()
    waiting = dict(enumerate(works))

    def part(index):
        try:
            answer = (index, waiting.pop(index)(), None)
        except Exception as error:
            answer = (index, None, error)
        answers.put(answer)

    for index in range(len(works)):
        _parts.add(functools.partial(part, index))
    results = [None] * len(works)
    failure = None
    for _ in range(len(works)):
        index, value, error = answers.get()
        failure = failure or error
        results[index] = value
    if failure:
        raise failure
    return results


def keep_cleanup_here():
    """Collect garbage on the main thread only, for the same reason."""
    gc.disable()

    def collect():
        gc.collect(1 if next(rounds) % 6 else 2)
        return GLib.SOURCE_CONTINUE

    rounds = itertools.count(1)
    GLib.timeout_add_seconds(10, collect, priority=GLib.PRIORITY_LOW)


def shutdown():
    return _saves.finish(QUIT_WAIT_SECONDS)


def explain(error):
    """Describe a failure in words."""
    if isinstance(error, Offline):
        return "Couldn’t reach Fizzy, so that may not have been saved."
    if isinstance(error, ApiError):
        return str(error)
    return "Something went wrong. Please try again."
