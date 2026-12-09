"""Unwired resident transport lab. All runnable audio and text are synthetic.

Running --benchmark explicitly prepares a warm stdlib child; it never opens a
microphone or a native model. On cancellation the resident is discarded rather
than trusting a task interrupt inside a potentially uncooperative decoder.
"""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import select
import struct
import subprocess
import sys
from threading import Event, Lock
from time import monotonic, sleep
from uuid import uuid4

if __package__:
    from . import prefix_asr_worker as isolated
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import prefix_asr_worker as isolated


_READY = b"DEXVOX-RESIDENT-FIXTURE-1\n"
_PREAMBLE = struct.Struct(">I")
_TICKET_BYTES = 16
_MAX_INPUT = 15 * 32_000
_MAX_BODY = 1 + _TICKET_BYTES + _MAX_INPUT
_MAX_RESULT = _TICKET_BYTES + isolated._MAX_REPLY
_MIN_FINAL = 3200  # 100ms of complete 16 kHz signed mono PCM.
_PREVIEW = b"P"
_FINAL = b"F"


class ResidentError(RuntimeError):
    """Bounded transport error, never containing paths, response bytes or text."""


@dataclass(frozen=True)
class Result:
    text: str
    decode_roundtrip_ms: float


def _milliseconds(started):
    return round((monotonic() - started) * 1000, 3)


def _frame(body):
    return _PREAMBLE.pack(len(body)) + body


def _valid(kind, pcm):
    return type(pcm) is bytes and (
        (kind == _PREVIEW and len(pcm) in isolated._PREFIX_BYTES)
        or (kind == _FINAL and _MIN_FINAL <= len(pcm) <= _MAX_INPUT and len(pcm) % 2 == 0)
    )


class ResidentPrefixBench:
    """One explicitly prepared owned child and one request on its pipes."""

    def __init__(self, *, spawn=None, timeout=2):
        if not .05 <= timeout <= 8:
            raise ValueError("Resident deadline must be bounded.")
        self._spawn = subprocess.Popen if spawn is None else spawn
        self._timeout = timeout
        self._owned = None
        self._operation = Lock()
        self._closed = self._poisoned = False

    def _check_open(self):
        if self._closed or self._poisoned:
            raise ResidentError("Resident worker is no longer available.")

    def _read_exact(self, count, stop, deadline):
        fd = self._owned.child.stdout.fileno()
        data = bytearray()
        while len(data) < count:
            if not select.select([fd], [], [], isolated._tick(deadline, stop))[0]:
                continue
            try:
                piece = os.read(fd, count - len(data))
            except BlockingIOError:
                continue
            if not piece:
                self._owned.eof = True
                raise ResidentError("Resident worker closed before completing its response.")
            data.extend(piece)
        return bytes(data)

    def _write_exact(self, data, stop, deadline):
        fd = self._owned.child.stdin.fileno()
        remaining = memoryview(data)
        while remaining:
            # Before the request is completely written, an already readable
            # response is stale/unexpected. Refuse it rather than queue writes.
            output = self._owned.child.stdout.fileno()
            readable, writable, _ = select.select([output], [fd], [], isolated._tick(deadline, stop))
            if readable:
                raise ResidentError("Resident worker emitted an out-of-turn response.")
            if writable:
                try:
                    count = os.write(fd, remaining[:4096])
                except BlockingIOError:
                    continue
                if count <= 0:
                    raise ResidentError("Resident worker could not read the request.")
                remaining = remaining[count:]

    def _retire(self, trigger):
        child = self._owned
        if child is None:
            return
        started = monotonic()
        try:
            report = child.terminate(trigger, started)
        except Exception:
            self._poisoned = True
            raise ResidentError("Resident worker cleanup could not be verified.") from None
        finally:
            # Always attempt both closes. The transport is never reused after
            # a cancellation, partial write, protocol error, or deadline.
            pipe_errors = child.close_pipes()
            if pipe_errors:
                self._poisoned = True
        if not report.verified or self._poisoned:
            self._poisoned = True
            raise ResidentError("Resident worker cleanup could not be verified.")
        self._owned = None

    def _command(self):
        return (sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--fixture-child")

    def _read_ready(self, stop, deadline):
        if self._read_exact(len(_READY), stop, deadline) != _READY:
            raise ResidentError("Resident fixture handshake did not match.")

    def _verify_request_identity(self):
        pass  # The fixture has no model or native launcher pins.

    def prepare(self, stop=None):
        """Start the fixture and wait for its protocol, with no audio input."""
        stop = Event() if stop is None else stop
        if not self._operation.acquire(blocking=False):
            raise ResidentError("A resident operation is already active.")
        try:
            self._check_open()
            if self._owned is not None:
                return 0.0
            if stop.is_set():
                return None
            started = monotonic()
            deadline = started + self._timeout
            command = self._command()
            try:
                self._owned = isolated._OwnedChild(self._spawn(
                    command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    cwd="/", start_new_session=True, close_fds=True, bufsize=0,
                    env={"HOME":"/var/empty","HF_HOME":"/var/empty","LANG":"C",
                         "HF_HUB_OFFLINE":"1","TRANSFORMERS_OFFLINE":"1"},
                ))
                self._owned.admit()
                self._read_ready(stop,deadline)
                isolated._tick(deadline, stop)
                return _milliseconds(started)
            except isolated._Cancelled:
                self._retire("cancel")
                return None
            except BaseException as error:
                self._retire("admission")
                if isinstance(error, (KeyboardInterrupt, SystemExit)):
                    raise
                raise ResidentError("Resident worker could not be prepared.") from None
        finally:
            self._operation.release()

    def preview(self, pcm, stop):
        return self._decode(_PREVIEW, pcm, stop)

    def final(self, pcm, stop):
        return self._decode(_FINAL, pcm, stop)

    def _decode(self, kind, pcm, stop):
        if not _valid(kind, pcm):
            raise ResidentError("Invalid resident PCM length.")
        if not self._operation.acquire(blocking=False):
            raise ResidentError("A resident operation is already active.")
        try:
            self._check_open()
            if stop.is_set():
                return None
            if self._owned is None:
                raise ResidentError("Prepare the resident fixture explicitly first.")
            # New identity for every operation, even when reusing the same child.
            ticket = uuid4().bytes
            started = monotonic()
            deadline = started + self._timeout
            try:
                self._verify_request_identity()
                self._write_exact(_frame(kind + ticket + pcm), stop, deadline)
                header = self._read_exact(_PREAMBLE.size, stop, deadline)
                size, = _PREAMBLE.unpack(header)
                if not _TICKET_BYTES < size <= _MAX_RESULT:
                    raise ResidentError("Resident response exceeded its frame bounds.")
                body = self._read_exact(size, stop, deadline)
                if body[:_TICKET_BYTES] != ticket:
                    raise ResidentError("Resident response did not match the current request.")
                parsed = json.loads(body[_TICKET_BYTES:], object_pairs_hook=isolated.lab._unique_fields)
                if type(parsed) is not dict or set(parsed) != {"text"}:
                    raise ResidentError("Invalid resident result.")
                text = isolated._check_text(parsed["text"])
                self._verify_request_identity()
                isolated._tick(deadline, stop)
                return Result(text, _milliseconds(started))
            except isolated._Cancelled:
                self._retire("cancel")
                return None
            except BaseException as error:
                self._retire("transport")
                if isinstance(error, (KeyboardInterrupt, SystemExit)):
                    raise
                raise ResidentError("Resident request did not complete.") from None
        finally:
            self._operation.release()

    def close(self):
        with self._operation:
            self._closed = True
            if not self._poisoned:
                self._retire("retire")


def _stdio_exact(reader, n):
    chunks = bytearray()
    while len(chunks) < n:
        piece = reader.read(n - len(chunks))
        if not piece:
            return None
        chunks.extend(piece)
    return bytes(chunks)


def _fixture_result(kind, pcm):
    tag = "prefix" if kind == _PREVIEW else "fresh-final"
    return f"{tag}:{len(pcm)//32}"


def _serve_fixture(reader, writer):
    """Fixed synthetic provider: no MLX, device, real audio or text input."""
    writer.write(_READY)
    writer.flush()
    _serve_requests(reader, writer, _fixture_result)


def _serve_requests(reader, writer, infer):
    while True:
        header = _stdio_exact(reader, _PREAMBLE.size)
        if header is None:
            return
        size, = _PREAMBLE.unpack(header)
        if not 1 + _TICKET_BYTES < size <= _MAX_BODY:
            return
        body = _stdio_exact(reader, size)
        if body is None:
            return
        kind, ticket, pcm = body[:1], body[1:1+_TICKET_BYTES], body[1+_TICKET_BYTES:]
        if not _valid(kind, pcm):
            return
        # Test marker reports whole independent request duration, not any
        # previously accumulated values, saved audio, or production transcript.
        output = json.dumps({"text":isolated._check_text(infer(kind, pcm))},
                            separators=(",",":"),ensure_ascii=False).encode("utf-8")
        if len(output)>isolated._MAX_REPLY:
            raise ResidentError("Resident reply exceeds its bound.")
        writer.write(_frame(ticket + output))
        writer.flush()
        del body, header, pcm, ticket, output


def run_benchmark():
    worker = ResidentPrefixBench()
    try:
        preparation = worker.prepare()
        onset = monotonic()
        # Simulate a capture clock, not a decoder. The supplied bytes are zeros;
        # no source microphone, real speech, or model is accessed.
        sleep(1.5)
        prefix = worker.preview(bytes(48_000), Event())
        onset_to_draft = _milliseconds(onset)
        sleep(max(0, 2.5 - (monotonic() - onset)))
        final = worker.final(bytes(80_000), Event())
        onset_to_final = _milliseconds(onset)
        if prefix.text != "prefix:1500" or final.text != "fresh-final:2500":
            raise ResidentError("Fixture unexpectedly reused a draft as a final result.")
        return {
            "scope":"synthetic stdlib resident transport only",
            "cold_mlx_or_physical_acceptance":False,
            "prepare_ms":preparation,
            "preview_roundtrip_ms":prefix.decode_roundtrip_ms,
            "onset_to_draft_ms":onset_to_draft,
            "fresh_final_roundtrip_ms":final.decode_roundtrip_ms,
            "onset_to_fresh_final_ms":onset_to_final,
        }
    finally:
        worker.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["--fixture-child"]:
        _serve_fixture(sys.stdin.buffer, sys.stdout.buffer)
    elif sys.argv[1:] == ["--benchmark"]:
        print(json.dumps(run_benchmark(), sort_keys=True))
    else:
        raise SystemExit("Use --benchmark for the opt-in synthetic transport benchmark.")
