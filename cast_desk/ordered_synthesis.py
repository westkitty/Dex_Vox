"""Fixture-proven sentence scheduling, deliberately not enabled in Live Talk.

A consumer can use the first completed in-order sentence while input is still
arriving. At most two renderers and four not-yet-consumed jobs are admitted.
Production integration still requires real engine concurrency/cancellation
proof; this helper does not change existing voice bindings or playback.
"""
from collections import deque
from dataclasses import dataclass
from threading import Condition, Event, Lock, Thread
from time import monotonic

from .studio import Problem, audio_info

POLL = .025  # External events cannot signal our condition directly.
MAX_LOOKAHEAD = 4
MAX_SENTENCES = 16
MAX_LINE = 700
SOURCE_ERROR = "Sentence input stopped. Later audio was withheld."
RENDER_ERROR = "Sentence synthesis failed. Later audio was withheld."


class _Stop:
    """Local cancellation layered on an optional caller's stop token."""
    def __init__(self, parent=None):
        self._event = Event()
        self._parent = parent

    def is_set(self):
        return self._event.is_set() or (self._parent is not None and self._parent.is_set())

    def wait(self, timeout=None):
        end = None if timeout is None else monotonic() + max(0, timeout)
        while not self.is_set():
            delay = POLL if end is None else min(POLL, end - monotonic())
            if delay <= 0:
                break
            self._event.wait(delay)
        return self.is_set()

    def _cancel(self):
        self._event.set()


@dataclass(frozen=True, slots=True)
class SynthesizedSentence:
    index: int
    sentence: str
    wav: bytes


class OrderedSynthesis:
    """Shared capacity for successive replies on a proven concurrent engine.

    Callbacks get a cancellation token exposing is_set() and wait(timeout).
    The returned iterator has a single consumer. Stop reading with the reply context manager or close(); that never blocks
    on engine work. A noncooperative callback can delay a *new* reply but not
    cancellation, and cannot cause additional workers to be created.
    """
    def __init__(self, *, workers=2, lookahead=3, max_sentences=5):
        if (any(type(value) is not int for value in (workers, lookahead, max_sentences))
                or not 1 <= workers <= 2 or not workers <= lookahead <= MAX_LOOKAHEAD
                or not 1 <= max_sentences <= MAX_SENTENCES):
            raise Problem("Choose 1–2 renderers, 1–4 lookahead slots and 1–16 sentences.")
        self._workers, self._lookahead, self._max_sentences = workers, lookahead, max_sentences
        self._lock = Lock()
        self._active = None

    def start(self, sentence_source, render, *, stop=None):
        """Start one reply. sentence_source(stop) returns an iterable of strings."""
        if not callable(sentence_source) or not callable(render):
            raise Problem("Supply a sentence source and a renderer.")
        with self._lock:
            if self._active is not None and not self._active._reclaimable():
                raise Problem("The previous synthesis reply is active or still draining.")
            reply = _Reply(self._workers, self._lookahead, self._max_sentences,
                           sentence_source, render, stop)
            self._active = reply
            reply._start()
            return reply


class _Reply:
    def __init__(self, workers, lookahead, limit, source, render, stop):
        self._cv = Condition()
        self._stop = _Stop(stop)
        self._source_stop = _Stop(self._stop)
        self._workers, self._lookahead, self._limit = workers, lookahead, limit
        self._source, self._render = source, render
        self._jobs = deque()
        self._ready = {}
        self._running = {}
        self._produced = self._consumed = 0
        self._threads = 0
        self._failure = None
        self._source_done = self._closed = False

    def _start(self):
        roles = [self._feed, *([self._work] * self._workers)]
        with self._cv:
            self._threads = len(roles)
        for index, run in enumerate(roles):
            try:
                Thread(target=self._thread, args=(run,), name="dex-ordered-synth", daemon=True).start()
            except RuntimeError as exc:
                with self._cv:
                    self._threads -= len(roles) - index
                    self._close_locked()
                raise Problem("Sentence synthesis workers could not be started.") from exc

    def _thread(self, run):
        try:
            run()
        finally:
            with self._cv:
                self._threads -= 1
                if not self._threads and self._stop.is_set():
                    self._close_locked()
                self._cv.notify_all()

    def _feed(self):
        iterator = None
        try:
            if self._source_stop.is_set():
                return
            iterator = iter(self._source(self._source_stop))
            while True:
                with self._cv:
                    self._cv.wait_for(lambda: self._source_stop.is_set() or self._produced >= self._limit
                                      or self._produced - self._consumed < self._lookahead, timeout=POLL)
                    if self._source_stop.is_set() or self._produced >= self._limit:
                        return
                    if self._produced - self._consumed >= self._lookahead:
                        continue
                # Never hold the reply lock across a potentially blocking model read.
                sentence = next(iterator)
                if not isinstance(sentence, str) or not 1 <= len(sentence) <= MAX_LINE or not sentence.strip():
                    raise ValueError("Invalid sentence")
                with self._cv:
                    if self._source_stop.is_set():
                        return
                    self._jobs.append((self._produced, sentence))
                    self._produced += 1
                    self._cv.notify_all()
        except StopIteration:
            pass
        except BaseException:
            # This is a worker, not the host thread. Even a callback abort
            # becomes a closed reply rather than leaving the reader waiting.
            with self._cv:
                if not self._source_stop.is_set():
                    self._fail_locked(self._produced, SOURCE_ERROR)
        finally:
            with self._cv:
                self._source_done = True
                self._cv.notify_all()
            if callable(getattr(iterator, "close", None)):
                try:
                    iterator.close()
                except Exception:
                    pass  # Cleanup cannot introduce a new output or expose input text.

    def _work(self):
        while True:
            with self._cv:
                self._cv.wait_for(lambda: self._stop.is_set() or self._source_done
                                  or self._failure is not None or self._jobs, timeout=POLL)
                if self._stop.is_set():
                    return
                if not self._jobs:
                    if self._source_done or self._failure is not None:
                        return
                    continue
                index, sentence = self._jobs.popleft()
                stop = _Stop(self._stop)
                self._running[index] = stop
            try:
                wav = self._render(sentence, stop) if not stop.is_set() else b""
                if not stop.is_set():
                    audio_info(wav)
            except BaseException:
                with self._cv:
                    if not stop.is_set():
                        self._fail_locked(index, RENDER_ERROR)
            else:
                with self._cv:
                    if not stop.is_set():
                        self._ready[index] = SynthesizedSentence(index, sentence, wav)
                        self._cv.notify_all()
            finally:
                with self._cv:
                    self._running.pop(index, None)

    def _fail_locked(self, index, detail):
        if self._failure is not None and self._failure[0] <= index:
            return
        self._failure = index, detail
        self._source_stop._cancel()
        self._jobs = deque(row for row in self._jobs if row[0] < index)
        self._ready = {i: row for i, row in self._ready.items() if i < index}
        for i, stop in self._running.items():
            if i > index:
                stop._cancel()
        self._cv.notify_all()

    def _close_locked(self):
        self._closed = True
        self._stop._cancel()
        self._jobs.clear()
        self._ready.clear()
        self._cv.notify_all()

    def close(self):
        with self._cv:
            self._close_locked()

    def wait_drained(self, timeout):
        with self._cv:
            return self._cv.wait_for(lambda: self._threads == 0, timeout=max(0, timeout))

    def _reclaimable(self):
        with self._cv:
            return self._closed and not self._threads

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def __iter__(self):
        return self

    def __next__(self):
        with self._cv:
            while not self._closed and not self._stop.is_set():
                if self._failure is not None and self._failure[0] == self._consumed:
                    self._close_locked()
                    raise Problem(self._failure[1])
                row = self._ready.pop(self._consumed, None)
                if row is not None:
                    self._consumed += 1
                    self._cv.notify_all()
                    return row
                if self._source_done and self._produced == self._consumed:
                    break
                self._cv.wait(POLL)
            self._close_locked()
            raise StopIteration
