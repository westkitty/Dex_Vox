"""Unwired, owner-acceptance fixture for single-output, exact-voice turns.

Nothing in the production app exposes or starts this sequencer. It accepts only
one explicitly supplied speech line per turn and does not use a mic or model.
"""
from dataclasses import dataclass, field
from hashlib import sha256
from threading import Event, Lock, Thread
from uuid import uuid4

from .studio import CAST, Problem, audio_info, dialogue


MAX_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class VoicePin:
    profile: str
    fingerprint: str
    engine: str

    def binding(self):
        return {"profile": self.profile, "fingerprint": self.fingerprint,
                "engine": self.engine, "reviewed": 1}


@dataclass(frozen=True, slots=True)
class TurnID:
    round: str
    generation: int


class StopReceipt:
    """Consumer-facing cancellation signal without set/clear methods."""
    def __init__(self, event):
        self.__event = event

    def is_set(self):
        return self.__event.is_set()

    def wait(self, timeout=None):
        return self.__event.wait(timeout)


@dataclass(frozen=True, slots=True)
class SpokenOffer:
    turn: TurnID
    speaker: str
    samples: int
    sha256: str
    wav: bytes
    stopped: StopReceipt


@dataclass(slots=True)
class _Turn:
    id: TurnID
    speaker: str
    stopped: Event = field(default_factory=Event)
    phase: str = "rendering"
    check_in_flight: bool = True
    output_owned: bool = False
    offer: SpokenOffer | None = None
    receipt: tuple | None = None


class SpokenRoundtable:
    """One exclusive output *lane*, never a shared transcript.

    The consumer must claim once, immediately observe the stop token, and send
    the exact physical output acknowledgement only after playback. If stopped
    after claiming, it must release old output and acknowledge the drain before
    any later turn can start. Invalid/late/stale events cannot advance order.
    """

    def __init__(self, studio, speakers, *, turns=4):
        if (not isinstance(speakers, (list, tuple)) or not 2 <= len(speakers) <= 3
                or any(not isinstance(s, str) or s not in CAST for s in speakers)
                or len(set(speakers)) != len(speakers) or type(turns) is not int or not len(speakers) <= turns <= 9):
            raise Problem("Choose two or three distinct cast members and enough turns for each to speak, up to nine.")
        self._shelf = studio.shelf
        if self._shelf is None or studio.test_voices:
            raise Problem("Spoken tests must use individually approved bindings, never built-in fixture voices.")
        self._order = tuple(speakers)
        self._pins = {speaker:self._read_approved(speaker) for speaker in self._order}
        if len({p.profile for p in self._pins.values()}) != len(self._order):
            raise Problem("Each participant must have a different approved voice profile.")
        self._check_all()
        self._limit = turns
        self._lock = Lock()
        self._round_id = uuid4().hex
        self._turn = None
        self._last = "ready"
        self._generation = self._played = 0
        self._closed = False

    def _read_approved(self, speaker):
        binding = self._shelf.binding(speaker)
        if not binding or binding.get("reviewed") != 1:
            raise Problem("Each participant needs its own listened-to Voice Shelf assignment.")
        profile = self._shelf.validate_binding(binding)
        if profile.get("approval") != "approved":
            raise Problem("Each participant needs an approved upstream voice, not just a ready draft.")
        return VoicePin(binding["profile"], binding["fingerprint"], binding["engine"])

    def _check_all(self):
        for speaker,pinned in self._pins.items():
            if self._read_approved(speaker) != pinned:
                raise Problem("A participant's exact voice changed. No alternate was used.")

    def _next(self):
        return None if self._closed or self._played >= self._limit else self._order[self._played % len(self._order)]

    def state(self):
        """Process state only: no speech, private profile metadata or audio."""
        with self._lock:
            t = self._turn
            return {"state":t.phase if t else self._last, "next":self._next(),
                    "busy":bool(t), "played":self._played}

    def start(self, speaker, line):
        cue = dialogue(line)
        with self._lock:
            if self._turn is not None or self._next() is None:
                raise Problem("The current spoken turn or output is not fully drained.")
            if speaker != self._next():
                raise Problem("Cue the next participant in the round order.")
            self._generation += 1
            t = self._turn = _Turn(TurnID(self._round_id,self._generation),speaker)
            try:
                Thread(target=self._render,args=(t,cue),name="dex-spoken-round",daemon=True).start()
            except RuntimeError as exc:
                self._turn = None
                raise Problem("The spoken turn did not start.") from exc
            return t.id

    def _render(self,t,cue):
        result = None
        try:
            if t.stopped.is_set():
                return
            self._check_all()
            if t.stopped.is_set():
                return
            wav = self._shelf.render(t.speaker,cue,self._pins[t.speaker].binding(),stop=t.stopped)
            if t.stopped.is_set():
                return
            self._check_all()
            if not isinstance(wav,bytes) or len(wav)>MAX_BYTES:
                raise Problem("The verified spoken WAV exceeded its local limit.")
            samples,_ = audio_info(wav)
            result = SpokenOffer(t.id,t.speaker,samples,sha256(wav).hexdigest(),wav,StopReceipt(t.stopped))
        except Exception:
            # Do not propagate raw service errors, voice labels, or cue text.
            result = None
        finally:
            with self._lock:
                t.check_in_flight=False
                if t.stopped.is_set():
                    self._release_stopped(t)
                elif result is None:
                    self._turn=None
                    self._last="refused"
                else:
                    t.offer=result
                    t.phase="ready"

    def claim(self, turn):
        """Return exactly one still-approved WAV or refuse without playing it."""
        with self._lock:
            t = self._turn
            if t is None or t.id != turn or t.phase != "ready":
                raise Problem("Only the current unclaimed spoken turn can be offered.")
            t.phase, t.check_in_flight = "checking", True
        try:
            self._check_all()
        except Exception:
            with self._lock:
                t.check_in_flight=False
                if t.stopped.is_set():
                    self._release_stopped(t)
                else:
                    t.offer=None
                    self._turn=None
                    self._last="refused"
            raise Problem("Exact voice approval could not be confirmed before playback.") from None
        with self._lock:
            t.check_in_flight=False
            if t.stopped.is_set():
                self._release_stopped(t)
                raise Problem("The spoken turn was interrupted before playback.")
            offer = t.offer
            t.offer = None
            t.receipt = (offer.samples,offer.sha256)
            t.phase, t.output_owned = "offered", True
            return offer

    def acknowledge_output(self,turn,samples,digest):
        """Accept an exact current receipt once, after trusted output completes."""
        with self._lock:
            t = self._turn
            if (t is None or t.id != turn or t.phase != "offered" or t.stopped.is_set()
                    or type(samples) is not int or t.receipt != (samples,digest)):
                return False
            self._turn = None
            self._played += 1
            self._last = "complete" if self._next() is None else "ready"
            return True

    def _release_stopped(self,t):
        if not t.check_in_flight and not t.output_owned:
            self._turn=None
            self._last="closed" if self._closed else "interrupted"

    def _stop_turn(self):
        t = self._turn
        if t:
            t.stopped.set()
            t.phase="draining"
            t.offer=t.receipt=None
            self._release_stopped(t)
            return t.id
        return None

    def interrupt(self):
        """Stops this entire round's current voice, wherever it is in the lane."""
        with self._lock:
            return self._stop_turn()

    def acknowledge_stopped_output(self, turn):
        """Trusted player confirms all scheduled output from the stopped turn is gone."""
        with self._lock:
            t = self._turn
            if t is None or t.id != turn or not t.stopped.is_set() or not t.output_owned:
                return False
            t.output_owned=False
            self._release_stopped(t)
            return True

    def close(self):
        with self._lock:
            self._closed=True
            self._stop_turn()
            if self._turn is None:
                self._last="closed"
