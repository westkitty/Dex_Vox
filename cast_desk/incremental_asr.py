"""Offline prototype for repeated-prefix recognition, not an enabled microphone path.

Owner integration, if independently admitted, must mint tickets through its
CaptionReducer, give this one controller the authorized in-order PCM frames,
and run its pulls on the admitted inference scheduler. A draft can only enter
the caption reducer; that reducer and the existing voice gates still own any
explicit confirmed-final handoff. When finishing or stopping, discard the old
preview in the UI; on cancel also interrupt the caption reducer's same ticket.
No engine, threads, storage, history, network, or LLM calls are created here.
"""

from dataclasses import dataclass, field
from threading import Event, Lock

from .live_captions import CaptionTicket, MAX_CAPTION_CHARS, MAX_COUNTER


# Existing capture: mono signed PCM16 LE at 16 kHz, 320 samples per 20 ms.
FRAME_BYTES = 640
MAX_TURN_FRAMES = 725  # Same 14.5s hard limit as Live Talk capture.
PREFIX_FRAMES = (75, 125, 175)  # Benchmarked 1.5s, 2.5s and 3.5s prefixes.


@dataclass(frozen=True, slots=True)
class RecognitionDraft:
    ticket: CaptionTicket
    sequence: int
    stage: str
    text: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class RecognitionSnapshot:
    phase: str
    draft: RecognitionDraft | None


@dataclass(slots=True)
class _Capture:
    ticket: CaptionTicket
    pcm: bytearray = field(default_factory=bytearray, repr=False)
    phase: str = "collecting"
    claimed_prefix: int = 0
    sequence: int = 0
    draft: RecognitionDraft | None = None


@dataclass(slots=True)
class _Job:
    ticket: CaptionTicket
    sequence: int
    final: bool
    frames: int
    stop: Event = field(default_factory=Event)


def _caption_text(raw):
    if type(raw) is not str or len(raw) > MAX_CAPTION_CHARS:
        raise ValueError("Invalid recognition result.")
    if any((ord(ch) < 32 and ch not in "\n\t") or ord(ch) == 127 for ch in raw):
        raise ValueError("Invalid recognition result.")
    raw.encode("utf-8")  # Reject unpaired surrogates rather than forwarding them.
    return raw.strip()


class PrefixASR:
    """One physical decode slot per controller; bounded logical capture state.

    The caller can run `run_next` on a worker while collecting frames. Pass a
    local callable `recognize(pcm, stop_event) -> str`. The Event gates results
    and lets a cooperative engine abort. An engine that ignores it still
    occupies the only slot until it returns. Do not run engine work elsewhere
    in parallel and do not infer GPU cancellation or latency from this class.
    """

    def __init__(self):
        self._lock = Lock()
        self._epoch = 0
        self._capture = None
        self._job = None

    @staticmethod
    def _ticket_shape(ticket):
        return (type(ticket) is CaptionTicket and type(ticket.epoch) is int
                and type(ticket.turn) is int and 1 <= ticket.turn <= MAX_COUNTER)

    def _current(self, ticket):
        return (self._capture if self._ticket_shape(ticket) and self._capture
                and self._capture.ticket == ticket else None)

    def begin(self, ticket):
        """Start a new scope from the same caption reducer; never revive old scopes."""
        if not self._ticket_shape(ticket):
            raise ValueError("Use a new caption capture ticket.")
        with self._lock:
            if not self._epoch < ticket.epoch <= MAX_COUNTER:
                raise ValueError("Use a new caption capture ticket.")
            if self._job:
                self._job.stop.set()
            self._epoch = ticket.epoch
            self._capture = _Capture(ticket)

    def append(self, ticket, pcm):
        """Append one admitted frame; reject stale, sealed or over-limit input."""
        if type(pcm) is not bytes or len(pcm) != FRAME_BYTES:
            raise ValueError("Use one 20 ms PCM16 frame.")
        with self._lock:
            capture = self._current(ticket)
            if not capture or capture.phase != "collecting" or len(capture.pcm) >= MAX_TURN_FRAMES * FRAME_BYTES:
                return False
            capture.pcm.extend(pcm)
            return True

    def finish(self, ticket):
        """Seal input and invalidate speculative results before any final decode."""
        with self._lock:
            capture = self._current(ticket)
            if not capture or capture.phase != "collecting":
                return False
            capture.phase = "final-pending" if capture.pcm else "final-empty"
            capture.draft = None
            if self._job and self._job.ticket == ticket:
                self._job.stop.set()
            return True

    def cancel(self, ticket):
        """Clear current input/output and signal stop without admitting overlap."""
        with self._lock:
            if not self._current(ticket):
                return False
            self._capture = None
            if self._job and self._job.ticket == ticket:
                self._job.stop.set()
            return True

    def read(self, ticket):
        """Snapshot for display only. Validate the ticket again at consumption."""
        with self._lock:
            capture = self._current(ticket)
            return RecognitionSnapshot(capture.phase, capture.draft) if capture else None

    @staticmethod
    def _current_prefix(capture):
        frames = len(capture.pcm) // FRAME_BYTES
        return max((threshold for threshold in PREFIX_FRAMES if threshold <= frames), default=0)

    def _claim(self):
        with self._lock:
            capture = self._capture
            if self._job or not capture:
                return None
            final = capture.phase == "final-pending"
            if final:
                frames = len(capture.pcm) // FRAME_BYTES
            elif capture.phase == "collecting":
                frames = self._current_prefix(capture)
                if frames <= capture.claimed_prefix:
                    return None
                capture.claimed_prefix = frames
            else:
                return None
            pcm = bytes(memoryview(capture.pcm)[:frames * FRAME_BYTES])
            if final:
                capture.pcm.clear()
            capture.sequence += 1
            job = self._job = _Job(capture.ticket, capture.sequence, final, frames)
            return job, pcm

    def _release(self, job, text, failed):
        with self._lock:
            self._job = None
            capture = self._current(job.ticket)
            if not capture or job.stop.is_set():
                return
            if job.final:
                capture.phase = "final-failed" if failed else "final-ready" if text else "final-empty"
            elif capture.phase != "collecting" or self._current_prefix(capture) > job.frames:
                return
            if not failed and text:
                capture.draft = RecognitionDraft(job.ticket, job.sequence, "final" if job.final else "partial", text)

    def run_next(self, recognize):
        """Try one decode, returning whether a slot was admitted, not whether it succeeded."""
        claimed = self._claim()
        if not claimed:
            return False
        job, pcm = claimed
        text, failed = None, True
        try:
            if not job.stop.is_set():
                text = _caption_text(recognize(pcm, job.stop))
                failed = False
        except Exception:
            # Provider failures or malformed texts never leak content/paths into output.
            pass
        finally:
            self._release(job, text, failed)
        return True
