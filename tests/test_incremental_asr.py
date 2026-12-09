"""Opaque PCM markers with no audio/model/network dependency."""
from dataclasses import replace
from threading import Event, Thread
import unittest

from cast_desk.incremental_asr import FRAME_BYTES, MAX_TURN_FRAMES, PrefixASR
from cast_desk.live_captions import CaptionReducer


FRAME=b"\x01\x00"*320


class PrefixASRTests(unittest.TestCase):
    def setUp(self):
        self.asr=PrefixASR()
        self.captions=CaptionReducer()
        self.ticket=self.captions.begin("event", "dexgpt", 1)
        self.asr.begin(self.ticket)

    def offer(self, frames, ticket=None):
        for _ in range(frames):
            self.assertTrue(self.asr.append(ticket or self.ticket, FRAME))

    def test_exact_prefixes_coalesce_and_final_always_decodes_afresh(self):
        lengths=[]
        def decode(pcm, stop):
            self.assertFalse(stop.is_set())
            self.assertEqual(pcm, FRAME*(len(pcm)//FRAME_BYTES))
            lengths.append(len(pcm)//FRAME_BYTES)
            return ["Tentative", "Still tentative", "The complete line."][len(lengths)-1]
        self.offer(74)
        self.assertFalse(self.asr.run_next(decode))
        self.offer(1)
        self.assertTrue(self.asr.run_next(decode))
        first=self.asr.read(self.ticket).draft
        self.assertEqual((first.stage,first.sequence,first.text),("partial",1,"Tentative"))
        self.assertTrue(self.captions.update(first.ticket,first.sequence,first.stage,first.text))
        self.assertIsNone(self.captions.confirm_final(first.ticket,first.sequence))
        self.offer(100)
        self.assertTrue(self.asr.run_next(decode))
        self.assertFalse(self.asr.run_next(decode))
        self.assertTrue(self.asr.finish(self.ticket))
        self.assertIsNone(self.asr.read(self.ticket).draft)
        self.assertTrue(self.asr.run_next(decode))
        self.assertFalse(self.asr.run_next(decode))
        self.assertEqual(lengths,[75,175,175])
        state=self.asr.read(self.ticket)
        self.assertEqual(state.phase,"final-ready")
        final=state.draft
        self.assertEqual((final.stage,final.sequence,final.text),("final",3,"The complete line."))
        self.assertTrue(self.captions.update(final.ticket,final.sequence,final.stage,final.text))
        self.assertEqual(self.captions.confirm_final(final.ticket,final.sequence),"The complete line.")

    def test_newer_prefix_drops_a_late_older_draft(self):
        entered,released=Event(),Event()
        self.offer(75)
        def decode(_pcm,_stop):
            entered.set()
            released.wait(2)
            return "obsolete partial"
        worker=Thread(target=self.asr.run_next,args=(decode,))
        worker.start()
        try:
            self.assertTrue(entered.wait(2))
            self.offer(50)
            self.assertFalse(self.asr.run_next(lambda *_:"not concurrent"))
        finally:
            released.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertIsNone(self.asr.read(self.ticket).draft)
        self.assertTrue(self.asr.run_next(lambda pcm,_:f"Current {len(pcm)//FRAME_BYTES}."))
        self.assertEqual(self.asr.read(self.ticket).draft.text,"Current 125.")

    def test_finish_signals_stop_without_clearing_active_worker(self):
        entered,released=Event(),Event()
        stops=[]
        self.offer(75)
        def decode(_pcm,stop):
            stops.append(stop)
            entered.set()
            released.wait(2)
            return "must not publish"
        worker=Thread(target=self.asr.run_next,args=(decode,))
        worker.start()
        try:
            self.assertTrue(entered.wait(2))
            self.offer(30)
            self.assertTrue(self.asr.finish(self.ticket))
            self.assertTrue(stops[0].is_set())
            self.assertEqual(self.asr.read(self.ticket).phase,"final-pending")
            self.assertFalse(self.asr.run_next(lambda *_:"still busy"))
            self.assertFalse(self.asr.append(self.ticket, FRAME))
        finally:
            released.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertIsNone(self.asr.read(self.ticket).draft)
        self.assertTrue(self.asr.run_next(lambda pcm,_:f"Final {len(pcm)//FRAME_BYTES}."))
        self.assertEqual(self.asr.read(self.ticket).draft.text,"Final 105.")

    def test_cancel_and_handoff_drop_old_results_and_hold_worker_slot(self):
        entered,released=Event(),Event()
        stops=[]
        self.offer(75)
        def decode(_pcm,stop):
            stops.append(stop)
            entered.set()
            released.wait(2)
            return "wrong capture"
        worker=Thread(target=self.asr.run_next,args=(decode,))
        worker.start()
        try:
            self.assertTrue(entered.wait(2))
            self.assertTrue(self.asr.cancel(self.ticket))
            self.assertTrue(stops[0].is_set())
            self.assertIsNone(self.asr.read(self.ticket))
            new=self.captions.begin("event", "tiger", 2)
            self.asr.begin(new)
            self.offer(75,new)
            self.assertFalse(self.asr.run_next(lambda *_:"must wait for drain"))
            self.assertFalse(self.asr.finish(self.ticket))
            self.assertFalse(self.asr.append(self.ticket,FRAME))
            with self.assertRaises(ValueError):
                self.asr.begin(self.ticket)
        finally:
            released.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertIsNone(self.asr.read(self.ticket))
        self.assertIsNone(self.asr.read(new).draft)
        self.assertTrue(self.asr.run_next(lambda *_:"right capture"))
        self.assertEqual(self.asr.read(new).draft.ticket,new)

    def test_all_three_speculative_attempts_are_bounded_even_on_failure(self):
        claims=[]
        def decode(pcm,_):
            frames=len(pcm)//FRAME_BYTES
            claims.append(frames)
            if frames==75:
                raise RuntimeError("unretained provisional error")
            return f"draft {frames}"
        self.offer(75)
        self.assertTrue(self.asr.run_next(decode))
        self.assertIsNone(self.asr.read(self.ticket).draft)
        for _ in range(2):
            self.offer(50)
            self.assertTrue(self.asr.run_next(decode))
        self.offer(25)
        self.assertFalse(self.asr.run_next(decode))
        self.assertEqual(claims,[75,125,175])
        self.assertTrue(self.asr.finish(self.ticket))
        self.assertTrue(self.asr.run_next(decode))
        self.assertEqual(claims,[75,125,175,200])
        self.assertEqual(self.asr.read(self.ticket).draft.text,"draft 200")
        self.assertNotIn("draft 200",repr(self.asr.read(self.ticket)))

    def test_direct_handoff_suppresses_an_uncooperative_late_final(self):
        entered,released=Event(),Event()
        stops=[]
        self.offer(10)
        self.assertTrue(self.asr.finish(self.ticket))
        def decode(_pcm,stop):
            stops.append(stop)
            entered.set()
            released.wait(2)
            return "late final of the wrong person"
        worker=Thread(target=self.asr.run_next,args=(decode,))
        worker.start()
        try:
            self.assertTrue(entered.wait(2))
            new=self.captions.begin("event","tiger",2)
            self.asr.begin(new)
            self.assertTrue(stops[0].is_set())
            self.offer(75,new)
            self.assertFalse(self.asr.run_next(lambda *_:"not concurrent"))
        finally:
            released.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertIsNone(self.asr.read(self.ticket))
        self.assertIsNone(self.asr.read(new).draft)
        self.assertTrue(self.asr.run_next(lambda *_:"fresh scope"))
        self.assertEqual(self.asr.read(new).draft.text,"fresh scope")

    def test_bool_cannot_alias_a_real_integer_capture_scope(self):
        for invalid in [replace(self.ticket,epoch=True),replace(self.ticket,turn=True)]:
            self.assertIsNone(self.asr.read(invalid))
            self.assertFalse(self.asr.cancel(invalid))
        self.assertEqual(self.asr.read(self.ticket).phase,"collecting")

    def test_bounds_silence_and_untrusted_decoder_errors(self):
        with self.assertRaises(ValueError):
            self.asr.append(self.ticket,b"\0")
        with self.assertRaises(ValueError):
            self.asr.append(self.ticket,bytearray(FRAME))
        self.offer(MAX_TURN_FRAMES)
        self.assertFalse(self.asr.append(self.ticket,FRAME))
        self.assertTrue(self.asr.finish(self.ticket))
        def decode(pcm,_):
            if len(pcm)!=MAX_TURN_FRAMES*FRAME_BYTES:
                return "would expose an unbounded request"
            raise RuntimeError("unretained model diagnostics")
        self.assertTrue(self.asr.run_next(decode))
        self.assertEqual(self.asr.read(self.ticket).phase,"final-failed")
        self.assertIsNone(self.asr.read(self.ticket).draft)
        self.assertFalse(self.asr.run_next(decode))
        for result,phase in [("  ","final-empty"),("\x00","final-failed"),("a"*701,"final-failed"),(None,"final-failed")]:
            ticket=self.captions.begin("event","dexgpt",2)
            self.asr.begin(ticket)
            self.offer(1,ticket)
            self.assertTrue(self.asr.finish(ticket))
            self.assertTrue(self.asr.run_next(lambda *_:result))
            self.assertEqual(self.asr.read(ticket).phase,phase)
            self.assertIsNone(self.asr.read(ticket).draft)
        empty=self.captions.begin("event","dexgpt",3)
        self.asr.begin(empty)
        self.assertTrue(self.asr.finish(empty))
        self.assertFalse(self.asr.run_next(decode))
        self.assertEqual(self.asr.read(empty).phase,"final-empty")


if __name__=="__main__":
    unittest.main()
