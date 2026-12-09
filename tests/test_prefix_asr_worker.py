"""Private synthetic process pipes, never audio hardware or a local model."""
from dataclasses import asdict
import errno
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
from unittest.mock import Mock, patch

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

    def test_simulated_cleanup_failure_closes_both_pipes_and_poison_reports_no_private_data(self):
        trace, reports = [], []
        proc = Mock(pid=54321, returncode=None)

        def wait(**_):
            trace.append("reap")
            proc.returncode=-signal.SIGKILL
            return proc.returncode

        proc.wait.side_effect=wait
        proc.stdin.close.side_effect=[OSError(errno.EBADF, "private fixture path"), None]
        proc.stdout.close.side_effect=lambda:trace.append("stdout_close")
        launch=Mock(return_value=proc)
        candidate=worker.PrefixWorker(("private launcher argument",),{"pin":"secret identifier"},
                                      spawn=launch,cleanup_observer=reports.append)

        def admitted(owned):
            owned.owned=True

        def emit(_owned,sig):
            trace.append("term" if sig==signal.SIGTERM else "kill")
            return "sent"

        def discard(owned,_):
            if trace[-1] == "reap":
                owned.eof=True
                return "eof"
            raise ValueError("private FD diagnostic")

        with patch.object(worker._OwnedChild,"admit",admitted), \
             patch.object(worker._OwnedChild,"exchange",side_effect=worker._Cancelled()), \
             patch.object(worker._OwnedChild,"_signal",emit), \
             patch.object(worker._OwnedChild,"_discard",discard):
            with self.assertRaisesRegex(worker.PrefixWorkerError,"cleanup could not be verified"):
                candidate.recognize(self.pcm(1500),Event())
            with self.assertRaisesRegex(worker.PrefixWorkerError,"did not complete"):
                candidate.recognize(self.pcm(1500),Event())

        launch.assert_called_once()
        self.assertEqual(trace,["term","kill","reap","stdout_close"])
        report,=reports
        self.assertEqual((report.trigger,report.sigterm,report.sigkill,report.grace_drain,
                          report.final_drain,report.exit_category),
                         ("cancel","sent","sent","failed","eof","killed"))
        self.assertTrue(report.owned_group and report.leader_reaped and report.pipe_eof)
        self.assertFalse(report.verified,"A cleaned-up child does not erase an earlier cleanup failure")
        self.assertEqual([(row.stage,row.category) for row in report.issues],
                         [("stdin_close","bad_descriptor"),("grace_drain","invalid_state")])
        contents=str(asdict(report))
        for private in ("54321","private","secret","launcher"):
            self.assertNotIn(private,contents)
        self.assertGreaterEqual(report.elapsed_ms,0)
        self.assertLessEqual(report.elapsed_ms,10000)

    def test_simulated_wait_error_and_signal_error_do_not_suppress_allowed_cleanup_attempts(self):
        trace=[]
        proc=Mock(pid=54321,returncode=None)
        owned=worker._OwnedChild(proc)
        owned.owned=True

        def issue(sig):
            trace.append(sig)
            if sig==signal.SIGKILL:
                raise PermissionError(errno.EPERM,"private process marker")
            return "no_process"

        def timed_wait(**_):
            trace.append("reap")
            raise subprocess.TimeoutExpired("private launcher",0.01)

        proc.wait.side_effect=timed_wait
        with patch.object(owned,"_signal",side_effect=issue), \
             patch.object(owned,"_discard",return_value="deadline") as drain:
            report=owned.terminate("cancel",monotonic())
        self.assertEqual(trace,[signal.SIGTERM,signal.SIGKILL,"reap"])
        drain.assert_called_once()
        self.assertEqual((report.sigterm,report.sigkill,report.grace_drain,report.final_drain),
                         ("no_process","failed","deadline","not_attempted"))
        self.assertFalse(report.leader_reaped or report.pipe_eof or report.verified)
        self.assertEqual([(x.stage,x.category) for x in report.issues],
                         [("sigkill","permission_denied"),("leader_reap","timeout")])

    def test_simulated_distinguishes_reaped_without_eof_and_ignores_observer_failure(self):
        for final in ("deadline","byte_limit","eof"):
            with self.subTest(final=final):
                proc=Mock(pid=54321,returncode=None)
                reports=[]

                def observer(report):
                    reports.append(report)
                    raise RuntimeError("fixture observer error")

                def waited(**_):
                    proc.returncode=-signal.SIGTERM
                    return proc.returncode

                proc.wait.side_effect=waited
                candidate=worker.PrefixWorker(("fixture launcher",),{},spawn=Mock(return_value=proc),
                                              cleanup_observer=observer)

                def admitted(owned):
                    owned.owned=True

                def drain(owned,_):
                    if proc.returncode is None:
                        return "deadline"
                    owned.eof=final=="eof"
                    return final

                with patch.object(worker._OwnedChild,"admit",admitted), \
                     patch.object(worker._OwnedChild,"exchange",side_effect=worker._Cancelled()), \
                     patch.object(worker._OwnedChild,"_signal",return_value="sent"), \
                     patch.object(worker._OwnedChild,"_discard",drain):
                    if final=="eof":
                        self.assertEqual(candidate.recognize(self.pcm(1500),Event()),"")
                    else:
                        with self.assertRaisesRegex(worker.PrefixWorkerError,"cleanup could not be verified"):
                            candidate.recognize(self.pcm(1500),Event())
                report,=reports
                self.assertTrue(report.leader_reaped)
                self.assertEqual(report.final_drain,final)
                self.assertEqual(report.verified,final=="eof")
                self.assertEqual(report.pipe_eof,final=="eof")
                if final!="eof":
                    self.assertEqual(report.issues,(worker.PrefixCleanupIssue("final_drain",final),))

    def test_native_process_creation_verification_uses_both_real_os_boundaries(self):
        denied=PermissionError(errno.EPERM,"the fixture permission denial")
        with patch.object(worker.os,"fork",side_effect=denied) as fork, \
             patch.object(worker.os,"posix_spawn",side_effect=denied) as spawn, \
             patch.object(worker.os,"waitpid") as reap:
            worker._prove_no_descendants()
            fork.assert_called_once_with()
            spawn.assert_called_once()
            self.assertEqual(spawn.call_args.args[:2],(
                worker.sys.executable,(worker.sys.executable,"-I","-S","-B","-c","pass"),
            ))
            reap.assert_not_called()
        with patch.object(worker.os,"fork",return_value=12340), \
             patch.object(worker.os,"posix_spawn") as spawn, \
             patch.object(worker.os,"waitpid") as reap:
            with self.assertRaisesRegex(worker.PrefixWorkerError,"fork denial"):
                worker._prove_no_descendants()
            reap.assert_called_once_with(12340,0)
            spawn.assert_not_called()
        for result in (OSError(errno.EAGAIN,"cannot classify this as denied"),12341):
            with patch.object(worker.os,"fork",side_effect=denied), \
                 patch.object(worker.os,"posix_spawn",
                              side_effect=result if isinstance(result,OSError) else None,
                              return_value=result), \
                 patch.object(worker.os,"waitpid") as reap:
                with self.assertRaisesRegex(worker.PrefixWorkerError,"spawn denial"):
                    worker._prove_no_descendants()
                if isinstance(result,OSError):
                    reap.assert_not_called()
                else:
                    reap.assert_called_once_with(12341,0)

    def test_native_receipt_is_exact_bounded_and_never_writes_audio(self):
        proc=Mock()
        proc.stdout.fileno.return_value=42
        for parts, accepted in (
            ([worker._NATIVE_ADMISSION[:4],worker._NATIVE_ADMISSION[4:]],True),
            ([b"configured but no actual proof"],False),
            ([worker._NATIVE_ADMISSION[:4],b""],False),
        ):
            with self.subTest(accepted=accepted, parts=parts):
                owned=worker._OwnedChild(proc)
                owned.owned=True
                with patch.object(worker.select,"select",return_value=([42],[],[])), \
                     patch.object(worker.os,"read",side_effect=parts) as read, \
                     patch.object(worker.os,"write") as write:
                    if accepted:
                        owned.verify_native_admission(Event(),monotonic()+1)
                        self.assertEqual(read.call_args_list[1].args[1],len(worker._NATIVE_ADMISSION)-4)
                    else:
                        with self.assertRaises(worker.PrefixWorkerError):
                            owned.verify_native_admission(Event(),monotonic()+1)
                    write.assert_not_called()
                    self.assertFalse(owned.no_descendants_verified,
                                     "only the pinned parent admission may commit a verified receipt")

    def test_native_admission_rechecks_pins_and_cancel_before_any_pcm(self):
        phases=[]
        proc=Mock(pid=54321,returncode=None)
        proc.wait.side_effect=lambda **_:(setattr(proc,"returncode",-signal.SIGTERM) or -signal.SIGTERM)
        saved=[]
        candidate=worker._NativePrefixWorker(
            ("fixture pinned launch",),{},
            spawn=Mock(return_value=proc),validate=lambda:phases.append("validate"),
            cleanup_observer=saved.append,
        )
        stop=Event()

        def verified(_owned,_stop,_deadline):
            phases.append("receipt")
            stop.set()  # A command cancelled just as the trusted receipt arrives.

        def drained(owned,_deadline):
            owned.eof=True
            return "eof"

        def admit(owned):
            owned.owned=True

        with patch.object(worker._OwnedChild,"admit",admit), \
             patch.object(worker._OwnedChild,"verify_native_admission",verified), \
             patch.object(worker._OwnedChild,"_signal",return_value="sent") as signal_group, \
             patch.object(worker._OwnedChild,"_discard",drained), \
             patch.object(worker._OwnedChild,"exchange") as exchange:
            self.assertEqual(candidate.recognize(self.pcm(1500),stop),"")
            exchange.assert_not_called()
        self.assertEqual(phases,["validate","receipt","validate"])
        self.assertEqual([row.args[0] for row in signal_group.call_args_list],[signal.SIGTERM])
        report,=saved
        self.assertTrue(report.verified and report.no_descendants_verified)
        self.assertEqual(report.sigkill,"not_needed_verified_single_child")

    def test_native_receipt_with_changed_pins_never_uses_single_child_cleanup(self):
        proc=Mock(pid=54321,returncode=None)
        proc.wait.side_effect=lambda **_:(setattr(proc,"returncode",-signal.SIGTERM) or -signal.SIGTERM)
        reports=[]
        pins=Mock(side_effect=[None,worker.PrefixWorkerError("private pinned path changed")])
        candidate=worker._NativePrefixWorker(("fixture pinned launch",),{},
            spawn=Mock(return_value=proc),validate=pins,cleanup_observer=reports.append)

        def admit(owned):
            owned.owned=True
        def drained(owned,_deadline):
            owned.eof=True
            return "eof"

        with patch.object(worker._OwnedChild,"admit",admit), \
             patch.object(worker._OwnedChild,"verify_native_admission"), \
             patch.object(worker._OwnedChild,"_signal",return_value="sent") as signal_group, \
             patch.object(worker._OwnedChild,"_discard",drained), \
             patch.object(worker._OwnedChild,"exchange") as exchange:
            with self.assertRaisesRegex(worker.PrefixWorkerError,"did not complete"):
                candidate.recognize(self.pcm(1500),Event())
            exchange.assert_not_called()
        self.assertEqual([row.args[0] for row in signal_group.call_args_list],
                         [signal.SIGTERM,signal.SIGKILL])
        self.assertFalse(reports[0].no_descendants_verified)

    def test_verified_native_reap_shortcut_never_changes_generic_eperm(self):
        for proved, grace_eof, reap_timeout, allowed in (
            (True,True,False,True),
            (False,True,False,False),
            (True,False,False,False),
            (True,True,True,False),
        ):
            with self.subTest(proved=proved,grace_eof=grace_eof,reap_timeout=reap_timeout):
                proc=Mock(pid=54321,returncode=None)
                answers=iter([subprocess.TimeoutExpired("fixture launch",.05),-signal.SIGTERM]
                             if reap_timeout else [-signal.SIGTERM])
                def timed_wait(timeout):
                    answer=next(answers)
                    if isinstance(answer,Exception):
                        raise answer
                    proc.returncode=answer
                    return answer
                proc.wait.side_effect=timed_wait
                owned=worker._OwnedChild(proc)
                owned.owned=True
                owned.no_descendants_verified=proved

                def send(kind):
                    if kind==signal.SIGKILL:
                        raise PermissionError(errno.EPERM,"private process")
                    return "sent"

                def drain(_):
                    if owned.eof or grace_eof or proc.returncode is not None:
                        owned.eof=True
                        return "eof"
                    return "deadline"

                with patch.object(owned,"_signal",side_effect=send) as signals, \
                     patch.object(owned,"_discard",side_effect=drain):
                    result=owned.terminate("cancel",monotonic())
                self.assertTrue(result.leader_reaped and result.pipe_eof)
                self.assertEqual(result.verified,allowed)
                self.assertEqual([row.args[0] for row in signals.call_args_list],
                                 [signal.SIGTERM] if allowed else [signal.SIGTERM,signal.SIGKILL])
                if not allowed:
                    self.assertIn(worker.PrefixCleanupIssue("sigkill","permission_denied"),result.issues)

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
                 patch.object(worker.sys,"executable",str(launch)),patch.object(worker,"_NativePrefixWorker") as init:
                observer=Mock()
                recognize=worker.native_prefix_recognizer(model,config_sha256=sha256(config).hexdigest(),
                                                          weights_sha256=sha256(weights).hexdigest(),
                                                          cleanup_observer=observer)
                self.assertIs(init.call_args.kwargs["cleanup_observer"],observer)
                command=init.call_args.args[0]
                self.assertEqual(command[3],str(launch))
                self.assertEqual(command[2],worker.lab.OFFLINE_PROFILE+
                                 " (deny file-write*) (deny process-fork)")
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
