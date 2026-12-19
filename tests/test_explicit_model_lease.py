"""Model admission uses the observed broker lease without changing owner settings."""
from datetime import UTC,datetime,timedelta
import unittest
from unittest.mock import Mock
from cast_desk.live import LiveBackend,LiveDesk
from cast_desk.studio import Problem

MODEL='fixture:latest'
DIGEST='a'*64
class ExplicitLeaseTest(unittest.TestCase):
    def setUp(self):
        self.reply={"name":MODEL,"model":MODEL,"digest":DIGEST,"context_length":2048}
        self.gen=0
        self.resident=False
        self.b=LiveBackend(Mock(),MODEL,None)
        def ollama(path,*args,**kwargs):
            if path=="/api/tags":return {"models":[{"name":MODEL,"digest":DIGEST}]}
            if path=="/api/show":return {"capabilities":["completion"]}
            if path=="/api/ps":return {"models":[self.reply] if self.resident else []}
            if path=="/api/generate":self.gen+=1;self.resident=True;return {}
            self.fail(path)
        self.b.ollama=Mock(side_effect=ollama)
        self.d=LiveDesk(self.b,synthetic=True);self.addCleanup(self.d.shutdown)

    def expiry(self,seconds):
        self.reply["expires_at"]=(datetime.now(UTC)+timedelta(seconds=seconds)).isoformat()

    def test_short_explicit_lease_not_replaced_with_optimistic_90_seconds(self):
        self.expiry(24)
        r=self.d.prepare_model(MODEL,inference_preset='quick')
        self.assertTrue(21 <= r['idle_seconds'] <= 24, r)
        self.assertEqual(r["inference_options"]["num_predict"],56)
        self.assertEqual(self.gen,1)

    def test_expired_or_unparseable_report_never_marks_ready(self):
        for value in ('not-a-date','2001-01-01T00:00:00+00:00','2031-01-01T00:00:00'):
            with self.subTest(value=value):
                self.resident=False
                self.reply["expires_at"]=value
                with self.assertRaisesRegex(Problem,"did not confirm a warm model"):
                    self.d.prepare_model(MODEL)
                self.assertFalse(self.b.loaded(MODEL,DIGEST))
                self.assertEqual(self.d.release_occupancy()["model_preparations"],0)

    def test_legacy_row_without_expiry_remains_compatible(self):
        self.assertEqual(self.d.prepare_model(MODEL)['idle_seconds'],90)
        self.assertEqual(self.gen,1)
