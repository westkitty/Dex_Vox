"""Private synthetic process pipes, never audio hardware or a local model."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import select
import signal
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic
import unittest
from unittest.mock import patch

from scripts import prefix_asr_worker as worker


_CHILD = r"""
import json, os, signal, sys, threading
mode=sys.argv[-1]
if mode == "stall_input":
    signal.signal(signal.SIGTERM,signal.SIG_IGN)
    os.write(int(os.environ["FIXTURE_READY"]),b"R")
    threading.Event().wait(15)
    raise SystemExit(1)
header=json.loads(sys.stdin.buffer.readline())
pcm=sys.stdin.buffer.read()
assert os.getpid()==os.getpgrp() and header["pcm_bytes"]==len(pcm)
assert pcm==b"\x01\x02"*(len(pcm)//2)
if mode == "flood":
    os.write(1,b"x"*8000)
elif mode == "bad":
    print('{"text":"private error text","text":"duplicate"}',flush=True)
elif mode == "badexit":
    print('{"text":"must never be published"}',flush=True)
    raise SystemExit(2)
elif mode == "stubborn":
    signal.signal(signal.SIGTERM,signal.SIG_IGN)
    if os.fork() == 0:
        os.write(int(os.environ["FIXTURE_READY"]),b"R")
        threading.Event().wait(15)
        raise SystemExit(1)
    print('{"text":"stale result"}',flush=True)
    threading.Event().wait(15)
else:
    sys.stderr.write("private fixture diagnostic")
    print(json.dumps({"text": str(len(pcm)//32) + " ms · fixture"},ensure_ascii=False),flush=True)
"""


class PrefixWorkerTests(unittest.TestCase):
    @staticmethod
    def pcm(ms):
        return b"\x01\x02"*(16*ms)

    def candidate(self, mode="normal", *, spawn=subprocess.Popen, timeout=2.5):
        return worker.PrefixWorker(
            (sys.executable,"-I","-S","-c",_CHILD,mode),
            {"pin":"synthetic-only"},spawn=spawn,timeout=timeout,
        )

    def test_exact_three_sizes_through_owned_pipes_and_main_process_reaped(self):
        children=[]
        def spawn(*args,**kwargs):
            self.assertTrue(kwargs["start_new_session"])
            self.assertTrue(kwargs["close_fds"])
            self.assertEqual(kwargs["stderr"],subprocess.DEVNULL)
            child=subprocess.Popen(*args,**kwargs)
            children.append(child)
            return child
        adapter=self.candidate(spawn=spawn)
        for ms in (1500,2500,3500):
            self.assertEqual(adapter.recognize(self.pcm(ms),Event()),f"{ms} ms · fixture")
        self.assertTrue(all(child.returncode==0 for child in children))
        self.assertTrue(all(child.stdin.closed and child.stdout.closed for child in children))

    def test_bounds_and_prestop_never_spawn(self):
        adapter=self.candidate(spawn=lambda *_a,**_kw:self.fail("must not spawn"))
        stop=Event()
        stop.set()
        self.assertEqual(adapter.recognize(self.pcm(1500),stop),"")
        for bad in (bytes(2),bytes(48001),self.pcm(4000),bytearray(self.pcm(1500))):
            with self.assertRaises(worker.PrefixWorkerError):
                adapter.recognize(bad,Event())

    def test_real_cancel_during_inference_discards_and_reaps_before_next_prefix(self):
        for mode in ("stubborn","stall_input"):
            with self.subTest(mode=mode):
                self._cancel_and_restart(mode)

    def _cancel_and_restart(self, mode):
        read_fd,write_fd=os.pipe()
        processes=[]
        def spawn(argv,**kwargs):
            kwargs["env"]["FIXTURE_READY"]=str(write_fd)
            kwargs["pass_fds"]=(write_fd,)
            if processes:
                argv=(*argv[:-1],"normal")  # Same adapter, but only the first generation stalls.
            child=subprocess.Popen(argv,**kwargs)
            processes.append(child)
            return child
        adapter=self.candidate(mode,spawn=spawn)
        stop=Event()
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending=pool.submit(adapter.recognize,self.pcm(3500),stop)
                try:
                    self.assertTrue(select.select([read_fd],[],[],2)[0])
                    self.assertEqual(os.read(read_fd,1),b"R")
                    self.assertEqual(adapter.recognize(self.pcm(1500),Event()),"","no overlapping process")
                    t=monotonic()
                    with patch.object(worker.os,"killpg",wraps=os.killpg) as signal_group:
                        stop.set()
                        self.assertEqual(pending.result(timeout=2),"")
                    self.assertLess(monotonic()-t,1.2)
                    ids={call.args[0] for call in signal_group.call_args_list}
                    self.assertEqual(ids,{processes[0].pid})
                    self.assertEqual(processes[0].returncode,-signal.SIGKILL)
                    self.assertTrue(processes[0].stdin.closed and processes[0].stdout.closed)
                finally:
                    stop.set()
            self.assertEqual(adapter.recognize(self.pcm(2500),Event()),"2500 ms · fixture")
            self.assertEqual(len(processes),2)
        finally:
            os.close(read_fd)
            os.close(write_fd)

    def test_private_malformed_overlong_and_nonzero_result_never_return(self):
        for mode in ("bad","flood","badexit"):
            with self.subTest(mode=mode),self.assertRaises(worker.PrefixWorkerError) as outcome:
                self.candidate(mode).recognize(self.pcm(1500),Event())
            self.assertNotIn("private",str(outcome.exception))
            self.assertNotIn("must never",str(outcome.exception))

    def test_disallowed_native_host_cannot_evaluate_untrusted_paths_or_spawn(self):
        touched=[]
        class Untouchable:
            def __fspath__(self):
                touched.append(True)
                raise AssertionError("path must not be touched")
        with patch.object(worker.lab.platform,"system",return_value="Linux"), \
             patch.object(worker.subprocess,"Popen") as spawn:
            with self.assertRaises(worker.PrefixWorkerError):
                worker.native_prefix_recognizer(Untouchable(),config_sha256="x",weights_sha256="y")
            spawn.assert_not_called()
        self.assertEqual(touched,[])

    def test_unowned_group_never_signaled_and_rejected_adapter_is_poisoned(self):
        children=[]
        def spawn(*args,**kwargs):
            child=subprocess.Popen(*args,**kwargs)
            children.append(child)
            return child
        adapter=self.candidate(spawn=spawn)
        with patch.object(worker.os,"getpgid",return_value=os.getpgrp()), \
             patch.object(worker.os,"killpg",wraps=os.killpg) as kill_group:
            with self.assertRaisesRegex(worker.PrefixWorkerError,"cleanup could not be verified"):
                adapter.recognize(self.pcm(1500),Event())
            with self.assertRaises(worker.PrefixWorkerError):
                adapter.recognize(self.pcm(2500),Event())
            kill_group.assert_not_called()
        self.assertEqual(len(children),1)
        self.assertIsNotNone(children[0].returncode)

    def test_regular_model_pins_and_exact_installed_launcher_fail_closed(self):
        with TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            model=root/"model"
            model.mkdir()
            config,weights=b"fixture config",b"fixture weight"
            (model/"config.json").write_bytes(config)
            (model/"weights.npz").write_bytes(weights)
            launch=root/"installed-python"
            launch.symlink_to(Path(sys.executable).resolve())
            helper=root/"synthetic-seatbelt"
            helper.write_bytes(b"not executed")

            with patch.object(worker.lab,"_require_seatbelt"),patch.object(worker.lab,"SEATBELT",helper), \
                 patch.object(worker.sys,"executable",str(launch)),patch.object(worker,"PrefixWorker") as init:
                recognize=worker.native_prefix_recognizer(model,config_sha256=sha256(config).hexdigest(),
                                                          weights_sha256=sha256(weights).hexdigest())
                self.assertEqual(init.call_args.args[0][3],str(launch))
                fn=init.call_args.kwargs["validate"]
                fn()
                with self.assertRaisesRegex(worker.PrefixWorkerError,"not the admitted"):
                    recognize(self.pcm(1500),model/"weights.npz",Event())
                init.return_value.recognize.assert_not_called()
                launch.unlink()
                launch.symlink_to(helper)
                with self.assertRaisesRegex(worker.PrefixWorkerError,"launcher changed"):
                    fn()

                (model/"weights.npz").rename(root/"opaque-blob")
                (model/"weights.npz").symlink_to(root/"opaque-blob")
                with self.assertRaisesRegex(worker.PrefixWorkerError,"pinned local model"):
                    worker.native_prefix_recognizer(model,config_sha256=sha256(config).hexdigest(),
                                                    weights_sha256=sha256(weights).hexdigest())
                self.assertEqual(init.call_count,1)


if __name__=="__main__":
    unittest.main()
