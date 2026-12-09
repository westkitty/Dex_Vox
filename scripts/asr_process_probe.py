#!/usr/bin/env python3
"""Offline synthetic proof of an isolated, cancellable ASR process boundary.

No model, microphone, service, socket, dependency installation, or user audio.
The only child is this file under isolated Python; fixture formats are tiny.
This is a process-containment probe, not a production sandbox or ASR adapter.
"""

from collections import deque
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
from threading import Event
from time import monotonic


MAX_PCM_BYTES = 3 * 16_000 * 2
MAX_EVENT_BYTES = 384
MAX_EVENTS = 4
IO_TIMEOUT = 2.0
TERM_GRACE = 0.12
SCRIPT = str(Path(__file__).resolve())
_CHILD_ARG = "--internal-probe-child"
_TYPES = frozenset({"partial", "final", "descendant_ready"})


class ProbeError(RuntimeError):
    pass


def _pcm_ok(pcm):
    return type(pcm) is bytes and 320 <= len(pcm) <= MAX_PCM_BYTES and len(pcm) % 2 == 0


def _emit(*events):
    raw = b"".join(json.dumps({"kind": kind, "sequence": sequence}, separators=(",", ":")).encode("ascii") + b"\n"
                   for kind, sequence in events)
    # This known short fixture is held in one atomic pipe write.
    if not 0 < len(raw) < MAX_EVENT_BYTES or os.write(sys.stdout.fileno(), raw) != len(raw):
        raise ProbeError("Could not emit the synthetic event.")


def _unique_fields(pairs):
    output = {}
    for key, value in pairs:
        if key in output:
            raise ValueError("Duplicate fixture event field.")
        output[key] = value
    return output


def _child(role):
    """Never run arbitrary commands or real decoding; the test descendants hold the shared output pipe."""
    if role == "stubborn-descendant":
        if os.getpgrp() != os.getppid():
            raise ProbeError("The fixture descendant must remain in the worker group.")
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        _emit(("descendant_ready", 2), ("partial", 3))
        Event().wait()
        return
    if role not in ("normal", "stubborn") or os.getpgrp() != os.getpid():
        raise ProbeError("Fixture worker requires its own process group.")
    if role == "stubborn":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    pcm = sys.stdin.buffer.read(MAX_PCM_BYTES + 1)
    if not _pcm_ok(pcm):
        raise ProbeError("Invalid synthetic PCM.")
    _emit(("partial", 1))
    if role == "normal":
        _emit(("final", 2))
    else:
        # Descendant must share this private group and keep the output pipe until it exits.
        child = subprocess.Popen(
            [sys.executable, "-I", "-S", SCRIPT, _CHILD_ARG, "stubborn-descendant"],
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
        )
        child.wait()


class SyntheticASRProbe:
    """One process group, bounded stdin/stdout, and a generation revoked before cancellation."""

    def __init__(self, pcm, *, stubborn=False):
        if not _pcm_ok(pcm) or type(stubborn) is not bool:
            raise ProbeError("Use bounded synthetic 16 kHz mono PCM.")
        self._events = deque()
        self._buffer = bytearray()
        self._events_read = 0
        self._final = False
        self._cancelled = False
        self._eof = False
        self._closed = False
        self._saw_descendant = False
        self._process = subprocess.Popen(
            [sys.executable, "-I", "-S", SCRIPT, _CHILD_ARG, "stubborn" if stubborn else "normal"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            bufsize=0, env={"LANG": "C"}, close_fds=True, start_new_session=True,
        )
        self._group = self._process.pid
        self._group_owned = False
        try:
            if self._group == os.getpgrp() or os.getpgid(self._process.pid) != self._group:
                raise ProbeError("The worker is not in its own process group.")
            self._group_owned = True
            os.set_blocking(self._process.stdin.fileno(), False)
            os.set_blocking(self._process.stdout.fileno(), False)
            self._write_pcm(pcm)
        except BaseException:
            # If isolated-group admission failed, signal only our direct worker.
            if self._group_owned:
                try:
                    self.cancel()
                except (ProbeError, ProcessLookupError, subprocess.TimeoutExpired):
                    self._process.kill()
                    self._process.wait(timeout=IO_TIMEOUT)
                    self._close_pipes()
            else:
                self._process.kill()
                self._process.wait(timeout=IO_TIMEOUT)
                self._close_pipes()
            raise

    def _write_pcm(self, pcm):
        deadline, sent = monotonic() + IO_TIMEOUT, 0
        fd = self._process.stdin.fileno()
        while sent < len(pcm):
            remaining = deadline - monotonic()
            if remaining <= 0 or not select.select([], [fd], [], remaining)[1]:
                raise ProbeError("Fixture input deadline expired.")
            try:
                sent += os.write(fd, pcm[sent:sent + 4096])
            except BlockingIOError:
                continue
        self._process.stdin.close()

    def _close_pipes(self):
        self._process.stdin.close()
        self._process.stdout.close()
        self._closed = True

    def _read_available(self, deadline):
        if self._eof:
            return b""
        fd = self._process.stdout.fileno()
        remaining = deadline - monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            return None
        try:
            data = os.read(fd, MAX_EVENT_BYTES)
        except BlockingIOError:
            return None
        if not data:
            self._eof = True
        return data

    def _parse(self, raw):
        if len(raw) > MAX_EVENT_BYTES or self._events_read >= MAX_EVENTS or self._final:
            raise ProbeError("Fixture response exceeded the event contract.")
        try:
            event = json.loads(raw, object_pairs_hook=_unique_fields)
        except (ValueError, RecursionError) as exc:
            raise ProbeError("Invalid fixture event.") from exc
        if (not isinstance(event, dict) or set(event) != {"kind", "sequence"}
                or not isinstance(event["kind"], str) or event["kind"] not in _TYPES
                or type(event["sequence"]) is not int or event["sequence"] != self._events_read + 1):
            raise ProbeError("Invalid fixture event.")
        self._events_read += 1
        self._saw_descendant = self._saw_descendant or event["kind"] == "descendant_ready"
        self._final = event["kind"] == "final"
        self._events.append(event)

    def next_event(self):
        if self._cancelled or self._closed:
            return None
        deadline = monotonic() + IO_TIMEOUT
        while not self._events:
            data = self._read_available(deadline)
            if data is None:
                raise ProbeError("Fixture event deadline expired.")
            if not data:
                if self._buffer:
                    raise ProbeError("Fixture closed mid-event.")
                return None
            self._buffer.extend(data)
            while b"\n" in self._buffer:
                raw, _sep, trail = self._buffer.partition(b"\n")
                self._buffer = trail
                self._parse(raw)
            if len(self._buffer) > MAX_EVENT_BYTES:
                raise ProbeError("Fixture event is too large.")
        return self._events.popleft()

    def _signal_worker_group(self, sig):
        if not self._group_owned or self._group == os.getpgrp():
            raise ProbeError("Refusing to signal a process group the probe did not create.")
        try:
            os.killpg(self._group, sig)
        except ProcessLookupError:
            pass

    def _discard_to_eof(self, seconds):
        deadline = monotonic() + seconds
        discarded = 0
        while not self._eof and discarded <= MAX_EVENT_BYTES * MAX_EVENTS:
            data = self._read_available(deadline)
            if data is None:
                break
            discarded += len(data)
        return self._eof

    def cancel(self):
        """Revoke delivery first, then prove leader reap and EOF for the fixture group."""
        if self._closed:
            raise ProbeError("Fixture was already closed.")
        self._cancelled = True
        queued_events = len(self._events)
        self._events.clear()
        self._buffer.clear()
        self._signal_worker_group(signal.SIGTERM)
        escalated = not self._discard_to_eof(TERM_GRACE)
        if not escalated:
            try:
                self._process.wait(timeout=TERM_GRACE)
            except subprocess.TimeoutExpired:
                escalated = True
        if escalated:
            self._signal_worker_group(signal.SIGKILL)
        try:
            leader_status = self._process.wait(timeout=IO_TIMEOUT)
            eof = self._discard_to_eof(IO_TIMEOUT)
            if not eof:
                raise ProbeError("A fixture pipe holder did not exit within the bound.")
            return {"leader_reaped": True, "return_code": leader_status,
                    "fixture_descendant_ready": self._saw_descendant, "group_pipe_eof": True,
                    "required_sigkill": escalated, "revoked_queued_events": queued_events,
                    "events_after_cancel": 0}
        finally:
            self._close_pipes()

    def finish(self):
        """Require a natural exit and a final event before calling the fixture complete."""
        if self._closed or self._cancelled or not self._final or self.next_event() is not None:
            raise ProbeError("Fixture has no complete terminal sequence.")
        status = self._process.wait(timeout=IO_TIMEOUT)
        self._close_pipes()
        if status != 0:
            raise ProbeError("Fixture did not complete normally.")

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        if not self._closed:
            self.cancel()


def run_probe():
    pcm = bytes(320)
    with SyntheticASRProbe(pcm, stubborn=True) as hanging:
        before = [hanging.next_event(), hanging.next_event()]
        cancelled = hanging.cancel()
        if hanging.next_event() is not None:
            raise ProbeError("Fixture produced a stale event after cancellation.")
    with SyntheticASRProbe(pcm) as fresh:
        new_generation = [fresh.next_event(), fresh.next_event()]
        fresh.finish()
    return {"version": 1, "enabled": False, "admission": "fixture_only",
            "evidence": "Synthetic process cancellation only; no real decoder or device used.",
            "initial_generation": before, "cancel": cancelled, "new_generation": new_generation}


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == _CHILD_ARG:
        _child(sys.argv[2])
    elif len(sys.argv) == 1:
        print(json.dumps(run_probe(), indent=2))
    else:
        raise SystemExit("Usage: python3 scripts/asr_process_probe.py")
