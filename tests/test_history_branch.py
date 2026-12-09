import tempfile
from threading import Event
import time
import unittest

from cast_desk.live import LiveSession
from cast_desk.profiles import ProfileStore
from cast_desk.studio import Problem


class Engine:
    def __init__(self):
        self.history=[]
        self.delayed=None

    def generate(self, messages, stop):
        self.history.append(messages)
        if self.delayed:
            self.delayed.set()
            stop.wait(3)
        yield f"Reply {len(self.history)}."

    @staticmethod
    def hear(*_):
        raise AssertionError("Text branches do not use the microphone.")

    @staticmethod
    def say(*_):
        raise AssertionError("Text branches do not synthesize audio.")


class HistoryBranchTest(unittest.TestCase):
    def setUp(self):
        self.engine=Engine()
        self.session=LiveSession("codec",self.engine,text_only=True,synthetic=True)
        self.addCleanup(self.session.close)
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.profiles=ProfileStore(folder.name)
        self.cursor=0

    def submit(self,text):
        # Unit clock only: the transport integration fixture uses real timing.
        self.session.last_turn_mono=None
        return self.session.submit_text(text)["turn"]

    def delivered(self, turn):
        until=time.monotonic()+2
        while time.monotonic()<until:
            snapshot=self.session.poll(self.cursor,.04)
            self.cursor=snapshot["cursor"]
            for event in snapshot["events"]:
                if event["turn"]==turn and event["type"]=="transcript":
                    return event["reply"]
        self.fail("No reply returned before deadline.")

    def branch(self):
        self.delivered(self.submit("Prior cue."))
        latest=self.submit("Branch this cue.")
        self.delivered(latest)
        alternate=self.session.request_text_alternate(latest)["turn"]
        return latest,alternate

    def test_chosen_reply_alone_persists_in_live_context_and_bookmark(self):
        original,alternative=self.branch()
        self.assertEqual(self.delivered(alternative),"Reply 3.")
        self.assertEqual(self.engine.history[1],self.engine.history[2])
        with self.assertRaisesRegex(Problem,"Choose a reply"):
            self.session.submit_text("Don't advance.")
        for turn in (original,alternative):
            with self.assertRaisesRegex(Problem,"Choose a reply"):
                self.session.save_bookmark(self.profiles,"Pending",turn)
        self.assertEqual(self.session.choose_text_alternate(alternative,True),
                         {"kept":True,"bookmark_turn":alternative})
        with self.assertRaises(Problem):
            self.session.choose_text_alternate(alternative,False)
        with self.assertRaises(Problem):
            self.session.request_text_alternate(original)
        with self.assertRaises(Problem):
            self.session.save_bookmark(self.profiles,"Wrong original",original)
        self.assertEqual(self.profiles.bookmarks("codec"),[])
        saved=self.session.save_bookmark(self.profiles,"Chosen reply",alternative)
        self.assertEqual(saved["reply"],"Reply 3.")
        self.delivered(self.submit("Next cue."))
        self.assertEqual(self.engine.history[-1][1:],[
            {"role":"user","content":"Prior cue."},{"role":"assistant","content":"Reply 1."},
            {"role":"user","content":"Branch this cue."},{"role":"assistant","content":"Reply 3."},
            {"role":"user","content":"Next cue."}])

    def test_keep_original_does_not_carry_or_bookmark_alternative(self):
        original,alternative=self.branch()
        self.delivered(alternative)
        self.assertEqual(self.session.choose_text_alternate(alternative,False),
                         {"kept":False,"bookmark_turn":original})
        with self.assertRaises(Problem):
            self.session.save_bookmark(self.profiles,"Incorrect",alternative)
        self.delivered(self.submit("Next cue."))
        self.assertEqual(self.engine.history[-1][-2],{"role":"assistant","content":"Reply 2."})
        self.assertNotIn("Reply 3.",str(self.engine.history[-1]))

    def test_cancel_stale_reply_cannot_change_context(self):
        original=self.submit("Cancelable.")
        self.delivered(original)
        started=Event()
        self.engine.delayed=started
        alternative=self.session.request_text_alternate(original)["turn"]
        self.assertTrue(started.wait(1))
        with self.assertRaises(Problem):
            self.session.choose_text_alternate(alternative,True)
        self.assertGreater(self.session.cancel_text_alternate(original)["turn"],alternative)
        self.session.future.result(timeout=1)
        self.engine.delayed=None
        self.delivered(self.submit("After cancel."))
        self.assertEqual(self.engine.history[-1][-2],{"role":"assistant","content":"Reply 1."})

    def test_close_forgets_pending_branch_and_rejects_actions(self):
        original,alternative=self.branch()
        self.delivered(alternative)
        self.session.close()
        self.assertIsNone(self.session._text_branch)
        self.assertFalse(self.session.heard)
        self.assertFalse(self.session.poll(self.cursor,.02)["events"])
        with self.assertRaises(Problem):
            self.session.choose_text_alternate(alternative,True)
        with self.assertRaises(Problem):
            self.session.request_text_alternate(original)
