"""Bounded, in-memory evidence of a local browser review, not voice approval."""
from base64 import b64encode
from dataclasses import dataclass
from threading import Lock
from time import monotonic
from uuid import uuid4

from .studio import Problem, RATE, ident

MAX_TICKETS = 16
TICKET_SECONDS = 180


@dataclass
class _Ticket:
    pins: tuple
    not_before: float
    expires: float
    ended: bool = False


class SignatureReview:
    def __init__(self, library):
        self.library = library
        self.lock = Lock()
        self.pending = {}

    def _prune(self, now):
        for key in list(self.pending):
            if self.pending[key].expires <= now:
                del self.pending[key]

    def _ticket(self, token, *, pins=None):
        token = ident(token)
        now = monotonic()
        self._prune(now)
        state = self.pending.get(token)
        if not state or (pins is not None and state.pins != pins):
            raise Problem("This exact take review expired or changed. Listen again.")
        return state, now

    def routes(self, action, data):
        allowed = {
            "list": {"character"},
            "preview": {"character", "take_id", "sha256", "revision"},
            "ended": {"ticket"}, "cancel": {"ticket"},
            "save": {"ticket", "character", "take_id", "sha256", "revision", "label", "reviewed"},
            "play": {"character", "reference", "sha256", "revision"},
            "remove": {"character", "reference"},
        }
        if action not in allowed or set(data) != allowed[action]:
            raise Problem("Choose a supported private signature reference action.")
        if action == "list":
            choices = self.library.candidates(data["character"])
            result = self.library.list(data["character"])
            if choices["revision"] != result["revision"]:
                raise Problem("Character settings changed. Load the references again.")
            return {**result, "takes": choices["takes"]}
        if action == "cancel":
            with self.lock:
                self.pending.pop(ident(data["ticket"]), None)
            return {"cancelled": True}
        if action == "ended":
            with self.lock:
                ticket, now = self._ticket(data["ticket"])
                if now < ticket.not_before:
                    raise Problem("Finish playing the exact take before confirming it.")
                ticket.ended = True
            return {"ready": True}
        if action == "play":
            raw = self.library.read_exact(data["character"], data["reference"],
                                          expected_sha=data["sha256"], expected_revision=data["revision"])
            return {"wav": b64encode(raw).decode("ascii"), "sha256": data["sha256"]}
        if action == "remove":
            return self.library.remove(data["character"], data["reference"])
        character, take, checksum, revision = (data[key] for key in ("character", "take_id", "sha256", "revision"))
        pins = character, take, checksum, revision
        if action == "preview":
            raw, samples = self.library.preview_selected(character, take, expected_sha=checksum, expected_revision=revision)
            token = uuid4().hex
            with self.lock:
                now = monotonic()
                self._prune(now)
                if len(self.pending) >= MAX_TICKETS:
                    raise Problem("Stop an existing signature review and try again.")
                self.pending[token] = _Ticket(pins, now + max(0, samples / RATE - .04), now + TICKET_SECONDS)
            return {"ticket": token, "wav": b64encode(raw).decode("ascii"), "sha256": checksum}
        if data["reviewed"] is not True:
            raise Problem("Confirm that you listened to this exact take.")
        with self.lock:
            ticket, _ = self._ticket(data["ticket"], pins=pins)
            if not ticket.ended:
                raise Problem("Finish playing the exact take before confirming it.")
            del self.pending[data["ticket"]]
        return self.library.register(character, take, data["label"], expected_sha=checksum,
                                     expected_revision=revision, reviewed=True)
