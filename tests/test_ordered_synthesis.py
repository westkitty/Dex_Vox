import unittest
from threading import Event, Lock, Thread

from cast_desk.ordered_synthesis import OrderedSynthesis
from cast_desk.studio import Problem, canonical_wav


def audio(index):
    return canonical_wav(bytes((index, 0)) * 240)


class OrderedSynthesisTest(unittest.TestCase):
    def test_later_audio_can_finish_first_but_only_earlier_audio_is_delivered_first(self):
        desk = OrderedSynthesis(workers=2, lookahead=3)
        first_can_finish = Event()
        second_finished = Event()

        def render(sentence, stop):
            if sentence == "first":
                if not first_can_finish.wait(2):
                    raise RuntimeError("fixture stalled")
                return audio(1)
            second_finished.set()
            return audio(2)

        with desk.start(lambda _stop: iter(("first", "second")), render) as reply:
            self.assertTrue(second_finished.wait(1))
            first_can_finish.set()
            self.assertEqual([(row.index, row.sentence, row.wav) for row in reply],
                             [(0, "first", audio(1)), (1, "second", audio(2))])
        self.assertTrue(reply.wait_drained(1))

    def test_first_wav_does_not_wait_for_next_model_sentence(self):
        desk = OrderedSynthesis()
        waiting_for_second = Event()

        def source(stop):
            yield "available now"
            waiting_for_second.set()
            stop.wait(2)

        with desk.start(source, lambda _sentence, _stop: audio(1)) as reply:
            self.assertTrue(waiting_for_second.wait(1))
            self.assertEqual(next(reply).wav, audio(1))
        self.assertTrue(reply.wait_drained(1))

    def test_lookahead_bounds_source_pulls_and_worker_concurrency(self):
        desk = OrderedSynthesis(workers=2, lookahead=3, max_sentences=5)
        can_finish = Event()
        admitted = Event()
        lock = Lock()
        input_calls = []
        running = 0
        peak = 0

        def source(_stop):
            for index in range(10):
                with lock:
                    input_calls.append(index)
                    if len(input_calls) == 3:
                        admitted.set()
                yield str(index)

        def render(sentence, stop):
            nonlocal running, peak
            with lock:
                running += 1
                peak = max(peak, running)
            try:
                if not can_finish.wait(2):
                    raise RuntimeError("fixture stalled")
                return audio(int(sentence) + 1)
            finally:
                with lock:
                    running -= 1

        with desk.start(source, render) as reply:
            self.assertTrue(admitted.wait(1))
            with lock:
                self.assertEqual(input_calls, [0, 1, 2])
            can_finish.set()
            self.assertEqual([row.index for row in reply], list(range(5)))
        self.assertLessEqual(peak, 2)
        self.assertEqual(input_calls, list(range(5)))
        self.assertTrue(reply.wait_drained(1))

    def test_cancellation_unblocks_consumer_without_waiting_for_uncooperative_synthesis(self):
        desk = OrderedSynthesis()
        started, release, external, consumer_done = Event(), Event(), Event(), Event()

        def render(_sentence, _stop):
            started.set()
            release.wait(3)
            return audio(1)

        with desk.start(lambda _token: iter(("old",)), render, stop=external) as old:
            delivered = []

            def consume():
                delivered.extend(old)
                consumer_done.set()

            consumer = Thread(target=consume)
            consumer.start()
            try:
                self.assertTrue(started.wait(1))
                external.set()
                self.assertTrue(consumer_done.wait(.5))
                self.assertEqual(delivered, [])
                with self.assertRaisesRegex(Problem, "draining"):
                    desk.start(lambda _stop: iter(("new",)), render)
            finally:
                release.set()
                consumer.join(1)
        self.assertTrue(old.wait_drained(1))
        with desk.start(lambda _stop: iter(("new",)), lambda _sentence, _stop: audio(2)) as fresh:
            self.assertEqual([(row.sentence, row.wav) for row in fresh], [("new", audio(2))])
        self.assertTrue(fresh.wait_drained(1))

    def test_ordered_render_failure_never_releases_a_later_completed_sentence(self):
        desk = OrderedSynthesis(workers=2, lookahead=4)
        later_finished = Event()

        def render(sentence, stop):
            if sentence == "second":
                if not later_finished.wait(2):
                    raise RuntimeError("fixture stopped")
                raise RuntimeError("sensitive fixture failure")
            if sentence == "third":
                later_finished.set()
            return audio(1)

        with desk.start(lambda _stop: iter(("first", "second", "third")), render) as reply:
            self.assertEqual(next(reply).sentence, "first")
            with self.assertRaisesRegex(Problem, "^Sentence synthesis failed[.] Later audio was withheld[.]$"):
                next(reply)
            self.assertEqual(list(reply), [])
        self.assertTrue(reply.wait_drained(1))

    def test_source_failure_releases_earlier_audio_then_fails_without_private_details(self):
        def source(_stop):
            yield "one grounded sentence"
            raise RuntimeError("sensitive fixture source failure")

        with OrderedSynthesis().start(source, lambda _, __: audio(1)) as reply:
            self.assertEqual(next(reply).sentence, "one grounded sentence")
            with self.assertRaisesRegex(Problem, "^Sentence input stopped[.] Later audio was withheld[.]$"):
                next(reply)
        self.assertTrue(reply.wait_drained(1))

    def test_unusable_audio_or_excessive_input_is_refused_without_scheduling_audio(self):
        desk = OrderedSynthesis()
        with desk.start(lambda _stop: iter(("bounded",)), lambda _, __: b"not wav") as reply:
            with self.assertRaisesRegex(Problem, "Sentence synthesis failed"):
                next(reply)
        self.assertTrue(reply.wait_drained(1))
        with desk.start(lambda _stop: iter(("x" * 701,)), lambda _, __: self.fail("long sentence reached renderer")) as reply:
            with self.assertRaisesRegex(Problem, "Sentence input stopped"):
                next(reply)
        self.assertTrue(reply.wait_drained(1))

    def test_invalid_limits_never_start_workers(self):
        for kwargs in ({"workers": 3}, {"lookahead": 0}, {"workers": 2, "lookahead": 1},
                       {"lookahead": 5}, {"max_sentences": 17}):
            with self.subTest(kwargs=kwargs), self.assertRaises(Problem):
                OrderedSynthesis(**kwargs)
