"""Local, reviewed manual-cue spoken roundtable; not autonomous conversation."""
import base64
import binascii
from collections import OrderedDict
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
import re
from threading import Event, Lock
from time import monotonic
from unicodedata import category
from uuid import UUID

from .spoken_roundtable import SpokenRoundtable, TurnID
from .studio import CAST, Problem, dialogue

PCM_LIMIT = 8 * 32_000
ROUND_TABLE_BODY_LIMIT = (PCM_LIMIT + 2) // 3 * 4 + 2048
_IDLE_SECONDS = 120
_RETIRED_COUNT = 64
_FIELDS = {
    "prepare": {"round", "speakers", "limit", "acknowledged"},
    "cue": {"round", "speaker", "pcm"}, "render": {"round", "generation", "text"},
    "draft-reply": {"round", "generation", "text"},
    "type-cue": {"round", "generation", "speaker"},
    "status": {"round"}, "claim": {"round", "generation"},
    "heard": {"round", "generation", "samples", "sha256"},
    "interrupt": {"round", "generation"}, "drained": {"round", "generation"},
    "close": {"round"},
}


@dataclass
class _Round:
    identifier: str
    expires: float
    phase: str = "preparing"
    generation: int = 0
    played: int = 0
    engine: SpokenRoundtable | None = None
    lease: ExitStack | None = None
    preparing: bool = True
    stop: Event | None = None
    turn: TurnID | None = None
    claim_in_flight: bool = False
    drafted: bool = False
    closed: bool = False


def _identifier(value):
    try:
        ident = UUID(value) if type(value) is str and len(value) == 36 else None
    except ValueError:
        ident = None
    if ident is None or str(ident) != value or ident.version != 4:
        raise Problem("Use a fresh spoken round ID.")
    return value


def _cue_text(value):
    value = dialogue(value)
    if any(category(char) in ("Cc", "Cs") and char not in "\n\r\t" for char in value):
        raise Problem("The spoken cue contains unsupported characters.")
    return value


def _pcm(value):
    if type(value) is not str or not 1 <= len(value) <= (PCM_LIMIT + 2) // 3 * 4:
        raise Problem("Record one microphone cue, up to eight seconds.")
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise Problem("The microphone cue was not valid PCM.") from None
    if not 8000 <= len(raw) <= PCM_LIMIT or len(raw) % 2:
        raise Problem("Record one PCM16 microphone cue, from a quarter-second to eight seconds.")
    return raw


class SpokenRoundtableAPI:
    """One admitted round, one cue, one exact-voice output. Never stores a transcript.

    The server host injects shared foreground admission and the existing local
    recognizer. The authenticated local browser owns capture and playback.
    Browser receipts prove lifecycle/sample identity, not physical acoustics.
    """

    def __init__(self, studio, *, admission, recognize, draft_reply=None, clock=monotonic):
        self.studio, self._admission, self._recognize = studio, admission, recognize
        self._draft_reply = draft_reply
        self._clock = clock
        self._lock = Lock()
        self._active = None
        self._retired = OrderedDict()
        self._shutdown = False
        self._releasing = False
        self._unsafe_cleanup = False

    @staticmethod
    def _empty(identifier):
        return {"round": identifier, "state": "closed", "next": None, "played": 0, "generation": 0}

    def _remember(self, snapshot):
        self._retired[snapshot["round"]] = snapshot
        self._retired.move_to_end(snapshot["round"])
        while len(self._retired) > _RETIRED_COUNT:
            self._retired.popitem(last=False)

    def _renew(self, row):
        row.expires = self._clock() + _IDLE_SECONDS

    def _expire(self):
        row = self._active
        if row and self._clock() >= row.expires:
            self._stop_locked(row, close=True)

    @contextmanager
    def _guard(self):
        lease = None
        try:
            with self._lock:
                try:
                    self._expire()
                    yield
                finally:
                    row = self._active
                    if row and self._settled(row):
                        self._remember(self._snapshot(row))
                        self._active = None
                        lease, row.lease = row.lease, None
                        self._releasing = lease is not None
        finally:
            if lease is not None:
                try:
                    lease.close()
                except Exception:
                    with self._lock:
                        self._shutdown = self._unsafe_cleanup = True
                    raise Problem("Spoken round output closed, but local ownership could not be verified.") from None
                finally:
                    with self._lock:
                        self._releasing = False

    def _sync(self, row):
        if not row.engine:
            return None
        state = row.engine.state()
        row.played = state["played"]
        if row.phase == "rendering":
            if state["state"] == "ready" and state["busy"]:
                row.phase = "output_ready"
            elif state["state"] == "refused" and not state["busy"]:
                row.phase, row.turn = "refused", None
        if row.phase == "draining" and not (row.stop or row.preparing or row.claim_in_flight or state["busy"]):
            row.phase, row.turn = ("closed" if row.closed else "ready"), None
        return state

    def _snapshot(self, row):
        state = self._sync(row)
        return {"round": row.identifier, "state": row.phase if row.phase != "claiming" else "rendering",
                "next": state["next"] if state and not row.closed else None,
                "played": row.played, "generation": row.generation}

    def _settled(self, row):
        state = self._sync(row)
        return (row.closed or row.phase == "complete") and not (
            row.preparing or row.stop or row.claim_in_flight or (state and state["busy"])
        )

    def _stop_locked(self, row, *, close=False):
        if close:
            row.closed = True
        if row.stop:
            row.stop.set()
        if row.engine:
            if close:
                row.engine.close()
            else:
                row.engine.interrupt()
        busy = row.preparing or row.stop or row.claim_in_flight or (row.engine and row.engine.state()["busy"])
        if busy:
            row.phase = "draining"
        else:
            row.phase, row.turn = ("closed" if row.closed else "ready"), None

    def busy(self):
        with self._guard():
            return self._unsafe_cleanup or self._releasing or bool(self._active and not self._settled(self._active))

    def reap(self):
        with self._guard():
            pass

    def shutdown(self):
        with self._guard():
            self._shutdown = True
            if self._active:
                self._stop_locked(self._active, close=True)

    def _current(self, identifier):
        if self._active is None or self._active.identifier != identifier:
            raise Problem("This spoken round is not active. Start a new round.")
        return self._active

    @staticmethod
    def _check_generation(row, generation):
        if type(generation) is not int or generation != row.generation:
            raise Problem("That spoken cue is no longer current.")

    def _prepare(self, identifier, payload):
        speakers, limit = payload["speakers"], payload["limit"]
        if (payload["acknowledged"] is not True or type(speakers) is not list or not 2 <= len(speakers) <= 3
                or any(type(speaker) is not str or speaker not in CAST for speaker in speakers)
                or len(set(speakers)) != len(speakers) or type(limit) is not int or not len(speakers) <= limit <= 9):
            raise Problem("Choose two or three distinct cast voices, enough turns for everyone, and confirm playback.")
        with self._guard():
            if self._shutdown or self._active is not None or self._releasing:
                raise Problem("Wait for the previous spoken round to finish or drain.")
            if identifier in self._retired:
                raise Problem("Use a fresh spoken round ID.")
            row = self._active = _Round(identifier, self._clock() + _IDLE_SECONDS)
        lease = ExitStack()
        try:
            try:
                lease.enter_context(self._admission())
            except Problem:
                raise
            except Exception:
                raise Problem("The local foreground lane could not be reserved.") from None
            with self._guard():
                row.lease = lease
                if row.closed:
                    raise Problem("The spoken round was stopped before preparation.")
            try:
                sequence = SpokenRoundtable(self.studio, speakers, turns=limit)
            except Exception:
                raise Problem("Confirm distinct, individually listened-to and approved Voice Shelf assignments for all selected characters.") from None
            with self._guard():
                if row.closed:
                    sequence.close()
                    raise Problem("The spoken round was stopped before preparation.")
                row.engine, row.phase = sequence, "ready"
                self._renew(row)
                return self._snapshot(row)
        except Exception:
            with self._guard():
                self._stop_locked(row, close=True)
            raise
        finally:
            with self._guard():
                row.preparing = False
                if row.engine is None:
                    row.phase = "closed"

    def _capture(self, identifier, speaker, raw):
        with self._guard():
            row = self._current(identifier)
            snapshot = self._snapshot(row)
            if (row.closed or row.stop is not None or row.preparing
                    or row.phase not in ("ready", "refused") or not row.engine
                    or not snapshot["next"] or speaker != snapshot["next"]):
                raise Problem("Cue only the next participant after previous work has drained.")
            row.generation += 1
            row.drafted = False
            stop = row.stop = Event()
            row.phase = "recognizing"
            self._renew(row)
        try:
            text = _cue_text(self._recognize(raw, stop))
            with self._guard():
                if row.closed or stop.is_set():
                    raise Problem("The spoken cue was stopped.")
                row.phase = "review"
                self._renew(row)
                return {**self._snapshot(row), "text": text}
        except Exception:
            with self._guard():
                if not row.closed and not stop.is_set():
                    row.phase = "refused"
            raise Problem("The local microphone cue could not be reviewed. Nothing was spoken. Try again if the round is open.") from None
        finally:
            with self._guard():
                row.stop = None

    def _draft(self, identifier, generation, text):
        if not callable(self._draft_reply):
            raise Problem("Local character drafting is unavailable. Keep the reviewed cue or close the round.")
        cue = _cue_text(text)
        with self._guard():
            row = self._current(identifier)
            self._check_generation(row, generation)
            snapshot = self._snapshot(row)
            speaker = snapshot["next"]
            if (row.closed or row.phase != "review" or row.stop is not None
                    or row.drafted or not speaker):
                raise Problem("Only the current reviewed cue can receive one character draft.")
            stop = row.stop = Event()
            row.phase = "drafting"
            self._renew(row)
        try:
            try:
                # Deliberately only a speaker and this one approved cue. No
                # prior assistant wording or conversation state is retained.
                answer = _cue_text(self._draft_reply(speaker, cue, stop))
            except Exception:
                with self._guard():
                    if row.closed or stop.is_set():
                        raise Problem("The spoken draft was stopped. Nothing was spoken.") from None
                    row.phase = "review"
                    self._renew(row)
                raise Problem("The local character draft did not finish. Nothing was spoken; your reviewed cue is unchanged.") from None
            with self._guard():
                if row.closed or stop.is_set():
                    raise Problem("The spoken draft was stopped. Nothing was spoken.")
                row.phase, row.drafted = "review", True
                self._renew(row)
                return {**self._snapshot(row), "text": answer}
        finally:
            with self._guard():
                row.stop = None

    def _claim(self, identifier, generation):
        with self._guard():
            row = self._current(identifier)
            self._check_generation(row, generation)
            self._sync(row)
            if row.closed or row.phase != "output_ready" or row.turn is None:
                raise Problem("Only the current unclaimed spoken cue may be played.")
            turn = row.turn
            row.phase, row.claim_in_flight = "claiming", True
            self._renew(row)
        try:
            offer = row.engine.claim(turn)
            with self._guard():
                if row.closed or row.phase != "claiming" or offer.stopped.is_set():
                    # No audio has crossed this service boundary. Only our own
                    # never-published offer can be drained here without a client.
                    row.engine.acknowledge_stopped_output(turn)
                    raise Problem("The spoken cue stopped before it could be played.")
                row.phase = "offered"
                self._renew(row)
            wav = base64.b64encode(offer.wav).decode("ascii")
            with self._guard():
                if row.closed or row.phase != "offered" or offer.stopped.is_set():
                    row.engine.acknowledge_stopped_output(turn)
                    raise Problem("The spoken cue stopped before it could be played.")
                return {**self._snapshot(row), "speaker": offer.speaker,
                        "samples": offer.samples, "sha256": offer.sha256, "wav": wav}
        except Exception:
            with self._guard():
                if not row.closed and row.phase == "claiming":
                    row.phase, row.turn = "refused", None
            raise Problem("Exact spoken output could not be verified or was stopped.") from None
        finally:
            with self._guard():
                row.claim_in_flight = False

    def routes(self, action, payload):
        if (type(action) is not str or action not in _FIELDS or type(payload) is not dict
                or set(payload) != _FIELDS[action]):
            raise Problem("Choose a supported spoken roundtable action.")
        identifier = _identifier(payload["round"])
        if action == "prepare":
            return self._prepare(identifier, payload)
        if action == "cue":
            if type(payload["speaker"]) is not str or payload["speaker"] not in CAST:
                raise Problem("Choose the next named participant.")
            return self._capture(identifier, payload["speaker"], _pcm(payload["pcm"]))
        if action == "draft-reply":
            return self._draft(identifier, payload["generation"], payload["text"])
        if action == "claim":
            return self._claim(identifier, payload["generation"])
        with self._guard():
            row = self._active
            if row is None or row.identifier != identifier:
                if action == "close" and identifier not in self._retired:
                    self._remember(self._empty(identifier))
                if action in ("status", "close", "interrupt", "drained") and identifier in self._retired:
                    return dict(self._retired[identifier])
                row = self._current(identifier)
            if action == "status":
                return self._snapshot(row)
            if action == "close":
                self._stop_locked(row, close=True)
                return self._snapshot(row)
            self._check_generation(row, payload["generation"])
            if action == "interrupt":
                self._stop_locked(row)
                return self._snapshot(row)
            if action == "drained":
                if row.phase == "draining" and row.turn is not None:
                    row.engine.acknowledge_stopped_output(row.turn)
                return self._snapshot(row)
            if row.closed or not row.engine:
                raise Problem("The spoken round has ended.")
            if action == "type-cue":
                next_speaker = self._snapshot(row)["next"]
                if (row.phase not in ("ready", "refused") or row.stop is not None
                        or row.preparing or not next_speaker or payload["speaker"] != next_speaker):
                    raise Problem("Cue only the next participant after previous work has drained.")
                row.generation += 1
                row.drafted = False
                row.phase = "review"
                self._renew(row)
            elif action == "render":
                if row.phase != "review" or row.stop is not None:
                    raise Problem("Review the current cue before rendering it.")
                row.turn = row.engine.start(row.engine.state()["next"], _cue_text(payload["text"]))
                row.phase = "rendering"
                self._renew(row)
            elif action == "heard":
                digest, samples = payload["sha256"], payload["samples"]
                if (row.phase != "offered" or row.claim_in_flight or row.turn is None or type(digest) is not str
                        or not re.fullmatch(r"[a-f0-9]{64}", digest)
                        or not row.engine.acknowledge_output(row.turn, samples, digest)):
                    raise Problem("Only the exact current playback receipt can advance this round.")
                row.turn = None
                row.phase = "ready" if row.engine.state()["next"] else "complete"
                self._renew(row)
            return self._snapshot(row)
