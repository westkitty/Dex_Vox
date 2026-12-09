"""Owned fixture pipes only; no Mac, model weights, devices, or external I/O."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from io import BytesIO
import os
import select
import signal
import subprocess
import sys
from threading import Event
import unittest
from unittest.mock import Mock, patch

from scripts import resident_prefix_bench as lab


_SCRIPT = r"""
import os, signal, struct, sys, threading
mode=sys.argv[-1]
reader, writer=sys.stdin.buffer,sys.stdout.buffer
writer.write(b"DEXVOX-RESIDENT-FIXTURE-1\n")
writer.flush()
size,=struct.unpack(">I",reader.read(4))
body=reader.read(size)
ticket=body[1:17]
if mode=="stall":
    signal.signal(signal.SIGTERM,signal.SIG_IGN)
    os.write(int(os.environ["FIXTURE_ENTERED"]),b"R")
    threading.Event().wait(15)
elif mode=="oversize":
    writer.write(struct.pack(">I",999999999))
    writer.flush()
    threading.Event().wait(15)
elif mode=="stale-ticket":
    ticket=bytes([ticket[0]^1])+ticket[1:]
    result=ticket+b'{"text":"private sentinel should not escape"}'
    writer.write(struct.pack(">I",len(result))+result)
    writer.flush()
    threading.Event().wait(15)
"""


class ResidentPrefixLab(unittest.TestCase):
    def test_explicit_prepare_then_exact_serial_warm_preview_and_fresh_final(self):
        children=[]

        def record(*args,**kwargs):
            child=subprocess.Popen(*args,**kwargs)
            children.append(child)
            return child

        worker=lab.ResidentPrefixBench(spawn=record)
        self.addCleanup(worker.close)
        with self.assertRaisesRegex(lab.ResidentError,"Prepare"):
            worker.preview(bytes(48_000),Event())
        self.assertEqual(children,[])
        self.assertGreater(worker.prepare(),0)
        self.assertEqual(worker.prepare(),0.0)
        for size,duration in ((48_000,1500),(80_000,2500),(112_000,3500)):
            self.assertEqual(worker.preview(bytes(size),Event()).text,f"prefix:{duration}")
        final=worker.final(b"\x02\x00"*40_000,Event())
        self.assertEqual(final.text,"fresh-final:2500")
        self.assertGreaterEqual(final.decode_roundtrip_ms,0)
        self.assertEqual(len(children),1,"all four operations should reuse the same warm process")
        self.assertIsNone(children[0].returncode)
        worker.close()
        self.assertIsNotNone(children[0].returncode)
        self.assertTrue(children[0].stdin.closed and children[0].stdout.closed)

    def test_child_passes_exact_full_input_in_final_and_rejects_invalid_frames_before_decode(self):
        first, last = b"\x01"*48_000,b"\x02"*72_000
        one,two=b"1"*16,b"2"*16
        fixture=lab._frame(lab._PREVIEW+one+first)+lab._frame(lab._FINAL+two+last)
        outputs=BytesIO()
        spy=Mock(side_effect=lab._fixture_result)
        with patch.object(lab,"_fixture_result",spy):
            lab._serve_fixture(BytesIO(fixture+lab._PREAMBLE.pack(lab._MAX_BODY+1)),outputs)
        self.assertEqual([item.args for item in spy.call_args_list],
                         [(lab._PREVIEW,first),(lab._FINAL,last)])
        raw=outputs.getvalue()
        self.assertTrue(raw.startswith(lab._READY))
        self.assertIn(one+b'{"text":"prefix:1500"}',raw)
        self.assertIn(two+b'{"text":"fresh-final:2250"}',raw)

    def test_precancel_and_invalid_pcm_never_spawn(self):
        worker=lab.ResidentPrefixBench(spawn=Mock(side_effect=AssertionError("must not spawn")))
        self.addCleanup(worker.close)
        stop=Event()
        stop.set()
        self.assertIsNone(worker.prepare(stop))
        self.assertIsNone(worker.preview(bytes(48_000),stop))
        for action,size in ((worker.preview,47_999),(worker.final,3198),
                            (worker.final,lab._MAX_INPUT+2),(worker.final,3201)):
            with self.assertRaisesRegex(lab.ResidentError,"Invalid resident PCM"):
                action(bytes(size),Event())

    def test_cancel_invalidates_exact_worker_and_next_prepare_waits_for_reap(self):
        read_fd,write_fd=os.pipe()
        self.addCleanup(os.close,write_fd)
        self.addCleanup(os.close,read_fd)
        children=[]

        def spawn(args,**kwargs):
            if not children:
                kwargs["pass_fds"]=(write_fd,)
                kwargs["env"]["FIXTURE_ENTERED"]=str(write_fd)
                args=(sys.executable,"-I","-S","-B","-c",_SCRIPT,"stall")
            else:
                self.assertIsNotNone(children[0].returncode,"Replacement cannot overlap unreaped worker")
            proc=subprocess.Popen(args,**kwargs)
            children.append(proc)
            return proc

        worker=lab.ResidentPrefixBench(spawn=spawn)
        self.addCleanup(worker.close)
        worker.prepare()
        stop,cleaning,drain=Event(),Event(),Event()
        original=lab.isolated._OwnedChild.terminate

        def delay_cleanup(owner,trigger,started):
            if trigger=="cancel":
                cleaning.set()
                if not drain.wait(2):
                    raise AssertionError("fixture did not release cleanup")
            return original(owner,trigger,started)

        with patch.object(lab.isolated._OwnedChild,"terminate",delay_cleanup):
            with ThreadPoolExecutor(max_workers=1) as pool:
                reply=pool.submit(worker.preview,bytes(48_000),stop)
                try:
                    self.assertTrue(select.select([read_fd],[],[],2)[0])
                    self.assertEqual(os.read(read_fd,1),b"R")
                    stop.set()
                    self.assertTrue(cleaning.wait(2))
                    with self.assertRaisesRegex(lab.ResidentError,"already active"):
                        worker.prepare()
                    with self.assertRaisesRegex(lab.ResidentError,"already active"):
                        worker.final(bytes(80_000),Event())
                    self.assertEqual(len(children),1)
                finally:
                    stop.set()
                    drain.set()
                self.assertIsNone(reply.result(timeout=2))
        self.assertEqual(children[0].returncode,-signal.SIGKILL)
        self.assertTrue(children[0].stdout.closed)
        with self.assertRaisesRegex(lab.ResidentError,"Prepare"):
            worker.preview(bytes(48_000),Event())
        worker.prepare()
        self.assertEqual(worker.final(bytes(80_000),Event()).text,"fresh-final:2500")
        self.assertEqual(len(children),2)

    def test_invalid_or_stale_result_is_not_returned_or_reused(self):
        for mode in ("oversize","stale-ticket"):
            with self.subTest(mode=mode):
                children=[]
                def spawn(_args,**kwargs):
                    child=subprocess.Popen((sys.executable,"-I","-S","-B","-c",_SCRIPT,mode),**kwargs)
                    children.append(child)
                    return child
                worker=lab.ResidentPrefixBench(spawn=spawn)
                try:
                    worker.prepare()
                    with self.assertRaisesRegex(lab.ResidentError,"request did not complete") as failure:
                        worker.preview(bytes(48_000),Event())
                    self.assertNotIn("private",str(failure.exception))
                    self.assertIsNotNone(children[0].returncode)
                    with self.assertRaisesRegex(lab.ResidentError,"Prepare"):
                        worker.final(bytes(80_000),Event())
                    self.assertEqual(len(children),1)
                finally:
                    worker.close()

    def test_unverified_cleanup_poison_blocks_even_explicit_replacement(self):
        spawn=Mock(wraps=subprocess.Popen)
        worker=lab.ResidentPrefixBench(spawn=spawn)
        self.addCleanup(worker.close)
        worker.prepare()
        original=lab.isolated._OwnedChild.terminate

        def simulate_unverified(owner,trigger,started):
            # Actually clean up this synthetic process, then simulate a failed proof.
            return replace(original(owner,trigger,started),pipe_eof=False)

        with patch.object(lab.isolated._OwnedChild,"terminate",simulate_unverified):
            with self.assertRaisesRegex(lab.ResidentError,"cleanup could not be verified"):
                worker.close()
        with self.assertRaisesRegex(lab.ResidentError,"no longer available"):
            worker.prepare()
        spawn.assert_called_once()


if __name__ == "__main__":
    unittest.main()
