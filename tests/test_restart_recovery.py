import tempfile
import unittest
from cast_desk.studio import Studio, Problem, canonical_wav
from cast_desk.shelf import Shelf
from test_voice_shelf import DexFixture

class RestartRecovery(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.audio=canonical_wav(b"\x11\x01"*3000)

    def interrupt(self,s,job="known-job"):
        with s.connect() as db:
            db.execute("UPDATE job SET status='running' WHERE id=?",(job,))
        s.recover()

    def test_restart_preserves_take_and_exact_retry_is_idempotent(self):
        studio=Studio(self.tmp.name,renderer=lambda *_:self.audio,test_voices=True)
        first=studio.import_take("2","Existing fixture take.",self.audio)
        studio.start("2","Only retry these words.","known-job",first)
        self.interrupt(studio)
        self.assertEqual(studio.wav(first),self.audio)
        self.assertEqual([x["id"] for x in studio.interrupted_renders("the-empty-box")],["known-job"])
        new=studio.retry_interrupted("known-job")
        self.assertEqual(studio.retry_interrupted("known-job"),new)
        self.assertEqual(studio.pending(),[new["id"]])
        self.assertEqual(studio.run(new["id"])["status"],"complete")
        self.assertEqual(studio.wav(first),self.audio)
        self.assertEqual(studio.interrupted_renders("the-empty-box"),[])

    def test_retry_fails_closed_when_selected_take_or_voice_changed(self):
        studio=Studio(self.tmp.name)
        fixture=DexFixture()
        studio.shelf=Shelf(studio,31337,request=fixture)
        studio.shelf.bind("codec","ready-voice","a"*16,True)
        studio.start("2","Exact original.","known-job",None)
        self.interrupt(studio)
        fixture.profiles["ready-voice"]["fingerprint"]="b"*16
        studio.shelf.bind("codec","ready-voice","b"*16,True)
        with self.assertRaisesRegex(Problem,"voice changed"):
            studio.retry_interrupted("known-job")
        fixture.profiles["ready-voice"]["fingerprint"]="a"*16
        studio.shelf.bind("codec","ready-voice","a"*16,True)
        studio.import_take("2","An intervening edit.",self.audio)
        with self.assertRaisesRegex(Problem,"Selected take changed"):
            studio.retry_interrupted("known-job")
        self.assertEqual(studio.pending(),[])

if __name__=="__main__": unittest.main()
